"""任务执行器测试（迭代 6 / T03，D6-5~D6-9；对应验收 T03-2/T03-4）。

覆盖（mock LLM 网关全链，零真实调用）：
- 非流式执行全链：execute_task(schedule) → task_run success + 系统会话 source='task'
  （user/assistant 行齐）+ title=任务名+运行时间 + tokens 对账（附录 C.2.1：
  task_run 合计=该会话 llm_call_log 合计）+ last_run_at/next_run_at 回写
- owner 实时身份：持 datasource:read → 工具 schema 下发；撤点（删角色权限行）→
  实时退化纯对话（tools=None、会话零 tool 行，D6-8③/C.2.3）
- owner 停用联动（D6-8）：schedule 触发 → enabled=0+disabled_reason='owner_disabled'
  +不产生 run+审计 task.toggle(operator='system')；手动 begin → 40001 同联动
- 300s 超时注入（常量化调快）：status='timeout' + 已产部分落库 truncated=1（D6-5②）
- 全局串行：3 任务并发执行区间不重叠、会话无交叉（D6-5①/A3⑤）
- 40903 双闸防重（running 集合 + DB running 行，D6-7②）
- 变量替换（P1 R6-12）：{{today}} 替换后文本落库为 user 消息
- 智能体下线：40304 → task_run error '智能体已下线' 且不产生会话（D6-6）
"""
from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime
from typing import List, Optional

import pytest
from sqlalchemy import text

from app.core.config import settings
from app.core.database import SessionLocal, utcnow
from app.core.deps import CurrentUser
from app.core.errors import BizError
from app.services import llm_gateway, task_executor, task_service
from app.services.llm_gateway import LlmUsage, StreamResult
from app.services.scheduler_service import scheduler_service

TASKS_URL = "/api/v1/tasks"


# ---------------------------------------------------------------------------
# mock 网关（支持：纯文本成功 / 记录 tools / 挂起注入超时 / 区间记录测串行）
# ---------------------------------------------------------------------------

class FakeGateway:
    """按行为脚本应答的 LLM 网关替身。

    behavior: ("ok", text, t_in, t_out) 纯文本成功；("hang", text, seconds)
    先发一段 delta 再挂起（超时注入）；(“sleep”, text, seconds) 睡眠后成功（串行区间）。
    tools_seen：每次调用收到的 tools（owner 实时身份断言点）。
    intervals：每次调用的 (start, end) monotonic 区间（串行不重叠断言点）。
    """

    def __init__(self) -> None:
        self.behavior: tuple = ("ok", "任务回复", 100, 50)
        self.tools_seen: List[Optional[list]] = []
        self.intervals: List[tuple] = []

    async def call(self, *, model, messages, on_delta, tools=None, **kwargs) -> StreamResult:
        self.tools_seen.append(tools)
        started = time.monotonic()
        try:
            kind = self.behavior[0]
            if kind == "hang":
                _, text_out, seconds = self.behavior
                await on_delta(text_out)
                await asyncio.sleep(seconds)
            elif kind == "sleep":
                _, text_out, seconds = self.behavior
                await asyncio.sleep(seconds)
                await on_delta(text_out)
            else:
                _, text_out, t_in, t_out = self.behavior
                await on_delta(text_out)
                return StreamResult(
                    text=text_out,
                    usage=LlmUsage(prompt_tokens=t_in, completion_tokens=t_out),
                    latency_ms=7,
                )
            return StreamResult(
                text="尾部",
                usage=LlmUsage(prompt_tokens=10, completion_tokens=5),
                latency_ms=7,
            )
        finally:
            self.intervals.append((started, time.monotonic()))


@pytest.fixture
def mock_gateway(monkeypatch) -> FakeGateway:
    fake = FakeGateway()
    monkeypatch.setattr(llm_gateway, "stream_chat_completion", fake.call)
    return fake


# ---------------------------------------------------------------------------
# DB 辅助
# ---------------------------------------------------------------------------

def scalar(sql: str, **params):
    db = SessionLocal()
    try:
        return db.execute(text(sql), params).scalar()
    finally:
        db.close()


