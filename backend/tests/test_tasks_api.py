"""定时任务接口测试（迭代 6 / T03，契约 §7.4；对应验收 T03-1/T03-4）。

覆盖：
- compute_next_run 纯函数三模式 + 跨日/跨周/月末分支（D6-14，UTC 落库本地触发）
- 任务 CRUD 闭环：创建（next_run_at 回写）→ 列表/详情 → 全量改（reschedule）→
  启停（停用 next_run_at=NULL）→ 删除（task_run 历史保留，D6-16）
- 校验链：schedule 三模式非法 40001 / entry 不存在 40001 / agent 下线 40001
- ≤20 闸口：第 21 个启用 40001（创建与 toggle 两路径）
- 数据范围=本人：他人任务 GET/PUT/toggle/DELETE/run/runs 全 40401
- 运行记录中心 GET /tasks/runs：跨任务 join owner 本人范围 + status/trigger 过滤 + 分页
- 权限矩阵：demo / test.noperm（无 task:manage）直调任务接口全 40301
- 审计 task.create/toggle/delete 落库
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest
from sqlalchemy import text

from app.core.database import SessionLocal
from app.services.task_service import _local_to_utc, _utc_to_local, compute_next_run

TASKS_URL = "/api/v1/tasks"


def scalar(sql: str, **params):
    db = SessionLocal()
    try:
        return db.execute(text(sql), params).scalar()
    finally:
        db.close()


def _entry_id() -> int:
    return int(scalar(
        "SELECT TOP 1 id FROM dbo.app_entry "
        "WHERE agent_code = N'receive-tracking' AND publish_status = 'published'"
    ))


def _user_id(username: str) -> int:
    return int(scalar("SELECT id FROM dbo.sys_user WHERE username = :u", u=username))


def _payload(**overrides) -> dict:
    base = {
        "name": "测试接口任务",
        "app_entry_id": _entry_id(),
        "input_text": "汇总今日收料",
        "schedule_type": "interval_hours",
        "schedule_json": {"hours": 4},
        "enabled": True,
    }
    base.update(overrides)
    return base


def _create(client, headers, **overrides) -> dict:
    resp = client.post(TASKS_URL, json=_payload(**overrides), headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def _delete_quiet(client, headers, task_id: int) -> None:
    client.delete(f"{TASKS_URL}/{task_id}", headers=headers)


# ---------------------------------------------------------------------------
# 1. compute_next_run 纯函数（三模式 + 跨日/跨周/月末）
# ---------------------------------------------------------------------------

def test_compute_next_run_interval_hours():
    """interval_hours：now + N 小时（绝对时长，时区无关）。"""
    now = datetime(2026, 9, 2, 12, 0, 0)
    assert compute_next_run("interval_hours", {"hours": 1}, now) == now + timedelta(hours=1)
    assert compute_next_run("interval_hours", {"hours": 168}, now) == now + timedelta(hours=168)


def test_compute_next_run_daily_same_day_and_cross_day():
    """daily：本地今日 HH:mm 未到→今日；已过→明日（跨日）。"""
    # 本地 2026-09-02 07:00 → 今日 08:00
    now = _local_to_utc(datetime(2026, 9, 2, 7, 0, 0))
    assert _utc_to_local(compute_next_run("daily", {"time": "08:00"}, now)) == datetime(2026, 9, 2, 8, 0)
    # 本地 2026-09-02 09:00 → 明日 08:00（跨日）
    now = _local_to_utc(datetime(2026, 9, 2, 9, 0, 0))
    assert _utc_to_local(compute_next_run("daily", {"time": "08:00"}, now)) == datetime(2026, 9, 3, 8, 0)
    # 恰等于设定点 → 明日（candidate <= now 进位）
    now = _local_to_utc(datetime(2026, 9, 2, 8, 0, 0))
    assert _utc_to_local(compute_next_run("daily", {"time": "08:00"}, now)) == datetime(2026, 9, 3, 8, 0)


def test_compute_next_run_daily_month_end():
    """daily 月末：1 月 31 日已过 → 2 月 1 日（自然进位，无 31 日陷阱）。"""
    now = _local_to_utc(datetime(2026, 1, 31, 9, 0, 0))
    assert _utc_to_local(compute_next_run("daily", {"time": "08:00"}, now)) == datetime(2026, 2, 1, 8, 0)


def test_compute_next_run_weekly_cross_week_and_month_end():
    """weekly：本周目标 weekday 未到→本周；已过→下周（跨周/跨月自然进位）。"""
    # 2026-09-02 是周三（isoweekday=3）：目标周一(1) → 下周一 2026-09-07（跨周）
    now = _local_to_utc(datetime(2026, 9, 2, 9, 0, 0))
    assert _utc_to_local(
        compute_next_run("weekly", {"time": "08:00", "weekday": 1}, now)
    ) == datetime(2026, 9, 7, 8, 0)
    # 目标周五(5) 本周未到 → 本周五 2026-09-04
    assert _utc_to_local(
        compute_next_run("weekly", {"time": "08:00", "weekday": 5}, now)
    ) == datetime(2026, 9, 4, 8, 0)
    # 当天目标时刻已过 → 下周同一天
    now_wed_late = _local_to_utc(datetime(2026, 9, 2, 9, 0, 0))
    assert _utc_to_local(
        compute_next_run("weekly", {"time": "08:00", "weekday": 3}, now_wed_late)
    ) == datetime(2026, 9, 9, 8, 0)
    # 月末跨周：2026-01-30（周五）目标下周一 → 2026-02-02
    now_month_end = _local_to_utc(datetime(2026, 1, 30, 9, 0, 0))
    assert _utc_to_local(
        compute_next_run("weekly", {"time": "08:00", "weekday": 1}, now_month_end)
    ) == datetime(2026, 2, 2, 8, 0)


# ---------------------------------------------------------------------------
# 2. CRUD 闭环
# ---------------------------------------------------------------------------

def test_task_crud_flow(client, taskmgr_headers):
    """创建（回写 next_run_at）→ 列表/详情 → 全量改（reschedule）→ 启停 → 删除留史。"""
    data = _create(client, taskmgr_headers, name="测试CRUD任务")
    task_id = data["id"]
    try:
        assert data["enabled"] is True and data["next_run_at"] is not None
        assert data["agent_code"] == "receive-tracking"
        assert data["app_display_name"] == "收料跟踪助手"      # entry 覆盖语义回落 agent 名

        listing = client.get(TASKS_URL, headers=taskmgr_headers).json()["data"]
        assert listing["max_enabled"] == 20
        assert listing["enabled_count"] >= 1
        assert any(item["id"] == task_id for item in listing["items"])

        detail = client.get(f"{TASKS_URL}/{task_id}", headers=taskmgr_headers).json()["data"]
        assert detail["schedule_type"] == "interval_hours"
        assert detail["schedule_json"] == {"hours": 4}

        # 全量改：schedule 变更 → 重算 next_run_at + reschedule
        updated = client.put(
            f"{TASKS_URL}/{task_id}",
            json=_payload(name="测试CRUD改", schedule_type="daily",
                          schedule_json={"time": "08:00"}),
            headers=taskmgr_headers,
        ).json()["data"]
        assert updated["name"] == "测试CRUD改"
        assert updated["schedule_type"] == "daily" and updated["schedule_json"] == {"time": "08:00"}

        # 停用：enabled=0、disabled_reason=NULL、next_run_at=NULL
        toggled = client.post(f"{TASKS_URL}/{task_id}/toggle", json={"enabled": False},
                              headers=taskmgr_headers).json()["data"]
        assert toggled["enabled"] is False
        assert toggled["disabled_reason"] is None
        assert toggled["next_run_at"] is None
        # 再启用：next_run_at 重算
        toggled = client.post(f"{TASKS_URL}/{task_id}/toggle", json={"enabled": True},
                              headers=taskmgr_headers).json()["data"]
        assert toggled["enabled"] is True and toggled["next_run_at"] is not None

        # 审计落库（create/update/toggle×2）
        assert int(scalar(
            "SELECT COUNT(*) FROM dbo.audit_log WHERE target = :t AND action = N'task.create'",
            t=f"task:{task_id}")) == 1
        assert int(scalar(
            "SELECT COUNT(*) FROM dbo.audit_log WHERE target = :t AND action = N'task.toggle'",
            t=f"task:{task_id}")) == 2
    finally:
        _delete_quiet(client, taskmgr_headers, task_id)


def test_delete_task_preserves_run_history(client, taskmgr_headers):
    """删除任务=硬删定义；task_run 历史保留（D6-16 无 FK 口径）。"""
    data = _create(client, taskmgr_headers, name="测试删除留史")
    task_id = data["id"]
    db = SessionLocal()
    try:
        db.execute(
            text("INSERT INTO dbo.task_run (tenant_id, job_task_id, status, [trigger], started_at, "
                 "finished_at) VALUES (1, :tid, N'success', N'manual', SYSUTCDATETIME(), SYSUTCDATETIME())"),
            {"tid": task_id},
        )
        db.commit()
    finally:
        db.close()
    resp = client.delete(f"{TASKS_URL}/{task_id}", headers=taskmgr_headers)
    assert resp.status_code == 200
    assert scalar("SELECT COUNT(*) FROM dbo.job_task WHERE id = :tid", tid=task_id) == 0
    assert int(scalar("SELECT COUNT(*) FROM dbo.task_run WHERE job_task_id = :tid",
                      tid=task_id)) == 1                       # 历史保留
    resp = client.get(f"{TASKS_URL}/{task_id}", headers=taskmgr_headers)
    assert resp.status_code == 404 and resp.json()["code"] == 40401
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM dbo.task_run WHERE job_task_id = :tid"), {"tid": task_id})
        db.execute(text("DELETE FROM dbo.audit_log WHERE target = :t"), {"t": f"task:{task_id}"})
        db.commit()
    finally:
        db.close()


def test_create_disabled_draft_has_no_next_run(client, taskmgr_headers):
    """enabled=false 创建=草稿：next_run_at=NULL，不注册调度。"""
    data = _create(client, taskmgr_headers, name="测试草稿任务", enabled=False)
    try:
        assert data["enabled"] is False and data["next_run_at"] is None
    finally:
        _delete_quiet(client, taskmgr_headers, data["id"])


# ---------------------------------------------------------------------------
# 3. 校验链（40001 矩阵）
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("schedule_type,schedule_json", [
    ("interval_hours", {"hours": 0}),            # 下限外
    ("interval_hours", {"hours": 169}),          # 上限外
    ("interval_hours", {"hours": "4"}),          # 非整数
    ("daily", {"time": "8:00"}),                 # 非 HH:mm
    ("daily", {"time": "24:00"}),                # 小时越界
    ("weekly", {"time": "08:00", "weekday": 0}),  # weekday 下限外
    ("weekly", {"time": "08:00", "weekday": 8}),  # weekday 上限外
    ("cron", {"expr": "* * * * *"}),             # 未知模式（不暴露 cron）
])
def test_create_invalid_schedule_40001(client, taskmgr_headers, schedule_type, schedule_json):
    """schedule 三模式非法 → 40001。"""
    resp = client.post(TASKS_URL, json=_payload(
        schedule_type=schedule_type, schedule_json=schedule_json), headers=taskmgr_headers)
    assert resp.status_code == 400 and resp.json()["code"] == 40001


def test_create_entry_not_published_40001(client, taskmgr_headers):
    """entry 不存在/未发布 → 40001「应用不存在或未发布」。"""
    resp = client.post(TASKS_URL, json=_payload(app_entry_id=999999), headers=taskmgr_headers)
    assert resp.status_code == 400 and resp.json()["code"] == 40001
    assert resp.json()["message"] == "应用不存在或未发布"


def test_create_agent_offline_40001(client, admin_headers, taskmgr_headers):
    """entry published 但 agent 已下线 → 40001「应用已下线，不可创建任务」。"""
    # 现场建测试智能体+应用并发布后下线智能体（code 用连字符口径，同 test_agents.py
    # 先例；conftest 水位线清理兜底，此处 finally 内联清理防 FK 悬挂）
    agent_resp = client.post("/api/v1/agents", json={
        "code": "test-taskagent", "name": "测试任务智能体", "system_prompt": "你是测试智能体",
    }, headers=admin_headers)
    assert agent_resp.status_code == 200, agent_resp.text
    agent_id = agent_resp.json()["data"]["id"]
    client.post(f"/api/v1/agents/{agent_id}/publish", headers=admin_headers)
    category_id = int(scalar("SELECT id FROM dbo.app_category WHERE code = N'cangchu'"))
    app_resp = client.post("/api/v1/apps", json={
        "agent_code": "test-taskagent", "category_id": category_id,
        "visibility": {"mode": "all"},
    }, headers=admin_headers)
    assert app_resp.status_code == 200, app_resp.text
    entry_id = app_resp.json()["data"]["id"]
    client.post(f"/api/v1/apps/{entry_id}/publish", headers=admin_headers)
    client.post(f"/api/v1/agents/{agent_id}/offline", headers=admin_headers)
    try:
        resp = client.post(TASKS_URL, json=_payload(app_entry_id=entry_id), headers=taskmgr_headers)
        assert resp.status_code == 400 and resp.json()["code"] == 40001
        assert resp.json()["message"] == "应用已下线，不可创建任务"
    finally:
        db = SessionLocal()
        try:
            db.execute(text("DELETE FROM dbo.app_entry WHERE agent_code = N'test-taskagent'"))
            db.execute(
                text("DELETE av FROM dbo.agent_version av "
                     "JOIN dbo.agent a ON a.id = av.agent_id WHERE a.code = N'test-taskagent'")
            )
            db.execute(text("DELETE FROM dbo.agent WHERE code = N'test-taskagent'"))
            db.commit()
        finally:
            db.close()


# ---------------------------------------------------------------------------
# 4. ≤20 闸口（第 21 个启用 40001，创建与 toggle 两路径）
# ---------------------------------------------------------------------------

def test_enabled_limit_21st_40001(client, taskmgr_headers):
    """本人启用中 20 个 → 第 21 个启用创建 40001；草稿创建成功但 toggle 启用 40001。"""
    owner = _user_id("test.taskmgr")
    entry_id = _entry_id()
    db = SessionLocal()
    try:
        for idx in range(20):
            db.execute(
                text(
                    "INSERT INTO dbo.job_task (tenant_id, name, agent_code, app_entry_id, "
                    "input_text, schedule_type, schedule_json, enabled, owner_user_id, "
                    "created_at, updated_at) "
                    "VALUES (1, :name, N'receive-tracking', :entry, N'x', N'daily', "
                    "N'{\"time\":\"08:00\"}', 1, :owner, SYSUTCDATETIME(), SYSUTCDATETIME())"
                ),
                {"name": f"测试上限{idx:02d}", "entry": entry_id, "owner": owner},
            )
        db.commit()
    finally:
        db.close()
    created_draft_id = None
    try:
        # 第 21 个「启用」创建 → 40001 上限文案
        resp = client.post(TASKS_URL, json=_payload(name="测试上限21"), headers=taskmgr_headers)
        assert resp.status_code == 400 and resp.json()["code"] == 40001
        assert resp.json()["message"] == "启用中的任务已达上限 20 个，请先停用部分任务"
        # 草稿（enabled=false）不受闸口 → 创建成功；toggle 启用 → 40001
        data = _create(client, taskmgr_headers, name="测试上限草稿", enabled=False)
        created_draft_id = data["id"]
        resp = client.post(f"{TASKS_URL}/{created_draft_id}/toggle", json={"enabled": True},
                           headers=taskmgr_headers)
        assert resp.status_code == 400 and resp.json()["code"] == 40001
        # 列表 enabled_count=20
        listing = client.get(TASKS_URL, headers=taskmgr_headers).json()["data"]
        assert listing["enabled_count"] == 20
    finally:
        db = SessionLocal()
        try:
            db.execute(text("DELETE FROM dbo.task_run WHERE job_task_id IN "
                            "(SELECT id FROM dbo.job_task WHERE owner_user_id = :owner)"),
                       {"owner": owner})
            db.execute(text("DELETE FROM dbo.job_task WHERE owner_user_id = :owner"),
                       {"owner": owner})
            db.execute(text("DELETE FROM dbo.audit_log WHERE action LIKE N'task.%' "
                            "AND user_id = :owner"), {"owner": owner})
            db.commit()
        finally:
            db.close()


# ---------------------------------------------------------------------------
# 5. 数据范围=本人（他人任务全 40401）
# ---------------------------------------------------------------------------

def test_other_user_task_40401(client, admin_headers, taskmgr_headers):
    """admin 建任务 → taskmgr 直调 GET/PUT/toggle/DELETE/run/runs 全 40401（不暴露存在性）。
    admin 名下建草稿（enabled=false）：共享库 admin 启用任务常满 20/20（现场采集任务），
    草稿不占上限额度；40401 范围断言与 enabled 无关。"""
    data = _create(client, admin_headers, name="测试他人任务", enabled=False)
    task_id = data["id"]
    try:
        for method, url, body in [
            ("get", f"{TASKS_URL}/{task_id}", None),
            ("put", f"{TASKS_URL}/{task_id}", _payload()),
            ("post", f"{TASKS_URL}/{task_id}/toggle", {"enabled": False}),
            ("delete", f"{TASKS_URL}/{task_id}", None),
            ("post", f"{TASKS_URL}/{task_id}/run", None),
            ("get", f"{TASKS_URL}/{task_id}/runs", None),
        ]:
            resp = getattr(client, method)(url, headers=taskmgr_headers, **(
                {"json": body} if body is not None else {}))
            assert resp.status_code == 404 and resp.json()["code"] == 40401, (
                f"{method.upper()} {url} 应 40401，实得 {resp.status_code} {resp.text}")
        # 本人列表不含他人任务
        listing = client.get(TASKS_URL, headers=taskmgr_headers).json()["data"]
        assert all(item["id"] != task_id for item in listing["items"])
    finally:
        _delete_quiet(client, admin_headers, task_id)


# ---------------------------------------------------------------------------
# 6. 权限矩阵（无 task:manage → 8 接口全 40301）
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("headers_fixture", ["demo_headers", "noperm_headers"])
def test_no_perm_matrix_40301(client, headers_fixture, request):
    """demo / test.noperm 直调 tasks 8 接口全 40301。"""
    headers = request.getfixturevalue(headers_fixture)
    entry_id = _entry_id()
    for method, url, body in [
        ("get", TASKS_URL, None),
        ("post", TASKS_URL, _payload()),
        ("get", f"{TASKS_URL}/1", None),
        ("put", f"{TASKS_URL}/1", _payload()),
        ("post", f"{TASKS_URL}/1/toggle", {"enabled": True}),
        ("delete", f"{TASKS_URL}/1", None),
        ("post", f"{TASKS_URL}/1/run", None),
        ("get", f"{TASKS_URL}/1/runs", None),
    ]:
        resp = getattr(client, method)(url, headers=headers, **(
            {"json": body} if body is not None else {}))
        assert resp.status_code == 403 and resp.json()["code"] == 40301, (
            f"{headers_fixture} {method.upper()} {url} 应 40301，实得 {resp.status_code}")


# ---------------------------------------------------------------------------
# 7. 运行历史分页（runs 端点）
# ---------------------------------------------------------------------------

def test_runs_pagination_and_fields(client, taskmgr_headers):
    """runs：started_at DESC 分页 + 字段齐（missed 行 tokens/产物/session=NULL）。"""
    data = _create(client, taskmgr_headers, name="测试历史任务")
    task_id = data["id"]
    db = SessionLocal()
    try:
        db.execute(
            text(
                "INSERT INTO dbo.task_run (tenant_id, job_task_id, status, [trigger], started_at, "
                "finished_at, tokens_in, tokens_out, latency_ms, artifact_count, session_id) "
                "VALUES (1, :tid, N'success', N'manual', DATEADD(minute, -2, SYSUTCDATETIME()), "
                "SYSUTCDATETIME(), 100, 50, 800, 0, NULL); "
                "INSERT INTO dbo.task_run (tenant_id, job_task_id, status, [trigger], started_at) "
                "VALUES (1, :tid, N'missed', N'schedule', DATEADD(minute, -1, SYSUTCDATETIME()));"
            ),
            {"tid": task_id},
        )
        db.commit()
    finally:
        db.close()
    try:
        resp = client.get(f"{TASKS_URL}/{task_id}/runs?page=1&size=10", headers=taskmgr_headers)
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["total"] == 2 and len(data["items"]) == 2
        first, second = data["items"]          # started_at DESC：missed（-1min）在前
        assert first["status"] == "missed"
        assert first["tokens_in"] is None and first["artifact_count"] is None
        assert first["session_id"] is None
        assert second["status"] == "success" and second["tokens_in"] == 100
        assert second["trigger"] == "manual"
        # size=1 分页稳定
        page2 = client.get(f"{TASKS_URL}/{task_id}/runs?page=2&size=1",
                           headers=taskmgr_headers).json()["data"]
        assert page2["items"][0]["status"] == "success"
    finally:
        db = SessionLocal()
        try:
            db.execute(text("DELETE FROM dbo.task_run WHERE job_task_id = :tid"), {"tid": task_id})
            db.commit()
        finally:
            db.close()
        _delete_quiet(client, taskmgr_headers, task_id)


# ---------------------------------------------------------------------------
# 8. 运行记录中心（GET /tasks/runs：跨任务 join owner 本人范围 + 过滤）
# ---------------------------------------------------------------------------

def test_all_runs_scope_filters_and_pagination(client, admin_headers, taskmgr_headers):
    """GET /tasks/runs：本人范围（他人任务 run 不可见，admin 亦然）+ status/trigger
    过滤 + 任务名回填 + started_at DESC 分页。"""
    own = _create(client, taskmgr_headers, name="测试中心任务A")
    # admin 名下建草稿（enabled=false）：共享库 admin 启用任务常满 20/20（现场采集
    # 任务），草稿不占上限额度；范围/分页断言只需任务存在且归属 admin
    other = _create(client, admin_headers, name="测试中心任务B", enabled=False)
    # 共享库可能残留 admin 名下其他任务（如演示采集任务）的 run——插入前取基线再对比
    base_total = client.get(f"{TASKS_URL}/runs?size=1", headers=admin_headers).json()["data"]["total"]
    db = SessionLocal()
    try:
        # 本人任务 3 行（success/manual、error/schedule、missed/schedule）+ 他人任务 1 行
        db.execute(
            text(
                "INSERT INTO dbo.task_run (tenant_id, job_task_id, status, [trigger], started_at, "
                "finished_at, tokens_in, tokens_out, latency_ms, artifact_count, session_id) "
                "VALUES (1, :tid, N'success', N'manual', DATEADD(minute, -3, SYSUTCDATETIME()), "
                "SYSUTCDATETIME(), 100, 50, 800, 0, NULL); "
                "INSERT INTO dbo.task_run (tenant_id, job_task_id, status, [trigger], started_at) "
                "VALUES (1, :tid, N'error', N'schedule', DATEADD(minute, -2, SYSUTCDATETIME())); "
                "INSERT INTO dbo.task_run (tenant_id, job_task_id, status, [trigger], started_at) "
                "VALUES (1, :tid, N'missed', N'schedule', DATEADD(minute, -1, SYSUTCDATETIME())); "
                "INSERT INTO dbo.task_run (tenant_id, job_task_id, status, [trigger], started_at) "
                "VALUES (1, :tid2, N'success', N'manual', DATEADD(minute, -1, SYSUTCDATETIME()));"
            ),
            {"tid": own["id"], "tid2": other["id"]},
        )
        db.commit()
    finally:
        db.close()
    try:
        resp = client.get(f"{TASKS_URL}/runs?page=1&size=10", headers=taskmgr_headers)
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["total"] == 3, f"只应见本人任务 run，实得 {data['total']}"
        # started_at DESC：missed（-1min）→ error（-2min）→ success（-3min）；任务名回填
        statuses = [item["status"] for item in data["items"]]
        assert statuses == ["missed", "error", "success"]
        assert all(item["task_id"] == own["id"] for item in data["items"])
        assert all(item["task_name"] == "测试中心任务A" for item in data["items"])
        # status 过滤
        only_err = client.get(f"{TASKS_URL}/runs?status=error", headers=taskmgr_headers).json()["data"]
        assert only_err["total"] == 1 and only_err["items"][0]["status"] == "error"
        # trigger 过滤
        only_manual = client.get(
            f"{TASKS_URL}/runs?trigger=manual", headers=taskmgr_headers).json()["data"]
        assert only_manual["total"] == 1 and only_manual["items"][0]["trigger"] == "manual"
        # 分页
        page1 = client.get(f"{TASKS_URL}/runs?page=1&size=2", headers=taskmgr_headers).json()["data"]
        page2 = client.get(f"{TASKS_URL}/runs?page=2&size=2", headers=taskmgr_headers).json()["data"]
        assert len(page1["items"]) == 2 and len(page2["items"]) == 1
        assert page1["items"][0]["id"] != page2["items"][0]["id"]
        # 他人视角（admin）：基线之上新增的只有 B 的这 1 行（B run=-1min 不保证比
        # 残留 run 新，故按行存在性断言而非全表切片）
        admin_view = client.get(f"{TASKS_URL}/runs?size=50", headers=admin_headers).json()["data"]
        assert admin_view["total"] == base_total + 1
        b_rows = [it for it in admin_view["items"] if it["task_name"] == "测试中心任务B"]
        assert len(b_rows) == 1 and b_rows[0]["task_id"] == other["id"]
    finally:
        db = SessionLocal()
        try:
            db.execute(
                text("DELETE FROM dbo.task_run WHERE job_task_id IN (:t1, :t2)"),
                {"t1": own["id"], "t2": other["id"]},
            )
            db.commit()
        finally:
            db.close()
        _delete_quiet(client, taskmgr_headers, own["id"])
        _delete_quiet(client, admin_headers, other["id"])


@pytest.mark.parametrize("headers_fixture", ["demo_headers", "noperm_headers"])
def test_all_runs_no_perm_40301(client, headers_fixture, request):
    """运行记录中心同样挂 task:manage（无点 → 40301）。"""
    headers = request.getfixturevalue(headers_fixture)
    resp = client.get(f"{TASKS_URL}/runs", headers=headers)
    assert resp.status_code == 403 and resp.json()["code"] == 40301
