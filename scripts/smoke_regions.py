#!/usr/bin/env python3
"""北南片场景在线冒烟：坏账隔离 → 片区化回填/退回保留 → 换档重划影响范围。

用法：
    python3 scripts/smoke_regions.py [BASE_URL]
默认 http://127.0.0.1:8000 。仅用标准库，对已运行的服务发 HTTP 请求。

对应任务要求的三段试跑：
1. 坏账隔离：北片两条旧小计配不平 → 北片 3 馆列待核、3 个牵涉组暂停；
   南片 8 组照常出数，最少补查名单仅覆盖这 8 组（3 馆）。
2. 回填：南片冲突数 409 且无录入；收下南片东区后试录北片 → 409，
   南片已录数据保留；补齐 3 馆名单后南片 8 组全对，北片仍隔离。
3. 换档：载入修正新底账 → 北片配平、暂停组恢复、名单扩为 4 馆；
   按名单录入底牌值后 11 组小计（含跨片组 880）全部正确。
"""
import json
import sys
import urllib.error
import urllib.request

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/")
PASS = 0
FAIL = 0

BAD_PLAN = ["南片东区馆", "南片北区馆", "南片开发区馆"]
BAD_INITIAL_DIRECT = {
    "南片城东年报组": 580,
    "南片开发城郊组": 390,
    "南片城区核心组": 1230,
    "南片城北少儿组": 740,
}
BAD_INITIAL_PENDING = {
    "南片中心总组", "南片城北生活组", "南片少儿专架组", "南片开发专馆组",
}
BAD_SOUTH_VALUES = dict(BAD_INITIAL_DIRECT)
BAD_SOUTH_VALUES.update({
    "南片中心总组": 1490,
    "南片城北生活组": 590,
    "南片少儿专架组": 300,
    "南片开发专馆组": 240,
})
BAD_PLAN_ENTRIES = {"南片东区馆": 320, "南片北区馆": 180, "南片开发区馆": 240}
SUSPENDED_BAD = {"北片两片合报组", "北片三馆总组", "南北跨片联合组"}
NORTH_PENDING = {"北片东区馆", "北片西区馆", "北片北区馆"}

FIXED_PLAN = ["北片东区馆", "南片东区馆", "南片南区馆", "南片开发区馆"]
FIXED_TRUTH = {
    "北片东区馆": 60, "南片东区馆": 320, "南片南区馆": 410, "南片开发区馆": 240,
}
FIXED_ALL_VALUES = dict(BAD_SOUTH_VALUES)
FIXED_ALL_VALUES.update({
    "北片两片合报组": 100,
    "北片三馆总组": 180,
    "南北跨片联合组": 880,
})


def call(method, path, body=None):
    url = BASE + path
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            text = resp.read().decode("utf-8")
            return resp.status, (json.loads(text) if text else {})
    except urllib.error.HTTPError as e:
        text = e.read().decode("utf-8")
        try:
            return e.code, json.loads(text)
        except json.JSONDecodeError:
            return e.code, {"error": text}


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def state_of(payload):
    return payload.get("state", payload)


def group_map(st):
    return {g["name"]: g for g in st.get("groups", [])}