def rows(sql: str, **params) -> list:
    db = SessionLocal()
    try:
        return db.execute(text(sql), params).mappings().all()
    finally:
        db.close()


def _user_id(username: str) -> int:
    return int(scalar("SELECT id FROM dbo.sys_user WHERE username = :u", u=username))


def _entry_id() -> int:
    return int(scalar(
        "SELECT TOP 1 id FROM dbo.app_entry "
        "WHERE agent_code = N'receive-tracking' AND publish_status = 'published'"
    ))


def _make_task(owner: int, *, name: str = "测试执行任务", input_text: str = "汇总今日收料",
               schedule_type: str = "daily", schedule_json: dict = None,
               enabled: bool = True, agent_code: str = "receive-tracking") -> int:
    """经 task_service 造数嫌重（需 CurrentUser），SQL 直插（返回 task_id）。"""
    schedule_json = schedule_json if schedule_json is not None else {"time": "08:00"}
    db = SessionLocal()
    try:
        result = db.execute(
            text(
                "SET NOCOUNT ON; "
                "INSERT INTO dbo.job_task (tenant_id, name, agent_code, app_entry_id, "
                "input_text, schedule_type, schedule_json, enabled, owner_user_id, "
                "created_at, updated_at) "
                "VALUES (1, :name, :agent, :entry, :input, :stype, :sjson, :enabled, :owner, "
                "SYSUTCDATETIME(), SYSUTCDATETIME()); SELECT SCOPE_IDENTITY();"
            ),
            {
                "name": name, "agent": agent_code, "entry": _entry_id(), "input": input_text,
                "stype": schedule_type,
                "sjson": json.dumps(schedule_json, ensure_ascii=False),
                "enabled": 1 if enabled else 0, "owner": owner,
            },
        )
        task_id = int(result.scalar())
        db.commit()
        return task_id
    finally:
        db.close()


def _drop_task(task_id: int) -> None:
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM dbo.task_run WHERE job_task_id = :tid"), {"tid": task_id})
        db.execute(text("DELETE FROM dbo.job_task WHERE id = :tid"), {"tid": task_id})
        db.execute(text("DELETE FROM dbo.audit_log WHERE target = :t"), {"t": f"task:{task_id}"})
        db.commit()
    finally:
        db.close()


def _latest_run(task_id: int) -> dict:
    return rows(
        "SELECT TOP 1 * FROM dbo.task_run WHERE job_task_id = :tid ORDER BY id DESC",
        tid=task_id)[0]


# ---------------------------------------------------------------------------
# 1. 非流式执行全链（success + source='task' + tokens 对账 + 回写）
# ---------------------------------------------------------------------------

