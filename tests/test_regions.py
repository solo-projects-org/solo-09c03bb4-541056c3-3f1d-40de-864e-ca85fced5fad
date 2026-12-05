"""片区划分、坏账隔离、片区化回填与换档重划的测试。

覆盖任务要求的三条试跑主线：
1. 坏账隔离：北片两条旧小计配不出非负整数册次 → 北片列待核分馆、
   涉及的组暂停出数；南片各组仍按原口径出数，补查名单只覆盖在算组且最少。
2. 回填核对：按本片旧小计＋本片其他馆已收册次校验；409 退回不改状态，
   已有录入保留。
3. 换档：载入修正后的新底账后，片区健康状态与影响范围立即重划。
"""
import json
import unittest
from types import SimpleNamespace

from app.server import create_app
from app.store import Store
from app.regions import partition_regions
from app.scenarios import SCENARIOS


def rec(rid, label, volume, branches):
    return SimpleNamespace(id=rid, label=label, volume=volume, branches=branches)


class TestPartitionRegions(unittest.TestCase):
    def test_shared_branch_connects_and_transitive_closure(self):
        records = [
            rec("R1", "旧小计1", 100, ["甲馆", "乙馆"]),
            rec("R2", "旧小计2", 60, ["乙馆", "丙馆"]),   # 与 R1 共用乙
            rec("R3", "旧小计3", 40, ["丙馆", "丁馆"]),   # 与 R2 共用丙（传递）
            rec("R4", "旧小计4", 9, ["戊馆", "己馆"]),    # 完全独立
        ]
        regions = partition_regions(records)
        self.assertEqual(len(regions), 2)
        big = regions[0]
        self.assertEqual(big.branches, ["甲馆", "乙馆", "丙馆", "丁馆"])
        self.assertEqual(big.record_ids, ["R1", "R2", "R3"])
        self.assertEqual(regions[1].branches, ["戊馆", "己馆"])
        # 这些简单和式都存在非负整数解
        self.assertTrue(all(not r.bad for r in regions))

    def test_bad_north_two_records_flagged_with_pending(self):
        scenario = SCENARIOS["north_south_bad"]
        from app.csvio import parse_old_csv
        inputs = parse_old_csv(scenario.csv_text)
        records = [
            rec(f"R{i+1}", r.label, r.volume, list(r.branches))
            for i, r in enumerate(inputs)
        ]
        regions = partition_regions(records)
        # 北片是第一条记录所在分量
        north = regions[0]
        self.assertTrue(north.bad)
        self.assertEqual(set(north.branches),
                         {"北片东区馆", "北片西区馆", "北片北区馆"})
        self.assertEqual(len(north.record_ids), 2)
        south = [r for r in regions if any(b.startswith("南片") for b in r.branches)]
        self.assertTrue(south)
        self.assertTrue(all(not r.bad for r in south))

    def test_fixed_ledger_makes_north_feasible(self):
        scenario = SCENARIOS["north_south_fixed"]
        from app.csvio import parse_old_csv
        inputs = parse_old_csv(scenario.csv_text)
        records = [rec(f"R{i+1}", r.label, r.volume, list(r.branches))
                   for i, r in enumerate(inputs)]
        regions = partition_regions(records)
        north = regions[0]
        self.assertFalse(north.bad, north.issue)
        self.assertIsNotNone(north.witness)
        # 见证满足北片两条等式
        pos = north.branch_pos
        for rid, volume, members in zip(north.record_ids, north.rhs, north.record_branches):
            self.assertEqual(
                sum(north.witness[pos[b]] for b in members), volume
            )

    def test_classic_sample_partitions_into_two_components(self):
        # 回归：原 8 馆样例中 OLD-04（开发区;城郊）与主名单无共用馆，
        # 按旧小计划片应为两个连通分量；这正是跨片组存在的原因。
        from app.csvio import parse_old_csv
        from app.store import SAMPLE_CSV_PATH
        text = SAMPLE_CSV_PATH.read_text(encoding="utf-8")
        inputs = parse_old_csv(text)
        records = [rec(r.label, r.label, r.volume, list(r.branches)) for r in inputs]
        regions = partition_regions(records)
        branch_sets = [set(r.branches) for r in regions]
        self.assertEqual(len(regions), 2)
        self.assertTrue(any({"开发区馆", "城郊馆"} <= bs for bs in branch_sets))
        self.assertTrue(any({"东区分馆", "北区分馆", "少儿馆"} <= bs for bs in branch_sets))
        self.assertTrue(all(not r.bad for r in regions))


