"""服务端状态、业务动作与分析编排（单进程、内存态、线程安全）。

片区隔离口径（本次修复）
------------------------
旧小计按“共用分馆”做连通分量划分片区（见 :mod:`app.regions`）。
* 每个片区独立做非负整数可行性核对；坏账片列出待核分馆，触及该片的
  新年报组一律 ``suspended``（暂停出数），且不参与补查名单覆盖；
* 其余在算组仍用原有的“有理张成 + 最少补查子集”口径，但等式只取
  本组/在算范围所牵涉片区的旧小计与已收册次，单片坏账不再全局毒化；
* 录入校验按“本馆所属片区的旧小计 + 本片其他馆已收册次”进行，
  失败抛 :class:`EntryRejected`（路由 409）且**不修改任何状态**，
  因此此前已收下的录入全部保留；
* 旧底账被替换（导入 CSV / 载入样例 / 换档）后，片区与影响范围每次
  分析都按新底账重新划定（区域结果带版本缓存，换档即失效）。
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import solver
from .csvio import CSVImportError, parse_old_csv
from .regions import Region, partition_regions, region_for_branch
from .scenarios import (
    SCENARIOS,
    resolve_scenario_kind,
    scenario_csv_text,
)

MAX_BRANCHES = 14

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"
SAMPLE_CSV_PATH = SAMPLES_DIR / "old_subtotals_sample.csv"

# 内置补查样例：8 馆、6 条旧小计（旧档系数秩为 5，留有 3 个不确定方向）。
SAMPLE_CSV_FALLBACK = """记录编号,旧小计册次,所含分馆
OLD-01,580,东区分馆;西区分馆
OLD-02,590,南区分馆;北区分馆
OLD-03,800,中心分馆;少儿馆
OLD-04,390,开发区馆;城郊馆
OLD-05,1230,东区分馆;南区分馆;中心分馆
OLD-06,740,西区分馆;北区分馆;少儿馆
"""

SAMPLE_GROUPS: List[Dict[str, Any]] = [
    {"name": "城东片年报组", "branches": ["东区分馆", "西区分馆"]},
    {"name": "开发城郊片组", "branches": ["开发区馆", "城郊馆"]},
    {"name": "城区核心组", "branches": ["东区分馆", "南区分馆", "中心分馆"]},
    {"name": "城北少儿组", "branches": ["西区分馆", "北区分馆", "少儿馆"]},
    {"name": "中心城区总组", "branches": ["中心分馆", "东区分馆", "西区分馆", "南区分馆"]},
    {"name": "城北生活组", "branches": ["北区分馆", "西区分馆", "城郊馆"]},
    {"name": "少儿专架组", "branches": ["少儿馆"]},
    {"name": "开发区专馆组", "branches": ["开发区馆"]},
]
SAMPLE_CHECKABLE = ["东区分馆", "北区分馆", "开发区馆", "少儿馆"]
# 最少补查方案（枚举按馆序取到的第一个基数最小解）
SAMPLE_PLAN = ["东区分馆", "北区分馆", "开发区馆"]
SAMPLE_VALUES = {"东区分馆": 320, "北区分馆": 180, "开发区馆": 240}
SAMPLE_CONFLICT_VALUE = {"branch": "开发区馆", "value": 999}


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


@dataclass
class OldRecord:
    id: str
    label: str
    branches: List[str]
    volume: int


@dataclass
class Group:
    id: str
    name: str
    branches: List[str]


@dataclass
class Entry:
    branch: str
    value: int
    accepted_at: float = field(default_factory=time.time)


class StateError(ValueError):
    """业务校验错误（路由层映射为 400）。"""


class EntryRejected(StateError):
    """录入因无法通过同一套非负整数一致性校验而被退回（路由映射为 409）。"""


class Store:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.old_records: List[OldRecord] = []
        self.groups: List[Group] = []
        self.checkable: List[str] = []
        self.entries: Dict[str, Entry] = {}
        self.import_note: Optional[str] = None
        # 片区划分只依赖旧档；旧档替换时递增版本并清空缓存。
        self._ledger_version = 0
        self._regions_cache: Optional[List[Region]] = None

    # ------------------------------------------------------------------ 基础
    def branch_universe(self) -> List[str]:
        """馆名按“旧档首次出现、再按新组首次出现”排序去重。"""
        seen: Dict[str, None] = {}
        order: List[str] = []
        for rec in self.old_records:
            for b in rec.branches:
                if b not in seen:
                    seen[b] = None
                    order.append(b)
        for g in self.groups:
            for b in g.branches:
                if b not in seen:
                    seen[b] = None
                    order.append(b)
        return order

    def _check_capacity(self, extra: int = 0) -> None:
        n = len(self.branch_universe()) + extra
        if n > MAX_BRANCHES:
            raise StateError(f"本年报最多涉及 {MAX_BRANCHES} 个分馆，当前将达到 {n} 馆")

    def _regions_locked(self) -> List[Region]:
        """当前旧档的片区划分（带缓存；调用方须持有 ``self._lock``）。"""
        if self._regions_cache is None:
            self._regions_cache = partition_regions(self.old_records)
        return self._regions_cache

    def _invalidate_ledger_locked(self) -> None:
        self._ledger_version += 1
        self._regions_cache = None

    # ------------------------------------------------------------------ 动作
    def reset(self) -> None:
        with self._lock:
            self.old_records = []
            self.groups = []
            self.checkable = []
            self.entries = {}
            self.import_note = None
            self._invalidate_ledger_locked()

    def import_csv(self, raw: bytes | str, filename: str = "") -> Dict[str, Any]:
        with self._lock:
            records = parse_old_csv(raw)
            new_branches: List[str] = []
            seen = set()
            for r in records:
                for b in r.branches:
                    if b not in seen:
                        seen.add(b)
                        new_branches.append(b)
            # 容量按“新旧档 + 现有分组”的并集估算
            group_branches = {b for g in self.groups for b in g.branches}
            union_count = len(set(new_branches) | group_branches)
            if union_count > MAX_BRANCHES:
                raise StateError(
                    f"CSV 涉及 {len(new_branches)} 馆，与现有新年报组合并后共 "
                    f"{union_count} 馆，超过上限 {MAX_BRANCHES}"
                )
            self.old_records = [
                OldRecord(id=new_id("OLD"), label=r.label, branches=list(r.branches),
                          volume=r.volume)
                for r in records
            ]
            # 旧档替换（换档）后，此前按旧档校验收下的录入不再可信，清空并提示
            self.entries = {}
            self._invalidate_ledger_locked()
            regions = self._regions_locked()
            bad = [r for r in regions if r.bad]
            scope_note = f"；按共用分馆划分为 {len(regions)} 个片区"
            if bad:
                scope_note += "，其中 " + "、".join(
                    f"「{r.name}」({len(r.branches)} 馆待核)" for r in bad
                ) + " 底账配不平、涉及组将暂停出数"
            self.import_note = (
                f"已导入 {len(records)} 条旧小计、{len(new_branches)} 个分馆"
                + (f"（来源 {filename}）" if filename else "")
                + scope_note
                + "；已清空此前录入的册次，请重新查回录入。"
            )
            return self.snapshot()

    def load_sample(self, kind: str = "classic") -> Dict[str, Any]:
        """载入内置样例。

        ``kind="classic"`` 为原 8 馆补查样例（单片连通、全流程回归）；
        ``kind="north_south_bad"`` / ``"north_south_fixed"`` 为北南片
        坏账隔离与换档场景（见 :mod:`app.scenarios`）。
        """
        with self._lock:
            if not kind or kind == "classic":
                scenario_key = "classic"
            else:
                scenario_key = resolve_scenario_kind(kind)
                if scenario_key is None:
                    raise StateError(f"未知的内置样例档位：{kind!r}")

            if scenario_key == "classic":
                csv_text = SAMPLE_CSV_PATH.read_text(encoding="utf-8") \
                    if SAMPLE_CSV_PATH.exists() else SAMPLE_CSV_FALLBACK
                records = parse_old_csv(csv_text)
                self.old_records = [
                    OldRecord(id=f"OLD-S{i+1:02d}", label=r.label,
                              branches=list(r.branches), volume=r.volume)
                    for i, r in enumerate(records)
                ]
                self.groups = [
                    Group(id=f"GRP-S{i+1:02d}", name=g["name"],
                          branches=list(g["branches"]))
                    for i, g in enumerate(SAMPLE_GROUPS)
                ]
                self.checkable = list(SAMPLE_CHECKABLE)
                self.import_note = (
                    "已载入“补查样例”：8 馆、6 条旧小计、8 个新年报组；"
                    "全部旧小计经重叠名单连成 1 个片区且底账配平。"
                    "请勾选/确认可查账分馆并执行补查录入。"
                )
            else:
                scenario = SCENARIOS[scenario_key]
                scenario_code = "BAD" if scenario_key == "north_south_bad" else "FIX"
                csv_text = scenario_csv_text(scenario_key, SAMPLES_DIR)
                records = parse_old_csv(csv_text)
                self.old_records = [
                    OldRecord(
                        id=f"RGN-{scenario_code}-{i+1:02d}",
                        label=r.label, branches=list(r.branches), volume=r.volume,
                    )
                    for i, r in enumerate(records)
                ]
                self.groups = [
                    Group(id=f"GRP-RGN-{i+1:02d}", name=str(g["name"]),
                          branches=list(g["branches"]))  # type: ignore[arg-type]
                    for i, g in enumerate(scenario.groups)
                ]
                self.checkable = list(scenario.checkable)
                if scenario_key == "north_south_bad":
                    self.import_note = (
                        "已载入“北南片坏账样例（坏账档）”：北片 BN-01/BN-02 两条旧小计"
                        "互相打架、整片配不出非负整数册次（北片 3 馆列为待核，涉及的 "
                        "2 个北片组与 1 个南北跨片组暂停出数）；南片 6 条旧小计齐全"
                        "自洽，8 个南片组照常按原口径计算，最少补查名单仅覆盖这些组"
                        "（南片东区、南片北区、南片开发区，共 3 馆）。可试：南片开发区"
                        "=999 被退回；依次录 南片东区=320、南片北区=180、南片开发区=240；"
                        "再试录北片任意馆会被 409 退回且南片已录数据保留。"
                    )
                else:
                    self.import_note = (
                        "已“换档”载入北南片修正新底账：北片 BN-02 已核正为 180，"
                        "北片重新配平，片区影响范围已按新底账重划——原暂停的 2 个"
                        "北片组与南北跨片组全部恢复出数，补查名单扩展为覆盖全部 11 组"
                        "的最少 4 馆方案（北片东区、南片东区、南片南区、南片开发区）。"
                        "按页面名单录入底牌值即可看到全部 11 组小计。"
                    )
            self.entries = {}
            self._invalidate_ledger_locked()
            # 立即触发一次片区核对，使坏档问题在首次快照中就可见
            self._regions_locked()
            return self.snapshot()

    def upsert_group(self, name: str, branches: List[str], gid: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            name = (name or "").strip()
            if not name:
                raise StateError("新年报组名称不能为空")
            clean: List[str] = []
            seen = set()
            for b in branches or []:
                b = (b or "").strip()
                if b and b not in seen:
                    seen.add(b)
                    clean.append(b)
            if not clean:
                raise StateError("每个新年报组至少要填写一个分馆")
            if gid:
                g = next((x for x in self.groups if x.id == gid), None)
                if g is None:
                    raise StateError("要修改的年报组不存在")
                g.name = name
                g.branches = clean
            else:
                g = Group(id=new_id("GRP"), name=name, branches=clean)
                self.groups.append(g)
            self._check_capacity()
            return self.snapshot()

    def delete_group(self, gid: str) -> Dict[str, Any]:
        with self._lock:
            before = len(self.groups)
            self.groups = [g for g in self.groups if g.id != gid]
            if len(self.groups) == before:
                raise StateError("要删除的年报组不存在")
            return self.snapshot()

    def set_checkable(self, names: List[str]) -> Dict[str, Any]:
        with self._lock:
            universe = set(self.branch_universe())
            clean: List[str] = []
            seen = set()
            for n in names or []:
                n = (n or "").strip()
                if not n:
                    continue
                if n not in universe:
                    raise StateError(f"分馆 {n!r} 不在当前旧档/名单中，不能标记为可查账")
                if n not in seen:
                    seen.add(n)
                    clean.append(n)
            self.checkable = clean
            # 取消勾选的馆若已有录入，保留录入：录入代表已查回的真实数，
            # 勾选只表示“还能查账”。已收下的数据继续参与计算，但不允许再录新值。
            return self.snapshot()

    # ---------------------------------------------------------------- 录入
    def _scoped_entry_equations(
        self, branch: str, value: int
    ) -> tuple[List[List[int]], List[int], Optional[Region]]:
        """构造一次录入的核对等式集：本片旧小计 + 本片其他馆已收册次 + 本次值。

        分馆不属于任何旧小计片区（只出现在新年报名单里）时，它自成一个
        单馆坐标块；不同片的等式坐标互不相交，不参与本次核对。
        """
        regions = self._regions_locked()
        region = region_for_branch(regions, branch)

        if region is not None:
            scope = list(region.branches)
            pos = dict(region.branch_pos)
            equations: List[tuple[List[int], int]] = []
            region_record_ids = set(region.record_ids)
            for rec in self.old_records:
                if rec.id not in region_record_ids:
                    continue
                q = [0] * len(scope)
                for b in rec.branches:
                    q[pos[b]] += 1
                equations.append((q, rec.volume))
            for b, entry in self.entries.items():
                if b == branch or b not in pos:
                    continue  # 同馆旧值以本次新值为准；外片馆坐标不相交
                q = [0] * len(scope)
                q[pos[b]] = 1
                equations.append((q, entry.value))
            q_new = [0] * len(scope)
            q_new[pos[branch]] = 1
            equations.append((q_new, value))
            rows = [c for c, _b in equations]
            rhs = [b for _c, b in equations]
            return rows, rhs, region

        # 名单外馆（无旧小计关联）：单馆块；同馆历史录入被本次替换
        return [[1], [value], None]

    def enter_value(self, branch: str, value: Any) -> Dict[str, Any]:
        """录入一个查回册次；按“本片旧小计 + 本片其他馆已收册次”做一致性校验。

        校验失败时不修改任何状态（退回本次录入），返回带诊断的异常；
        此前已收下的其他录入原样保留。
        """
        with self._lock:
            branch = (branch or "").strip()
            if not branch:
                raise StateError("缺少分馆名称")
            universe = self.branch_universe()
            if branch not in universe:
                raise StateError(f"分馆 {branch!r} 不在当前名单中")
            if branch not in self.checkable:
                raise StateError(
                    f"分馆「{branch}」尚未勾选为“能查账”，请先在第 3 步勾选后再录入"
                )
            try:
                if isinstance(value, bool):
                    raise ValueError
                if isinstance(value, int):
                    v = value
                else:
                    s = str(value).strip().replace(",", "").replace("，", "")
                    if not s.isdigit():
                        raise ValueError
                    v = int(s)
            except (ValueError, TypeError):
                raise StateError(f"册次必须是非负整数，收到：{value!r}")
            if v < 0:
                raise StateError("册次不能为负数")

            rows, rhs, region = self._scoped_entry_equations(branch, v)

            rational_ok = solver.rational_consistent(rows, rhs)
            ok, _witness, reason = solver.find_nonnegative_integer_solution(
                list(zip(rows, rhs)), len(rows[0]) if rows else 0
            )
            region_hint = ""
            if region is not None and region.bad:
                pending = "、".join(region.branches)
                region_hint = (
                    f"「{region.name}」片区的 {len(region.record_ids)} 条旧小计本身就"
                    f"无法配成一套非负整数册次（{region.issue}）；该片待核分馆为：{pending}。"
                    "请先核对/换档修正本片底账，再行回填。"
                )
            if not rational_ok:
                raise EntryRejected(
                    "录入被退回：本片旧小计与该实查数在有理数层面就互相矛盾，"
                    "不可能来自同一套分馆册次。" + region_hint
                    + " 本次录入未收下，已有录入全部保留。"
                )
            if not ok:
                raise EntryRejected(
                    f"录入被退回：{reason or '本片数据无法对应同一套非负整数分馆册次'}。"
                    + region_hint
                    + " 旧小计与实查数无法同时来自同一套非负整数的分馆册次，"
                    "本次录入未收下，已有录入全部保留。"
                )

            self.entries[branch] = Entry(branch=branch, value=v)
            return self.snapshot()

    def remove_entry(self, branch: str) -> Dict[str, Any]:
        with self._lock:
            branch = (branch or "").strip()
            if branch not in self.entries:
                raise StateError("该分馆没有已收下的录入")
            del self.entries[branch]
            # 撤销一条单位等式后，更少约束仍可行；分析会立即重算名单与小计
            return self.snapshot()

    # ---------------------------------------------------------------- 分析
    def _group_scope_equations(
        self, g: Group, regions: List[Region]
    ) -> tuple[List[str], List[List[int]], List[int], List[Dict[str, Any]], List[int]]:
        """为单个在算组构造其专属坐标范围与等式（所涉好片区旧档＋范围内录入）。

        返回 (scope_branches, rows, rhs, meta, target_q)。
        """
        region_by_branch = {b: r for r in regions for b in r.branches}
        touched = [r for r in regions if any(b in r.branch_set for b in g.branches)]
        scope: List[str] = []
        scope_set = set()
        for r in touched:  # 片区按编号顺序
            for b in r.branches:
                if b not in scope_set:
                    scope.append(b)
                    scope_set.add(b)
        for b in g.branches:  # 仅出现在新年报名单、不属于任何旧片的馆
            if b not in region_by_branch and b not in scope_set:
                scope.append(b)
                scope_set.add(b)
        pos = {b: i for i, b in enumerate(scope)}

        rows: List[List[int]] = []
        rhs: List[int] = []
        meta: List[Dict[str, Any]] = []
        touched_record_ids = {rid for r in touched for rid in r.record_ids}
        for rec in self.old_records:  # 保持旧档原始顺序，公式系数稳定
            if rec.id not in touched_record_ids:
                continue
            q = [0] * len(scope)
            for b in rec.branches:
                q[pos[b]] += 1
            rows.append(q)
            rhs.append(rec.volume)
            meta.append({
                "kind": "old", "ref": rec.id, "label": rec.label,
                "detail": "＋".join(rec.branches), "amount": rec.volume,
            })
        for b in sorted(self.entries.keys()):
            if b not in pos:
                continue
            e = self.entries[b]
            q = [0] * len(scope)
            q[pos[b]] = 1
            rows.append(q)
            rhs.append(e.value)
            meta.append({
                "kind": "checked", "ref": f"ENTRY-{b}", "label": f"查回·{b}",
                "detail": f"{b} 原账册次", "amount": e.value,
            })
        target = [0] * len(scope)
        for b in g.branches:
            target[pos[b]] += 1
        return scope, rows, rhs, meta, target

    def analyze(self) -> Dict[str, Any]:
        with self._lock:
            branches = self.branch_universe()
            n = len(branches)

            regions = self._regions_locked()
            region_by_branch = {b: r for r in regions for b in r.branches}

            # 坏账片区 → 全局提示条（不再压制其他片的出数）
            issues: List[Dict[str, str]] = []
            for r in regions:
                if r.bad:
                    issues.append({
                        "level": "error",
                        "code": "region_infeasible",
                        "region_id": r.id,
                        "message": (
                            f"片区「{r.name}」的 {len(r.record_ids)} 条旧小计对不上，"
                            f"无法配成一套非负整数分馆册次：{r.issue}"
                            f" 该片待核分馆：{'、'.join(r.branches)}；"
                            f"涉及该片的年报组已暂停出数，补查名单不覆盖这些组。"
                        ),
                    })

            # 每个片区被哪些组触及（用于片区卡片的影响范围）
            affected: Dict[str, List[Dict[str, str]]] = {r.id: [] for r in regions}
            for g in self.groups:
                for r in regions:
                    if any(b in r.branch_set for b in g.branches):
                        affected[r.id].append({"id": g.id, "name": g.name})

            group_results: List[Dict[str, Any]] = []
            active_data: List[Dict[str, Any]] = []
            suspended_payload: List[Dict[str, Any]] = []

            for g in self.groups:
                touched = [r for r in regions if any(b in r.branch_set for b in g.branches)]
                bad_touch = [r for r in touched if r.bad]
                item: Dict[str, Any] = {
                    "id": g.id, "name": g.name, "branches": list(g.branches),
                    "computable": False, "value": None, "value_fraction": None,
                    "terms": [], "formula_text": "",
                    "status": "active",
                    "region_ids": [r.id for r in touched],
                    "region_names": [r.name for r in touched],
                    "suspended": False,
                    "suspend_reasons": [],
                }

                if bad_touch:
                    item["status"] = "suspended"
                    item["suspended"] = True
                    item["suspend_reasons"] = [
                        {
                            "region_id": r.id,
                            "region_name": r.name,
                            "issue": r.issue or "本片底账无法配平",
                            "pending_branches": list(r.branches),
                        }
                        for r in bad_touch
                    ]
                    group_results.append(item)
                    suspended_payload.append({
                        "id": g.id, "name": g.name, "branches": list(g.branches),
                        "reasons": item["suspend_reasons"],
                    })
                    continue

                scope, rows, rhs, meta, target = self._group_scope_equations(g, regions)
                comp = solver.groups_currently_computable(rows, [target])[0] if target else False
                item["computable"] = bool(comp)
                if comp:
                    coeff = solver.express_as_combination(rows, target)
                    if coeff is not None:
                        total = Fraction(0)
                        terms: List[Dict[str, Any]] = []
                        for e, c in enumerate(coeff):
                            if c == 0:
                                continue
                            amount = Fraction(rhs[e])
                            product = c * amount
                            total += product
                            terms.append({
                                "coefficient": _frac_text(c),
                                "coefficient_num": c.numerator,
                                "coefficient_den": c.denominator,
                                "label": meta[e]["label"],
                                "kind": meta[e]["kind"],
                                "detail": meta[e]["detail"],
                                "amount": rhs[e],
                                "product": _frac_text(product),
                            })
                        item["terms"] = terms
                        item["value_fraction"] = _frac_text(total)
                        item["value"] = total.numerator // total.denominator \
                            if total.denominator == 1 else None
                        item["formula_text"] = _formula_text(terms, total)
                group_results.append(item)
                active_data.append({
                    "group": g, "item": item, "scope": scope,
                    "rows": rows, "rhs": rhs, "target": target,
                })

            # -------------------------------------------------- 补查名单（只覆盖在算组）
            entered = set(self.entries.keys())
            checkable_set = set(self.checkable)

            plan_scope: List[str] = []
            plan_scope_set = set()
            active_region_ids = {rid for d in active_data for rid in d["item"]["region_ids"]}
            for r in regions:  # 片区序
                if r.id in active_region_ids:
                    for b in r.branches:
                        if b not in plan_scope_set:
                            plan_scope.append(b)
                            plan_scope_set.add(b)
            for d in active_data:  # 组内、不属于任何旧片的馆
                for b in d["group"].branches:
                    if b not in region_by_branch and b not in plan_scope_set:
                        plan_scope.append(b)
                        plan_scope_set.add(b)
            ppos = {b: i for i, b in enumerate(plan_scope)}

            plan_rows: List[List[int]] = []
            active_region_record_ids = {
                rid for r in regions if r.id in active_region_ids for rid in r.record_ids
            }
            for rec in self.old_records:
                if rec.id not in active_region_record_ids:
                    continue
                q = [0] * len(plan_scope)
                for b in rec.branches:
                    q[ppos[b]] += 1
                plan_rows.append(q)
            for b in sorted(self.entries.keys()):
                if b in ppos:
                    q = [0] * len(plan_scope)
                    q[ppos[b]] = 1
                    plan_rows.append(q)

            plan_targets: List[List[int]] = []
            for d in active_data:
                q = [0] * len(plan_scope)
                for b in d["group"].branches:
                    q[ppos[b]] += 1
                plan_targets.append(q)

            plan_avail: Dict[str, Any]
            plan_ideal: Optional[Dict[str, Any]]
            missing_checkable: List[str] = []

            if not self.groups:
                plan_avail = {"branches": [], "size": None, "feasible": False}
                plan_ideal = None
            elif not active_data:
                # 所有组都触及坏账片：没有需要覆盖的在算组，名单为空（ vacuous ），
                # 页面应引导先处理坏账片，而不是报“无法凑齐方案”。
                plan_avail = {"branches": [], "size": 0, "feasible": True, "vacuous": True}
                plan_ideal = {"branches": [], "size": 0}
            else:
                avail_idx = [
                    i for i, b in enumerate(plan_scope)
                    if b in checkable_set and b not in entered
                ]
                all_idx = [i for i, b in enumerate(plan_scope) if b not in entered]
                plan_avail_idx = solver.minimum_check_subset(
                    plan_rows, plan_targets, avail_idx, len(plan_scope)
                )
                plan_ideal_idx = solver.minimum_check_subset(
                    plan_rows, plan_targets, all_idx, len(plan_scope)
                )
                if plan_avail_idx is not None:
                    plan_avail = {
                        "branches": [plan_scope[i] for i in plan_avail_idx],
                        "size": len(plan_avail_idx), "feasible": True,
                    }
                else:
                    plan_avail = {"branches": [], "size": None, "feasible": False}
                if plan_ideal_idx is not None:
                    plan_ideal = {
                        "branches": [plan_scope[i] for i in plan_ideal_idx],
                        "size": len(plan_ideal_idx),
                    }
                else:
                    plan_ideal = None
                if plan_avail_idx is None and plan_ideal_idx is not None:
                    ticked = set(self.checkable)
                    missing_checkable = [
                        b for b in plan_ideal["branches"] if b not in ticked
                    ]

            unsupported_groups = [
                {"id": g.id, "name": g.name, "branches": list(g.branches)}
                for g, item in zip(self.groups, group_results)
                if item["status"] == "active" and not item["computable"]
            ]

            regions_payload = [
                {
                    "id": r.id,
                    "index": r.index,
                    "name": r.name,
                    "status": "bad" if r.bad else "ok",
                    "branches": list(r.branches),
                    "branch_count": len(r.branches),
                    "records": [
                        {"id": rid, "label": lab, "volume": vol,
                         "branches": list(members)}
                        for rid, lab, vol, members in zip(
                            r.record_ids, r.record_labels, r.rhs, r.record_branches)
                    ],
                    "record_count": len(r.record_ids),
                    "issue": r.issue,
                    "pending_branches": list(r.branches) if r.bad else [],
                    "affected_groups": affected.get(r.id, []),
                    "affected_group_names": [x["name"] for x in affected.get(r.id, [])],
                }
                for r in regions
            ]
            bad_regions_payload = [
                {"id": r.id, "name": r.name, "issue": r.issue,
                 "pending_branches": list(r.branches)}
                for r in regions if r.bad
            ]

            return {
                "branches": branches,
                "max_branches": MAX_BRANCHES,
                "branch_count": n,
                "old_records": [
                    {"id": r.id, "label": r.label, "branches": list(r.branches),
                     "volume": r.volume}
                    for r in self.old_records
                ],
                "regions": regions_payload,
                "groups": group_results,
                "checkable": list(self.checkable),
                "entries": [
                    {"branch": b, "value": e.value,
                     "accepted_at": int(e.accepted_at * 1000)}
                    for b, e in sorted(self.entries.items())
                ],
                "issues": issues,
                "import_note": self.import_note,
                "analysis": {
                    "computable_count": sum(
                        1 for g in group_results if g["computable"] and g["value"] is not None
                    ),
                    "total_group_count": len(group_results),
                    "active_group_count": len(active_data),
                    "suspended_group_count": len(suspended_payload),
                    "region_count": len(regions),
                    "bad_region_count": len(bad_regions_payload),
                    "bad_regions": bad_regions_payload,
                    "suspended_groups": suspended_payload,
                    "plan_scope_branches": plan_scope,
                    "unsupported_groups": unsupported_groups,
                    "plan_available": plan_avail,
                    "plan_ideal": plan_ideal,
                    "missing_checkable": missing_checkable,
                },
            }

    def snapshot(self) -> Dict[str, Any]:
        return self.analyze()


def _frac_text(f: Fraction) -> str:
    if f.denominator == 1:
        return str(f.numerator)
    return f"{f.numerator}/{f.denominator}"


def _formula_text(terms: List[Dict[str, Any]], total: Fraction) -> str:
    if not terms:
        return "0"
    signed = []
    for t in terms:
        c = Fraction(t["coefficient_num"], t["coefficient_den"])
        sign = "−" if c < 0 else "＋"
        abs_c = _frac_text(abs(c))
        if abs_c == "1":
            body = f"{t['label']} 小计 {t['amount']}"
        else:
            body = f"有理数倍数 {abs_c} × {t['label']} 小计 {t['amount']}"
        signed.append(f"{sign} {body}")
    text = " ".join(signed).lstrip("＋ ").strip()
    return f"{text} ＝ {_frac_text(total)}"
