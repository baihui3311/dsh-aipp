"""对话权限档位测试（2.1.48 / 051，Codex 三档权限对照）。

覆盖：
- ChatSendIn 档位字段：三合法值 + None 通过，越界值 ValidationError
- command_policy.decide(mode=)：full 提升 prompt/allow→allow；forbidden 不让步；
  auto/readonly 零漂移（种子基线 + 显式规则双面）
- _asm_permission_mode_tools 装配步：readonly 剔 web_search；full 临时开六组写
  工具闸 + 管理面四工具不覆盖；幂等不重复补发；web_search 补开需权限点；
  ASSEMBLY_PIPELINE 居步 11 后（full 补发不被剔除）
- 对话端到端（SSE）：permission_mode 落 chat_session.permission_mode + 审计
  chat.mode 单条 + SessionOut 回显 + meta_json 每轮留痕 + 续聊继承不重审计 +
  auto 缺省零列零审计 + 越界档位拒绝

造数口径：测试智能体 test.perm-mode-agent（published + app_entry）；发起人=demo
（agent:chat 既有）；规则行沿用 test_command_chat 的 _add_rule/_del_rules 助手
（manual 源、模块水位清理，种子行零触碰）。
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import text

from app.core.database import SessionLocal
from app.services import command_policy, llm_gateway, web_search_service
from app.schemas.chat import ChatSendIn

from .test_command_chat import DEMO_SCENE, _add_rule, _del_rules
from .tool_helpers import ToolGateway, post_sse, scalar

AGENT_CODE = "test.perm-mode-agent"


def _exec(sql: str, **params) -> None:
    db = SessionLocal()
    try:
        db.execute(text(sql), params)
        db.commit()
    finally:
        db.close()


def _scalar(sql: str, **params):
    return scalar(sql, **params)


@pytest.fixture(scope="module", autouse=True)
def perm_mode_env():
    """测试智能体造数 + 规则水位清理（approved/manual 全清防残留污染判定矩阵）。"""
    mark_audit = int(scalar("SELECT ISNULL(MAX(id), 0) FROM dbo.audit_log"))
    _exec("DELETE FROM dbo.command_policy_rule WHERE source IN (N'approved', N'manual')")
    _exec("DELETE FROM dbo.agent WHERE code = :c", c=AGENT_CODE)
    _exec(
        "INSERT INTO dbo.agent (code, name, system_prompt, status, version) "
        "VALUES (:c, N'档位测试智能体', N'你是助手。', N'published', 1)",
        c=AGENT_CODE,
    )
    category_id = int(_scalar("SELECT MIN(id) FROM dbo.app_category"))
    _exec(
        "INSERT INTO dbo.app_entry (category_id, agent_code, publish_status, visibility_json) "
        "VALUES (:cid, :c, N'published', N'{\"mode\":\"all\"}')",
        cid=category_id, c=AGENT_CODE,
    )
    yield
    _exec("DELETE FROM dbo.chat_message WHERE session_id IN "
          "(SELECT id FROM dbo.chat_session WHERE agent_code = :c)", c=AGENT_CODE)
    _exec("DELETE FROM dbo.chat_session WHERE agent_code = :c", c=AGENT_CODE)
    _exec("DELETE FROM dbo.app_entry WHERE agent_code = :c", c=AGENT_CODE)
    _exec("DELETE FROM dbo.agent WHERE code = :c", c=AGENT_CODE)
    _exec("DELETE FROM dbo.audit_log WHERE id > :m AND action = N'chat.mode'", m=mark_audit)
    _exec("DELETE FROM dbo.command_policy_rule WHERE source IN (N'approved', N'manual')")


@pytest.fixture
def mock_gateway(monkeypatch) -> ToolGateway:
    fake = ToolGateway()
    monkeypatch.setattr(llm_gateway, "stream_chat_completion", fake.call)
    return fake


# ---------------------------------------------------------------------------
# 入参 schema
# ---------------------------------------------------------------------------


class TestSchema:
    def test_valid_modes(self):
        for mode in (None, "readonly", "auto", "full"):
            assert ChatSendIn(agent_code="a", input="hi", permission_mode=mode) is not None

    def test_invalid_mode_rejected(self):
        with pytest.raises(ValidationError):
            ChatSendIn(agent_code="a", input="hi", permission_mode="owner")


# ---------------------------------------------------------------------------
# command_policy.decide(mode=) 联动
# ---------------------------------------------------------------------------


class TestCommandPolicyMode:
    def test_full_promotes_prompt_seed_to_allow(self):
        db = SessionLocal()
        rids: list = []
        try:
            preview = {"action": "INSERT", "table": "demo_write_target", "rows": []}
            # 种子基线 prompt：auto/readonly 零漂移；full 提升 allow
            assert command_policy.decide(
                db, scene_code=DEMO_SCENE, preview=preview, session_id=999999) == "prompt"
            assert command_policy.decide(
                db, scene_code=DEMO_SCENE, preview=preview, session_id=999999,
                mode="auto") == "prompt"
            assert command_policy.decide(
                db, scene_code=DEMO_SCENE, preview=preview, session_id=999999,
                mode="readonly") == "prompt"
            assert command_policy.decide(
                db, scene_code=DEMO_SCENE, preview=preview, session_id=999999,
                mode="full") == "allow"
            # 显式 allow + full → 仍 allow
            rids.append(_add_rule("global", "allow"))
            assert command_policy.decide(
                db, scene_code=DEMO_SCENE, preview=preview, session_id=999999,
                mode="full") == "allow"
        finally:
            _del_rules(rids)
            db.close()

    def test_full_never_overrides_forbidden(self):
        db = SessionLocal()
        rids: list = []
        try:
            preview = {"action": "INSERT", "table": "demo_write_target", "rows": []}
            rids.append(_add_rule("global", "forbidden"))
            assert command_policy.decide(
                db, scene_code=DEMO_SCENE, preview=preview, session_id=999999,
                mode="full") == "forbidden"
            assert command_policy.decide(
                db, scene_code=DEMO_SCENE, preview=preview, session_id=999999,
                mode="auto") == "forbidden"
        finally:
            _del_rules(rids)
            db.close()


# ---------------------------------------------------------------------------
# 装配步 _asm_permission_mode_tools
# ---------------------------------------------------------------------------


def _mk_ctx(mode: str, *, tools=None, permissions=(), **flags):
    from app.services import chat_service
    db = SessionLocal()
    ctx = chat_service._AssemblyCtx(
        db=db,
        user=SimpleNamespace(id=1, permissions=set(permissions)),
        agent=SimpleNamespace(code="a"),
        session=SimpleNamespace(id=1),
        agent_code="a",
        permissions=set(permissions),
        perm_granted=True,
        entry_id=0,
        expert=None,
        resolved_skills=[],
        input_text="hi",
        attachments=[],
        permission_mode=mode,
        tools=tools,
        **flags,
    )
    return ctx, db


def _tool_names(ctx) -> set:
    return {t.get("function", {}).get("name") for t in (ctx.tools or [])}


class TestAssemblyModeStep:
    def test_pipeline_order_after_readonly_guard(self):
        from app.services import chat_service
        steps = chat_service.ASSEMBLY_PIPELINE
        assert steps.index(chat_service._asm_permission_mode_tools) \
            == steps.index(chat_service._asm_readonly_guard) + 1

    def test_readonly_strips_web_search(self):
        from app.services import chat_service, tool_service
        ctx, db = _mk_ctx(
            "readonly",
            tools=[tool_service.build_web_search_tool_schema()],
            web_search_on=True,
        )
        try:
            chat_service._asm_permission_mode_tools(ctx)
            assert ctx.tools is None
            assert ctx.web_search_on is False
        finally:
            db.close()

    def test_full_opens_six_groups_not_management_plane(self, monkeypatch):
        from app.services import chat_service, tool_service
        monkeypatch.setattr(
            web_search_service, "provider_available", lambda db: True)
        ctx, db = _mk_ctx("full", permissions={"chat:web-search"})
        try:
            chat_service._asm_permission_mode_tools(ctx)
            names = _tool_names(ctx)
            assert ctx.report_tool_on and ctx.kb_doc_tool_on and ctx.user_pref_tool_on
            assert ctx.memory_tool_on and ctx.skill_tool_on and ctx.alert_tool_on
            # 管理面四工具不覆盖（RBAC 硬约束，档位不得架空）
            assert not ctx.skill_install_tool_on
            assert not ctx.data_api_tool_on
            assert not ctx.mcp_conn_tool_on
            assert not ctx.data_scope_tool_on
            assert ctx.command_scene is None
            # 写工具 schema 已补发 + web_search 补开
            for name in ("save_report", "save_kb_doc", "save_user_pref", "save_memory",
                         "recall_memory", "save_skill", "save_alert", "web_search"):
                assert name in names, name
            # 指导段追加（C12/C13 同性质）
            assert "交付" in ctx.system_prompt or "报告" in ctx.system_prompt
            assert "预警" in ctx.system_prompt
        finally:
            db.close()

    def test_full_idempotent_no_duplicate(self, monkeypatch):
        from app.services import chat_service
        monkeypatch.setattr(
            web_search_service, "provider_available", lambda db: True)
        ctx, db = _mk_ctx("full", permissions={"chat:web-search"})
        try:
            chat_service._asm_permission_mode_tools(ctx)
            first = _tool_names(ctx)
            chat_service._asm_permission_mode_tools(ctx)
            assert _tool_names(ctx) == first
            assert len(ctx.tools) == len(first)
        finally:
            db.close()

    def test_full_web_search_requires_perm(self, monkeypatch):
        from app.services import chat_service
        monkeypatch.setattr(
            web_search_service, "provider_available", lambda db: True)
        ctx, db = _mk_ctx("full", permissions=set())
        try:
            chat_service._asm_permission_mode_tools(ctx)
            assert ctx.web_search_on is False
            assert "web_search" not in _tool_names(ctx)
        finally:
            db.close()

    def test_auto_noop(self):
        from app.services import chat_service, tool_service
        web = tool_service.build_web_search_tool_schema()
        ctx, db = _mk_ctx("auto", tools=[dict(web)], web_search_on=True)
        try:
            chat_service._asm_permission_mode_tools(ctx)
            assert _tool_names(ctx) == {"web_search"}
            assert ctx.web_search_on is True
            assert not ctx.report_tool_on
            assert ctx.system_prompt == ""
        finally:
            db.close()


# ---------------------------------------------------------------------------
# 对话端到端（SSE）：落库 / 审计 / 回显 / 继承
# ---------------------------------------------------------------------------


def _send(client, headers, payload: dict, gateway: ToolGateway):
    gateway.set([{"type": "text", "text": "好的"}])
    status, events, raw = post_sse(client, headers, payload)
    assert status == 200, raw
    dones = [e for e in events if e["event"] == "done"]
    assert len(dones) == 1, f"done 事件缺失：{events}"
    return dones[0]["data"]["session_id"], events


def _session_mode(session_id: int):
    return _scalar(
        "SELECT permission_mode FROM dbo.chat_session WHERE id = :i", i=session_id)


def _chat_mode_audits(session_id: int) -> list:
    db = SessionLocal()
    try:
        return [tuple(r) for r in db.execute(
            text("SELECT action, detail_json FROM dbo.audit_log "
                 "WHERE action = N'chat.mode' AND target = :t ORDER BY id"),
            {"t": f"session:{session_id}"}).all()]
    finally:
        db.close()


class TestChatModeEndToEnd:
    def test_readonly_persists_audits_and_echoes(
            self, client, demo_headers, mock_gateway):
        sid, _ = _send(client, demo_headers, {
            "agent_code": AGENT_CODE, "input": "只读档你好",
            "permission_mode": "readonly"}, mock_gateway)
        assert _session_mode(sid) == "readonly"
        audits = _chat_mode_audits(sid)
        assert len(audits) == 1
        detail = json.loads(audits[0][1] or "{}")
        assert detail.get("mode") == "readonly"
        resp = client.get(f"/api/v1/chat/sessions/{sid}", headers=demo_headers)
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["permission_mode"] == "readonly"
        # 每轮 meta_json 留痕
        meta = _scalar(
            "SELECT TOP 1 meta_json FROM dbo.chat_message "
            "WHERE session_id = :i AND role = N'assistant' ORDER BY id DESC", i=sid)
        assert meta is not None and "permission_mode" in (meta or "")

    def test_full_persists_and_echoes(self, client, demo_headers, mock_gateway):
        sid, _ = _send(client, demo_headers, {
            "agent_code": AGENT_CODE, "input": "完全控制档你好",
            "permission_mode": "full"}, mock_gateway)
        assert _session_mode(sid) == "full"
        assert len(_chat_mode_audits(sid)) == 1
        resp = client.get(f"/api/v1/chat/sessions/{sid}", headers=demo_headers)
        assert resp.json()["data"]["permission_mode"] == "full"

    def test_auto_default_no_column_no_audit(self, client, demo_headers, mock_gateway):
        sid, _ = _send(client, demo_headers, {
            "agent_code": AGENT_CODE, "input": "标准档你好"}, mock_gateway)
        assert _session_mode(sid) is None
        assert _chat_mode_audits(sid) == []

    def test_continuation_inherits_without_reaudit(
            self, client, demo_headers, mock_gateway):
        sid, _ = _send(client, demo_headers, {
            "agent_code": AGENT_CODE, "input": "首轮",
            "permission_mode": "readonly"}, mock_gateway)
        assert len(_chat_mode_audits(sid)) == 1
        # 续聊不传档位（服务端忽略入参）：继承 readonly，审计不重复
        _send(client, demo_headers, {
            "session_id": sid, "input": "续聊一轮",
            "permission_mode": "full"}, mock_gateway)
        assert _session_mode(sid) == "readonly"
        assert len(_chat_mode_audits(sid)) == 1

    def test_invalid_mode_rejected(self, client, demo_headers, mock_gateway):
        mock_gateway.set([{"type": "text", "text": "不应到达"}])
        status, _events, raw = post_sse(client, demo_headers, {
            "agent_code": AGENT_CODE, "input": "越界档位",
            "permission_mode": "owner"})
        assert status == 400, raw