def test_execute_full_chain_success_and_reconcile_tokens(mock_gateway, taskmgr_token):
    """schedule 触发全链：success + 会话 source='task'/title + user/assistant 行 +
    tokens 对账（C.2.1）+ last_run_at/next_run_at 回写 + 变量替换落库（P1）。"""
    owner = _user_id("test.taskmgr")
    task_id = _make_task(owner, name="测试全链任务", input_text="汇总 {{today}} 收料")
    try:
        result = asyncio.run(task_executor.execute_task(task_id, "schedule"))
        assert result["status"] == "success"
        run = _latest_run(task_id)
        assert run["trigger"] == "schedule" and run["status"] == "success"
        assert run["tokens_in"] == 100 and run["tokens_out"] == 50
        assert run["latency_ms"] is not None and run["finished_at"] is not None

        # 系统会话：source='task'、title=任务名+运行时间、user 行=替换后文本（P1 R6-12）
        session = rows("SELECT * FROM dbo.chat_session WHERE id = :sid",
                       sid=run["session_id"])[0]
        assert session["source"] == "task"
        assert session["user_id"] == owner
        assert str(session["title"]).startswith("测试全链任务 · ")
        user_msg = rows(
            "SELECT content_json FROM dbo.chat_message "
            "WHERE session_id = :sid AND role = 'user'", sid=run["session_id"])[0]
        text_sent = json.loads(user_msg["content_json"])["text"]
        assert "{{today}}" not in text_sent
        assert datetime.now().strftime("%Y-%m-%d") in text_sent
        # assistant 行落库且非截断
        assert int(scalar(
            "SELECT COUNT(*) FROM dbo.chat_message WHERE session_id = :sid "
            "AND role = 'assistant' AND truncated = 0", sid=run["session_id"])) == 1

        # tokens 对账（附录 C.2.1）：task_run 合计 = 该会话 llm_call_log 合计
        log_in = int(scalar(
            "SELECT ISNULL(SUM(tokens_in), 0) FROM dbo.llm_call_log WHERE session_id = :sid",
            sid=run["session_id"]))
        log_out = int(scalar(
            "SELECT ISNULL(SUM(tokens_out), 0) FROM dbo.llm_call_log WHERE session_id = :sid",
            sid=run["session_id"]))
        assert run["tokens_in"] == log_in and run["tokens_out"] == log_out
        assert log_in > 0                                   # tokens 100% 进 llm_call_log

        # last_run_at / next_run_at 回写（D6-14 触发后回写点）
        task = rows("SELECT last_run_at, next_run_at FROM dbo.job_task WHERE id = :tid",
                    tid=task_id)[0]
        assert task["last_run_at"] is not None
        from datetime import datetime as _dt

        def _as_dt(v):
            return v if isinstance(v, _dt) else _dt.fromisoformat(str(v))

        assert task["next_run_at"] is not None and _as_dt(task["next_run_at"]) > utcnow()
    finally:
        _drop_task(task_id)


def test_run_scheduled_job_wrapper(mock_gateway, taskmgr_token):
    """模块级 job func（JobStore args=[task_id] 引用点）：入队 effect + handler 直驱走通 schedule 管线。

    2.1.73：run_scheduled_job=入队（kind='task.run'），执行由 Passes 循环认领；
    本测试直驱该效果行的 handler（等价认领执行；不走全局 run_once 以免认领
    共享库中其他环境的到期效果）。
    """
    owner = _user_id("test.taskmgr")
    task_id = _make_task(owner, name="测试jobfunc")
    try:
        asyncio.run(task_executor.run_scheduled_job(task_id))
        from app.models.runtime import SysEffect

        db = SessionLocal()
        try:
            row = (
                db.query(SysEffect)
                .filter(SysEffect.kind == "task.run", SysEffect.dedup_key == f"task:{task_id}")
                .one()
            )
            assert row.status == "pending"
            payload = json.loads(row.payload_json)
            assert payload["task_id"] == task_id
        finally:
            db.close()
        asyncio.run(task_executor._handle_task_run(payload))
        run = _latest_run(task_id)
        assert run["trigger"] == "schedule" and run["status"] == "success"
    finally:
        _drop_task(task_id)
        db = SessionLocal()
        try:
            db.query(SysEffect).filter(
                SysEffect.kind == "task.run", SysEffect.dedup_key == f"task:{task_id}"
            ).delete(synchronize_session=False)
            db.commit()
        finally:
            db.close()


# ---------------------------------------------------------------------------
# 2. owner 实时身份与撤点退化（D6-8③；C.2.3 会话零 tool 行）
# ---------------------------------------------------------------------------

def _set_role_perm(role_code: str, perm_code: str, grant: bool) -> None:
    """授/撤角色权限行（撤点注入；执行侧实时装配即时生效，D6-15 同构）。"""
    db = SessionLocal()
    try:
        if grant:
            db.execute(
                text(
                    "INSERT INTO dbo.sys_role_permission (role_id, permission_id) "
                    "SELECT r.id, p.id FROM dbo.sys_role r, dbo.sys_permission p "
                    "WHERE r.code = :rc AND p.code = :pc AND NOT EXISTS ("
                    "  SELECT 1 FROM dbo.sys_role_permission rp "
                    "  WHERE rp.role_id = r.id AND rp.permission_id = p.id)"
                ),
                {"rc": role_code, "pc": perm_code},
            )
        else:
            db.execute(
                text(
                    "DELETE rp FROM dbo.sys_role_permission rp "
                    "JOIN dbo.sys_role r ON r.id = rp.role_id "
                    "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
                    "WHERE r.code = :rc AND p.code = :pc"
                ),
                {"rc": role_code, "pc": perm_code},
            )
        db.commit()
    finally:
        db.close()


