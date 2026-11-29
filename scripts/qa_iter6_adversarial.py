"""迭代 6 QA 聚焦对抗验收脚本（主理人亲跑版，live 打 8100）。

目的：QA 独立挑刺，换路径复核开发已验场景 + 时序/状态类反向用例。
场景：
  Q1 interval 首跑修复 live 实证（创建后 45s 内零自动触发 + next_run_at=now+1h）
  Q2 schedule 参数校验反向（hours=0 / time=25:00 / weekday=8 / 非法类型 全 40001）
  Q3 应用未发布/不存在创建任务 → 40001
  Q4 越权反向（demo 操作 admin 任务 GET/PUT/DELETE/RUN 全 40401）
  Q5 停用反向（toggle off → next_run_at 清空；toggle on → 重算 ≈now+1h）
  Q6 删除反向（DELETE 后 GET/RUN 全 40401）
  Q7 40903 在飞冲突（手动 run 在飞窗口内二次 run 必 40903）

纪律：全部产物用完即删；失败的登录零发生（只用过期不存在用户之外的正确凭据）。
"""
import sys
import time
from datetime import datetime, timedelta, timezone

import httpx
import redis

BASE = "http://127.0.0.1:8100/api/v1"
RESULTS = []


def clear_rate_limit_keys() -> None:
    """清空限流滑窗桶（与 smoke 同口径；探针自身密集请求会触顶，非产品缺陷）。"""
    r = redis.Redis(host="localhost", port=6379, db=0)
    n = 0
    for pattern in ("rl:login:*", "rl:api:*", "rl:chat:*", "rl:ds:*"):
        for key in r.scan_iter(pattern):
            r.delete(key)
            n += 1
    print(f"[INFO] 限流滑窗键已清理 {n} 个")


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, cond, detail))
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f"：{detail}" if detail else ""))


