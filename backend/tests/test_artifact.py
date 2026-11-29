"""迭代 4 / T02：artifact 表格卡与回放内嵌用例（D4-6/D4-8，§7.6）。

覆盖：
- GET /chat/artifacts/{id}：本人 200 全量（columns+rows）；跨用户 40401（不暴露存在性，
  无数据点用户拉他人亦 40401——D8-9a 归属在先）；不存在 id 40401
- 消息回放内嵌：assistant 消息项 artifacts 数组含 columns+rows 全量；
  tool 行（role='tool', msg_type='tool_call'）随分页天然返回（折叠块回放数据源）；
  无产物 assistant 行 artifacts=[] 不破坏旧前端

前置：测试数据源 test-artds + v_agent_smoke 注册（module 夹具，模块末删除）。
"""
from __future__ import annotations

import pytest

from app.services import llm_gateway
from tests.tool_helpers import (
    ToolGateway,
    ensure_erp_smoke_view,
    post_sse,
    register_tool_datasource,
)


@pytest.fixture(scope="module", autouse=True)
def _erp_view():
    ensure_erp_smoke_view()
    yield


@pytest.fixture(scope="module")
def ads(client, admin_token) -> dict:
    context = register_tool_datasource(client, admin_token, "test-artds", "artifact 测试数据源")
    yield context
    client.delete(f"/api/v1/datasources/{context['ds_id']}", headers=context["headers"])


@pytest.fixture
def tool_gateway(monkeypatch) -> ToolGateway:
    gateway = ToolGateway()
    monkeypatch.setattr(llm_gateway, "stream_chat_completion", gateway.call)
    return gateway


def _run_tool_chat(client, admin_headers: dict, gateway: ToolGateway, vid: int) -> dict:
    """跑一轮 query_view 工具对话，返回 {session_id, message_id, artifact_id, events}。"""
    gateway.set([
        {"type": "tools", "tool_calls": [{"name": "query_view", "args": {"view_id": vid, "limit": 7}}],
         "preamble": "好的，我先查询。"},
        {"type": "text", "text": "已查到 7 行，请见表格。"},
    ])
    status, events, _ = post_sse(
        client, admin_headers, {"agent_code": "general-agent", "input": "查 7 行烟测数据"}
    )
    assert status == 200
    done = [e for e in events if e["event"] == "done"][0]["data"]
    artifact = [e for e in events if e["event"] == "artifact"][0]["data"]
    return {
        "session_id": done["session_id"],
        "message_id": done["message_id"],
        "artifact_id": artifact["artifact_id"],
        "events": events,
    }


@pytest.fixture
def produced(client, admin_headers, tool_gateway, ads) -> dict:
    return _run_tool_chat(client, admin_headers, tool_gateway, ads["smoke_vid"])


# ---------------------------------------------------------------------------
# GET /chat/artifacts/{id}（D4-8 live 路径 + A2③ 双防线）
# ---------------------------------------------------------------------------

class TestGetArtifact:
    def test_owner_gets_full_payload(self, client, admin_headers, produced):
        resp = client.get(f"/api/v1/chat/artifacts/{produced['artifact_id']}", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["id"] == produced["artifact_id"]
        assert data["kind"] == "data_table" and data["title"] == "烟测视图"
        # D-BE-01 新语义：100 行视图 limit=7 → 数据驱动溢出 → truncated=true
        assert data["row_count"] == 7 and data["truncated"] is True
        assert len(data["rows"]) == 7 and len(data["columns"]) == 3
        assert data["columns"][0]["name"] == "table_name"

    def test_no_datasource_read_cross_user_40401(self, client, nodsread_headers, produced):
        """无数据点用户拉他人 artifact → 40401（D8-9a 新口径：归属校验在授权闸之前，
        不暴露存在性；本人但无数据点 → 40301 用例见 test_agent_access.py
        TestArtifactDataGate）。"""
        resp = client.get(
            f"/api/v1/chat/artifacts/{produced['artifact_id']}", headers=nodsread_headers
        )
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401

    def test_cross_user_40401(self, client, dsread_headers, produced):
        """他人 artifact（持点但非本人）→ 40401 不暴露存在性（A2③ 第二道防线）。"""
        resp = client.get(
            f"/api/v1/chat/artifacts/{produced['artifact_id']}", headers=dsread_headers
        )
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401

    def test_not_exists_40401(self, client, admin_headers, produced):
        resp = client.get("/api/v1/chat/artifacts/99999999", headers=admin_headers)
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401


# ---------------------------------------------------------------------------
# 消息回放内嵌（D4-7/D4-8，§7.6）
# ---------------------------------------------------------------------------

class TestReplayEmbedding:
    def test_messages_replay_with_tool_row_and_artifacts(self, client, admin_headers, produced):
        resp = client.get(
            f"/api/v1/chat/sessions/{produced['session_id']}/messages", headers=admin_headers
        )
        assert resp.status_code == 200
        items = resp.json()["data"]["items"]
        assert [m["role"] for m in items] == ["user", "tool", "assistant"]

        # tool 行：折叠块回放数据源（D4-7 content 结构）
        tool_item = items[1]
        assert tool_item["msg_type"] == "tool_call"
        content = tool_item["content"]
        assert content["tool"] == "query_view" and content["status"] == "ok"
        assert content["row_count"] == 7
        assert content["artifact_id"] == produced["artifact_id"]
        assert content["args"] == {"view_id": content["args"]["view_id"], "limit": 7, "offset": 0}

        # assistant 行：artifacts 内嵌全量（columns+rows，刷新后完整重现原子性，D4-8）
        assistant = items[2]
        assert len(assistant["artifacts"]) == 1
        embedded = assistant["artifacts"][0]
        assert embedded["id"] == produced["artifact_id"]
        assert embedded["kind"] == "data_table" and embedded["title"] == "烟测视图"
        assert len(embedded["rows"]) == 7 and len(embedded["columns"]) == 3

    def test_plain_assistant_has_empty_artifacts(self, client, demo_headers, tool_gateway):
        """无工具对话：assistant 行 artifacts=[]（缺省字段不破坏旧前端，D4-8）。"""
        tool_gateway.set([{"type": "text", "text": "普通回答"}])
        _, events, _ = post_sse(
            client, demo_headers, {"agent_code": "general-agent", "input": "普通问答"}
        )
        session_id = [e for e in events if e["event"] == "done"][0]["data"]["session_id"]
        resp = client.get(f"/api/v1/chat/sessions/{session_id}/messages", headers=demo_headers)
        assert resp.status_code == 200
        items = resp.json()["data"]["items"]
        assert [m["role"] for m in items] == ["user", "assistant"]
        assert items[1]["artifacts"] == []