def test_owner_realtime_identity_and_revoke_degrades(mock_gateway, taskds_token):
    """持点执行 tools 下发 → 撤 datasource:read 后数据工具退化（仅剩 save_report，
    迭代 12 智能体闸默认开）且会话零 tool 行。"""
    owner = _user_id("test.taskds")
    task_id = _make_task(owner, name="测试身份任务")
    try:
        # ① 持 datasource:read：工具 schema 下发（owner 实时身份装配生效）
        _set_role_perm("r_testtaskds", "datasource:read", grant=True)
        asyncio.run(task_executor.execute_task(task_id, "schedule"))
        assert mock_gateway.tools_seen[-1] is not None and len(mock_gateway.tools_seen[-1]) > 0

        # ② 撤点：数据工具实时退化（仅剩 save_report，智能体闸默认开；无数据调用不报错不造假数）
        _set_role_perm("r_testtaskds", "datasource:read", grant=False)
        asyncio.run(task_executor.execute_task(task_id, "schedule"))
        assert [t["function"]["name"] for t in (mock_gateway.tools_seen[-1] or [])] == [
            "save_report", "read_local_file",  # 049：read_local_file 无授权闸恒下发
        ]
        run = _latest_run(task_id)
        assert run["status"] == "success"
        assert int(scalar(
            "SELECT COUNT(*) FROM dbo.chat_message WHERE session_id = :sid "
            "AND msg_type = 'tool_call'", sid=run["session_id"])) == 0   # C.2.3
    finally:
        _set_role_perm("r_testtaskds", "datasource:read", grant=True)     # 还原授权
        _drop_task(task_id)


# ---------------------------------------------------------------------------
# 3. owner 停用联动（D6-8）
# ---------------------------------------------------------------------------

def test_owner_disabled_auto_disables_task_without_run(mock_gateway, taskmgr2_token):
    """schedule 触发时 owner 已停用 → enabled=0+disabled_reason='owner_disabled'
    +不产生 run + 审计 task.toggle(operator='system')。"""
    owner = _user_id("test.taskmgr2")
    task_id = _make_task(owner, name="测试owner停用")
    db = SessionLocal()
    try:
        db.execute(text("UPDATE dbo.sys_user SET status = N'disabled' WHERE id = :uid"),
                   {"uid": owner})
        db.commit()
    finally:
        db.close()
    try:
        result = asyncio.run(task_executor.execute_task(task_id, "schedule"))
        assert result is None                                        # 不产生 run
        task = rows("SELECT enabled, disabled_reason FROM dbo.job_task WHERE id = :tid",
                    tid=task_id)[0]
        assert task["enabled"] is False
        assert task["disabled_reason"] == "owner_disabled"
        assert int(scalar(
            "SELECT COUNT(*) FROM dbo.task_run WHERE job_task_id = :tid", tid=task_id)) == 0
        assert int(scalar(
            "SELECT COUNT(*) FROM dbo.audit_log WHERE target = :t AND action = N'task.toggle' "
            "AND detail_json LIKE N'%owner_disabled%'", t=f"task:{task_id}")) == 1
    finally:
        db = SessionLocal()
        try:
            db.execute(text("UPDATE dbo.sys_user SET status = N'active' WHERE id = :uid"),
                       {"uid": owner})
            db.commit()
        finally:
            db.close()
        _drop_task(task_id)


