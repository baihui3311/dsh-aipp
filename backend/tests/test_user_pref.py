"""2026-09-11：用户偏好 + 会话背景种子用例（ADK 对照 get_user_state·create_session(state) / 024 DDL）。

覆盖：
- user_profile_service：key 白名单 / value 上限 / upsert+list 往返 / merge 保留未提及键
- REST /users/me/preferences GET/PUT（本人登录态，无需 user:manage）
- describe_call save_user_pref 分支：key 非法 40001、value 缺失 40001、
  args_public 不含 value 全文
- execute 双向：闸关 40301 人话回填；闸开落 user_profile
- readonly guard：save_user_pref 与命令/报告/知识库写入同列写副作用剔除清单
- 对话链路装配集成：general-agent 默认关不下发；UPDATE user_pref_enabled=1 →
  下发 save_user_pref schema；【用户偏好】段注入
- session_state：新建带种子 → initial_state_json 落库 + 【会话背景】注入 + 续聊继承；
  非法值 / 超限 40001
"""
from __future__ import annotations

import asyncio
import json

import pytest
from sqlalchemy import text

from app.core.database import SessionLocal
from app.core.deps import CurrentUser
from app.services import chat_service, llm_gateway, tool_service, user_profile_service
from app.services.llm_gateway import ToolCall
from tests.tool_helpers import ToolGateway, post_sse


@pytest.fixture
def tool_gateway(monkeypatch) -> ToolGateway:
    gateway = ToolGateway()
    monkeypatch.setattr(llm_gateway, "stream_chat_completion", gateway.call)
    return gateway


@pytest.fixture
def clean_admin_prefs():
    """admin 用户偏好清理夹具（用前先清，用后再清，防共享库残留漂移）。

    用前必清：8100 真实对话会话会给 admin 落 user_profile（如 output_format），
    只清尾部会让下一个用例的「精确 dict 比对」首跑即挂、二跑才绿。
    """

    def _purge() -> None:
        db = SessionLocal()
        try:
            db.execute(text(
                "DELETE FROM dbo.user_profile WHERE user_id = "
                "(SELECT id FROM dbo.sys_user WHERE username = N'admin')"))
            db.commit()
        finally:
            db.close()

    _purge()
    yield
    _purge()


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


def _pref_call(key="reply_language", value="中文"):
    args = {"key": key, "value": value}
    db = SessionLocal()
    try:
        return db, tool_service.describe_call(
            db, ToolCall(id="call_1", name="save_user_pref",
                         arguments_raw=json.dumps(args, ensure_ascii=False)))
    except BaseException:
        db.close()
        raise


# ---------------------------------------------------------------------------
# 1. user_profile_service 单元
# ---------------------------------------------------------------------------


class TestUserProfileService:
    def test_upsert_and_list_roundtrip(self, clean_admin_prefs):
        uid = _exec_user().id
        db = SessionLocal()
        try:
            user_profile_service.upsert_preference(db, 1, uid, "reply_language", "中文")
            user_profile_service.upsert_preference(db, 1, uid, "nickname", "张工")
            db.commit()
            items = user_profile_service.list_preferences(db, 1, uid)
            by_key = {i["key"]: i["value"] for i in items}
            assert by_key == {"reply_language": "中文", "nickname": "张工"}
        finally:
            db.close()

    def test_upsert_overwrites(self, clean_admin_prefs):
        uid = _exec_user().id
        db = SessionLocal()
        try:
            user_profile_service.upsert_preference(db, 1, uid, "reply_language", "中文")
            db.commit()
            user_profile_service.upsert_preference(db, 1, uid, "reply_language", "English")
            db.commit()
            items = user_profile_service.list_preferences(db, 1, uid)
            assert len(items) == 1 and items[0]["value"] == "English"
        finally:
            db.close()

    def test_invalid_key_rejected(self, clean_admin_prefs):
        uid = _exec_user().id
        db = SessionLocal()
        try:
            for bad in ("ReplyLang", "1abc", "has space", "中文名", "", "a" * 65):
                with pytest.raises(Exception):
                    user_profile_service.upsert_preference(db, 1, uid, bad, "x")
            db.rollback()
            assert user_profile_service.list_preferences(db, 1, uid) == []
        finally:
            db.close()

    def test_value_over_limit_rejected(self, clean_admin_prefs):
        uid = _exec_user().id
        db = SessionLocal()
        try:
            with pytest.raises(Exception):
                user_profile_service.upsert_preference(db, 1, uid, "note", "字" * 4001)
            db.rollback()
            assert user_profile_service.list_preferences(db, 1, uid) == []
        finally:
            db.close()

    def test_merge_preserves_unmentioned_keys(self, clean_admin_prefs):
        uid = _exec_user().id
        db = SessionLocal()
        try:
            user_profile_service.merge_preferences(db, 1, uid, {"reply_language": "中文"})
            user_profile_service.merge_preferences(db, 1, uid, {"nickname": "张工"})
            items = user_profile_service.list_preferences(db, 1, uid)
            by_key = {i["key"]: i["value"] for i in items}
            assert by_key == {"reply_language": "中文", "nickname": "张工"}
        finally:
            db.close()


