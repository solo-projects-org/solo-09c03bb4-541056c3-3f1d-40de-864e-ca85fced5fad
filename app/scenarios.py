"""内置“北片 / 南片”片区隔离演示场景。

两套底账对应任务里的三个试跑环节：

* ``north_south_bad``（坏账底账）：北片两条旧小计互相打架
  （BN-01 只含北东+北西=100，BN-02 却含北东+北西+北北且总数只有 80，
  等于要求“北北”为 -20），整片配不出非负整数册次；南片 6 条旧小计
  结构与补查样例同构、完全自洽。用于试跑**坏账隔离**与**回填核对/退回
  且保留已有录入**。
* ``north_south_fixed``（换档新底账）：北片 BN-02 核正为 180
  （北东 60 + 北西 40 + 北北 80），北片立即配平；用于试跑**换档后按新
  底账重新划定影响范围**。

两套场景的新年报组名单完全相同（含北片组、南片组与一个南北跨片组），
差别只在北片新底账，便于对照隔离范围的收缩/恢复。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"

BAD_CSV_FILENAME = "北南片_坏账底账.csv"
FIXED_CSV_FILENAME = "北南片_换档新底账.csv"

NORTH_SOUTH_BAD_CSV = """记录编号,旧小计册次,所含分馆
BN-01,100,北片东区馆;北片西区馆
BN-02,80,北片东区馆;北片西区馆;北片北区馆
SN-01,580,南片东区馆;南片西区馆
SN-02,590,南片南区馆;南片北区馆
SN-03,800,南片中心馆;南片少儿馆
SN-04,390,南片开发区馆;南片城郊馆
SN-05,1230,南片东区馆;南片南区馆;南片中心馆
SN-06,740,南片西区馆;南片北区馆;南片少儿馆
"""

NORTH_SOUTH_FIXED_CSV = """记录编号,旧小计册次,所含分馆
BN-01,100,北片东区馆;北片西区馆
BN-02,180,北片东区馆;北片西区馆;北片北区馆
SN-01,580,南片东区馆;南片西区馆
SN-02,590,南片南区馆;南片北区馆
SN-03,800,南片中心馆;南片少儿馆
SN-04,390,南片开发区馆;南片城郊馆
SN-05,1230,南片东区馆;南片南区馆;南片中心馆
SN-06,740,南片西区馆;南片北区馆;南片少儿馆
"""

# 11 个分馆，按坏账底账 CSV 中首次出现排序（北片 3 + 南片 8）。
ALL_BRANCHES: List[str] = [
    "北片东区馆", "北片西区馆", "北片北区馆",
    "南片东区馆", "南片西区馆", "南片南区馆", "南片北区馆",
    "南片中心馆", "南片少儿馆", "南片开发区馆", "南片城郊馆",
]

# 两套底账共同的新年报组（前 8 个为南片组，后 2 个为北片组，末个跨片）。
REGION_GROUPS: List[Dict[str, object]] = [
    {"name": "南片城东年报组", "branches": ["南片东区馆", "南片西区馆"]},
    {"name": "南片开发城郊组", "branches": ["南片开发区馆", "南片城郊馆"]},
    {"name": "南片城区核心组", "branches": ["南片东区馆", "南片南区馆", "南片中心馆"]},
    {"name": "南片城北少儿组", "branches": ["南片西区馆", "南片北区馆", "南片少儿馆"]},
    {"name": "南片中心总组", "branches": ["南片中心馆", "南片东区馆", "南片西区馆", "南片南区馆"]},
    {"name": "南片城北生活组", "branches": ["南片北区馆", "南片西区馆", "南片城郊馆"]},
    {"name": "南片少儿专架组", "branches": ["南片少儿馆"]},
    {"name": "南片开发专馆组", "branches": ["南片开发区馆"]},
    {"name": "北片两片合报组", "branches": ["北片东区馆", "北片西区馆"]},
    {"name": "北片三馆总组", "branches": ["北片东区馆", "北片西区馆", "北片北区馆"]},
    {"name": "南北跨片联合组", "branches": ["南片东区馆", "南片中心馆", "北片东区馆"]},
]

# 坏账档勾选：南片 4 个可查账馆（含最少方案 3 馆）＋北片 3 个待核馆
# （勾选后才允许在网页/API 里试录北片数字，用于观察 409 退回与录入保留）。
BAD_CHECKABLE: List[str] = [
    "南片东区馆", "南片北区馆", "南片开发区馆", "南片少儿馆",
    "北片东区馆", "北片西区馆", "北片北区馆",
]

# 换档档：全部 11 馆都可查账，便于求覆盖全部在算组的理论最少方案。
FIXED_CHECKABLE: List[str] = list(ALL_BRANCHES)

# 与两套底账都相容的一套真实册次（北片取核正后的新底账口径）。
TRUTH_VOLUMES: Dict[str, int] = {
    "北片东区馆": 60,
    "北片西区馆": 40,
    "北片北区馆": 80,
    "南片东区馆": 320,
    "南片西区馆": 260,
    "南片南区馆": 410,
    "南片北区馆": 180,
    "南片中心馆": 500,
    "南片少儿馆": 300,
    "南片开发区馆": 240,
    "南片城郊馆": 150,
}

# 全量册次录入后，11 个组的正确小计（坏账档下北片 3 组暂停，不出数）。
EXPECTED_GROUP_VALUES: Dict[str, int] = {
    "南片城东年报组": 580,
    "南片开发城郊组": 390,
    "南片城区核心组": 1230,
    "南片城北少儿组": 740,
    "南片中心总组": 1490,
    "南片城北生活组": 590,
    "南片少儿专架组": 300,
    "南片开发专馆组": 240,
    "北片两片合报组": 100,
    "北片三馆总组": 180,
    "南北跨片联合组": 880,  # 南东 320 + 南中 500 + 北东 60
}

# 坏账档初始补查名单（仅覆盖 8 个南片在算组；枚举按南片局部馆序取首个最小解）。
BAD_PLAN_BRANCHES: List[str] = ["南片东区馆", "南片北区馆", "南片开发区馆"]

# 换档档全组（11 个）在全勾选下的首个基数最小方案。
FIXED_PLAN_BRANCHES: List[str] = [
    "北片东区馆", "南片东区馆", "南片南区馆", "南片开发区馆",
]

# 坏账档按 BAD_PLAN_BRANCHES 录入的查回值（取自 TRUTH_VOLUMES）。
BAD_PLAN_VALUES: Dict[str, int] = {b: TRUTH_VOLUMES[b] for b in BAD_PLAN_BRANCHES}


@dataclass(frozen=True)
class RegionScenario:
    key: str
    title: str
    csv_text: str
    csv_filename: str
    groups: Tuple[Dict[str, object], ...]
    checkable: Tuple[str, ...]
    truth: Dict[str, int] = field(default_factory=dict)
    expected: Dict[str, int] = field(default_factory=dict)
    initial_plan: Tuple[str, ...] = ()


SCENARIOS: Dict[str, RegionScenario] = {
    "north_south_bad": RegionScenario(
        key="north_south_bad",
        title="北南片坏账底账（北片两条旧小计对不上）",
        csv_text=NORTH_SOUTH_BAD_CSV,
        csv_filename=BAD_CSV_FILENAME,
        groups=tuple(REGION_GROUPS),
        checkable=tuple(BAD_CHECKABLE),
        truth=dict(TRUTH_VOLUMES),
        expected={k: v for k, v in EXPECTED_GROUP_VALUES.items()
                  if k.startswith("南片")},
        initial_plan=tuple(BAD_PLAN_BRANCHES),
    ),
    "north_south_fixed": RegionScenario(
        key="north_south_fixed",
        title="换档新底账（北片 BN-02 已核正）",
        csv_text=NORTH_SOUTH_FIXED_CSV,
        csv_filename=FIXED_CSV_FILENAME,
        groups=tuple(REGION_GROUPS),
        checkable=tuple(FIXED_CHECKABLE),
        truth=dict(TRUTH_VOLUMES),
        expected=dict(EXPECTED_GROUP_VALUES),
        initial_plan=tuple(FIXED_PLAN_BRANCHES),
    ),
}

# API 入参别名 → 标准 key。
_KIND_ALIASES = {
    "north_south_bad": "north_south_bad",
    "bad": "north_south_bad",
    "region_bad": "north_south_bad",
    "regions_bad": "north_south_bad",
    "坏账": "north_south_bad",
    "坏账档": "north_south_bad",
    "north_south_fixed": "north_south_fixed",
    "fixed": "north_south_fixed",
    "shift": "north_south_fixed",
    "gear_b": "north_south_fixed",
    "region_fixed": "north_south_fixed",
    "regions_fixed": "north_south_fixed",
    "换档": "north_south_fixed",
    "新底账": "north_south_fixed",
}


def resolve_scenario_kind(kind: Optional[str]) -> Optional[str]:
    """把 API 传入的档位名归一化为场景 key；无法识别返回 None。"""
    if kind is None:
        return None
    raw = str(kind).strip()
    if not raw:
        return None
    if raw in SCENARIOS:
        return raw
    low = raw.lower()
    if low in SCENARIOS:
        return low
    return _KIND_ALIASES.get(raw) or _KIND_ALIASES.get(low)


def scenario_csv_text(key: str, samples_dir: Optional[Path] = None) -> str:
    """优先读取 samples/ 下的随仓 CSV（与常量内容一致），缺失时回退内置文本。"""
    scenario = SCENARIOS[key]
    base = samples_dir or SAMPLES_DIR
    path = base / scenario.csv_filename
    try:
        if path.exists():
            return path.read_text(encoding="utf-8-sig")
    except OSError:
        pass
    return scenario.csv_text


def scenario_csv_path(key: str, samples_dir: Optional[Path] = None) -> Path:
    return (samples_dir or SAMPLES_DIR) / SCENARIOS[key].csv_filename
