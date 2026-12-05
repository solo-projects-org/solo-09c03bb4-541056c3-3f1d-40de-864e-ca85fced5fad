"""片区划分与片区级坏账隔离（任务修复的核心数学编排）。

划片口径（严格按旧小计，不按新年报组）
----------------------------------------
* 每条旧小计 ``r`` 含有若干分馆，这些馆通过同一条记录互相牵连；
* 两条旧小计只要共用任意一个分馆，就属于同一片区；连通关系可传递
  （A、B 共用甲馆，B、C 共用乙馆，则 A/B/C 与名单中的全部馆同片）；
* 实现上就是“旧小计记录—分馆”二部图的连通分量，用并查集求。
* 新年报组允许跨片：组本身不参与划片，只在分析时映射到它所触及的片区。

坏账隔离
--------
对每个片区，只用本片的旧小计系数与右端，独立判定是否存在
``x ∈ Z_{\ge 0}^{m}`` 的分馆册次把本片全部旧小计配平：

* 配不出 → 该片 ``bad=True``，``pending_branches`` 即本片全部分馆
  （网页“待核分馆”名单），任何触及该片的新年报组暂停出数；
* 配得出 → 该片正常，涉及的组仍按原有理组合口径计算小计。

片区之间在旧档系数上天然块不相交（没有共用馆才会分成两个分量），
因此逐片求解与全局求解的线性结论一致，但单片坏账不再污染其他片的
出数与回填校验。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from . import solver


class _DSU:
    """按馆名做并查集（馆名即节点）。"""

    def __init__(self) -> None:
        self.parent: Dict[str, str] = {}

    def add(self, name: str) -> None:
        if name not in self.parent:
            self.parent[name] = name

    def find(self, name: str) -> str:
        root = name
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[name] != name:
            nxt = self.parent[name]
            self.parent[name] = root
            name = nxt
        return root

    def union(self, a: str, b: str) -> None:
        self.add(a)
        self.add(b)
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            # 按名字稳定挂接，保证分量顺序可复现
            if ra < rb:
                self.parent[rb] = ra
            else:
                self.parent[ra] = rb


_TRAILING_ID = re.compile(r"[\s\-_·•:：.．、,，()（）\[\]【】]*[A-Za-z0-9０-９]+$")
_GENERIC_TAIL = re.compile(
    r"(旧小计册次|旧小计|小计册次|小计册数|小计|册次|册数|借阅册次|借阅册数|"
    r"记录编号|记录名称|记录|档号|旧档编号|旧档|档案|编号|台账|底账|年报组?|年)+$"
)
_NAME_STRIP = " \t\r\n·•-_/\\|、,，;；:：.．()（）[]【】"


def _common_prefix(names: Sequence[str]) -> str:
    if not names:
        return ""
    prefix = names[0]
    for name in names[1:]:
        k = 0
        while k < len(prefix) and k < len(name) and prefix[k] == name[k]:
            k += 1
        prefix = prefix[:k]
        if not prefix:
            break
    return prefix


def derive_region_name(index: int, branches: Sequence[str],
                       labels: Sequence[str], used: set[str]) -> str:
    """尽量从馆名/记录编号归纳片区名（如“北片”“南片”），失败回退“片区N”。

    名字只用于展示；划片与一切判定都只依赖连通结构与馆名。
    """
    candidate = _common_prefix(branches).strip(_NAME_STRIP)
    if len(candidate) < 2:
        for label in labels:
            text = (label or "").strip()
            text = _TRAILING_ID.sub("", text)
            text = _GENERIC_TAIL.sub("", text)
            text = text.strip(_NAME_STRIP)
            if len(text) >= 2:
                candidate = text
                break
    if len(candidate) < 2:
        candidate = f"片区{index}"
    if candidate in used:
        candidate = f"{candidate}-{index}"
    return candidate


@dataclass
class Region:
    """一个旧小计连通片区及其独立可行性核对结果。"""

    id: str
    index: int
    name: str
    branches: List[str]
    branch_set: set[str] = field(default_factory=set)
    branch_pos: Dict[str, int] = field(default_factory=dict)
    record_ids: List[str] = field(default_factory=list)
    record_labels: List[str] = field(default_factory=list)
    record_branches: List[List[str]] = field(default_factory=list)
    rows: List[List[int]] = field(default_factory=list)
    rhs: List[int] = field(default_factory=list)
    bad: bool = False
    issue: Optional[str] = None
    witness: Optional[List[int]] = None

    def has_branch(self, branch: str) -> bool:
        return branch in self.branch_set


def partition_regions(old_records: Sequence[Any]) -> List[Region]:
    """把旧小计记录划成片区，并逐片做非负整数可行性核对。

    ``old_records`` 元素需有 ``id / label / branches / volume`` 属性
    （Store.OLDRecord）或兼容的同名键（测试可直接用简单对象）。
    """
    dsu = _DSU()
    for rec in old_records:
        bs = list(getattr(rec, "branches", None) or rec.get("branches", []))
        if not bs:
            continue
        for b in bs:
            dsu.add(b)
        for b in bs[1:]:
            dsu.union(bs[0], b)

    comp_order: List[str] = []
    comp_records: Dict[str, List[Any]] = {}
    comp_branches: Dict[str, List[str]] = {}
    for rec in old_records:
        bs = list(getattr(rec, "branches", None) or rec.get("branches", []))
        if not bs:
            continue
        root = dsu.find(bs[0])
        if root not in comp_records:
            comp_records[root] = []
            comp_branches[root] = []
            comp_order.append(root)
        comp_records[root].append(rec)
        for b in bs:
            if b not in comp_branches[root]:
                comp_branches[root].append(b)

    regions: List[Region] = []
    used_names: set[str] = set()
    for index, root in enumerate(comp_order, start=1):
        recs = comp_records[root]
        branches = comp_branches[root]
        pos = {b: j for j, b in enumerate(branches)}
        rows: List[List[int]] = []
        rhs: List[int] = []
        record_ids: List[str] = []
        record_labels: List[str] = []
        record_branches: List[List[str]] = []
        for rec in recs:
            label = getattr(rec, "label", None) or rec.get("label", "")
            rid = getattr(rec, "id", None) or rec.get("id", f"REC-{index}")
            volume = int(getattr(rec, "volume", None)
                         if getattr(rec, "volume", None) is not None
                         else rec.get("volume", 0))
            bs = list(getattr(rec, "branches", None) or rec.get("branches", []))
            row = [0] * len(branches)
            for b in bs:
                row[pos[b]] += 1
            rows.append(row)
            rhs.append(volume)
            record_ids.append(str(rid))
            record_labels.append(str(label))
            record_branches.append(list(bs))

        ok, witness, reason = solver.find_nonnegative_integer_solution(
            list(zip(rows, rhs)), len(branches)
        )
        name = derive_region_name(index, branches, record_labels, used_names)
        used_names.add(name)
        regions.append(Region(
            id=f"REG-{index:02d}",
            index=index,
            name=name,
            branches=list(branches),
            branch_set=set(branches),
            branch_pos=pos,
            record_ids=record_ids,
            record_labels=record_labels,
            record_branches=record_branches,
            rows=rows,
            rhs=rhs,
            bad=not ok,
            issue=None if ok else (reason or "本片旧小计无法配成一套非负整数分馆册次。"),
            witness=list(witness) if ok and witness is not None else None,
        ))
    return regions


def region_for_branch(regions: Sequence[Region], branch: str) -> Optional[Region]:
    for region in regions:
        if region.has_branch(branch):
            return region
    return None