# ---------------------------------------------------------------------------
# 2. REST /users/me/preferences
# ---------------------------------------------------------------------------


class TestMePreferencesApi:
    def test_put_then_get(self, client, admin_headers, clean_admin_prefs):
        resp = client.put("/api/v1/users/me/preferences",
                          json={"prefs": {"reply_language": "中文"}}, headers=admin_headers)
        assert resp.status_code == 200
        resp = client.get("/api/v1/users/me/preferences", headers=admin_headers)
        assert resp.status_code == 200
        items = resp.json()["data"]["items"]
        assert {"key": "reply_language", "value": "中文"} in \
            [{"key": i["key"], "value": i["value"]} for i in items]

    def test_invalid_key_400(self, client, admin_headers, clean_admin_prefs):
        resp = client.put("/api/v1/users/me/preferences",
                          json={"prefs": {"Bad Key": "x"}}, headers=admin_headers)
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# 3. describe_call 形状校验
# ---------------------------------------------------------------------------


class TestDescribeUserPrefCall:
    def test_bad_key_pre_error(self):
        db, preview = _pref_call(key="Bad Key")
        try:
            assert preview.pre_error is not None
            assert preview.pre_error["code"] == 40001
        finally:
            db.close()

    def test_missing_value_pre_error(self):
        db, preview = _pref_call(value="  ")
        try:
            assert preview.pre_error is not None
            assert "value 必填" in preview.pre_error["message"]
        finally:
            db.close()

    def test_value_over_limit_pre_error(self):
        db, preview = _pref_call(value="字" * 2001)
        try:
            assert preview.pre_error is not None
            assert "超长" in preview.pre_error["message"]
        finally:
            db.close()

    def test_ok_args_public_excludes_value(self):
        db, preview = _pref_call()
        try:
            assert preview.pre_error is None
            assert preview.args == {"key": "reply_language", "value": "中文"}
            assert "value" not in preview.args_public
            assert preview.args_public == {"key": "reply_language"}
        finally:
            db.close()


# ---------------------------------------------------------------------------
# 4. execute：闸 + 落库
# ---------------------------------------------------------------------------


class TestExecuteUserPref:
    def test_gate_closed_40301(self, clean_admin_prefs):
        db, preview = _pref_call()
        try:
            outcome = asyncio.run(tool_service.execute(
                db, _exec_user(), 0, preview, user_pref_tool_enabled=False))
            assert outcome.status == "error"
            assert outcome.error["code"] == 40301
            assert "用户偏好记忆" in outcome.error["message"]
        finally:
            db.close()

    def test_gate_open_persists(self, clean_admin_prefs):
        db, preview = _pref_call(key="nickname", value="张工")
        try:
            outcome = asyncio.run(tool_service.execute(
                db, _exec_user(), 0, preview, user_pref_tool_enabled=True))
            assert outcome.status == "ok"
            payload = json.loads(outcome.content_for_llm)
            assert payload["status"] == "ok"
            assert payload["key"] == "nickname"
        finally:
            db.close()

        db = SessionLocal()
        try:
            uid = _exec_user().id
            items = user_profile_service.list_preferences(db, 1, uid)
            assert [i["value"] for i in items if i["key"] == "nickname"] == ["张工"]
        finally:
            db.close()


# ---------------------------------------------------------------------------
# 5. readonly guard 剔除
# ---------------------------------------------------------------------------


class TestReadonlyGuardIncludesUserPref:
    def test_save_user_pref_stripped(self):
        schema = {"type": "function", "function": {"name": tool_service.USER_PREF_TOOL_NAME,
                                                   "parameters": {}}}
        tools = [schema, {"type": "function", "function": {"name": "web_search"}}]
        out, _ = chat_service._apply_readonly_guard(tools, None)
        assert [t["function"]["name"] for t in out] == ["web_search"]


# ---------------------------------------------------------------------------
# 6. 对话链路装配集成（SSE 注入期）
# ---------------------------------------------------------------------------


def _set_agent_flag(db_value: int) -> None:
    db = SessionLocal()
    try:
        db.execute(text(
            "UPDATE dbo.agent SET user_pref_enabled = :v WHERE code = N'general-agent'"),
            {"v": db_value})
        db.commit()
    finally:
        db.close()