def main():
    print(f"[regions-smoke] target {BASE}")

    status, health = call("GET", "/api/health")
    check("GET /api/health 200", status == 200 and health.get("ok") is True, (status, health))

    call("POST", "/api/reset", {})

    # ------------------------------------------------------- 阶段一：坏账隔离
    status, payload = call("POST", "/api/sample", {"kind": "north_south_bad"})
    check("载入坏账档 200", status == 200, (status, payload))
    st = state_of(payload)
    a = st.get("analysis", {})

    check("场景涉及 11 馆", st.get("branch_count") == 11, st.get("branch_count"))
    check("场景有 11 个新年报组", len(st.get("groups", [])) == 11, len(st.get("groups", [])))
    regions = st.get("regions", [])
    check("旧档划成 3 个连通片区（北片+南片主城+开发城郊）", len(regions) == 3,
          [(r["name"], r["status"]) for r in regions])
    check("恰好 1 个坏账片区", a.get("bad_region_count") == 1, a.get("bad_regions"))
    bad_region = a.get("bad_regions", [{}])[0]
    check("坏账片为北片", "北片" in bad_region.get("name", ""), bad_region)
    check("北片待核分馆=3 馆且齐全", set(bad_region.get("pending_branches", [])) == NORTH_PENDING,
          bad_region.get("pending_branches"))
    north_card = next((r for r in regions if r["id"] == bad_region.get("id")), {})
    check("北片含 2 条旧小计", north_card.get("record_count") == 2, north_card)
    check("其余片区全部配平", all(r["status"] == "ok" for r in regions if r["id"] != bad_region.get("id")),
          [(r["name"], r["status"]) for r in regions])

    gm = group_map(st)
    suspended = {name for name, g in gm.items() if g.get("status") == "suspended"}
    check("3 个牵涉北片的组暂停出数", suspended == SUSPENDED_BAD, suspended)
    check("暂停组均无小计且带待核原因", all(
        gm[n].get("value") is None and gm[n].get("suspend_reasons") for n in SUSPENDED_BAD),
        {n: gm[n].get("value") for n in SUSPENDED_BAD})
    check("在算组=8、暂停组=3", a.get("active_group_count") == 8 and a.get("suspended_group_count") == 3,
          (a.get("active_group_count"), a.get("suspended_group_count")))

    for name, value in BAD_INITIAL_DIRECT.items():
        g = gm[name]
        check(f"隔离后南片直算组 {name} 初始小计={value}", g.get("value") == value, g.get("value"))
    for name in BAD_INITIAL_PENDING:
        g = gm[name]
        check(f"补查依赖组 {name} 初始无值（缺依据，不被坏账误压）",
              g.get("status") == "active" and g.get("value") is None
              and g.get("computable") is False,
              (g.get("status"), g.get("value"), g.get("computable")))
    unsupported = {g["name"] for g in a.get("unsupported_groups", [])}
    check("缺依据名单恰为 4 个补查依赖南片组", unsupported == BAD_INITIAL_PENDING, unsupported)
    check("初始可算组数=4（4 个直等于旧小计）", a.get("computable_count") == 4,
          a.get("computable_count"))
    check("坏账隔离下补查名单=南东/南北/南开发（3 馆，只覆盖在算组）",
          a.get("plan_available", {}).get("branches") == BAD_PLAN,
          a.get("plan_available"))
    check("补查名单 size=3 且 feasible",
          a.get("plan_available", {}).get("size") == 3
          and a.get("plan_available", {}).get("feasible") is True,
          a.get("plan_available"))
    check("问题条目标记 region_infeasible",
          any(i.get("code") == "region_infeasible" for i in st.get("issues", [])),
          st.get("issues"))

    # 场景 CSV 下载
    for gear, marker in [("bad", "BN-02,80"), ("fixed", "BN-02,180")]:
        try:
            with urllib.request.urlopen(f"{BASE}/api/scenario.csv?gear={gear}", timeout=10) as resp:
                text = resp.read().decode("utf-8-sig")
                check(f"下载场景 CSV gear={gear} 含 {marker}", resp.status == 200 and marker in text,
                      resp.status)
        except urllib.error.HTTPError as e:
            check(f"下载场景 CSV gear={gear}", False, e.code)

    # ------------------------------------------------------- 阶段二：回填/退回/保留
    status, rej = call("POST", "/api/entries", {"branch": "南片开发区馆", "value": 999})
    check("南片冲突录入 999 → 409 entry_rejected",
          status == 409 and rej.get("code") == "entry_rejected", (status, rej))
    check("退回文案含“退回”", "退回" in rej.get("error", ""), rej.get("error"))
    status, state = call("GET", "/api/state")
    check("首次退回后无任何录入", state_of(state).get("entries") == [], state_of(state).get("entries"))

    status, p = call("POST", "/api/entries", {"branch": "南片东区馆", "value": 320})
    check("南片东区=320 接受 200", status == 200, (status, p))
    st = state_of(p)
    check("收下后补查名单收缩为 2 馆",
          st["analysis"]["plan_available"]["branches"] == ["南片北区馆", "南片开发区馆"],
          st["analysis"]["plan_available"])

    status, rej_n = call("POST", "/api/entries", {"branch": "北片东区馆", "value": 60})
    check("坏账片北片录入 → 409", status == 409 and rej_n.get("code") == "entry_rejected",
          (status, rej_n))
    check("北片退回文案点名北片与待核馆",
          "退回" in rej_n.get("error", "") and "北片" in rej_n.get("error", "")
          and "北片北区馆" in rej_n.get("error", ""), rej_n.get("error"))
    status, state = call("GET", "/api/state")
    entries = state_of(state).get("entries", [])
    check("北片退回后南片已录数据保留（仅南东=320）",
          [(e["branch"], e["value"]) for e in entries] == [("南片东区馆", 320)], entries)

    status, rej2 = call("POST", "/api/entries", {"branch": "南片开发区馆", "value": 999})
    check("在已有南东录入基础上的冲突更新仍 409", status == 409, (status, rej2))
    status, state = call("GET", "/api/state")
    check("冲突更新不新增录入、南东仍在",
          [e["branch"] for e in state_of(state)["entries"]] == ["南片东区馆"],
          state_of(state)["entries"])

    for branch, value in [("南片北区馆", 180), ("南片开发区馆", 240)]:
        status, p = call("POST", "/api/entries", {"branch": branch, "value": value})
        check(f"按名单录入 {branch}={value} 接受", status == 200, (status, p))

    status, state = call("GET", "/api/state")
    st = state_of(state)
    a = st["analysis"]
    gm = group_map(st)
    check("南片名单补齐后 8/8 在算组出数", a.get("computable_count") == 8, a.get("computable_count"))
    check("在算组补查名单为空", a.get("plan_available", {}).get("branches") == [], a.get("plan_available"))
    for name, value in BAD_SOUTH_VALUES.items():
        check(f"南片组小计 {name}={value}", gm[name].get("value") == value, gm[name].get("value"))
    check("北片 3 组仍暂停（坏账隔离不被南片录入解除）",
          a.get("suspended_group_count") == 3
          and all(gm[n]["status"] == "suspended" for n in SUSPENDED_BAD),
          a.get("suspended_group_count"))

    status, rej3 = call("POST", "/api/entries", {"branch": "南片少儿馆", "value": 301})
    check("满秩后南片少儿=301 被精确退回 409", status == 409, (status, rej3))
    status, rej4 = call("POST", "/api/entries", {"branch": "北片西区馆", "value": 40})
    check("北片另一待核馆录入仍 409", status == 409, (status, rej4))
    status, state = call("GET", "/api/state")
    check("多次退回后三条南片录入完整保留",
          sorted((e["branch"], e["value"]) for e in state_of(state)["entries"])
          == sorted(BAD_PLAN_ENTRIES.items()),
          state_of(state)["entries"])

    # ------------------------------------------------------- 阶段三：换档重划
    status, payload = call("POST", "/api/sample", {"kind": "north_south_fixed"})
    check("换档载入修正新底账 200", status == 200, (status, payload))
    st = state_of(payload)
    a = st["analysis"]
    check("换档后坏账片=0（北片配平）", a.get("bad_region_count") == 0, a.get("bad_regions"))
    check("换档后暂停组=0、在算组=11",
          a.get("suspended_group_count") == 0 and a.get("active_group_count") == 11,
          (a.get("suspended_group_count"), a.get("active_group_count")))
    check("换档后旧录入已按新底账语义清空", st.get("entries") == [], st.get("entries"))
    gm = group_map(st)
    check("原暂停的北片两片组恢复且=100", gm["北片两片合报组"].get("value") == 100,
          gm["北片两片合报组"].get("value"))
    check("原暂停的北片三馆组恢复且=180", gm["北片三馆总组"].get("value") == 180,
          gm["北片三馆总组"].get("value"))
    check("南北跨片组恢复 active（不暂停）",
          gm["南北跨片联合组"].get("status") == "active"
          and not gm["南北跨片联合组"].get("suspended"),
          gm["南北跨片联合组"].get("status"))
    plan_b = a.get("plan_available", {}).get("branches")
    check("换档后覆盖 11 组的最少方案=4 馆", plan_b == FIXED_PLAN, plan_b)

    for branch in FIXED_PLAN:
        status, p = call("POST", "/api/entries",
                         {"branch": branch, "value": FIXED_TRUTH[branch]})
        check(f"换档方案录入 {branch}={FIXED_TRUTH[branch]} 接受", status == 200, (status, p))

    status, state = call("GET", "/api/state")
    st = state_of(state)
    a = st["analysis"]
    gm = group_map(st)
    check("换档全量录入后 11/11 组出数", a.get("computable_count") == 11, a.get("computable_count"))
    check("换档后补查名单为空", a.get("plan_available", {}).get("branches") == [],
          a.get("plan_available"))
    check("换档后无暂停组", a.get("suspended_group_count") == 0, a.get("suspended_group_count"))
    for name, value in FIXED_ALL_VALUES.items():
        check(f"换档后组小计 {name}={value}", gm[name].get("value") == value, gm[name].get("value"))

    print(f"\n[regions-smoke] PASS={PASS} FAIL={FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