def login(client: httpx.Client, username: str, password: str) -> str:
    resp = client.post(f"{BASE}/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, f"登录失败 {username}: {resp.text}"
    return resp.json()["data"]["access_token"]


def parse_utc(text):
    if not text:
        return None
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def main() -> int:
    clear_rate_limit_keys()
    client = httpx.Client(timeout=30.0)
    admin_token = login(client, "admin", "Admin@123")
    admin = {"Authorization": f"Bearer {admin_token}"}

    created_task_ids = []
    r_user_snapshot = None
    r_user_id = None
    try:
        # ---------- Q4 前置：r_user 快照 + 临时授 task:manage ----------
        # （demo 无 task:manage 权限点时 40301 权限闸先命中是正确分层；
        #   「40401 他人」语义须由持有权限点的用户触发，故临时授权后测、测毕复原）
        roles = client.get(f"{BASE}/roles?size=100", headers=admin).json()["data"]
        ritems = roles.get("items", roles) if isinstance(roles, dict) else roles
        for role in ritems:
            if role.get("code") == "r_user":
                r_user_id = role["id"]
                r_user_snapshot = list(role.get("permission_ids") or [])
                break
        assert r_user_id, "未找到 r_user 角色"
        perms = client.get(f"{BASE}/permissions", headers=admin).json()["data"]
        task_manage_id = None

        def walk(nodes):
            nonlocal task_manage_id
            for node in nodes:
                if node.get("code") == "task:manage":
                    task_manage_id = node["id"]
                walk(node.get("children") or [])
        walk(perms if isinstance(perms, list) else perms.get("items", []))
        assert task_manage_id, "未找到 task:manage 权限点"
        if task_manage_id not in r_user_snapshot:
            resp = client.put(f"{BASE}/roles/{r_user_id}/permissions", headers=admin,
                              json={"permission_ids": r_user_snapshot + [task_manage_id]})
            assert resp.status_code == 200, f"临时授权失败：{resp.text}"
            print(f"[INFO] r_user 临时授 task:manage（id={task_manage_id}），测毕复原")

        demo_token = login(client, "demo", "Demo@123")
        demo = {"Authorization": f"Bearer {demo_token}"}

        # 取一个已发布应用条目（Q1/Q5/Q7 的载体）
        resp = client.get(f"{BASE}/apps?publish_status=published&size=50", headers=admin)
        data = resp.json()["data"]
        items = data.get("items", data) if isinstance(data, dict) else data
        assert items, "无已发布应用条目，无法构造任务"
        entry = items[0]
        entry_id = entry["id"]
        print(f"[INFO] 载体应用条目 id={entry_id} name={entry.get('name')}")

        # ---------- Q1 interval 首跑修复 live 实证 ----------
        t0 = datetime.now(timezone.utc)
        resp = client.post(f"{BASE}/tasks", headers=admin, json={
            "name": "qa-iter6-q1-interval", "app_entry_id": entry_id,
            "input_text": "QA对抗探针Q1", "schedule_type": "interval_hours",
            "schedule_json": {"hours": 1}, "enabled": True})
        assert resp.status_code == 200, f"Q1 建任务失败：{resp.text}"
        q1_id = resp.json()["data"]["id"]
        created_task_ids.append(q1_id)
        detail = client.get(f"{BASE}/tasks/{q1_id}", headers=admin).json()["data"]
        next_run = parse_utc(detail.get("next_run_at"))
        expect = t0 + timedelta(hours=1)
        drift = abs((next_run - expect).total_seconds()) if next_run else 9e9
        check("Q1a interval 任务 next_run_at≈now+1h", drift < 120,
              f"漂移 {drift:.0f}s（容差 120s）next={detail.get('next_run_at')}")
        # 45s 轮询：旧缺陷会在注册 5ms 内白跑一次（runs 出现记录）
        fired = False
        deadline = time.time() + 45
        while time.time() < deadline:
            runs = client.get(f"{BASE}/tasks/{q1_id}/runs", headers=admin).json()["data"]
            ritems = runs.get("items", runs) if isinstance(runs, dict) else runs
            if ritems:
                fired = True
                break
            time.sleep(5)
        check("Q1b 创建后 45s 内零自动触发（首跑不白跑）", not fired,
              "45s 轮询 runs 空" if not fired else "runs 出现记录=首跑白跑缺陷复现！")

        # ---------- Q2 schedule 参数校验反向 ----------
        bad_specs = [
            ("hours=0", "interval_hours", {"hours": 0}),
            ("time=25:00", "daily", {"time": "25:00"}),
            ("weekday=8", "weekly", {"time": "09:00", "weekday": 8}),
            ("非法类型 cron", "cron", {"expression": "* * * * *"}),
        ]
        for label, stype, sjson in bad_specs:
            resp = client.post(f"{BASE}/tasks", headers=admin, json={
                "name": f"qa-iter6-q2-{label}", "app_entry_id": entry_id,
                "input_text": "x", "schedule_type": stype,
                "schedule_json": sjson, "enabled": False})
            body = resp.json()
            check(f"Q2 非法 schedule 拒绝（{label}）",
                  resp.status_code == 400 and body.get("code") == 40001,
                  f"http={resp.status_code} code={body.get('code')}")

        # ---------- Q3 应用未发布/不存在 ----------
        resp = client.post(f"{BASE}/tasks", headers=admin, json={
            "name": "qa-iter6-q3-noentry", "app_entry_id": 999999,
            "input_text": "x", "schedule_type": "daily",
            "schedule_json": {"time": "08:00"}, "enabled": False})
        body = resp.json()
        check("Q3 不存在应用条目建任务 → 40001",
              resp.status_code == 400 and body.get("code") == 40001,
              f"http={resp.status_code} code={body.get('code')} msg={body.get('message')}")

        # ---------- Q4 越权反向（demo 操作 admin 的 Q1 任务）----------
        for label, method, path, kwargs in [
            ("GET", "GET", f"{BASE}/tasks/{q1_id}", {}),
            ("PUT", "PUT", f"{BASE}/tasks/{q1_id}", {"json": {
                "name": "越权改写", "app_entry_id": entry_id, "input_text": "x",
                "schedule_type": "daily", "schedule_json": {"time": "08:00"}}}),
            ("DELETE", "DELETE", f"{BASE}/tasks/{q1_id}", {}),
            ("RUN", "POST", f"{BASE}/tasks/{q1_id}/run", {}),
        ]:
            resp = client.request(method, path, headers=demo, **kwargs)
            body = resp.json()
            check(f"Q4 demo 越权 {label} 他人任务 → 40401",
                  resp.status_code == 404 and body.get("code") == 40401,
                  f"http={resp.status_code} code={body.get('code')}")
        # 确认 Q1 任务未被越权改动
        detail = client.get(f"{BASE}/tasks/{q1_id}", headers=admin).json()["data"]
        check("Q4e 越权操作后任务零漂移", detail["name"] == "qa-iter6-q1-interval",
              f"name={detail['name']}")

        # ---------- Q5 停用反向 ----------
        resp = client.post(f"{BASE}/tasks/{q1_id}/toggle", headers=admin,
                           json={"enabled": False})
        assert resp.status_code == 200, f"toggle off 失败：{resp.text}"
        detail = client.get(f"{BASE}/tasks/{q1_id}", headers=admin).json()["data"]
        check("Q5a 停用后 next_run_at 清空", detail.get("next_run_at") is None,
              f"next_run_at={detail.get('next_run_at')} enabled={detail.get('enabled')}")
        t1 = datetime.now(timezone.utc)
        resp = client.post(f"{BASE}/tasks/{q1_id}/toggle", headers=admin,
                           json={"enabled": True})
        assert resp.status_code == 200, f"toggle on 失败：{resp.text}"
        detail = client.get(f"{BASE}/tasks/{q1_id}", headers=admin).json()["data"]
        next_run = parse_utc(detail.get("next_run_at"))
        drift = abs((next_run - (t1 + timedelta(hours=1))).total_seconds()) if next_run else 9e9
        check("Q5b 重新启用后 next_run_at 重算 ≈now+1h", drift < 120,
              f"漂移 {drift:.0f}s")

        # ---------- Q7 40903 在飞冲突 ----------
        resp = client.post(f"{BASE}/tasks", headers=admin, json={
            "name": "qa-iter6-q7-conflict", "app_entry_id": entry_id,
            "input_text": "请用不少于200字详细介绍制造业MES系统的核心功能模块。",
            "schedule_type": "daily", "schedule_json": {"time": "08:00"},
            "enabled": False})
        assert resp.status_code == 200, f"Q7 建任务失败：{resp.text}"
        q7_id = resp.json()["data"]["id"]
        created_task_ids.append(q7_id)
        r1 = client.post(f"{BASE}/tasks/{q7_id}/run", headers=admin)
        r2 = client.post(f"{BASE}/tasks/{q7_id}/run", headers=admin)
        b1, b2 = r1.json(), r2.json()
        check("Q7a 首次手动 run 受理", r1.status_code == 200 and b1.get("code") == 0,
              f"http={r1.status_code} body={str(b1)[:120]}")
        check("Q7b 在飞窗口二次 run → 40903",
              r2.status_code == 409 and b2.get("code") == 40903,
              f"http={r2.status_code} code={b2.get('code')} msg={b2.get('message')}")
        # 等在飞运行终态（真实 LLM 执行，上限 150s），期间再试一次 run 仍应 40903
        mid_checked = False
        deadline = time.time() + 150
        final_status = "unknown"
        while time.time() < deadline:
            runs = client.get(f"{BASE}/tasks/{q7_id}/runs", headers=admin).json()["data"]
            ritems = runs.get("items", runs) if isinstance(runs, dict) else runs
            if ritems and ritems[0].get("status") == "running" and not mid_checked:
                r3 = client.post(f"{BASE}/tasks/{q7_id}/run", headers=admin)
                check("Q7c 运行中段第三次 run 仍 40903",
                      r3.status_code == 409 and r3.json().get("code") == 40903,
                      f"http={r3.status_code} code={r3.json().get('code')}")
                mid_checked = True
            if ritems and ritems[0].get("status") in ("success", "error", "timeout"):
                final_status = ritems[0]["status"]
                break
            time.sleep(5)
        print(f"[INFO] Q7 在飞运行终态={final_status}（LLM 真实执行，成败不影响闸口结论）")

        # ---------- Q6 删除反向 ----------
        resp = client.delete(f"{BASE}/tasks/{q7_id}", headers=admin)
        assert resp.status_code == 200, f"Q6 删除失败：{resp.text}"
        created_task_ids.remove(q7_id)
        clear_rate_limit_keys()  # 探针密集轮询已触顶 admin 通用桶，清桶后再断言
        g = client.get(f"{BASE}/tasks/{q7_id}", headers=admin)
        rn = client.post(f"{BASE}/tasks/{q7_id}/run", headers=admin)
        check("Q6a 删除后 GET → 40401", g.status_code == 404 and g.json().get("code") == 40401,
              f"http={g.status_code} code={g.json().get('code')}")
        check("Q6b 删除后 RUN → 40401", rn.status_code == 404 and rn.json().get("code") == 40401,
              f"http={rn.status_code} code={rn.json().get('code')}")
    finally:
        for tid in created_task_ids:
            try:
                client.delete(f"{BASE}/tasks/{tid}", headers=admin)
                print(f"[INFO] 清理任务 id={tid}")
            except Exception as exc:  # noqa: BLE001
                print(f"[WARN] 清理任务 id={tid} 失败：{exc}")
        if r_user_id and r_user_snapshot is not None:
            try:
                cur = client.get(f"{BASE}/roles/{r_user_id}", headers=admin).json()["data"]
                cur_ids = list(cur.get("permission_ids") or [])
                if sorted(cur_ids) != sorted(r_user_snapshot):
                    client.put(f"{BASE}/roles/{r_user_id}/permissions", headers=admin,
                               json={"permission_ids": r_user_snapshot})
                    print("[INFO] r_user 权限点已复原快照")
            except Exception as exc:  # noqa: BLE001
                print(f"[WARN] r_user 权限复原失败：{exc}（须人工复核！）")
        client.close()

    passed = sum(1 for _, c, _ in RESULTS if c)
    total = len(RESULTS)
    print("=" * 68)
    print(f"QA 对抗结果：{passed}/{total} PASS" + ("，全绿" if passed == total else "，存在 FAIL！"))
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