class TestChatInjectionUserPref:
    def test_default_off_not_injected(self, client, admin_headers, tool_gateway,
                                      clean_admin_prefs):
        db = SessionLocal()
        try:
            orig = db.execute(text(
                "SELECT user_pref_enabled FROM dbo.agent WHERE code = N'general-agent'"
            )).scalar()
            _set_agent_flag(0)
        finally:
            db.close()
        try:
            tool_gateway.set([{"type": "text", "text": "好的。", "t_in": 5, "t_out": 2}])
            status, events, _ = post_sse(
                client, admin_headers, {"agent_code": "general-agent", "input": "查数据"}
            )
            assert status == 200
            names = [t["function"]["name"] for call in tool_gateway.calls
                     for t in (call["tools"] or [])]
            assert "save_user_pref" not in names
        finally:
            _set_agent_flag(orig)

    def test_enabled_injected_and_pref_segment(self, client, admin_headers, tool_gateway,
                                               clean_admin_prefs):
        # 预置一条偏好 → 注入段应含【用户偏好】与键名
        uid = _exec_user().id
        db = SessionLocal()
        try:
            user_profile_service.upsert_preference(db, 1, uid, "reply_language", "中文")
            db.commit()
            orig = db.execute(text(
                "SELECT user_pref_enabled FROM dbo.agent WHERE code = N'general-agent'"
            )).scalar()
            _set_agent_flag(1)
        finally:
            db.close()
        try:
            tool_gateway.set([{"type": "text", "text": "好的。", "t_in": 5, "t_out": 2}])
            status, events, _ = post_sse(
                client, admin_headers, {"agent_code": "general-agent", "input": "查数据"}
            )
            assert status == 200
            names = [t["function"]["name"] for call in tool_gateway.calls
                     for t in (call["tools"] or [])]
            assert "save_user_pref" in names
            first_messages = tool_gateway.calls[0]["messages"]
            system_text = first_messages[0]["content"]
            assert "【用户偏好】" in system_text
            assert "reply_language: 中文" in system_text
        finally:
            _set_agent_flag(orig)


# ---------------------------------------------------------------------------
# 7. session_state 会话背景种子
# ---------------------------------------------------------------------------


class TestSessionStateSeed:
    def _cleanup_session(self, session_id: int) -> None:
        db = SessionLocal()
        try:
            db.execute(text("DELETE FROM dbo.chat_message WHERE session_id = :s"),
                       {"s": session_id})
            db.execute(text("DELETE FROM dbo.chat_session WHERE id = :s"), {"s": session_id})
            db.commit()
        finally:
            db.close()

    def test_new_session_seed_stored_and_injected(self, client, admin_headers, tool_gateway):
        tool_gateway.set([{"type": "text", "text": "好的。", "t_in": 5, "t_out": 2}])
        status, events, _ = post_sse(
            client, admin_headers,
            {"agent_code": "general-agent", "input": "分析这个看板",
             "session_state": {"webapp_id": 536, "source": "dashboard", "focus": "采购进度"}},
        )
        assert status == 200
        done = next(e for e in events if e["event"] == "done")
        session_id = done["data"]["session_id"]
        try:
            system_text = tool_gateway.calls[0]["messages"][0]["content"]
            assert "【会话背景】" in system_text
            assert "webapp_id: 536" in system_text
            assert "source: dashboard" in system_text
            assert "focus: 采购进度" in system_text
            stored = tool_helpers_scalar(
                "SELECT initial_state_json FROM dbo.chat_session WHERE id = :s",
                s=session_id)
            assert json.loads(stored) == {"webapp_id": 536, "source": "dashboard",
                                          "focus": "采购进度"}
        finally:
            self._cleanup_session(session_id)

    def test_continue_turn_inherits_seed(self, client, admin_headers, tool_gateway):
        tool_gateway.set([{"type": "text", "text": "第一轮。", "t_in": 5, "t_out": 2},
                          {"type": "text", "text": "第二轮。", "t_in": 5, "t_out": 2}])
        status, events, _ = post_sse(
            client, admin_headers,
            {"agent_code": "general-agent", "input": "第一问",
             "session_state": {"webapp_id": 536}},
        )
        assert status == 200
        done = next(e for e in events if e["event"] == "done")
        session_id = done["data"]["session_id"]
        try:
            status, events, _ = post_sse(
                client, admin_headers, {"session_id": session_id, "input": "第二问"}
            )
            assert status == 200
            system_text = tool_gateway.calls[1]["messages"][0]["content"]
            assert "【会话背景】" in system_text
            assert "webapp_id: 536" in system_text
        finally:
            self._cleanup_session(session_id)

    def test_invalid_value_type_400(self, client, admin_headers, tool_gateway):
        status, events, raw = post_sse(
            client, admin_headers,
            {"agent_code": "general-agent", "input": "查数据",
             "session_state": {"bad": {"deep": 1}}},
        )
        assert status == 400

    def test_over_limit_400(self, client, admin_headers, tool_gateway):
        status, events, raw = post_sse(
            client, admin_headers,
            {"agent_code": "general-agent", "input": "查数据",
             "session_state": {"big": "字" * 5000}},
        )
        assert status == 400


def tool_helpers_scalar(sql: str, **params):
    from tests.tool_helpers import scalar
    return scalar(sql, **params)
