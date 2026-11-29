"""图片视觉输入 + 本地 ASR 转写测试（2026-10-17 视觉/语音批次）。

覆盖：
- ChatAttachmentIn schema：kind/image 校验（data 仅 image 携带 + dataURL 前缀）
- 流前校验：>4 张图片 40001；vision_channel_code 空 40001
- 全链路（mock 网关）：图片附件 → 本轮 user 消息多模态数组（text + image_url）、
  文本块仅留告知行、content_json 元数据 image:True、会话绑定 vision 通道
- 纯函数：_content_text（str 透传 / 数组取 text 段）、llm_gateway est 兜底（图片 1000/张）
- ASR 端点：asr_enabled=false 50301 / 空体 40001 / 超限 40001 / AsrError 50000 /
  成功回传转写结果（mock asr_service.transcribe，不依赖真实模型）
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import settings
from app.schemas.chat import ChatAttachmentIn
from app.services import asr_service, chat_service, llm_gateway
from tests.test_chat import CHAT_URL, FakeGateway, post_sse, rows, scalar

IMG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUg=="


@pytest.fixture
def mock_gateway(monkeypatch) -> FakeGateway:
    fake = FakeGateway()
    monkeypatch.setattr(llm_gateway, "stream_chat_completion", fake.call)
    return fake


# ---------------------------------------------------------------------------
# 1. Schema 校验
# ---------------------------------------------------------------------------

class TestChatAttachmentInSchema:
    def test_text_attachment_without_data(self):
        att = ChatAttachmentIn(filename="a.txt", content="x")
        assert att.kind == "text"
        assert att.data is None

    def test_image_attachment_valid(self):
        att = ChatAttachmentIn(filename="pic.png", content="", kind="image", data=IMG)
        assert att.kind == "image"
        assert att.data == IMG

    def test_text_kind_with_data_rejected(self):
        with pytest.raises(ValidationError):
            ChatAttachmentIn(filename="a.txt", content="x", kind="text", data=IMG)

    def test_image_kind_non_dataurl_rejected(self):
        with pytest.raises(ValidationError):
            ChatAttachmentIn(
                filename="pic.png", kind="image", data="http://example.com/pic.png",
            )

    def test_image_kind_non_image_mime_rejected(self):
        with pytest.raises(ValidationError):
            ChatAttachmentIn(
                filename="a.pdf", kind="image", data="data:application/pdf;base64,AAA",
            )

    def test_image_data_over_schema_limit_rejected(self):
        with pytest.raises(ValidationError):
            ChatAttachmentIn(
                filename="big.png", kind="image", data=IMG + "A" * 2_600_000,
            )


# ---------------------------------------------------------------------------
# 2. 流前校验（40001；均在通道解析前拒绝，无 DPAPI 依赖）
# ---------------------------------------------------------------------------

class TestVisionValidation:
    def test_over_four_images_40001(self, client: TestClient, demo_headers: dict):
        atts = [{"filename": f"p{i}.png", "kind": "image", "data": IMG} for i in range(5)]
        resp = client.post(
            CHAT_URL,
            json={"agent_code": "general-agent", "input": "看图", "attachments": atts},
            headers=demo_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_vision_channel_not_configured_40001(
        self, client: TestClient, demo_headers: dict, monkeypatch,
    ):
        monkeypatch.setattr(settings, "vision_channel_code", "")
        resp = client.post(
            CHAT_URL,
            json={
                "agent_code": "general-agent",
                "input": "看图",
                "attachments": [{"filename": "p.png", "kind": "image", "data": IMG}],
            },
            headers=demo_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001


# ---------------------------------------------------------------------------
# 3. 全链路（mock 网关）
# ---------------------------------------------------------------------------

class TestVisionFlow:
    def test_image_turn_multimodal_and_persistence(
        self, client: TestClient, demo_headers: dict, mock_gateway,
    ):
        mock_gateway.set(settings.llm_default_model, [("图收到", 20, 5)])
        status, events, _ = post_sse(
            client,
            demo_headers,
            {
                "agent_code": "general-agent",
                "input": "这张图里是什么",
                "attachments": [
                    {"filename": "截图.png", "kind": "image", "data": IMG},
                    {"filename": "说明.txt", "content": "现场照片"},
                ],
            },
        )
        assert status == 200
        done = [e for e in events if e["event"] == "done"][0]["data"]
        session_id = done["session_id"]

        # 本轮 user 消息 = 多模态数组（text 含附件块告知行 + image_url）
        last_user = mock_gateway.last_messages[-1]
        assert last_user["role"] == "user"
        assert isinstance(last_user["content"], list)
        assert last_user["content"][0]["type"] == "text"
        assert "【图片附件】本轮另有 1 张图片以视觉内容" in last_user["content"][0]["text"]
        assert "--- 附件 1：说明.txt ---\n现场照片" in last_user["content"][0]["text"]
        image_parts = [p for p in last_user["content"] if p["type"] == "image_url"]
        assert len(image_parts) == 1
        assert image_parts[0]["image_url"]["url"] == IMG

        # 新建会话绑定视觉通道（glm-flash；继承列落 vision code）
        channel_code = scalar(
            "SELECT channel_code FROM dbo.chat_session WHERE id = :sid", sid=session_id,
        )
        assert channel_code == (settings.vision_channel_code or "glm-flash")

        # content_json：text 保持纯 input_text + 元数据（图片 chars=0 image=True）
        user_row = rows(
            "SELECT content_json FROM dbo.chat_message "
            "WHERE session_id = :sid AND role = N'user' ORDER BY seq",
            sid=session_id,
        )[0]
        content = json.loads(user_row["content_json"])
        assert content["text"] == "这张图里是什么"
        assert content["attachments"] == [
            {"filename": "说明.txt", "chars": len("现场照片")},
            {"filename": "截图.png", "chars": 0, "image": True},
        ]

    def test_followup_turn_no_image_resend(
        self, client: TestClient, demo_headers: dict, mock_gateway,
    ):
        """续聊（无图）回归文本 content 且历史轮不回传图片（image_url 仅本轮）。"""
        mock_gateway.set(settings.llm_default_model, [("图收到", 20, 5)])
        status, events, _ = post_sse(
            client,
            demo_headers,
            {
                "agent_code": "general-agent",
                "input": "这张图里是什么",
                "attachments": [{"filename": "p.png", "kind": "image", "data": IMG}],
            },
        )
        assert status == 200
        session_id = [e for e in events if e["event"] == "done"][0]["data"]["session_id"]

        mock_gateway.set(settings.llm_default_model, [("好的", 10, 5)])
        status, events, _ = post_sse(
            client,
            demo_headers,
            {"session_id": session_id, "input": "再说说"},
        )
        assert status == 200
        # 首轮（历史轮，含 image_url）不重发；本轮 user content 回归纯文本
        user_contents = [
            m["content"] for m in mock_gateway.last_messages if m["role"] == "user"
        ]
        assert all(isinstance(c, str) for c in user_contents)


# ---------------------------------------------------------------------------
# 4. 纯函数与估算
# ---------------------------------------------------------------------------

class TestContentText:
    def test_str_passthrough(self):
        assert chat_service._content_text("你好") == "你好"
        assert chat_service._content_text(None) == ""

    def test_list_joins_text_parts(self):
        content = [
            {"type": "text", "text": "看这张图"},
            {"type": "image_url", "image_url": {"url": IMG}},
        ]
        assert chat_service._content_text(content) == "看这张图"

    def test_gateway_est_with_image_parts(self):
        """usage 缺失兜底：图片项按 1000 计、文本段照常 est（base64 不膨胀估算）。"""
        messages = [
            {"role": "user", "content": "短问题"},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "看这张图"},
                    {"type": "image_url", "image_url": {"url": IMG * 100}},
                ],
            },
        ]
        usage = llm_gateway._estimate_usage(messages, "回复")
        assert usage.estimated is True
        expected = (
            llm_gateway.est_tokens("短问题")
            + llm_gateway.est_tokens("看这张图")
            + 1000
            + llm_gateway.est_tokens("回复")
        )
        assert usage.prompt_tokens + usage.completion_tokens == expected


# ---------------------------------------------------------------------------
# 5. ASR 端点（mock asr_service.transcribe，不依赖真实模型）
# ---------------------------------------------------------------------------

TRANSCRIBE_URL = "/api/v1/chat/transcribe"


class TestTranscribeEndpoint:
    def test_disabled_50301(self, client: TestClient, demo_headers: dict, monkeypatch):
        monkeypatch.setattr(settings, "asr_enabled", False)
        resp = client.post(f"{TRANSCRIBE_URL}?ext=webm", content=b"xx", headers=demo_headers)
        assert resp.status_code == 503
        assert resp.json()["code"] == 50301

    def test_empty_body_40001(self, client: TestClient, demo_headers: dict):
        resp = client.post(TRANSCRIBE_URL, content=b"", headers=demo_headers)
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_oversize_40001(self, client: TestClient, demo_headers: dict, monkeypatch):
        monkeypatch.setattr(settings, "asr_max_upload_mb", 1)
        resp = client.post(
            TRANSCRIBE_URL, content=b"a" * (1024 * 1024 + 1), headers=demo_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_asr_error_50000(self, client: TestClient, demo_headers: dict, monkeypatch):
        def boom(data: bytes, ext: str = "webm"):
            raise asr_service.AsrError("语音模型加载失败")

        monkeypatch.setattr(asr_service, "transcribe", boom)
        resp = client.post(TRANSCRIBE_URL, content=b"audio", headers=demo_headers)
        assert resp.status_code == 500
        assert resp.json()["code"] == 50000

    def test_success(self, client: TestClient, demo_headers: dict, monkeypatch):
        def fake(data: bytes, ext: str = "webm"):
            assert data == b"fake-audio"
            assert ext == "wav"
            return {
                "text": "明天下午三点提醒我开会",
                "language": "zh",
                "duration_seconds": 2.5,
                "latency_ms": 300,
            }

        monkeypatch.setattr(asr_service, "transcribe", fake)
        resp = client.post(
            f"{TRANSCRIBE_URL}?ext=wav", content=b"fake-audio", headers=demo_headers,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["code"] == 0
        assert body["data"]["text"] == "明天下午三点提醒我开会"
        assert body["data"]["language"] == "zh"

    def test_requires_chat_perm(self, client: TestClient):
        resp = client.post(TRANSCRIBE_URL, content=b"x")
        assert resp.status_code == 401
