"""save_task 对话创建定时任务工具测试（2.1.76 / 060 DDL，dsh 对照 P1 能力延伸）。

覆盖面：
- describe_call 形状校验（name/input_text 必填、schedule_type 域内、schedule 必须对象、
  app_entry_id 整数）；
- execute 双闸（agent.task_write_enabled 单点 ∧ 用户 task:manage）各自 40301 专属文案；
- 成功链：建 job_task（enabled+next_run_at 回写）+ 审计 task.create / task.create_chat；
- 条目解析：当前智能体未发布应用 → 40001 回填候选清单；
- 装配闸 _asm_task_tool 下发/不下发；readonly guard 剔除写副作用工具；
  full 档不得架空 agent 闸（管理面写工具口径）。
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.core.database import SessionLocal
from app.core.deps import CurrentUser
from app.services import chat_service, task_service, tool_service
from app.services.llm_gateway import ToolCall

_TASK_NAME = "测试-save_task 每周一周报"
_ARGS = {
    "name": _TASK_NAME,
    "schedule_type": "weekly",
    "schedule": {"time": "09:00", "weekday": 1},
    "input_text": "生成上周系统使用周报并出报告卡（{{today}}）",
}


def _admin_user(with_perm: bool = True) -> CurrentUser:
    db = SessionLocal()
    try:
        uid = int(db.execute(
            text("SELECT id FROM dbo.sys_user WHERE username = N'admin'")
        ).scalar())
    finally:
        db.close()
    return CurrentUser(
        id=uid, username="admin", name="管理员", tenant_id=1,
        status="active", must_change_pwd=False, token_version=0,
        roles=["r_admin"], role_names=["系统管理员"],
        permissions={"task:manage"} if with_perm else set(),
        jti="test", web_search_enabled=False,
    )


def _published_entry():
    """取一个已发布企业应用条目（entry + 其 agent_code）。"""
    db = SessionLocal()
    try:
        row = db.execute(text(
            "SELECT TOP 1 e.id, e.agent_code FROM dbo.app_entry e "
            "JOIN dbo.agent a ON a.code = e.agent_code "
            "WHERE e.publish_status = 'published' AND a.status = 'published' "
            "ORDER BY e.id DESC"
        )).first()
    finally:
        db.close()
    return (int(row[0]), row[1]) if row else (None, None)


def _cleanup() -> None:
    db = SessionLocal()
    try:
        db.execute(text(
            "DELETE FROM dbo.audit_log WHERE target LIKE 'task:%' AND action IN "
            "(N'task.create', N'task.create_chat') AND detail_json LIKE :n"),
            {"n": f"%{_TASK_NAME}%"})
        db.execute(text("DELETE FROM dbo.task_run WHERE job_task_id IN "
                        "(SELECT id FROM dbo.job_task WHERE name = :n)"), {"n": _TASK_NAME})
        db.execute(text("DELETE FROM dbo.apscheduler_jobs WHERE id IN "
                        "(SELECT 'task:' + CAST(id AS NVARCHAR(20)) FROM dbo.job_task WHERE name = :n)"),
                   {"n": _TASK_NAME})
        db.execute(text("DELETE FROM dbo.job_task WHERE name = :n"), {"n": _TASK_NAME})
        db.commit()
    finally:
        db.close()


@pytest.fixture
def task_rows():
    _cleanup()
    yield
    _cleanup()


def _describe(args: dict):
    db = SessionLocal()
    try:
        return db, tool_service.describe_call(
            db, ToolCall(id="call_t", name=tool_service.TASK_TOOL_NAME,
                         arguments_raw=json.dumps(args, ensure_ascii=False))
        )
    except BaseException:
        db.close()
        raise


# ---------------------------------------------------------------------------
# 1. describe_call 形状校验
# ---------------------------------------------------------------------------

class TestDescribeShape:
    def test_valid_args_normalized(self):
        db, preview = _describe(_ARGS)
        try:
            assert preview.pre_error is None
            assert preview.args["schedule_type"] == "weekly"
            assert preview.args["schedule"] == {"time": "09:00", "weekday": 1}
            assert preview.args["app_entry_id"] is None
            assert _TASK_NAME in preview.display
        finally:
            db.close()

    @pytest.mark.parametrize("drop,keyword", [
        ("name", "name 必填"),
        ("input_text", "input_text 必填"),
    ])
    def test_required_fields(self, drop, keyword):
        args = dict(_ARGS)
        args.pop(drop)
        db, preview = _describe(args)
        try:
            assert preview.pre_error is not None and keyword in preview.pre_error["message"]
        finally:
            db.close()

    def test_bad_schedule_type(self):
        db, preview = _describe({**_ARGS, "schedule_type": "monthly"})
        try:
            assert preview.pre_error is not None and "interval_hours" in preview.pre_error["message"]
        finally:
            db.close()

    def test_schedule_must_be_object(self):
        db, preview = _describe({**_ARGS, "schedule": "09:00"})
        try:
            assert preview.pre_error is not None and "schedule 必须是对象" in preview.pre_error["message"]
        finally:
            db.close()

    def test_entry_id_must_be_int(self):
        db, preview = _describe({**_ARGS, "app_entry_id": "abc"})
        try:
            assert preview.pre_error is not None and "app_entry_id" in preview.pre_error["message"]
        finally:
            db.close()


# ---------------------------------------------------------------------------
# 2. execute 双闸与成功链
# ---------------------------------------------------------------------------

def _execute(user, enabled_flag, args=None):
    entry_id, _agent = _published_entry()
    payload = dict(_ARGS, app_entry_id=entry_id) if args is None else args
    db = SessionLocal()
    try:
        _db2, preview = _describe(payload)
        return asyncio.run(tool_service.execute(
            db, user, session_id=0, preview=preview,
            agent_code="general-agent", task_tool_enabled=enabled_flag,
        ))
    finally:
        db.close()
        _db2.close()


class TestExecuteGate:
    def test_agent_gate_closed_denied(self):
        outcome = _execute(_admin_user(), False)
        assert outcome.status == "error"
        assert "task_write_enabled" in ((outcome.error or {}).get("message", "")) or "未开通" in ((outcome.error or {}).get("message", ""))

    def test_permission_gate_denied(self):
        outcome = _execute(_admin_user(with_perm=False), True)
        assert outcome.status == "error"
        assert "task:manage" in ((outcome.error or {}).get("message", ""))


class TestExecuteSuccess:
    def test_creates_task_with_next_run(self, task_rows):
        outcome = _execute(_admin_user(), True)
        assert outcome.status == "ok", (outcome.error or {}).get("message")
        payload = json.loads(outcome.content_for_llm)
        assert payload["status"] == "ok" and payload["task_id"] > 0
        assert payload["schedule_type"] == "weekly"
        assert payload["next_run_at"], "调度器同步后应回写下次执行时间"
        assert "任务运行记录" in payload["note"]
        db = SessionLocal()
        try:
            row = db.execute(text(
                "SELECT enabled, task_kind, schedule_type, owner_user_id FROM dbo.job_task WHERE name = :n"
            ), {"n": _TASK_NAME}).first()
            assert (row[0], row[1], row[2]) == (True, "chat", "weekly")
            actions = {r[0] for r in db.execute(text(
                "SELECT DISTINCT action FROM dbo.audit_log WHERE action IN "
                "(N'task.create', N'task.create_chat') AND detail_json LIKE :n"
            ), {"n": f"%{_TASK_NAME}%"}).all()}
            assert {"task.create", "task.create_chat"} <= actions, "来源会话须留痕"
        finally:
            db.close()

    def test_unpublished_agent_returns_candidates(self, task_rows):
        user = _admin_user()
        db = SessionLocal()
        try:
            _db2, preview = _describe(dict(_ARGS, app_entry_id=None))
            outcome = asyncio.run(tool_service.execute(
                db, user, session_id=0, preview=preview,
                agent_code="no-such-agent-code-zzz", task_tool_enabled=True,
            ))
            _db2.close()
        finally:
            db.close()
        assert outcome.status == "error"
        assert "尚未发布" in ((outcome.error or {}).get("message", "")) or "候选" in ((outcome.error or {}).get("message", ""))


# ---------------------------------------------------------------------------
# 3. 装配闸与 readonly
# ---------------------------------------------------------------------------

class TestAssembly:
    def _ctx(self, agent_flag: bool, perms):
        return SimpleNamespace(
            agent=SimpleNamespace(task_write_enabled=agent_flag),
            tools=[], system_prompt="SP", permissions=set(perms),
            task_tool_on=False,
        )

    def test_gates_open(self):
        ctx = self._ctx(True, {"task:manage"})
        chat_service._asm_task_tool(ctx)
        assert ctx.task_tool_on is True
        names = [t["function"]["name"] for t in ctx.tools]
        assert tool_service.TASK_TOOL_NAME in names
        assert "定时任务创建" in ctx.system_prompt

    def test_agent_flag_off(self):
        ctx = self._ctx(False, {"task:manage"})
        chat_service._asm_task_tool(ctx)
        assert ctx.task_tool_on is False and ctx.tools == []

    def test_permission_missing(self):
        ctx = self._ctx(True, {"agent:chat"})
        chat_service._asm_task_tool(ctx)
        assert ctx.task_tool_on is False and ctx.tools == []

    def test_readonly_guard_strips(self):
        tools = [{"function": {"name": tool_service.TASK_TOOL_NAME}},
                 {"function": {"name": "query_view"}}]
        kept, scene = chat_service._apply_readonly_guard(tools, None)
        assert [t["function"]["name"] for t in kept] == ["query_view"]

    def test_full_mode_does_not_override_agent_gate(self):
        """full 档不得架空 agent 闸：save_task 属管理面写工具（同 install_skill 四例
        口径），仅 agent.task_write_enabled ∧ task:manage 才下发。"""
        ctx = SimpleNamespace(
            permission_mode="full", tools=[], system_prompt="SP",
            permissions={"task:manage"}, db=None, user=None, session=None,
            report_tool_on=True, kb_doc_tool_on=True, user_pref_tool_on=True,
            memory_tool_on=True, skill_tool_on=True, alert_tool_on=True,
            write_local_file_tool_on=True, web_search_on=True, task_tool_on=False,
        )
        chat_service._asm_permission_mode_tools(ctx)
        assert ctx.task_tool_on is False and ctx.tools == []


# ---------------------------------------------------------------------------
# 4. 契约：schema 声明的调度枚举与执行层常量一致（提示词契约测试口径）
# ---------------------------------------------------------------------------

def test_schema_schedule_enum_matches_validator():
    from app.schemas.task import validate_schedule
    schema = tool_service.build_task_tool_schema()
    enum = schema["function"]["parameters"]["properties"]["schedule_type"]["enum"]
    assert set(enum) == {"interval_hours", "daily", "weekly"}
    for t, sj in (("interval_hours", {"hours": 6}), ("daily", {"time": "08:00"}),
                  ("weekly", {"time": "08:00", "weekday": 3})):
        assert validate_schedule(t, dict(sj)) == sj
    with pytest.raises(Exception):
        validate_schedule("monthly", {})
