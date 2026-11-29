"""2026-09-11：024 批次5 收口用例（{user.key} 占位符 + 附件工件直通 + 本人工件清单 + 管理面会话查看器）。

覆盖：
- _resolve_user_placeholders：行级替换 / 任一键无值整行剔除（{key?} 语义）/
  无占位符直通 / 单趟不回扫（替换值内 {user. 不展开）
- _asm_user_profile 集成：prompt 含 {user.key} 时先解析再拼偏好段
- 附件工件直通（ADK save_input_blobs_as_artifacts 简化版）：附件轮落 artifact
  kind='file'（meta filename/content/chars）+ user 消息 meta_json.attachment_artifacts
  + backfill message_id；无附件轮零漂移（会话内零 artifact 行）
- GET /chat/artifacts：本人工件清单含 kind='file' 行（message_id 已回填）；
  无 agent:chat → 40301
- 管理面会话查看器（session:read）：demo/noperm 双 40301、跨用户列表带用户名、
  详情含撤回墓碑行与 meta 原样、404 → 40401
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.database import SessionLocal
from app.core.deps import CurrentUser
from app.services import chat_service, llm_gateway, user_profile_service
from tests.test_chat import CHAT_URL, FakeGateway, post_sse, rows, scalar


@pytest.fixture
def mock_gateway(monkeypatch) -> FakeGateway:
    fake = FakeGateway()
    monkeypatch.setattr(llm_gateway, "stream_chat_completion", fake.call)
    return fake


@pytest.fixture
def sweep_sessions():
    """会话清扫夹具：用例登记 session_id，用后删 artifact/chat_message/chat_session 行。"""
    ids: list[int] = []

    def register(session_id: int) -> int:
        ids.append(int(session_id))
        return int(session_id)

    yield register
    db = SessionLocal()
    try:
        for sid in ids:
            db.execute(text("DELETE FROM dbo.artifact WHERE session_id = :s"), {"s": sid})
            db.execute(text("DELETE FROM dbo.chat_message WHERE session_id = :s"), {"s": sid})
            db.execute(text("DELETE FROM dbo.chat_session WHERE id = :s"), {"s": sid})
        db.commit()
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 1. {user.key} 占位符（批次5①）
# ---------------------------------------------------------------------------

class TestUserPlaceholders:
    def test_line_replaced_when_all_keys_present(self):
        prompt = "你是助手。\n默认查询 {user.default_ds} 数据源。"
        out = chat_service._resolve_user_placeholders(
            prompt, {"default_ds": "NBSLM"}
        )
        assert out == "你是助手。\n默认查询 NBSLM 数据源。"

    def test_line_dropped_when_any_key_missing(self):
        prompt = "保持行\n称呼 {user.name}，库 {user.default_ds}\n尾行"
        out = chat_service._resolve_user_placeholders(prompt, {"name": "张总"})
        assert out == "保持行\n尾行"

    def test_no_placeholder_passthrough(self):
        prompt = "普通提示词 {agent_name} 不动"
        assert chat_service._resolve_user_placeholders(prompt, {}) == prompt

    def test_no_rescan(self):
        out = chat_service._resolve_user_placeholders(
            "值：{user.v}", {"v": "{user.loop}"}
        )
        assert out == "值：{user.loop}"

    def test_asm_user_profile_resolves_before_section(self, monkeypatch):
        def fake_list_preferences(db, tenant_id, user_id):
            return [{"key": "default_ds", "value": "NBSLM"}]

        monkeypatch.setattr(user_profile_service, "list_preferences", fake_list_preferences)
        ctx = SimpleNamespace(
            db=None,
            user=SimpleNamespace(tenant_id=1, id=1),
            system_prompt="默认库 {user.default_ds}。",
        )
        chat_service._asm_user_profile(ctx)
        assert ctx.system_prompt.startswith("默认库 NBSLM。")
        assert "【用户偏好】" in ctx.system_prompt
        assert "- default_ds: NBSLM" in ctx.system_prompt

    def test_asm_user_profile_drops_line_without_value(self, monkeypatch):
        monkeypatch.setattr(
            user_profile_service, "list_preferences", lambda db, t, u: []
        )
        ctx = SimpleNamespace(
            db=None,
            user=SimpleNamespace(tenant_id=1, id=1),
            system_prompt="保留\n未知键 {user.ghost} 行",
        )
        chat_service._asm_user_profile(ctx)
        assert ctx.system_prompt == "保留"


# ---------------------------------------------------------------------------
# 2. 附件工件直通（批次5②；SYSTEM 窗口跑——通道 api_key 为 LocalSystem 作用域密文）
# ---------------------------------------------------------------------------

class TestAttachmentArtifactFlow:
    def test_attachments_create_file_artifacts(
        self, client: TestClient, demo_headers: dict, mock_gateway, sweep_sessions
    ):
        from app.core.config import settings

        mock_gateway.set(settings.llm_default_model, [("附件已收到", 20, 5)])
        status, events, _ = post_sse(
            client,
            demo_headers,
            {
                "agent_code": "general-agent",
                "input": "总结附件要点",
                "attachments": [
                    {"filename": "库存表.csv", "content": "sku,qty\nA-1,30"},
                    {"filename": "备注.md", "content": "A-1 需补货"},
                ],
            },
        )
        assert status == 200
        session_id = sweep_sessions(
            [e for e in events if e["event"] == "done"][0]["data"]["session_id"]
        )

        # artifact kind='file' 两行：title=文件名、meta 全文内嵌、message_id 已回填
        arts = rows(
            "SELECT id, kind, title, message_id, meta_json FROM dbo.artifact "
            "WHERE session_id = :sid ORDER BY id",
            sid=session_id,
        )
        assert [a["kind"] for a in arts] == ["file", "file"]
        assert [a["title"] for a in arts] == ["库存表.csv", "备注.md"]
        user_id = scalar(
            "SELECT id FROM dbo.chat_message "
            "WHERE session_id = :sid AND role = N'user' AND seq = 1",
            sid=session_id,
        )
        assert all(a["message_id"] == user_id for a in arts)
        meta0 = json.loads(arts[0]["meta_json"])
        assert meta0 == {
            "filename": "库存表.csv",
            "content": "sku,qty\nA-1,30",
            "chars": len("sku,qty\nA-1,30"),
        }

        # user 消息 meta_json 记 attachment_artifacts ids
        user_meta = json.loads(scalar(
            "SELECT meta_json FROM dbo.chat_message WHERE id = :mid", mid=user_id,
        ))
        assert user_meta["attachment_artifacts"] == [a["id"] for a in arts]

        # GET /chat/artifacts 清单含两行（message_id 回填、摘要形状）
        resp = client.get("/api/v1/chat/artifacts?page=1&size=50", headers=demo_headers)
        assert resp.status_code == 200
        listed = [
            it for it in resp.json()["data"]["items"]
            if it["session_id"] == session_id
        ]
        assert [it["kind"] for it in listed] == ["file", "file"]
        assert all(it["message_id"] == user_id for it in listed)

    def test_no_attachment_zero_artifacts(
        self, client: TestClient, demo_headers: dict, mock_gateway, sweep_sessions
    ):
        from app.core.config import settings

        mock_gateway.set(settings.llm_default_model, [("好", 10, 5)])
        status, events, _ = post_sse(
            client, demo_headers, {"agent_code": "general-agent", "input": "普通消息"}
        )
        assert status == 200
        session_id = sweep_sessions(
            [e for e in events if e["event"] == "done"][0]["data"]["session_id"]
        )
        count = scalar(
            "SELECT COUNT(*) FROM dbo.artifact WHERE session_id = :sid", sid=session_id,
        )
        assert count == 0


# ---------------------------------------------------------------------------
# 3. 管理面会话查看器（批次5③，session:read）
# ---------------------------------------------------------------------------

ADMIN_LIST_URL = "/api/v1/chat/admin/sessions"


class TestAdminSessionViewer:
    def test_demo_and_noperm_forbidden(self, client: TestClient, demo_headers: dict, noperm_headers: dict):
        for headers in (demo_headers, noperm_headers):
            resp = client.get(ADMIN_LIST_URL, headers=headers)
            assert resp.status_code == 403
            assert resp.json()["code"] == 40301

    def test_detail_40401_for_unknown(self, client: TestClient, admin_headers: dict):
        resp = client.get(f"{ADMIN_LIST_URL}/99999999", headers=admin_headers)
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401

    def test_list_and_detail_with_tombstones(
        self, client: TestClient, demo_headers: dict, admin_headers: dict,
        mock_gateway, sweep_sessions,
    ):
        from app.core.config import settings

        mock_gateway.set(settings.llm_default_model, [("答一", 10, 5)])
        status, events, _ = post_sse(
            client, demo_headers, {"agent_code": "general-agent", "input": "第一问审计"}
        )
        assert status == 200
        session_id = sweep_sessions(
            [e for e in events if e["event"] == "done"][0]["data"]["session_id"]
        )
        mock_gateway.set(settings.llm_default_model, [("答二", 10, 5)])
        status, events, _ = post_sse(
            client, demo_headers,
            {"agent_code": "general-agent", "input": "第二问审计", "session_id": session_id},
        )
        assert status == 200

        # 列表：跨用户带用户名；keyword 按标题命中
        resp = client.get(
            f"{ADMIN_LIST_URL}?keyword=第一问审计", headers=admin_headers,
        )
        assert resp.status_code == 200
        target = [
            it for it in resp.json()["data"]["items"] if it["id"] == session_id
        ]
        assert len(target) == 1
        item = target[0]
        assert item["username"] == "demo"
        assert item["user_name"] == "演示用户"
        assert item["message_count"] == 4
        assert item["status"] == "active"

        # 撤回第二轮（seq 3 起）→ 详情含墓碑行原样
        resp = client.put(
            f"/api/v1/chat/sessions/{session_id}/rewind",
            json={"before_seq": 3}, headers=demo_headers,
        )
        assert resp.status_code == 200
        resp = client.get(f"{ADMIN_LIST_URL}/{session_id}", headers=admin_headers)
        assert resp.status_code == 200
        detail = resp.json()["data"]
        assert detail["session"]["id"] == session_id
        assert detail["session"]["username"] == "demo"
        seqs_hidden = [(m["seq"], m["hidden"]) for m in detail["messages"]]
        assert seqs_hidden == [(1, False), (2, False), (3, True), (4, True)]
        # meta 原样解析（assistant 行 meta 为 null；content text 原文）
        texts = {m["seq"]: m["content"]["text"] for m in detail["messages"]}
        assert texts[1] == "第一问审计"
        assert texts[3] == "第二问审计"
        assert detail["messages"][0]["meta"] is None