def test_begin_manual_run_owner_disabled_raises_40001(taskmgr2_token):
    """手动运行前置闸：owner 停用 → 40001「创建者已停用」并联动停用任务（D6-8②）。"""
    owner = _user_id("test.taskmgr2")
    task_id = _make_task(owner, name="测试手动owner停用")
    db = SessionLocal()
    try:
        db.execute(text("UPDATE dbo.sys_user SET status = N'disabled' WHERE id = :uid"),
                   {"uid": owner})
        db.commit()
    finally:
        db.close()
    fake_user = CurrentUser(
        id=owner, username="test.taskmgr2", name="测试任务管理二", tenant_id=1,
        status="disabled", must_change_pwd=False, token_version=0,
        roles=["r_testtaskmgr"], role_names=["测试-任务管理"],
        permissions={"task:manage"}, jti="test",
    )
    db = SessionLocal()
    try:
        with pytest.raises(BizError) as exc_info:
            task_service.begin_manual_run(db, fake_user, task_id, "127.0.0.1")
        assert exc_info.value.code == 40001
        task = rows("SELECT enabled, disabled_reason FROM dbo.job_task WHERE id = :tid",
                    tid=task_id)[0]
        assert task["enabled"] is False and task["disabled_reason"] == "owner_disabled"
    finally:
        db.close()
        db = SessionLocal()
        try:
            db.execute(text("UPDATE dbo.sys_user SET status = N'active' WHERE id = :uid"),
                       {"uid": owner})
            db.commit()
        finally:
            db.close()
        _drop_task(task_id)


# ---------------------------------------------------------------------------
# 4. 超时注入（D6-5②；常量化调快）
# ---------------------------------------------------------------------------

def test_execute_timeout_marks_timeout_and_keeps_partial(mock_gateway, monkeypatch, taskmgr_token):
    """挂起 > 超时预算 → status='timeout'；已产部分落库 truncated=1（D2-3 顺延）。"""
    monkeypatch.setattr(settings, "task_exec_timeout_seconds", 1)
    mock_gateway.behavior = ("hang", "半截回复", 30)
    owner = _user_id("test.taskmgr")
    task_id = _make_task(owner, name="测试超时任务")
    try:
        result = asyncio.run(task_executor.execute_task(task_id, "schedule"))
        assert result["status"] == "timeout"
        run = _latest_run(task_id)
        assert run["status"] == "timeout"
        # 已产部分落库 truncated=1 保留（stream_chat CancelledError 分支，D6-5②）
        assert int(scalar(
            "SELECT COUNT(*) FROM dbo.chat_message WHERE session_id = :sid "
            "AND role = 'assistant' AND truncated = 1", sid=run["session_id"])) == 1
    finally:
        _drop_task(task_id)


# ---------------------------------------------------------------------------
# 5. 全局串行（D6-5①；3 任务并发区间不重叠、会话无交叉）
# ---------------------------------------------------------------------------

def test_three_tasks_run_serially_without_overlap(mock_gateway, taskmgr_token):
    """3 任务同时 execute_task → 全局串行锁排队：LLM 调用区间互不重叠、
    3 个会话互不交叉（A3⑤ 串行断言）。"""
    mock_gateway.behavior = ("sleep", "串行回复", 0.3)
    owner = _user_id("test.taskmgr")
    task_ids = [_make_task(owner, name=f"测试串行{idx}") for idx in range(3)]

    async def run_all():
        return await asyncio.gather(
            *(task_executor.execute_task(tid, "schedule") for tid in task_ids)
        )

    try:
        results = asyncio.run(run_all())
        assert all(r["status"] == "success" for r in results)
        intervals = sorted(mock_gateway.intervals)
        assert len(intervals) == 3
        for (_, end), (next_start, _) in zip(intervals, intervals[1:]):
            assert next_start >= end - 1e-6                      # 区间不重叠=串行
        session_ids = {
            _latest_run(tid)["session_id"] for tid in task_ids
        }
        assert len(session_ids) == 3                             # 会话无交叉
    finally:
        for tid in task_ids:
            _drop_task(tid)


# ---------------------------------------------------------------------------
# 6. 40903 双闸防重（D6-7②）
# ---------------------------------------------------------------------------

