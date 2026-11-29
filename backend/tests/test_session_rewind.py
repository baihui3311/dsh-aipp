"""2026-09-11：轮级撤回 rewind + 会话导出 + 摘要 prompt 可选用例（ADK rewind 对照 / 024 chat_message.hidden）。

覆盖：
- rewind_session：目标及其后行墓碑 hidden=1（非 user 目标 400、已撤回段再撤 400）、
  摘要边界覆盖全量回退、消息物理保留
- 回放/装配同口径：list_messages 只见未撤回行；续聊新消息 seq=max+1 hidden=0
  天然可见且历史不含被撤回内容
- export_session：元信息+可见消息全量、撤回段不导出、密钥出站脱敏（sk-***）
- REST：PUT rewind 200/400、GET export JSON 附件
- 摘要 prompt 热读：sys_config chat_compaction_prompt 改值即时生效（reset_cache 口径）
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import text

from app.core.database import SessionLocal
from app.core.deps import CurrentUser
from app.services import session_service, sys_config_service, llm_gateway
from tests.tool_helpers import ToolGateway, post_sse, scalar


@pytest.fixture
def tool_gateway(monkeypatch) -> ToolGateway:
    gateway = ToolGateway()
    monkeypatch.setattr(llm_gateway, "stream_chat_completion", gateway.call)
    return gateway


def _exec_user() -> CurrentUser:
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
        permissions={"datasource:read"}, jti="test",
        web_search_enabled=True,
    )


@pytest.fixture
def rew_session():
    """四消息会话夹具：seq1 user / seq2 assistant / seq3 user / seq4 assistant。用后删行。"""
    from app.core.database import utcnow
    from app.models.chat import ChatMessage, ChatSession

    uid = _exec_user().id
    db = SessionLocal()
    try:
        session = ChatSession(
            user_id=uid, agent_code="general-agent", title="撤回测试会话", status="active",
        )
        db.add(session)
        db.flush()
        for seq, role, content in (
            (1, "user", "第一问"),
            (2, "assistant", "第一答 sk-abcdefghijklmnop1234"),
            (3, "user", "第二问"),
            (4, "assistant", "第二答"),
        ):
            db.add(ChatMessage(
                session_id=session.id, seq=seq, role=role, msg_type="text",
                content_json=json.dumps({"text": content}, ensure_ascii=False),
            ))
        db.commit()
        session_id = int(session.id)
    finally:
        db.close()
    yield session_id
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM dbo.chat_message WHERE session_id = :s"), {"s": session_id})
        db.execute(text("DELETE FROM dbo.chat_session WHERE id = :s"), {"s": session_id})
        db.commit()
    finally:
        db.close()


class TestRewindService:
    def test_rewind_sets_cutoff_and_hides(self, rew_session):
        user = _exec_user()
        db = SessionLocal()
        try:
            out = session_service.rewind_session(db, user, rew_session, 3, ip="test")
            assert out["id"] == rew_session
            flags = db.execute(text(
                "SELECT seq, hidden FROM dbo.chat_message WHERE session_id = :s "
                "ORDER BY seq"), {"s": rew_session}).all()
            assert [(int(seq), int(hid)) for seq, hid in flags] == [
                (1, 0), (2, 0), (3, 1), (4, 1)]
            page = session_service.list_messages(db, user, rew_session, None, 50)
            assert [m["seq"] for m in page["items"]] == [1, 2]
            assert page["has_more"] is False
        finally:
            db.close()

    def test_rewind_non_user_target_400(self, rew_session):
        user = _exec_user()
        db = SessionLocal()
        try:
            from app.core.errors import BizError
            with pytest.raises(BizError) as ei:
                session_service.rewind_session(db, user, rew_session, 2, ip="test")
            assert ei.value.http_status == 400
        finally:
            db.close()

    def test_rewind_hidden_range_400(self, rew_session):
        user = _exec_user()
        db = SessionLocal()
        try:
            session_service.rewind_session(db, user, rew_session, 3, ip="test")
            from app.core.errors import BizError
            with pytest.raises(BizError):
                session_service.rewind_session(db, user, rew_session, 3, ip="test")
            with pytest.raises(BizError):
                session_service.rewind_session(db, user, rew_session, 4, ip="test")
        finally:
            db.close()

    def test_rewind_rolls_back_summary(self, rew_session):
        db = SessionLocal()
        try:
            db.execute(text(
                "UPDATE dbo.chat_session SET summary = N'旧摘要', summary_seq = 4 "
                "WHERE id = :s"), {"s": rew_session})
            db.commit()
        finally:
            db.close()
        user = _exec_user()
        db = SessionLocal()
        try:
            session_service.rewind_session(db, user, rew_session, 3, ip="test")
            summary, summary_seq = db.execute(text(
                "SELECT summary, summary_seq FROM dbo.chat_session WHERE id = :s"),
                {"s": rew_session}).first()
            assert summary is None and summary_seq is None
        finally:
            db.close()

    def test_messages_physically_kept_and_new_turn_visible(self, client, admin_headers,
                                                           tool_gateway, rew_session):
        session_service.rewind_session(_own_db(), _exec_user(), rew_session, 3, ip="test")
        tool_gateway.set([{"type": "text", "text": "好的。", "t_in": 5, "t_out": 2}])
        status, events, _ = post_sse(
            client, admin_headers, {"session_id": rew_session, "input": "第三问"}
        )
        assert status == 200
        # 历史装配不含被撤回内容（cutoff 同口径）
        streamed = json.dumps(
            [c["messages"] for c in tool_gateway.calls], ensure_ascii=False)
        assert "第二问" not in streamed
        assert "第一问" in streamed
        # 物理保留：4 行旧消息 + 1 行新 user + 1 行新 assistant
        count = scalar(
            "SELECT COUNT(*) FROM dbo.chat_message WHERE session_id = :s", s=rew_session)
        assert int(count) == 6
        # 新消息 seq=max+1（5/6）在边界右侧可见
        db = SessionLocal()
        try:
            page = session_service.list_messages(db, _exec_user(), rew_session, None, 50)
            assert [m["seq"] for m in page["items"]] == [1, 2, 5, 6]
        finally:
            db.close()


def _own_db():
    return SessionLocal()


class TestExportService:
    def test_export_visible_only_and_redacted(self, rew_session):
        session_service.rewind_session(_own_db(), _exec_user(), rew_session, 3, ip="test")
        db = SessionLocal()
        try:
            payload = session_service.export_session(db, _exec_user(), rew_session)
        finally:
            db.close()
        assert payload["session"]["id"] == rew_session
        assert payload["session"]["title"] == "撤回测试会话"
        texts = [m["content"]["text"] for m in payload["messages"]]
        assert texts == ["第一问", "第一答 sk-***"]
        assert "第二问" not in json.dumps(payload, ensure_ascii=False)

    def test_export_full_without_rewind(self, rew_session):
        db = SessionLocal()
        try:
            payload = session_service.export_session(db, _exec_user(), rew_session)
        finally:
            db.close()
        assert len(payload["messages"]) == 4


class TestRewindApi:
    def test_put_rewind_then_list(self, client, admin_headers, rew_session):
        resp = client.put(f"/api/v1/chat/sessions/{rew_session}/rewind",
                          json={"before_seq": 3}, headers=admin_headers)
        assert resp.status_code == 200
        resp = client.get(f"/api/v1/chat/sessions/{rew_session}/messages",
                          headers=admin_headers)
        assert resp.status_code == 200
        seqs = [m["seq"] for m in resp.json()["data"]["items"]]
        assert seqs == [1, 2]

    def test_put_rewind_bad_target_400(self, client, admin_headers, rew_session):
        resp = client.put(f"/api/v1/chat/sessions/{rew_session}/rewind",
                          json={"before_seq": 2}, headers=admin_headers)
        assert resp.status_code == 400
        resp = client.put(f"/api/v1/chat/sessions/{rew_session}/rewind",
                          json={"before_seq": 0}, headers=admin_headers)
        assert resp.status_code == 400

    def test_get_export_json(self, client, admin_headers, rew_session):
        resp = client.get(f"/api/v1/chat/sessions/{rew_session}/export",
                          headers=admin_headers)
        assert resp.status_code == 200
        assert "attachment" in resp.headers["content-disposition"]
        payload = json.loads(resp.content.decode("utf-8"))
        assert payload["session"]["id"] == rew_session
        assert len(payload["messages"]) == 4


class TestCompactionPromptConfig:
    def test_hot_read_from_sys_config(self):
        from app.services.chat_service import _COMPACTION_SYSTEM_PROMPT, _compaction_system_prompt
        db = SessionLocal()
        try:
            orig = db.execute(text(
                "SELECT cfg_value FROM dbo.sys_config WHERE cfg_key = N'chat_compaction_prompt'"
            )).scalar()
            db.execute(text(
                "UPDATE dbo.sys_config SET cfg_value = N'测试摘要提示词' "
                "WHERE cfg_key = N'chat_compaction_prompt'"))
            db.commit()
            try:
                sys_config_service.reset_cache()
                assert _compaction_system_prompt() == "测试摘要提示词"
            finally:
                db.execute(text(
                    "UPDATE dbo.sys_config SET cfg_value = :v "
                    "WHERE cfg_key = N'chat_compaction_prompt'"), {"v": orig})
                db.commit()
                sys_config_service.reset_cache()
            # 种子=CRLF 落库、读取侧归一 LF，与代码缺省等值
            assert _compaction_system_prompt() == _COMPACTION_SYSTEM_PROMPT
        finally:
            db.close()