class TestRegionApiWorkflow(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.app = create_app(self.store)
        self.client = self.app.test_client()

    def jpost(self, path, body):
        return self.client.post(path, data=json.dumps(body),
                                content_type="application/json")

    def load_bad(self):
        r = self.jpost("/api/sample", {"kind": "north_south_bad"})
        self.assertEqual(r.status_code, 200, r.data)
        return r.get_json()["state"]

    def test_bad_scenario_isolation_and_scoped_plan(self):
        st = self.load_bad()
        a = st["analysis"]
        self.assertEqual(st["branch_count"], 11)
        self.assertEqual(len(st["groups"]), 11)

        # 片区结构：恰好 1 个坏账片（北片，3 个待核分馆），其余配平
        self.assertEqual(a["bad_region_count"], 1)
        bad = a["bad_regions"][0]
        self.assertIn("北片", bad["name"])
        self.assertEqual(set(bad["pending_branches"]),
                         {"北片东区馆", "北片西区馆", "北片北区馆"})
        self.assertEqual(a["region_count"], 3)

        # 3 个涉及北片的组暂停：2 个北片组 + 1 个南北跨片组
        suspended = {g["name"]: g for g in st["groups"] if g["status"] == "suspended"}
        self.assertEqual(set(suspended), {"北片两片合报组", "北片三馆总组", "南北跨片联合组"})
        for g in suspended.values():
            self.assertFalse(g["computable"])
            self.assertIsNone(g["value"])
            self.assertTrue(g["suspend_reasons"][0]["pending_branches"])
        self.assertEqual(a["suspended_group_count"], 3)
        self.assertEqual(a["active_group_count"], 8)

        # 南片 4 个直接等于旧小计的组初始就出数（旧全局毒化 bug 的回归点）
        values = {g["name"]: g["value"] for g in st["groups"]}
        self.assertEqual(values["南片城东年报组"], 580)
        self.assertEqual(values["南片开发城郊组"], 390)
        self.assertEqual(values["南片城区核心组"], 1230)
        self.assertEqual(values["南片城北少儿组"], 740)
        self.assertEqual(a["computable_count"], 4)

        # 补查名单只覆盖 8 个在算南片组，且仍是勾选范围内的最少 3 馆
        self.assertEqual(a["plan_available"]["branches"],
                         ["南片东区馆", "南片北区馆", "南片开发区馆"])
        self.assertEqual(a["plan_available"]["size"], 3)
        plan_names = {g["name"] for g in a["unsupported_groups"]}
        self.assertEqual(plan_names, {
            "南片中心总组", "南片城北生活组", "南片少儿专架组", "南片开发专馆组"})

        # 页面状态里有片区错误条，但不影响南片出数
        self.assertTrue(any(i["code"] == "region_infeasible" for i in st["issues"]))

    def test_entry_rejection_preserves_existing_entries_and_south_flow(self):
        self.load_bad()

        # 南片冲突录入（开发=999 超过 SN-04 的 390）→ 409，状态不变
        r = self.jpost("/api/entries", {"branch": "南片开发区馆", "value": 999})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.get_json()["code"], "entry_rejected")
        st = self.client.get("/api/state").get_json()["state"]
        self.assertEqual(st["entries"], [])

        # 收下南片东区 320
        r = self.jpost("/api/entries", {"branch": "南片东区馆", "value": 320})
        self.assertEqual(r.status_code, 200, r.data)

        # 北片（坏账片）录入任何值都被 409 退回，且南片已录数据保留
        r = self.jpost("/api/entries", {"branch": "北片东区馆", "value": 60})
        self.assertEqual(r.status_code, 409)
        body = r.get_json()
        self.assertEqual(body["code"], "entry_rejected")
        self.assertIn("退回", body["error"])
        self.assertIn("北片", body["error"])
        st = self.client.get("/api/state").get_json()["state"]
        self.assertEqual([(e["branch"], e["value"]) for e in st["entries"]],
                         [("南片东区馆", 320)])

        # 南片另一条冲突更新（在东区已收基础上录开发=999）同样退回且不新增
        r = self.jpost("/api/entries", {"branch": "南片开发区馆", "value": 999})
        self.assertEqual(r.status_code, 409)
        st = self.client.get("/api/state").get_json()["state"]
        self.assertEqual([e["branch"] for e in st["entries"]], ["南片东区馆"])

        # 按最少名单补齐南片
        for branch, value in [("南片北区馆", 180), ("南片开发区馆", 240)]:
            r = self.jpost("/api/entries", {"branch": branch, "value": value})
            self.assertEqual(r.status_code, 200, r.data)

        st = self.client.get("/api/state").get_json()["state"]
        a = st["analysis"]
        self.assertEqual(a["computable_count"], 8)
        self.assertEqual(a["plan_available"]["branches"], [])
        expected = SCENARIOS["north_south_bad"].expected
        values = {g["name"]: g["value"] for g in st["groups"]}
        for name, value in expected.items():
            self.assertEqual(values[name], value, name)
        # 北片/跨片组依旧暂停，北片录入仍被拒，三条南片录入都在
        self.assertEqual(a["suspended_group_count"], 3)
        r = self.jpost("/api/entries", {"branch": "北片西区馆", "value": 40})
        self.assertEqual(r.status_code, 409)
        st = self.client.get("/api/state").get_json()["state"]
        self.assertEqual(sorted(e["branch"] for e in st["entries"]),
                         ["南片东区馆", "南片北区馆", "南片开发区馆"])
        # 满秩后南片少儿=301 被精确校验退回
        r = self.jpost("/api/entries", {"branch": "南片少儿馆", "value": 301})
        self.assertEqual(r.status_code, 409)

    def test_shift_to_fixed_ledger_redelineates_impact(self):
        self.load_bad()
        # 换档：载入修正新底账
        r = self.jpost("/api/sample", {"kind": "north_south_fixed"})
        self.assertEqual(r.status_code, 200, r.data)
        st = r.get_json()["state"]
        a = st["analysis"]
        self.assertEqual(a["bad_region_count"], 0)
        self.assertEqual(a["suspended_group_count"], 0)
        self.assertEqual(a["active_group_count"], 11)
        # 换档会清空旧录入（旧底账替换的既有语义）
        self.assertEqual(st["entries"], [])
        # 原暂停的北片组现在直接可算
        values = {g["name"]: g for g in st["groups"]}
        self.assertEqual(values["北片两片合报组"]["value"], 100)
        self.assertEqual(values["北片三馆总组"]["value"], 180)
        cross = values["南北跨片联合组"]
        self.assertEqual(cross["status"], "active")
        self.assertFalse(cross["suspended"])
        # 全勾选下覆盖 11 组的最少方案为 4 馆
        plan = a["plan_available"]["branches"]
        self.assertEqual(plan, list(SCENARIOS["north_south_fixed"].initial_plan))

        # 按方案录入底牌值 → 11 组小计全部正确（含跨片组 880）
        truth = SCENARIOS["north_south_fixed"].truth
        for branch in plan:
            r = self.jpost("/api/entries", {"branch": branch, "value": truth[branch]})
            self.assertEqual(r.status_code, 200, r.data)
        st = self.client.get("/api/state").get_json()["state"]
        self.assertEqual(st["analysis"]["computable_count"], 11)
        self.assertEqual(st["analysis"]["plan_available"]["branches"], [])
        got = {g["name"]: g["value"] for g in st["groups"]}
        for name, value in SCENARIOS["north_south_fixed"].expected.items():
            self.assertEqual(got[name], value, name)

    def test_unknown_scenario_kind_400(self):
        r = self.jpost("/api/sample", {"kind": "nope"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["code"], "unknown_scenario")

    def test_scenario_csv_downloads(self):
        for gear, marker in [("bad", "BN-02,80"), ("fixed", "BN-02,180")]:
            r = self.client.get(f"/api/scenario.csv?gear={gear}")
            self.assertEqual(r.status_code, 200)
            text = r.data.decode("utf-8-sig")
            self.assertIn(marker, text)
            self.assertIn("北片东区馆", text)

    def test_imported_narrative_csv_gets_regions(self):
        # 不走内置样例，直接上传任务叙述对应的北/南 CSV，片区结构同样成立
        csv_text = (
            "记录编号,旧小计册次,所含分馆\n"
            "北1,100,北甲馆;北乙馆\n"
            "北2,90,北甲馆;北乙馆;北丙馆\n"   # 100>90 → 北片配不平
            "南1,50,南甲馆;南乙馆\n"
            "南2,70,南乙馆;南丙馆\n"
        )
        r = self.jpost("/api/import", {"csv_text": csv_text})
        self.assertEqual(r.status_code, 200, r.data)
        st = r.get_json()["state"]
        self.assertEqual(len(st["regions"]), 2)
        north, south = st["regions"]
        self.assertEqual(north["status"], "bad")
        self.assertEqual(set(north["pending_branches"]),
                         {"北甲馆", "北乙馆", "北丙馆"})
        self.assertEqual(south["status"], "ok")
        # 建一个触及北片的组和一个只涉及南片的组
        r = self.jpost("/api/groups", {"name": "北组", "branches": ["北甲馆"]})
        self.assertEqual(r.status_code, 200)
        r = self.jpost("/api/groups", {"name": "南组", "branches": ["南甲馆", "南乙馆"]})
        self.assertEqual(r.status_code, 200)
        st = self.client.get("/api/state").get_json()["state"]
        by_name = {g["name"]: g for g in st["groups"]}
        self.assertEqual(by_name["北组"]["status"], "suspended")
        self.assertEqual(by_name["南组"]["status"], "active")
        self.assertEqual(by_name["南组"]["value"], 50)
        self.assertEqual(st["analysis"]["suspended_group_count"], 1)

    def test_classic_sample_has_no_suspended_groups(self):
        r = self.jpost("/api/sample", {})  # 无 kind → 经典样例
        self.assertEqual(r.status_code, 200, r.data)
        st = r.get_json()["state"]
        self.assertEqual(st["analysis"]["suspended_group_count"], 0)
        self.assertEqual(st["analysis"]["bad_region_count"], 0)
        self.assertEqual(st["analysis"]["plan_available"]["branches"],
                         ["东区分馆", "北区分馆", "开发区馆"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