def test_duplicate_run_conflict_40903(client, mock_gateway, taskmgr_headers):
    """running 集合闸：执行中重复 POST /run → 40903；终态后落库 success。"""
    mock_gateway.behavior = ("sleep", "慢回复", 1.5)
    owner = _user_id("test.taskmgr")
    task_id = _make_task(owner, name="测试防重任务")
    try:
        # 第一次运行（begin_manual_run 后立即返回 running；执行 fire-and-forget
        # 在 TestClient portal 循环上推进）
        resp = client.post(f"{TASKS_URL}/{task_id}/run", headers=taskmgr_headers)
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["status"] == "running"
        # 执行中重复触发 → 40903（running 集合闸）
        resp2 = client.post(f"{TASKS_URL}/{task_id}/run", headers=taskmgr_headers)
        assert resp2.status_code == 409 and resp2.json()["code"] == 40903
        assert resp2.json()["message"] == "任务正在执行中，请稍候"
        # 等待终态（portal 循环上的后台执行完结）
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if _latest_run(task_id)["status"] != "running":
                break
            time.sleep(0.2)
        run = _latest_run(task_id)
        assert run["status"] == "success"
        assert run["trigger"] == "manual"
    finally:
        _drop_task(task_id)


def test_db_running_row_guard_40903(taskmgr_token):
    """DB running 行闸（双闸之二）：进程内集合清空后，库内 running 行仍挡住 40903。"""
    owner = _user_id("test.taskmgr")
    task_id = _make_task(owner, name="测试DB闸")
    db = SessionLocal()
    try:
        db.execute(
            text("INSERT INTO dbo.task_run (tenant_id, job_task_id, status, [trigger], started_at) "
                 "VALUES (1, :tid, N'running', N'manual', SYSUTCDATETIME())"),
            {"tid": task_id},
        )
        db.commit()
    finally:
        db.close()
    fake_user = CurrentUser(
        id=owner, username="test.taskmgr", name="测试任务管理", tenant_id=1,
        status="active", must_change_pwd=False, token_version=0,
        roles=["r_testtaskmgr"], role_names=["测试-任务管理"],
        permissions={"task:manage"}, jti="test",
    )
    db = SessionLocal()
    try:
        with pytest.raises(BizError) as exc_info:
            task_service.begin_manual_run(db, fake_user, task_id, "127.0.0.1")
        assert exc_info.value.code == 40903
    finally:
        db.close()
        _drop_task(task_id)


# ---------------------------------------------------------------------------
# 7. 智能体下线（D6-6：40304 → error '智能体已下线'，不产生会话）
# ---------------------------------------------------------------------------

def test_agent_offline_marks_error_without_session(mock_gateway, taskmgr_token):
    """agent 下线 → prepare_chat 40304 → task_run error '智能体已下线'，session_id=NULL。"""
    owner = _user_id("test.taskmgr")
    # general-agent 无 published entry 时同 40304 口径；用不存在 code 等价（不暴露存在性）
    task_id = _make_task(owner, name="测试下线任务", agent_code="offline-agent-x")
    try:
        result = asyncio.run(task_executor.execute_task(task_id, "schedule"))
        assert result["status"] == "error"
        run = _latest_run(task_id)
        assert run["error_summary"] == "智能体已下线"
        assert run["session_id"] is None
        assert mock_gateway.tools_seen == []                          # 未触达 LLM
    finally:
        _drop_task(task_id)


# ---------------------------------------------------------------------------
# 8. 变量替换纯函数（P1 R6-12）
# ---------------------------------------------------------------------------

def test_substitute_variables_pure():
    """{{today}}/{{yesterday}}/{{now}} 本地口径替换；未知变量原样保留。"""
    fixed = datetime(2026, 9, 5, 14, 30)
    out = task_executor.substitute_variables("今天{{today}} 昨天{{ yesterday }} 现在{{now}}", fixed)
    assert out == "今天2026-09-05 昨天2026-09-04 现在2026-09-05 14:30"
    assert task_executor.substitute_variables("{{tomorrow}}", fixed) == "{{tomorrow}}"
