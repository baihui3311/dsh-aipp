"""用户附件测试（2026-09-07 附件功能：选择文件/文件夹随消息发送）。

覆盖：
- build_attachment_block 纯函数（块格式 / 元数据）
- 流前校验 40001（文件名空 / 总字符超预算 / 单文件超 schema 上限 / 数量超上限）——
  均在 agent/通道解析之前拒绝，Administrator 上下文可跑（无 DPAPI 依赖）
- 全链路（mock 网关）：附件块进 LLM 本轮 user 消息 + content_json 元数据落库 +
  RAG 查询/会话标题保持纯 input_text；无附件轮零漂移（content_json 无 attachments 键）
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.schemas.chat import ChatAttachmentIn
from app.services import chat_service, llm_gateway
from tests.test_chat import CHAT_URL, FakeGateway, post_sse, rows, scalar


@pytest.fixture
def mock_gateway(monkeypatch) -> FakeGateway:
    """test_chat.py 的 mock_gateway 为模块级 fixture 跨文件不可见——本地复刻同实现"""
    fake = FakeGateway()
    monkeypatch.setattr(llm_gateway, "stream_chat_completion", fake.call)
    return fake


# ---------------------------------------------------------------------------
# 1. 纯函数
# ---------------------------------------------------------------------------

class TestBuildAttachmentBlock:
    def test_block_format_and_meta(self):
        block, meta = chat_service.build_attachment_block(
            [
                ChatAttachmentIn(filename="a.csv", content="id,name\n1,张三"),
                ChatAttachmentIn(filename="b.md", content="# 标题"),
            ]
        )
        assert block.startswith("【用户附件】以下是用户随本轮消息上传的 2 个文件内容：")
        assert "--- 附件 1：a.csv ---\nid,name\n1,张三" in block
        assert "--- 附件 2：b.md ---\n# 标题" in block
        assert meta == [
            {"filename": "a.csv", "chars": len("id,name\n1,张三")},
            {"filename": "b.md", "chars": 4},
        ]

    def test_single_attachment(self):
        block, meta = chat_service.build_attachment_block(
            [ChatAttachmentIn(filename="日志.log", content="line1")]
        )
        assert "1 个文件" in block
        assert "--- 附件 1：日志.log ---" in block
        assert meta == [{"filename": "日志.log", "chars": 5}]


# ---------------------------------------------------------------------------
# 2. 流前校验（40001；均在通道解析前拒绝，无 DPAPI 依赖）
# ---------------------------------------------------------------------------

class TestAttachmentValidation:
    def _post(self, client: TestClient, demo_headers: dict, attachments: list) -> tuple:
        resp = client.post(
            CHAT_URL,
            json={"agent_code": "general-agent", "input": "分析附件", "attachments": attachments},
            headers=demo_headers,
        )
        return resp.status_code, resp.json()

    def test_empty_filename_40001(self, client: TestClient, demo_headers: dict):
        status, body = self._post(
            client, demo_headers, [{"filename": "", "content": "x"}]
        )
        assert status == 400
        assert body["code"] == 40001

    def test_total_over_budget_40001(self, client: TestClient, demo_headers: dict):
        # 3 × 90_000 = 270_000 > 200_000（单文件均在 schema 上限内，服务层总闸拒绝）
        status, body = self._post(
            client,
            demo_headers,
            [{"filename": f"f{i}.txt", "content": "a" * 90_000} for i in range(3)],
        )
        assert status == 400
        assert body["code"] == 40001

    def test_single_file_over_schema_limit_40001(self, client: TestClient, demo_headers: dict):
        # 单文件 100_001 字符超 schema max_length → 全局校验处理器 40001
        status, body = self._post(
            client, demo_headers, [{"filename": "big.txt", "content": "a" * 100_001}]
        )
        assert status == 400
        assert body["code"] == 40001

    def test_over_fifty_files_40001(self, client: TestClient, demo_headers: dict):
        status, body = self._post(
            client,
            demo_headers,
            [{"filename": f"f{i}.txt", "content": "x"} for i in range(51)],
        )
        assert status == 400
        assert body["code"] == 40001


# ---------------------------------------------------------------------------
# 3. 全链路（mock 网关；SYSTEM 窗口跑——通道 api_key 为 LocalSystem 作用域密文）
# ---------------------------------------------------------------------------

class TestAttachmentFlow:
    def test_attachment_block_and_persistence(
        self, client: TestClient, demo_headers: dict, mock_gateway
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
        dones = [e for e in events if e["event"] == "done"]
        assert len(dones) == 1
        session_id = dones[0]["data"]["session_id"]

        # LLM 本轮 user 消息 = 纯 input_text + 附件块
        last_user = mock_gateway.last_messages[-1]
        assert last_user["role"] == "user"
        assert last_user["content"].startswith("总结附件要点\n\n【用户附件】")
        assert "--- 附件 1：库存表.csv ---\nsku,qty\nA-1,30" in last_user["content"]
        assert "--- 附件 2：备注.md ---\nA-1 需补货" in last_user["content"]

        # 用户消息 content_json：text 保持纯 input_text + attachments 元数据
        user_row = rows(
            "SELECT content_json FROM dbo.chat_message "
            "WHERE session_id = :sid AND role = N'user' ORDER BY seq",
            sid=session_id,
        )[0]
        content = json.loads(user_row["content_json"])
        assert content["text"] == "总结附件要点"
        assert content["attachments"] == [
            {"filename": "库存表.csv", "chars": len("sku,qty\nA-1,30")},
            {"filename": "备注.md", "chars": len("A-1 需补货")},
        ]

        # 会话标题 = 纯 input_text 前 20 字（不受附件块污染）
        title = scalar("SELECT title FROM dbo.chat_session WHERE id = :sid", sid=session_id)
        assert title == "总结附件要点"

    def test_no_attachments_zero_drift(self, client: TestClient, demo_headers: dict, mock_gateway):
        from app.core.config import settings

        mock_gateway.set(settings.llm_default_model, [("好", 10, 5)])
        status, events, _ = post_sse(
            client, demo_headers, {"agent_code": "general-agent", "input": "普通消息"}
        )
        assert status == 200
        done = [e for e in events if e["event"] == "done"][0]["data"]
        user_row = rows(
            "SELECT content_json FROM dbo.chat_message "
            "WHERE session_id = :sid AND role = N'user' ORDER BY seq",
            sid=done["session_id"],
        )[0]
        content = json.loads(user_row["content_json"])
        assert content["text"] == "普通消息"
        assert "attachments" not in content
        # LLM 本轮 user 消息无附件块
        assert mock_gateway.last_messages[-1]["content"] == "普通消息"
