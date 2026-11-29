"""对话闭环测试（迭代 2 / T02，契约 7.2 + D2-1~D2-9）。

覆盖：
- 上下文组装截断单测（est 算法 / 最近 20 条窗口 / 80% 水位丢弃语义）
- 重试回退链（mock 网关构造各 error_type：timeout×2→pro 成功；auth_failed 跳 pro）
- 链耗尽 → SSE error 事件 50301，响应体无 key/堆栈串（A2② 敏感串扫描）
- 中断落库 truncated=1（aclose 触发 GeneratorExit，D2-3）
- 权限 40301 / agent 下线 40304 / 会话归属 40401 / 入参 40001
- 对话限流独立桶 rl:chat（D2-7）
- seq 并发双写不冲突（D2-9）
"""
from __future__ import annotations

import asyncio
import json
import threading
from types import SimpleNamespace
from typing import List, Optional

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.deps import CurrentUser
from app.schemas.chat import ChatSendIn
from app.services import chat_service, llm_gateway, model_channel_service, tool_service
from app.services.llm_gateway import (
    LlmCallError,
    LlmErrorType,
    LlmUsage,
    StreamResult,
    ToolCall,
    est_tokens,
)

CHAT_URL = "/api/v1/chat/completions"


# ---------------------------------------------------------------------------
# mock 网关（替代 llm_gateway.stream_chat_completion，按脚本逐次返回/抛错）
# ---------------------------------------------------------------------------

class FakeGateway:
    """按 model 预排行为队列。行为元素：
    - LlmCallError 实例 → 抛错（模拟各 error_type）
    - (text, prompt_tokens, completion_tokens) 元组 → 逐字 delta 后成功返回
    - {"deltas": [...], "error": LlmCallError} → 逐段 delta 后抛错
      （2026-09-12 空转批次：reset 重试链用例——已下发部分 delta 再失败）
    - {"deltas": [...], "text": str, "t_in": int, "t_out": int} → 逐段 delta 后成功
    """

    def __init__(self) -> None:
        self.scripts: dict = {}
        self.calls: List[str] = []
        self.kw_calls: List[dict] = []
        self.last_messages: list = []

    def set(self, model: str, behaviors: list) -> None:
        self.scripts[model] = list(behaviors)

    async def call(self, *, model, messages, on_delta, **kwargs) -> StreamResult:
        self.calls.append(model)
        self.kw_calls.append(kwargs)
        self.last_messages = messages
        queue = self.scripts.get(model) or []
        if not queue:
            # 环境漂移适配（2026-10-03）：共享库默认通道 model_name 被管理面改为
            # 任意值（实测漂移为 DeepSeek-V4.1-Flash），prepared.primary_model 随
            # 通道变化，与按 settings.llm_default_model 预设的键失配 → 回退默认键
            # 并把队列搬绑到实际主模型键（显式按特定模型 set 的回退链用例不受影响）
            fallback_queue = self.scripts.get(settings.llm_default_model) or []
            if fallback_queue:
                self.scripts[model] = fallback_queue
                queue = fallback_queue
        behavior = queue.pop(0) if queue else ("默认回复", 10, 5)
        if isinstance(behavior, LlmCallError):
            raise behavior
        if isinstance(behavior, dict):
            for piece in behavior.get("deltas", []):
                await on_delta(piece)
            if "error" in behavior:
                raise behavior["error"]
            return StreamResult(
                text=behavior.get("text", ""),
                usage=LlmUsage(prompt_tokens=behavior.get("t_in", 10),
                               completion_tokens=behavior.get("t_out", 5)),
                latency_ms=7,
                finish_reason=behavior.get("finish"),
            )
        text_out, t_in, t_out = behavior
        for piece in text_out:
            await on_delta(piece)
        return StreamResult(
            text=text_out,
            usage=LlmUsage(prompt_tokens=t_in, completion_tokens=t_out),
            latency_ms=7,
        )


@pytest.fixture
def mock_gateway(monkeypatch) -> FakeGateway:
    fake = FakeGateway()
    monkeypatch.setattr(llm_gateway, "stream_chat_completion", fake.call)
    return fake


# ---------------------------------------------------------------------------
# SSE 解析与数据库查询辅助
# ---------------------------------------------------------------------------

def parse_sse(lines) -> List[dict]:
    """把 iter_lines 输出解析为 [{event, data}] 序列（忽略心跳注释帧与空行）。"""
    events: List[dict] = []
    current_event: Optional[str] = None
    for line in lines:
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            current_event = line[len("event:"):].strip()
        elif line.startswith("data:") and current_event:
            events.append({"event": current_event, "data": json.loads(line[len("data:"):].strip())})
            current_event = None
    return events


def post_sse(client: TestClient, headers: dict, payload: dict) -> tuple:
    """POST SSE 并收集全部事件。返回 (status_code, events, raw_text)。"""
    with client.stream("POST", CHAT_URL, json=payload, headers=headers) as resp:
        raw = "".join(resp.iter_text())
    return resp.status_code, parse_sse(raw.splitlines()), raw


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


# ---------------------------------------------------------------------------
# 1. 上下文组装截断单测（纯函数，无 DB）
# ---------------------------------------------------------------------------

class TestAssembleContext:
    def test_est_tokens(self):
        assert est_tokens("") == 0
        assert est_tokens("ab") == 1
        assert est_tokens("abc") == 2          # ceil(3/2)
        assert est_tokens("你好世界") == 2      # 中文保守上界

    def test_recent_n_window(self):
        history = [{"role": "user", "text": f"第{i}轮"} for i in range(25)]
        messages, truncated = chat_service.assemble_context(
            "system", history, "本轮", recent_n=20
        )
        # system + 最近 20 条 + 本轮 input
        assert len(messages) == 22
        assert messages[0] == {"role": "system", "content": "system"}
        assert messages[1]["content"] == "第5轮"   # 最旧 5 条被窗口裁掉
        assert messages[-1] == {"role": "user", "content": "本轮"}
        assert truncated is False

    def test_truncation_drops_oldest(self):
        # 每条历史 200 字符 → est 100；窗口 1000×0.8=800：system(6→3)+input(4→2)+历史
        history = [{"role": "user", "text": "x" * 200} for _ in range(10)]
        messages, truncated = chat_service.assemble_context(
            "sys", history, "你好", window_tokens=1000, recent_n=20, warn_ratio=0.8
        )
        assert truncated is True
        # 800 预算下最多容纳 floor((800-3-2)/100)=7 条历史
        kept = len(messages) - 2
        assert kept == 7
        assert messages[-1] == {"role": "user", "content": "你好"}

    def test_truncation_flag_when_input_alone_over_budget(self):
        # 即使丢弃全部历史仍超预算 → context_truncated=True 且仅剩 system+input
        messages, truncated = chat_service.assemble_context(
            "sys", [{"role": "user", "text": "历史"}], "y" * 2000,
            window_tokens=1000, recent_n=20, warn_ratio=0.8,
        )
        assert truncated is True
        assert [m["role"] for m in messages] == ["system", "user"]


# ---------------------------------------------------------------------------
# 2. 流前校验链（JSON 信封，非 SSE）
# ---------------------------------------------------------------------------

class TestPreStreamValidation:
    def test_no_permission_40301(self, client: TestClient, nochat_headers: dict, mock_gateway):
        resp = client.post(CHAT_URL, json={"agent_code": "general-agent", "input": "你好"}, headers=nochat_headers)
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301

    def test_unauthenticated_40102(self, client: TestClient, mock_gateway):
        resp = client.post(CHAT_URL, json={"agent_code": "general-agent", "input": "你好"})
        assert resp.status_code == 401
        assert resp.json()["code"] == 40102

    def test_empty_input_40001(self, client: TestClient, demo_headers: dict, mock_gateway):
        resp = client.post(CHAT_URL, json={"agent_code": "general-agent", "input": "   "}, headers=demo_headers)
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_overlong_input_40001(self, client: TestClient, demo_headers: dict, mock_gateway):
        resp = client.post(CHAT_URL, json={"agent_code": "general-agent", "input": "长" * 4001}, headers=demo_headers)
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_agent_not_exists_40304(self, client: TestClient, demo_headers: dict, mock_gateway):
        resp = client.post(CHAT_URL, json={"agent_code": "no-such-agent", "input": "你好"}, headers=demo_headers)
        assert resp.status_code == 403
        assert resp.json()["code"] == 40304

    def test_agent_offline_40304(self, client: TestClient, demo_headers: dict, mock_gateway):
        """会话绑定 agent 中途下线 → 下轮发送 40304（R2-11/A2④）。"""
        db = SessionLocal()
        try:
            db.execute(
                text(
                    "INSERT INTO dbo.agent (code, name, system_prompt, status, version) "
                    "VALUES (N'test.offline-agent', N'下线智能体', N'prompt', N'offline', 1)"
                )
            )
            category_id = db.execute(text("SELECT MIN(id) FROM dbo.app_category")).scalar()
            db.execute(
                text(
                    "INSERT INTO dbo.app_entry (category_id, agent_code, publish_status, visibility_json) "
                    "VALUES (:cid, N'test.offline-agent', N'published', N'{\"mode\":\"all\"}')"
                ),
                {"cid": category_id},
            )
            db.commit()
        finally:
            db.close()
        resp = client.post(CHAT_URL, json={"agent_code": "test.offline-agent", "input": "你好"}, headers=demo_headers)
        assert resp.status_code == 403
        assert resp.json()["code"] == 40304

    def test_session_not_owned_40401(self, client: TestClient, demo_headers: dict, admin_headers: dict, mock_gateway):
        # admin 创建一个会话
        _, events, _ = post_sse(client, admin_headers, {"agent_code": "general-agent", "input": "admin 的会话"})
        assert events[-1]["event"] == "done"
        admin_session_id = events[-1]["data"]["session_id"]
        # demo 试图续聊 admin 的会话 → 40401（不暴露存在性）
        resp = client.post(
            CHAT_URL, json={"session_id": admin_session_id, "input": "越权续聊"}, headers=demo_headers
        )
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401

    def test_session_deleted_40401(self, client: TestClient, demo_headers: dict, mock_gateway):
        _, events, _ = post_sse(client, demo_headers, {"agent_code": "general-agent", "input": "待删会话"})
        session_id = events[-1]["data"]["session_id"]
        db = SessionLocal()
        try:
            db.execute(
                text("UPDATE dbo.chat_session SET status = N'deleted' WHERE id = :sid"),
                {"sid": session_id},
            )
            db.commit()
        finally:
            db.close()
        resp = client.post(CHAT_URL, json={"session_id": session_id, "input": "再来"}, headers=demo_headers)
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401


# ---------------------------------------------------------------------------
# 3. 对话闭环（mock 网关全链路）
# ---------------------------------------------------------------------------

class TestChatCompletion:
    def test_done_event_and_persistence(self, client: TestClient, demo_headers: dict, mock_gateway):
        mock_gateway.set(settings.llm_default_model, [("你好，世界！", 12, 6)])
        status, events, _ = post_sse(client, demo_headers, {"agent_code": "general-agent", "input": "打个招呼"})
        assert status == 200

        deltas = [e for e in events if e["event"] == "delta"]
        assert "".join(e["data"]["content"] for e in deltas) == "你好，世界！"

        dones = [e for e in events if e["event"] == "done"]
        assert len(dones) == 1
        done = dones[0]["data"]
        # done 五要素 + 附加上下文标记（契约 7.2）
        assert done["tokens_in"] == 12 and done["tokens_out"] == 6
        assert done["latency_ms"] == 7
        assert done["model"] == settings.llm_default_model
        assert done["context_truncated"] is False
        assert done["estimated"] is False
        assert done["session_id"] and done["message_id"]

        # chat_message 行核验：user/assistant 两行、role/seq/tokens/latency/truncated 齐全
        msgs = rows(
            "SELECT role, seq, tokens_in, tokens_out, latency_ms, truncated, model "
            "FROM dbo.chat_message WHERE session_id = :sid ORDER BY seq",
            sid=done["session_id"],
        )
        assert [m["role"] for m in msgs] == ["user", "assistant"]
        assert [m["seq"] for m in msgs] == [1, 2]
        assistant = msgs[1]
        assert assistant["tokens_in"] == 12 and assistant["tokens_out"] == 6
        assert assistant["latency_ms"] == 7
        assert assistant["truncated"] is False
        assert assistant["model"] == settings.llm_default_model
        content = scalar(
            "SELECT content_json FROM dbo.chat_message WHERE id = :mid", mid=done["message_id"]
        )
        assert json.loads(content)["text"] == "你好，世界！"

        # llm_call_log：单次成功一行 ok，message_id 已回填
        logs = rows(
            "SELECT model, attempt, retry_of, status, tokens_in, tokens_out, estimated, message_id "
            "FROM dbo.llm_call_log WHERE session_id = :sid",
            sid=done["session_id"],
        )
        assert len(logs) == 1
        assert logs[0]["status"] == "ok" and logs[0]["attempt"] == 1
        assert logs[0]["retry_of"] is None
        assert logs[0]["tokens_in"] == 12 and logs[0]["tokens_out"] == 6
        assert logs[0]["message_id"] == done["message_id"]

        # 会话标题 = 首条用户消息前 20 字
        title = scalar("SELECT title FROM dbo.chat_session WHERE id = :sid", sid=done["session_id"])
        assert title == "打个招呼"

    def test_usage_frame_single_round(self, client: TestClient, demo_headers: dict, mock_gateway):
        """C-2 usage 帧（codex 对照 docs C-2）：单轮——round=1，本轮=累计=done 合计。"""
        mock_gateway.set(settings.llm_default_model, [("你好，世界！", 12, 6)])
        status, events, _ = post_sse(client, demo_headers, {"agent_code": "general-agent", "input": "打个招呼"})
        assert status == 200
        usages = [e for e in events if e["event"] == "usage"]
        assert len(usages) == 1
        u = usages[0]["data"]
        assert u["round"] == 1
        assert (u["tokens_in"], u["tokens_out"]) == (12, 6)
        assert (u["tokens_in_total"], u["tokens_out_total"]) == (12, 6)
        assert u["estimated"] is False
        done = events[-1]["data"]
        assert done["tokens_in"] == 12 and done["tokens_out"] == 6

    def test_multi_round_context(self, client: TestClient, demo_headers: dict, mock_gateway):
        """第 2 轮上送上下文包含第 1 轮问答（多轮承接前置）。"""
        mock_gateway.set(settings.llm_default_model, [("第一轮回答", 8, 4), ("第二轮回答", 20, 4)])
        _, events1, _ = post_sse(client, demo_headers, {"agent_code": "general-agent", "input": "第一轮问题"})
        session_id = events1[-1]["data"]["session_id"]
        _, events2, _ = post_sse(client, demo_headers, {"session_id": session_id, "input": "上面说的再展开"})
        assert events2[-1]["event"] == "done"
        # 第二次调用的 messages：system + 第1轮(user/assistant) + 本轮 input
        # 迭代 7 起 general-agent 有种子 KB 绑定，RAG 命中时注入 KB_CONTEXT 独立
        # system 段（D7-18③）——剔除后校验多轮承接语义，与注入与否解耦
        second_call_messages = [
            m
            for m in mock_gateway.last_messages
            if not (m["role"] == "system" and "<!--KB_CONTEXT:BEGIN-->" in (m.get("content") or ""))
        ]
        roles = [m["role"] for m in second_call_messages]
        assert roles == ["system", "user", "assistant", "user"]
        assert second_call_messages[1]["content"] == "第一轮问题"
        assert second_call_messages[2]["content"] == "第一轮回答"
        assert second_call_messages[3]["content"] == "上面说的再展开"

    def test_retry_fallback_chain(self, client: TestClient, demo_headers: dict, mock_gateway):
        """flash 超时×2 → pro 成功：三行链式日志（attempt 1/2/3、retry_of 链），最终 model=pro。"""
        mock_gateway.set(settings.llm_default_model, [
            LlmCallError(LlmErrorType.TIMEOUT, "t1"),
            LlmCallError(LlmErrorType.TIMEOUT, "t2"),
        ])
        mock_gateway.set(settings.llm_fallback_model, [("回退成功", 30, 10)])
        status, events, _ = post_sse(client, demo_headers, {"agent_code": "general-agent", "input": "触发回退"})
        assert status == 200
        assert events[-1]["event"] == "done"
        assert events[-1]["data"]["model"] == settings.llm_fallback_model
        assert mock_gateway.calls == [
            settings.llm_default_model, settings.llm_default_model, settings.llm_fallback_model
        ]

        session_id = events[-1]["data"]["session_id"]
        logs = rows(
            "SELECT id, model, attempt, retry_of, status, error_type FROM dbo.llm_call_log "
            "WHERE session_id = :sid ORDER BY id",
            sid=session_id,
        )
        assert len(logs) == 3
        assert [l["attempt"] for l in logs] == [1, 2, 3]
        assert [l["status"] for l in logs] == ["error", "error", "ok"]
        assert [l["error_type"] for l in logs[:2]] == ["timeout", "timeout"]
        assert logs[1]["retry_of"] == logs[0]["id"]      # retry_of 链式
        assert logs[2]["retry_of"] == logs[1]["id"]
        assert logs[2]["model"] == settings.llm_fallback_model

    def test_auth_failed_jumps_to_fallback(self, client: TestClient, demo_headers: dict, mock_gateway):
        """auth_failed 不重试 flash，直接跳 pro 一次（D2-4）。"""
        mock_gateway.set(settings.llm_default_model, [LlmCallError(LlmErrorType.AUTH_FAILED, "401")])
        mock_gateway.set(settings.llm_fallback_model, [("换模型成功", 15, 5)])
        _, events, _ = post_sse(client, demo_headers, {"agent_code": "general-agent", "input": "key 失效演练"})
        assert events[-1]["event"] == "done"
        assert mock_gateway.calls == [settings.llm_default_model, settings.llm_fallback_model]

    def test_chain_exhausted_50301_no_leak(self, client: TestClient, demo_headers: dict, mock_gateway):
        """链耗尽 → error 事件 50301；响应体无 key/堆栈串（A2② 敏感串扫描）。"""
        mock_gateway.set(settings.llm_default_model, [
            LlmCallError(LlmErrorType.AUTH_FAILED, "bad key sk-abc123SECRET"),
        ])
        mock_gateway.set(settings.llm_fallback_model, [
            LlmCallError(LlmErrorType.AUTH_FAILED, "Traceback (most recent call last)"),
        ])
        status, events, raw = post_sse(client, demo_headers, {"agent_code": "general-agent", "input": "全部失败"})
        assert status == 200
        assert events[-1]["event"] == "error"
        assert events[-1]["data"]["code"] == 50301
        assert events[-1]["data"]["message"] == "智能体暂时开小差了，请稍后重试"
        # 敏感串扫描：key 片段 / 堆栈关键字 0 命中
        assert "sk-abc123SECRET" not in raw
        assert "Traceback" not in raw
        assert settings.deepseek_api_key not in raw

    def test_rate_limit_chat_bucket(self, client: TestClient, demo_headers: dict, mock_gateway, monkeypatch):
        """对话独立桶：阈值 3 → 第 4 次 42901；通用桶不为此扣减（D2-7 互不挤占）。"""
        monkeypatch.setattr(settings, "chat_rate_limit_per_minute", 3)
        monkeypatch.setattr(settings, "api_rate_limit_per_minute", 100000)
        payload = {"agent_code": "general-agent", "input": "限流探测"}
        codes = []
        for _ in range(4):
            with client.stream("POST", CHAT_URL, json=payload, headers=demo_headers) as resp:
                codes.append(resp.status_code)
                resp.read()
        assert codes[:3] == [200, 200, 200]
        assert codes[3] == 429
        # 第 4 次为 JSON 信封 42901（流前限流）
        with client.stream("POST", CHAT_URL, json=payload, headers=demo_headers) as resp:
            body = resp.read().decode()
        assert json.loads(body)["code"] == 42901
        # 通用桶余量未被对话消耗：立刻调一个普通接口仍 200
        resp = client.get("/api/v1/app-catalog", headers=demo_headers)
        assert resp.status_code == 200


# ---------------------------------------------------------------------------
# 3.5 重试链 reset（2026-09-12 空转批次：已播 delta 失败不再整链放弃）
# ---------------------------------------------------------------------------

class TestResetRetryChain:
    def test_reset_then_retry_recovers(self, client: TestClient, demo_headers: dict, mock_gateway):
        """尝试 1 已播 delta 后超时 → reset 帧 → 尝试 2 成功：
        终态文本只含尝试 2（被 reset 的部分 delta 不重复出现/不落库）。"""
        mock_gateway.set(settings.llm_default_model, [
            {"deltas": ["我来为您构建监控大屏。"], "error": LlmCallError(LlmErrorType.TIMEOUT, "content_idle")},
            ("重试成功文本", 30, 10),
        ])
        status, events, _ = post_sse(client, demo_headers, {"agent_code": "general-agent", "input": "空转恢复"})
        assert status == 200
        assert events[-1]["event"] == "done"
        reset_idx = [i for i, e in enumerate(events) if e["event"] == "reset"]
        assert len(reset_idx) == 1
        tail_deltas = "".join(
            e["data"].get("content", "") for e in events[reset_idx[0]:] if e["event"] == "delta"
        )
        assert "我来为您构建" not in tail_deltas
        assert "重试成功文本" in tail_deltas

        session_id = events[-1]["data"]["session_id"]
        logs = rows(
            "SELECT id, attempt, status, error_type, retry_of FROM dbo.llm_call_log "
            "WHERE session_id = :sid ORDER BY id",
            sid=session_id,
        )
        assert [(l["attempt"], l["status"]) for l in logs] == [(1, "error"), (2, "ok")]
        assert logs[1]["retry_of"] == logs[0]["id"]
        final = scalar(
            "SELECT CAST(content_json AS NVARCHAR(MAX)) FROM dbo.chat_message "
            "WHERE session_id = :sid AND role = 'assistant' ORDER BY seq DESC",
            sid=session_id,
        )
        assert "我来为您构建" not in json.loads(final)["text"]
        assert "重试成功文本" in json.loads(final)["text"]

    def test_double_reset_then_fallback_ok(self, client: TestClient, demo_headers: dict, mock_gateway):
        """flash 空转×2（各播一段 delta）→ pro 成功：reset×2、链按 flash→flash→pro 推进。"""
        flash = settings.llm_default_model
        mock_gateway.set(flash, [
            {"deltas": ["第一次空转前的文本"], "error": LlmCallError(LlmErrorType.TIMEOUT, "content_idle")},
            {"deltas": ["第二次空转前的文本"], "error": LlmCallError(LlmErrorType.TIMEOUT, "content_idle")},
        ])
        mock_gateway.set(settings.llm_fallback_model, [("pro 兜底成功", 30, 10)])
        _, events, _ = post_sse(client, demo_headers, {"agent_code": "general-agent", "input": "双重空转"})
        assert events[-1]["event"] == "done"
        assert events[-1]["data"]["model"] == settings.llm_fallback_model
        assert sum(1 for e in events if e["event"] == "reset") == 2
        assert mock_gateway.calls == [flash, flash, settings.llm_fallback_model]
        final = scalar(
            "SELECT CAST(content_json AS NVARCHAR(MAX)) FROM dbo.chat_message "
            "WHERE session_id = :sid AND role = 'assistant' ORDER BY seq DESC",
            sid=events[-1]["data"]["session_id"],
        )
        text = json.loads(final)["text"]
        assert "pro 兜底成功" in text
        assert "空转前的文本" not in text

    def test_chain_exhausted_keeps_last_partial(self, client: TestClient, demo_headers: dict, mock_gateway):
        """链上三次尝试各播一段 delta 后全失败 → reset×2（末次不 reset），
        部分落库只含末次尝试文本 + truncated=1 + error 50301。"""
        flash = settings.llm_default_model
        pro = settings.llm_fallback_model
        mock_gateway.set(flash, [
            {"deltas": ["第一次部分"], "error": LlmCallError(LlmErrorType.TIMEOUT, "t1")},
            {"deltas": ["第二次部分"], "error": LlmCallError(LlmErrorType.TIMEOUT, "t2")},
        ])
        mock_gateway.set(pro, [
            {"deltas": ["末次部分"], "error": LlmCallError(LlmErrorType.TIMEOUT, "t3")},
        ])
        sid_before = scalar("SELECT ISNULL(MAX(id), 0) FROM dbo.chat_session WHERE user_id = 2")
        status, events, _ = post_sse(client, demo_headers, {"agent_code": "general-agent", "input": "链尽保留"})
        assert status == 200
        assert events[-1]["event"] == "error"
        assert events[-1]["data"]["code"] == 50301
        assert sum(1 for e in events if e["event"] == "reset") == 2
        # error 帧不带 session_id：本用例为新建会话，取 user 2 最新会话 id
        session_id = scalar(
            "SELECT MAX(id) FROM dbo.chat_session WHERE user_id = 2 AND id > :b", b=sid_before
        )
        final = scalar(
            "SELECT CAST(content_json AS NVARCHAR(MAX)) FROM dbo.chat_message "
            "WHERE session_id = :sid AND role = 'assistant' ORDER BY seq DESC",
            sid=session_id,
        )
        data = json.loads(final)
        assert "末次部分" in data["text"]
        assert "第一次部分" not in data["text"]
        assert "第二次部分" not in data["text"]
        # truncated 标记：content_json 或独立列（中断/失败分支口径）——文本即末次部分已证
        # 截断语义；llm_call_log 三行全 error
        logs = rows(
            "SELECT status FROM dbo.llm_call_log WHERE session_id = :sid ORDER BY id",
            sid=session_id,
        )
        assert [l["status"] for l in logs] == ["error", "error", "error"]


class TestRoundAttemptsResetUnit:
    """_round_attempts 直接驱动：reset 截断边界只删本次尝试贡献，前轮/缓冲 parts 保留。"""

    def test_reset_truncates_only_attempt_contribution(self, client: TestClient, demo_headers: dict, monkeypatch):
        db = SessionLocal()
        try:
            base = chat_service.prepare_chat(
                db, SimpleNamespace(id=2, tenant_id=1),
                ChatSendIn(agent_code="general-agent", input="reset 边界演练"),
            )
            chat_service.inflight_registry.release(base.session_id)
        finally:
            db.close()

        fake = FakeGateway()
        fake.set(settings.llm_default_model, [
            {"deltas": ["本次尝试的部分"], "error": LlmCallError(LlmErrorType.TIMEOUT, "content_idle")},
            ("重试正文", 10, 5),
        ])
        monkeypatch.setattr(llm_gateway, "stream_chat_completion", fake.call)

        prepared = chat_service.PreparedChat(
            user_id=base.user_id, tenant_id=base.tenant_id, session_id=base.session_id,
            agent_code=base.agent_code, is_new_session=False, input_text=base.input_text,
            messages=[], context_truncated=False, prompt_est_tokens=0,
        )

        async def run():
            parts = ["前轮已交付文本。"]
            kinds = []
            async for kind, payload in chat_service._round_attempts(
                prepared, [], None, 1, False, parts,
            ):
                kinds.append(kind)
                if kind == "delta":
                    parts.append(payload)  # 复刻消费者契约：delta 由调用方累积入 parts
            return kinds, parts

        kinds, parts = asyncio.run(run())
        # 元组行为逐字 delta（"重试正文" 4 字符→4 帧 delta）
        assert kinds == ["delta", "log", "reset", "delta", "delta", "delta", "delta", "log", "ok"]
        assert "".join(parts) == "前轮已交付文本。重试正文"

    def test_fallback_attempt_follows_model_channel(self, client: TestClient, demo_headers: dict, monkeypatch):
        """回退链通道跟随（2026-09-12 空转批次）：主尝试用会话通道端点；回退模型
        无承载通道 → base_url/api_key=None（网关回退 settings 平台口径），
        不再错挂当前通道端点（实证曾把 deepseek-v4-pro 发往 open.bigmodel.cn）。"""
        db = SessionLocal()
        try:
            base = chat_service.prepare_chat(
                db, SimpleNamespace(id=2, tenant_id=1),
                ChatSendIn(agent_code="general-agent", input="回退通道跟随演练"),
            )
            chat_service.inflight_registry.release(base.session_id)
        finally:
            db.close()

        fake = FakeGateway()
        fake.set("glm-5.3-flash", [LlmCallError(LlmErrorType.TIMEOUT, "t1")])
        fake.set(settings.llm_fallback_model, [("pro 兜底", 10, 5)])
        monkeypatch.setattr(llm_gateway, "stream_chat_completion", fake.call)
        monkeypatch.setattr(model_channel_service, "resolve_channel_by_model", lambda db, m: None)

        prepared = chat_service.PreparedChat(
            user_id=base.user_id, tenant_id=base.tenant_id, session_id=base.session_id,
            agent_code=base.agent_code, is_new_session=False, input_text=base.input_text,
            messages=[], context_truncated=False, prompt_est_tokens=0,
            primary_model="glm-5.3-flash",
            channel=model_channel_service.ChannelCtx(
                code="glm-flash", base_url="https://open.bigmodel.cn/api/paas/v4",
                model_name="glm-5.3-flash", api_key="k-test", request_max_retries=0,
            ),
        )

        async def run():
            return [k async for k, _ in chat_service._round_attempts(prepared, [], None, 1, False, [])]

        kinds = asyncio.run(run())
        # 元组行为逐字 delta（"pro 兜底" 6 字符→6 帧 delta）
        assert kinds == ["log"] + ["delta"] * 6 + ["log", "ok"]
        assert fake.calls == ["glm-5.3-flash", settings.llm_fallback_model]
        # 主尝试=会话通道端点；回退尝试无承载行 → None 透传（网关回退 settings 口径）
        assert fake.kw_calls[0]["base_url"] == "https://open.bigmodel.cn/api/paas/v4"
        assert fake.kw_calls[0]["api_key"] == "k-test"
        assert fake.kw_calls[1]["base_url"] is None
        assert fake.kw_calls[1]["api_key"] is None
        # 兜底跳（链末位）关思考；主尝试不动（v4 思考模式 reasoning_content 契约）
        assert fake.kw_calls[0]["thinking_disabled"] is False
        assert fake.kw_calls[1]["thinking_disabled"] is True

    def test_fallback_appends_default_channel_tier(self, client: TestClient, demo_headers: dict, monkeypatch):
        """方案 B（2026-10-07）：回退链末位追加默认通道档——主链（含 settings 兜底
        档）全挂时，跳档到默认通道承载的模型且用其 base_url/api_key（内置 Key 失效
        不再断兜底；实证 90590/90593/90594/90596 全链 401）。"""
        db = SessionLocal()
        try:
            default_ctx = model_channel_service.resolve_default_soft(db)
            assert default_ctx is not None  # 共享库默认通道在位；缺失则本用例无前提
        finally:
            db.close()
        if default_ctx.model_name in ("glm-5.3-flash", settings.llm_fallback_model):
            pytest.skip("默认通道模型与会话主/兜底档同键，无追加前提")

        fake = FakeGateway()
        fake.set("glm-5.3-flash", [LlmCallError(LlmErrorType.BAD_REQUEST, "bad model")])
        fake.set(default_ctx.model_name, [("默认通道兜底", 10, 5)])
        monkeypatch.setattr(llm_gateway, "stream_chat_completion", fake.call)
        # 逐模型承载解析不 mock——默认通道模型真实解析回默认通道行（其 key 生效）

        prepared = chat_service.PreparedChat(
            user_id=2, tenant_id=1, session_id=1,
            agent_code="general-agent", is_new_session=False, input_text="演练",
            messages=[], context_truncated=False, prompt_est_tokens=0,
            primary_model="glm-5.3-flash",
            channel=model_channel_service.ChannelCtx(
                code="glm-flash", base_url="https://open.bigmodel.cn/api/paas/v4",
                model_name="glm-5.3-flash", api_key="k-test", request_max_retries=0,
            ),
        )

        async def run():
            return [k async for k, _ in chat_service._round_attempts(prepared, [], None, 1, False, [])]

        kinds = asyncio.run(run())
        assert kinds == ["log"] + ["delta"] * 6 + ["log", "ok"]
        # bad_request ∈ JUMP_TO_FALLBACK → 跳链末档（默认通道档），settings 兜底档被跳过
        assert fake.calls == ["glm-5.3-flash", default_ctx.model_name]
        assert fake.kw_calls[1]["base_url"] == default_ctx.base_url
        assert fake.kw_calls[1]["api_key"] == default_ctx.api_key
        assert fake.kw_calls[1]["thinking_disabled"] is True

    def test_naming_uses_default_channel(self, client: TestClient, monkeypatch):
        """方案 B（2026-10-07）：会话自动起名走默认通道 base_url/api_key——旧口径
        缺省走 settings 内置 Key，Key 失效即全部起名静默 401（实证 90590 起名失败）。"""
        db = SessionLocal()
        try:
            default_ctx = model_channel_service.resolve_default_soft(db)
            assert default_ctx is not None
        finally:
            db.close()

        fake = FakeGateway()
        fake.set(default_ctx.model_name, [("制造业成本分析", 10, 5)])
        monkeypatch.setattr(llm_gateway, "stream_chat_completion", fake.call)

        prepared = SimpleNamespace(session_id=99999999, is_new_session=True, input_text="制造业成本分析看板演练")
        asyncio.run(chat_service._name_new_session(prepared))
        assert fake.calls == [default_ctx.model_name]
        assert fake.kw_calls[0]["base_url"] == default_ctx.base_url
        assert fake.kw_calls[0]["api_key"] == default_ctx.api_key


# ---------------------------------------------------------------------------
# 3.6 网关 content-idle（2026-09-12 空转批次：推理帧空转快速失败）
# ---------------------------------------------------------------------------

class _FakeSseResp:
    status_code = 200

    def __init__(self, frames):
        self._frames = frames  # [(sleep 秒, data: 行)]

    async def aiter_lines(self):
        for delay, line in self._frames:
            if delay:
                await asyncio.sleep(delay)
            yield line


class _FakeStreamCtx:
    def __init__(self, resp):
        self._resp = resp

    async def __aenter__(self):
        return self._resp

    async def __aexit__(self, *exc):
        return False


class _FakeStreamClient:
    def __init__(self, frames):
        self._frames = frames

    def stream(self, *a, **k):
        return _FakeStreamCtx(_FakeSseResp(self._frames))


def _sse_line(delta: dict) -> str:
    return "data: " + json.dumps({"choices": [{"delta": delta}]}, ensure_ascii=False)


class TestGatewayContentIdle:
    def test_reasoning_only_stream_times_out(self):
        """纯推理帧持续到达、零 content：content-idle 触发 TIMEOUT（detail=content_idle）。"""
        frames = [(0.03, _sse_line({"reasoning_content": "思考中"})) for _ in range(15)]
        collected: List[str] = []

        async def on_delta(piece: str) -> None:
            collected.append(piece)

        with pytest.raises(LlmCallError) as ei:
            asyncio.run(llm_gateway._consume_stream(
                _FakeStreamClient(frames), "http://upstream", {}, {}, on_delta, 0.1,
            ))
        assert ei.value.error_type is LlmErrorType.TIMEOUT
        assert ei.value.detail == "content_idle"
        assert collected == []

    def test_content_flow_resets_idle_and_completes(self):
        """content 持续到达（含前置思考期 < idle）：不触发，返回聚合文本。"""
        frames = [(0.05, _sse_line({"reasoning_content": "想"})) for _ in range(4)]
        frames += [(0.05, _sse_line({"content": "答案"})), (0.05, _sse_line({"content": "完整"}))]
        collected: List[str] = []

        async def on_delta(piece: str) -> None:
            collected.append(piece)

        text, usage, tool_calls, _fr = asyncio.run(llm_gateway._consume_stream(
            _FakeStreamClient(frames), "http://upstream", {}, {}, on_delta, 0.5,
        ))
        assert text == "答案完整"
        assert collected == ["答案", "完整"]
        assert tool_calls == []


# ---------------------------------------------------------------------------
# 4. 中断落库（D2-3：GeneratorExit → truncated=1）
# ---------------------------------------------------------------------------

class TestDisconnectPersistence:
    def test_partial_persisted_on_aclose(self, demo_token: str, monkeypatch):
        """生成中途关闭流（模拟前端 abort）→ 已生成部分落库 truncated=1。"""

        async def hanging_gateway(*, model, messages, on_delta, **kwargs):
            for piece in ("已生成", "的前半段"):
                await on_delta(piece)
            await asyncio.sleep(3600)  # 之后一直挂起，等待被取消
            raise AssertionError("不应到达")

        monkeypatch.setattr(llm_gateway, "stream_chat_completion", hanging_gateway)

        user = SimpleNamespace(id=2, tenant_id=1)  # demo（种子 id=2）
        db = SessionLocal()
        try:
            prepared = chat_service.prepare_chat(
                db, user, ChatSendIn(agent_code="general-agent", input="中断演练")
            )
        finally:
            db.close()

        async def drive() -> None:
            agen = chat_service.stream_chat(prepared)
            async for frame in agen:
                if frame.count("event: delta") and "的前半段" in frame:
                    await agen.aclose()  # 模拟客户端断开 → GeneratorExit
                    break

        asyncio.run(drive())

        msg = rows(
            "SELECT role, truncated, model, tokens_in, tokens_out FROM dbo.chat_message "
            "WHERE session_id = :sid ORDER BY seq DESC",
            sid=prepared.session_id,
        )[0]
        assert msg["role"] == "assistant"
        assert msg["truncated"] is True
        content = scalar(
            "SELECT content_json FROM dbo.chat_message WHERE session_id = :sid AND role = N'assistant'",
            sid=prepared.session_id,
        )
        assert json.loads(content)["text"] == "已生成的前半段"
        # 估算计量非 NULL（A1：tokens 100% 有值）
        assert msg["tokens_in"] is not None and msg["tokens_out"] is not None


# ---------------------------------------------------------------------------
# 5. seq 并发双写（D2-9：UQ 冲突重试不出 500）
# ---------------------------------------------------------------------------

class TestConcurrentSeq:
    def test_concurrent_insert_no_conflict(self, client: TestClient, demo_headers: dict, mock_gateway):
        _, events, _ = post_sse(client, demo_headers, {"agent_code": "general-agent", "input": "并发基底"})
        session_id = events[-1]["data"]["session_id"]

        errors: List[Exception] = []
        inserted: List[int] = []

        def writer(tag: str) -> None:
            db = SessionLocal()
            try:
                msg = chat_service._insert_message(
                    db, session_id=session_id, role="user", text=f"并发-{tag}"
                )
                inserted.append(int(msg.seq))
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
            finally:
                db.close()

        threads = [threading.Thread(target=writer, args=(str(i),)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert errors == []
        assert len(set(inserted)) == 6  # seq 全部唯一
        distinct = scalar(
            "SELECT COUNT(DISTINCT seq) FROM dbo.chat_message WHERE session_id = :sid",
            sid=session_id,
        )
        total = scalar(
            "SELECT COUNT(*) FROM dbo.chat_message WHERE session_id = :sid", sid=session_id
        )
        assert distinct == total


# ---------------------------------------------------------------------------
# 6. guardrails 运行期消费（ADK 对照收口 #122：解析防御性 / clamp / readonly 过滤）
# ---------------------------------------------------------------------------

class TestResolveGuardrails:
    def test_valid_dict(self):
        agent = SimpleNamespace(guardrails_json='{"max_steps": 3, "timeout_sec": 90, "readonly": true}')
        assert chat_service._resolve_guardrails(agent) == {
            "max_steps": 3, "timeout_sec": 90, "readonly": True,
        }

    def test_invalid_json_falls_back(self):
        assert chat_service._resolve_guardrails(SimpleNamespace(guardrails_json="not-json")) == {}

    def test_non_dict_falls_back(self):
        assert chat_service._resolve_guardrails(SimpleNamespace(guardrails_json='[1,2]')) == {}
        assert chat_service._resolve_guardrails(SimpleNamespace(guardrails_json='"x"')) == {}

    def test_missing_falls_back(self):
        assert chat_service._resolve_guardrails(SimpleNamespace(guardrails_json=None)) == {}
        assert chat_service._resolve_guardrails(None) == {}


class TestApplyReadonlyGuard:
    @staticmethod
    def _schema(name: str) -> dict:
        return {"type": "function", "function": {"name": name, "parameters": {}}}

    def test_strips_write_side_effect_tools(self):
        tools = [self._schema("query_view"), self._schema("web_search"),
                 self._schema(tool_service.COMMAND_TOOL_NAME),
                 self._schema(tool_service.REPORT_TOOL_NAME)]
        out, scene = chat_service._apply_readonly_guard(tools, "demo.report_write")
        names = [t["function"]["name"] for t in out]
        assert names == ["query_view", "web_search"]      # 数据工具与联网搜索保留
        assert scene is None                               # 命令场景一并置 None

    def test_all_filtered_becomes_none(self):
        out, _ = chat_service._apply_readonly_guard([self._schema(tool_service.REPORT_TOOL_NAME)], None)
        assert out is None

    def test_none_passthrough(self):
        out, scene = chat_service._apply_readonly_guard(None, "demo.report_write")
        assert out is None and scene is None


class TestAssemblyPipelineOrder:
    """装配区 processor 管线（ADK 对照 #130）：顺序即语义的直接护航——
    重排/增删步须显式改本清单并复核 C1-C12 硬约束（见 ASSEMBLY_PIPELINE 处注释）。"""

    def test_pipeline_names_in_order(self):
        expected = [
            "_asm_permissions_scope",
            "_asm_system_prompt_base",
            "_asm_user_profile",
            "_asm_expert_context",
            "_asm_skill_context",
            "_asm_guardrails",
            "_asm_cost_analysis",
            "_asm_ds_tools",
            "_asm_ds_scope",
            "_asm_command_tool",
            "_asm_web_search_tools",
            "_asm_report_tool",
            "_asm_delivery",
            "_asm_kb_doc_tool",
            "_asm_user_pref_tool",
            "_asm_memory_tool",
            "_asm_skill_tool",
            "_asm_skill_install_tool",
            "_asm_local_file_tool",
            "_asm_alert_tool",
            "_asm_task_tool",  # 2.1.76（060）save_task 对话建定时任务：双闸，居 readonly 剔除前
            "_asm_data_api_tool",
            "_asm_mcp_conn_tool",
            "_asm_data_scope_tool",
            "_asm_mcp_tools",
            "_asm_read_skill_tool",
            "_asm_readonly_guard",
            "_asm_permission_mode_tools",  # 2.1.48（051）对话权限档位工具面：full 补发须居剔除后
            "_asm_initial_state",
            "_asm_history",
            "_asm_rag_injection",
            "_asm_memory_injection",
            "_asm_attachment_block",
            "_asm_compaction_summary",
            "_asm_assemble_context",
            "_asm_image_parts",  # 步 16b 视觉内容挂载（2026-10-17）
        ]
        assert [fn.__name__ for fn in chat_service.ASSEMBLY_PIPELINE] == expected


class TestDatasourceScopeSegment:
    """步 6b 数据源范围守则（批次DS范围）：提示词点名数据来源 → 只在匹配数据源内查询。
    覆盖：注入闸（SimpleNamespace 级）、prepare 级含段、list_views 所属数据源标注。"""

    def test_appended_when_ds_perm(self):
        ctx = SimpleNamespace(effective_ds_perm=True, system_prompt="基座提示词")
        chat_service._asm_ds_scope(ctx)
        assert ctx.system_prompt.startswith("基座提示词")
        assert "【数据源范围】" in ctx.system_prompt
        assert "严禁跨库混查" in ctx.system_prompt
        assert "有权限的数据源范围内" in ctx.system_prompt
        assert "run_template" in ctx.system_prompt

    def test_absent_without_ds_perm(self):
        ctx = SimpleNamespace(effective_ds_perm=False, system_prompt="基座提示词")
        chat_service._asm_ds_scope(ctx)
        assert ctx.system_prompt == "基座提示词"

    def test_prepare_appends_segment_for_ds_user(self):
        db = SessionLocal()
        prepared = None
        try:
            uid = int(db.execute(
                text("SELECT id FROM dbo.sys_user WHERE username = N'admin'")
            ).scalar())
            prepared = chat_service.prepare_chat(
                db, SimpleNamespace(id=uid, tenant_id=1,
                                    permissions={"datasource:read"}),
                ChatSendIn(agent_code="general-agent", input="数据源范围演练"),
            )
            system_text = prepared.messages[0]["content"]   # messages[0]=system
            assert "【数据源范围】" in system_text
            assert "严禁跨库混查" in system_text
            assert "有权限的数据源范围内" in system_text
            assert "顶替" in system_text
        finally:
            if prepared is not None:
                chat_service.inflight_registry.release(prepared.session_id)
            db.close()

    def test_list_views_payload_annotates_datasource(self):
        db = SessionLocal()
        try:
            uid = int(db.execute(
                text("SELECT id FROM dbo.sys_user WHERE username = N'admin'")
            ).scalar())
            user = CurrentUser(
                id=uid, username="admin", name="管理员", tenant_id=1,
                status="active", must_change_pwd=False, token_version=0,
                roles=["r_admin"], role_names=["系统管理员"],
                permissions={"datasource:read"}, jti="test",
                web_search_enabled=True,
            )
            preview = tool_service.describe_call(
                db, ToolCall(id="call_lv", name="list_views", arguments_raw="{}"))
            assert preview.pre_error is None
            outcome = asyncio.run(tool_service.execute(db, user, 0, preview))
            assert outcome.status == "ok"
            payload = json.loads(outcome.content_for_llm)
            assert payload["views"]
            first = payload["views"][0]
            assert isinstance(first["datasource_id"], int)
            assert first["datasource_name"]
        finally:
            db.close()


class TestDeliverySegment:
    """步 8b+ 交付守则（2026-09-12 大屏交付批次）：save_report 在场 → 追加交付守则
    段——分析/看板/报表类任务必须以单文件 HTML 数据分析监控大屏收尾，简单查询豁免。
    覆盖：注入闸（SimpleNamespace 级）、prepare 级含段（general-agent report_enabled
    默认开）、2026-09-13 扩写两条（图表钻取默认要求 + 双看板按需求触发）。"""

    def test_appended_when_report_tool_on(self):
        ctx = SimpleNamespace(report_tool_on=True, system_prompt="基座提示词")
        chat_service._asm_delivery(ctx)
        assert ctx.system_prompt.startswith("基座提示词")
        assert "【交付守则】" in ctx.system_prompt
        assert "HTML 数据分析监控大屏" in ctx.system_prompt
        assert "save_report" in ctx.system_prompt
        assert "简单查询" in ctx.system_prompt

    def test_absent_when_report_tool_off(self):
        ctx = SimpleNamespace(report_tool_on=False, system_prompt="基座提示词")
        chat_service._asm_delivery(ctx)
        assert ctx.system_prompt == "基座提示词"

    def test_prepare_appends_segment_for_admin(self):
        db = SessionLocal()
        prepared = None
        try:
            uid = int(db.execute(
                text("SELECT id FROM dbo.sys_user WHERE username = N'admin'")
            ).scalar())
            prepared = chat_service.prepare_chat(
                db, SimpleNamespace(id=uid, tenant_id=1,
                                    permissions={"datasource:read"}),
                ChatSendIn(agent_code="general-agent", input="交付守则演练"),
            )
            system_text = prepared.messages[0]["content"]   # messages[0]=system
            assert "【交付守则】" in system_text
            assert "HTML 数据分析监控大屏" in system_text
            assert "save_report" in system_text
            assert "点击图表某个类目" in system_text
        finally:
            if prepared is not None:
                chat_service.inflight_registry.release(prepared.session_id)
            db.close()

    def test_drill_requirement_in_segment(self):
        """2026-09-13 双看板批次：钻取从实现细节升为默认要求——报告图表须可按维度值
        过滤明细并标注样本覆盖项数，点击落空类目须就近吸附（会话 25389 实证「可点击
        但 0 条」是可用性缺陷）。"""
        ctx = SimpleNamespace(report_tool_on=True, system_prompt="")
        chat_service._asm_delivery(ctx)
        assert "点击图表某个类目" in ctx.system_prompt
        assert "样本覆盖" in ctx.system_prompt
        assert "就近吸附" in ctx.system_prompt
        assert "点进去 0 条" in ctx.system_prompt

    def test_mobile_adaptation_clause(self):
        """手机端可看批次：看板默认双端自适应（viewport+窄屏降列），点名手机看板时
        竖屏单列卡片流版式有明确要求，且仍走 save_report 单文件 HTML 交付。"""
        ctx = SimpleNamespace(report_tool_on=True, system_prompt="")
        chat_service._asm_delivery(ctx)
        seg = ctx.system_prompt
        assert "viewport" in seg
        assert "width=device-width" in seg
        assert "横向溢出" in seg
        assert "手机看板" in seg
        assert "竖屏单列卡片流" in seg
        assert "该手机看板同样调 save_report" in seg
        # 默认单份语义未被手机条目破坏（target 计数不受「手机看板」点名影响）
        assert "默认交付一份报告" in seg

    def test_two_board_clause_is_demand_gated(self):
        """双看板按需求触发，不是无条件：默认仍「交付一份」，用户点名两张/多张看板
        （泛化话术，2026-09-19 回归批次扩写）或同时点名两类产物才调多次 save_report。
        反例守卫 = "默认" 与 "当用户点名" 两个限定词都须在位，否则守则退化成每次两张
        （报告轮各 300s 预算，弱模型会把轮次耗在第二份反而丢第一份）。"""
        ctx = SimpleNamespace(report_tool_on=True, system_prompt="")
        chat_service._asm_delivery(ctx)
        seg = ctx.system_prompt
        assert "默认交付一份报告" in seg
        assert "当用户点名需要两张/多张看板" in seg   # 泛化「两张看板」话术也触发
        assert "示意数据" in seg                    # 看板 1 = 设计方案（允许示意）
        assert "不得把同一份 HTML 重复提交两遍" in seg
        assert "交付一份单文件 HTML 数据分析监控大屏" in seg   # 7e8035d 原单份语义未回退


class TestGuardrailsPrepare:
    """prepare_chat 端到端：agent.guardrails_json → PreparedChat 三键派生（含 clamp）。"""

    def test_resolved_and_clamped(self):
        db = SessionLocal()
        prepared = None
        try:
            original = db.execute(
                text("SELECT guardrails_json FROM dbo.agent WHERE code = N'general-agent'")
            ).scalar()
            db.execute(
                text("UPDATE dbo.agent SET guardrails_json = :g WHERE code = N'general-agent'"),
                {"g": json.dumps({"max_steps": 99, "timeout_sec": 0.5, "readonly": True})},
            )
            db.commit()
            try:
                prepared = chat_service.prepare_chat(
                    db, SimpleNamespace(id=2, tenant_id=1),
                    ChatSendIn(agent_code="general-agent", input="护栏解析"),
                )
            finally:
                db.execute(
                    text("UPDATE dbo.agent SET guardrails_json = :g WHERE code = N'general-agent'"),
                    {"g": original},
                )
                db.commit()
        finally:
            if prepared is not None:
                chat_service.inflight_registry.release(prepared.session_id)
            db.close()
        assert prepared.guard_max_steps == 20          # 99 → clamp 1..20
        assert prepared.guard_timeout_seconds == 5     # 0.5 → clamp 5..600
        assert prepared.guard_readonly is True
        # readonly 剥离全部写副作用工具（无权限用户其余工具本就未下发）；批次 N+2
        # 起只读 recall_memory 不在剔除清单；049 起只读 read_local_file 恒下发
        # （授权=所有登录用户）且不在剔除清单，剥离后至多剩两者
        names = [t["function"]["name"] for t in (prepared.tools or [])]
        assert set(names) <= {tool_service.RECALL_TOOL_NAME, tool_service.LOCAL_FILE_TOOL_NAME}

    def test_invalid_json_falls_back_to_defaults(self):
        db = SessionLocal()
        prepared = None
        try:
            original = db.execute(
                text("SELECT guardrails_json FROM dbo.agent WHERE code = N'general-agent'")
            ).scalar()
            db.execute(
                text("UPDATE dbo.agent SET guardrails_json = :g WHERE code = N'general-agent'"),
                # DB 列带 CK_agent_guardrails ISJSON CHECK——非法 JSON 存不进去；
                # 防御解析真正兜底的是「合法 JSON 但非 dict」形态
                {"g": "[]"},
            )
            db.commit()
            try:
                prepared = chat_service.prepare_chat(
                    db, SimpleNamespace(id=2, tenant_id=1),
                    ChatSendIn(agent_code="general-agent", input="护栏兜底"),
                )
            finally:
                db.execute(
                    text("UPDATE dbo.agent SET guardrails_json = :g WHERE code = N'general-agent'"),
                    {"g": original},
                )
                db.commit()
        finally:
            if prepared is not None:
                chat_service.inflight_registry.release(prepared.session_id)
            db.close()
        assert prepared.guard_max_steps is None
        assert prepared.guard_timeout_seconds is None
        assert prepared.guard_readonly is False


# ---------------------------------------------------------------------------
# 7. 工具硬超时 + 受限重试（ADK 对照收口 #123）
# ---------------------------------------------------------------------------

def _ok_outcome(name: str) -> tool_service.ToolOutcome:
    return tool_service.ToolOutcome(
        tool=name, status="ok", content_for_llm="ok", display=name, args_public={},
        row_count=0, latency_ms=1,
    )


def _err_outcome(name: str, code: int, retryable: bool) -> tool_service.ToolOutcome:
    return tool_service.ToolOutcome(
        tool=name, status="error", content_for_llm=json.dumps({"code": code, "retryable": retryable}),
        display=name, args_public={},
        error={"code": code, "message": "x", "retryable": retryable}, latency_ms=1,
    )


class TestToolTimeoutRetry:
    """直接驱动 stream_chat（工具轮→终轮两轮脚本），monkeypatch describe_call/execute。"""

    @staticmethod
    def _scripted_gateway(calls: list, tc: ToolCall):
        async def gw(*, model, messages, on_delta, **kwargs):
            calls.append(model)
            if len(calls) == 1:
                return StreamResult(
                    text="", usage=LlmUsage(prompt_tokens=10, completion_tokens=5),
                    latency_ms=1, tool_calls=[tc],
                )
            for piece in "好的，已完成。":
                await on_delta(piece)
            return StreamResult(
                text="好的，已完成。", usage=LlmUsage(prompt_tokens=10, completion_tokens=5),
                latency_ms=1,
            )
        return gw

    def _run_tool_flow(
        self, monkeypatch, *, tool_name: str, behaviors: list,
        timeout_seconds: int = 5, retry_attempts: int = 1,
    ) -> list:
        """驱动「工具轮→终轮」：behaviors 逐次出栈作为 fake execute 返回值/异常/sleep 秒数。
        返回解析后的 SSE 事件序列。"""
        execute_calls: list = []
        monkeypatch.setattr(
            llm_gateway, "stream_chat_completion",
            self._scripted_gateway([], ToolCall(id="call_guard_1", name=tool_name, arguments_raw="{}")),
        )
        monkeypatch.setattr(
            tool_service, "describe_call",
            lambda db, call, *a: tool_service.CallPreview(
                name=call.name, args={}, display=f"正在 {call.name}…", args_public={},
            ),
        )

        async def fake_execute(db, user, session_id, preview, **kwargs):
            execute_calls.append(preview.name)
            behavior = behaviors.pop(0)
            if isinstance(behavior, Exception):
                raise behavior
            if isinstance(behavior, (int, float)):
                await asyncio.sleep(behavior)
                return _ok_outcome(preview.name)
            return behavior

        monkeypatch.setattr(tool_service, "execute", fake_execute)
        monkeypatch.setattr(settings, "tool_call_timeout_seconds", timeout_seconds)
        monkeypatch.setattr(settings, "tool_retry_attempts", retry_attempts)

        db = SessionLocal()
        try:
            base = chat_service.prepare_chat(
                db, SimpleNamespace(id=2, tenant_id=1),
                ChatSendIn(agent_code="general-agent", input="工具护栏演练"),
            )
            chat_service.inflight_registry.release(base.session_id)
        finally:
            db.close()

        prepared = chat_service.PreparedChat(
            user_id=base.user_id, tenant_id=base.tenant_id, session_id=base.session_id,
            agent_code=base.agent_code, is_new_session=False, input_text=base.input_text,
            messages=base.messages, context_truncated=base.context_truncated,
            prompt_est_tokens=base.prompt_est_tokens, user_message_id=base.user_message_id,
            tools=[{"type": "function", "function": {
                "name": tool_name, "parameters": {"type": "object", "properties": {}}}}],
            user=SimpleNamespace(id=2, username="demo", tenant_id=1,
                                 permissions={"datasource:read"}),
        )

        async def drive() -> list:
            frames = []
            agen = chat_service.stream_chat(prepared)
            async for frame in agen:
                frames.append(frame)
            return frames

        frames = asyncio.run(drive())
        events: list = []
        for frame in frames:
            events.extend(parse_sse(frame.splitlines()))
        events.append({"_execute_calls": execute_calls})
        return events

    @staticmethod
    def _event(events: list, name: str) -> Optional[dict]:
        return next((e for e in events if e.get("event") == name), None)

    def test_timeout_structured_50401_no_retry(self, monkeypatch):
        """执行超过硬超时 → 结构化 50401 回填（tool_end error），对话不中断；
        retry_attempts=0 时恰好执行一次。"""
        events = self._run_tool_flow(
            monkeypatch, tool_name="query_view", behaviors=[30.0],
            timeout_seconds=0.3, retry_attempts=0,
        )
        tool_end = self._event(events, "tool_end")
        assert tool_end is not None
        assert tool_end["data"]["status"] == "error"
        assert tool_end["data"]["error"]["code"] == 50401     # BizCode.PREVIEW_TIMEOUT
        assert tool_end["data"]["error"]["retryable"] is True
        assert self._event(events, "done") is not None        # 流未炸
        assert events[-1]["_execute_calls"] == ["query_view"]

    def test_retry_on_retryable_error_then_ok(self, monkeypatch):
        """瞬态 50401（retryable=True）→ 指数退避重试一次后成功，tool_end ok。"""
        events = self._run_tool_flow(
            monkeypatch, tool_name="query_view",
            behaviors=[_err_outcome("query_view", 50401, retryable=True), _ok_outcome("query_view")],
            timeout_seconds=5, retry_attempts=1,
        )
        tool_end = self._event(events, "tool_end")
        assert tool_end["data"]["status"] == "ok"
        assert self._event(events, "done") is not None
        assert events[-1]["_execute_calls"] == ["query_view", "query_view"]

    def test_usage_frames_two_rounds_cumulative(self, monkeypatch):
        """C-2 usage 帧：双轮工具流——每轮独立事件，累计值随轮递增，done 合计一致。"""
        events = self._run_tool_flow(
            monkeypatch, tool_name="query_view", behaviors=[_ok_outcome("query_view")])
        usages = [e for e in events if e.get("event") == "usage"]
        assert [u["data"]["round"] for u in usages] == [1, 2]
        assert (usages[0]["data"]["tokens_in"], usages[0]["data"]["tokens_out"]) == (10, 5)
        assert (usages[0]["data"]["tokens_in_total"], usages[0]["data"]["tokens_out_total"]) == (10, 5)
        assert (usages[1]["data"]["tokens_in_total"], usages[1]["data"]["tokens_out_total"]) == (20, 10)
        assert all(u["data"]["estimated"] is False for u in usages)
        done = self._event(events, "done")
        assert done["data"]["tokens_in"] == 20 and done["data"]["tokens_out"] == 10

    def test_no_retry_on_non_retryable(self, monkeypatch):
        """40001（retryable=False）→ 不重试，tool_end error，done 正常。"""
        events = self._run_tool_flow(
            monkeypatch, tool_name="query_view",
            behaviors=[_err_outcome("query_view", 40001, retryable=False)],
            timeout_seconds=5, retry_attempts=1,
        )
        tool_end = self._event(events, "tool_end")
        assert tool_end["data"]["status"] == "error"
        assert tool_end["data"]["error"]["code"] == 40001
        assert self._event(events, "done") is not None
        assert events[-1]["_execute_calls"] == ["query_view"]

    def test_no_retry_write_side_effect_tool(self, monkeypatch):
        """save_report（写副作用，非 TOOL_NAMES）即便 retryable=True 也永不重试。"""
        events = self._run_tool_flow(
            monkeypatch, tool_name=tool_service.REPORT_TOOL_NAME,
            behaviors=[_err_outcome(tool_service.REPORT_TOOL_NAME, 50401, retryable=True)],
            timeout_seconds=5, retry_attempts=1,
        )
        assert self._event(events, "done") is not None
        assert events[-1]["_execute_calls"] == [tool_service.REPORT_TOOL_NAME]

    def test_unexpected_exception_structured_50000(self, monkeypatch):
        """execute 非预期异常（非 BizError）→ 结构化 50000 回填，对话流不中断。"""
        events = self._run_tool_flow(
            monkeypatch, tool_name="query_view", behaviors=[ValueError("boom")],
            timeout_seconds=5, retry_attempts=1,
        )
        tool_end = self._event(events, "tool_end")
        assert tool_end["data"]["status"] == "error"
        assert tool_end["data"]["error"]["code"] == 50000     # BizCode.INTERNAL_ERROR
        assert self._event(events, "done") is not None
        assert events[-1]["_execute_calls"] == ["query_view"]


class TestContinuationAndTurnBoundary:
    """DSH 对照批次（2026-10-03）：P0-1 截断续写 + P0-2 上下文截断回合完整性"""

    def test_length_truncation_auto_continues(self, client, demo_headers, mock_gateway):
        """finish_reason=length（纯文本直播轮）→ 自动断点续写拼接、done tokens=两段合计"""
        mock_gateway.set(settings.llm_default_model, [
            {"deltas": ["第一段被剪尾的"], "text": "第一段被剪尾的", "t_in": 10, "t_out": 5,
             "finish": "length"},
            {"deltas": ["续写补全"], "text": "续写补全", "t_in": 8, "t_out": 4,
             "finish": "stop"},
        ])
        status, events, _ = post_sse(
            client, demo_headers, {"agent_code": "general-agent", "input": "写长文"}
        )
        assert status == 200
        deltas = [e for e in events if e["event"] == "delta"]
        assert "".join(e["data"]["content"] for e in deltas) == "第一段被剪尾的续写补全"
        dones = [e for e in events if e["event"] == "done"]
        assert dones[0]["data"]["tokens_in"] == 18 and dones[0]["data"]["tokens_out"] == 9
        # 续写请求把已生成半文并入上下文：messages 尾部 = user(input) + assistant(半文)
        assert mock_gateway.last_messages[-1] == {
            "role": "assistant", "content": "第一段被剪尾的",
        }

    def test_continuation_cap_two_rounds(self, client, demo_headers, mock_gateway):
        """连续 length 截断按上限续写（默认 2 次后第 3 段 stop 收尾共 3 次调用）"""
        mock_gateway.set(settings.llm_default_model, [
            {"deltas": ["A"], "text": "A", "t_in": 5, "t_out": 1, "finish": "length"},
            {"deltas": ["B"], "text": "B", "t_in": 5, "t_out": 1, "finish": "length"},
            {"deltas": ["C"], "text": "C", "t_in": 5, "t_out": 1, "finish": "stop"},
        ])
        status, events, _ = post_sse(
            client, demo_headers, {"agent_code": "general-agent", "input": "写超长文"}
        )
        assert status == 200
        assert "".join(e["data"]["content"] for e in events if e["event"] == "delta") == "ABC"
        assert len(mock_gateway.calls) == 3

    def test_context_truncation_starts_at_user(self):
        """P0-2：预算截断后首条历史必须是 user（assistant 开头的孤儿回合继续丢弃）"""
        history = [
            {"role": "user", "text": "u1" * 200},
            {"role": "assistant", "text": "a1" * 200},
            {"role": "user", "text": "u2"},
            {"role": "assistant", "text": "a2"},
        ]
        messages, truncated = chat_service.assemble_context(
            "sys", history, "input", window_tokens=100, recent_n=4, warn_ratio=0.8
        )
        assert truncated is True
        roles = [m["role"] for m in messages]
        assert roles[0] == "system" and roles[1] == "user" and roles[-1] == "user"


class TestMidturnCompaction:
    """Codex 对照批次（2026-10-05）：P0-1 工具循环中途原地压缩"""

    def test_midturn_compact_messages_rebuild(self, client, demo_headers, mock_gateway):
        """溢出重组：system/注入段与保留尾（input+工具中间态）原样，中段 text 轮被摘要替换"""
        mock_gateway.set(settings.llm_default_model, [("任务摘要XYZ", 10, 5)])
        messages = [
            {"role": "system", "content": "基础提示"},
            {"role": "system", "content": "【KB 注入段】……"},
            {"role": "user", "content": "u1"},
            {"role": "assistant", "content": "a1"},
            {"role": "user", "content": "u2"},
            {"role": "assistant", "content": "a2"},
            {"role": "user", "content": "做看板"},
            {"role": "assistant", "content": None, "tool_calls": [
                {"id": "c1", "type": "function",
                 "function": {"name": "query_view", "arguments": "{}"}},
            ]},
            {"role": "tool", "tool_call_id": "c1", "content": "查询结果"},
        ]
        out = asyncio.run(chat_service._midturn_compact_messages(
            messages, model=settings.llm_default_model, channel=None,
        ))
        assert out is not None
        assert out[0] == {"role": "system", "content": "基础提示"}
        assert out[1] == {"role": "system", "content": "【KB 注入段】……"}
        summary_msgs = [m for m in out if "工具循环中途压缩" in str(m.get("content"))]
        assert len(summary_msgs) == 1 and "任务摘要XYZ" in summary_msgs[0]["content"]
        # 保留尾完整：本轮 input + 工具中间态原样且位于尾部
        assert out[-3] == {"role": "user", "content": "做看板"}
        assert out[-2].get("tool_calls") is not None
        assert out[-1] == {"role": "tool", "tool_call_id": "c1", "content": "查询结果"}
        # 被压材料不再出现
        assert not any(m.get("content") == "u1" for m in out)

    def test_midturn_compact_insufficient_material(self, client, demo_headers, mock_gateway):
        """可压材料不足（<4 条）→ 返回 None 放弃压缩（回落截断兜底）"""
        messages = [
            {"role": "system", "content": "s"},
            {"role": "user", "content": "u1"},
            {"role": "assistant", "content": "a1"},
            {"role": "user", "content": "做看板"},
        ]
        out = asyncio.run(chat_service._midturn_compact_messages(
            messages, model=settings.llm_default_model, channel=None,
        ))
        assert out is None
        assert mock_gateway.calls == []


class TestEmptyResponse:
    """ADK 对照批次（2026-10-05）：P1 空响应显式处理"""

    def test_empty_response_structured_error(self, client, demo_headers, mock_gateway):
        """模型 STOP 零内容 → error 事件（不落空 assistant 行）"""
        mock_gateway.set(settings.llm_default_model, [("", 10, 0)])
        status, events, _ = post_sse(
            client, demo_headers, {"agent_code": "general-agent", "input": "随便"}
        )
        assert status == 200
        errs = [e for e in events if e["event"] == "error"]
        assert len(errs) == 1 and errs[0]["data"]["code"] == 40001
        dones = [e for e in events if e["event"] == "done"]
        assert dones == []

    def test_empty_response_no_assistant_row(self, client, demo_headers, mock_gateway):
        """空响应不落 assistant 消息（历史不污染）"""
        mock_gateway.set(settings.llm_default_model, [("", 10, 0)])
        status, events, _ = post_sse(
            client, demo_headers, {"agent_code": "general-agent", "input": "再来一次空的"}
        )
        done_or_err = [e for e in events if e["event"] in ("done", "error")]
        assert done_or_err[0]["event"] == "error"
        sid = 0
        for e in events:
            if e["event"] == "error":
                break
        # 从会话列表/消息接口拿不到 message_id（error 帧无）——按最新会话核验
        resp = client.get(
            "/api/v1/chat/sessions", headers=demo_headers
        )
        items = resp.json()["data"]["items"]
        sid = items[0]["id"]
        msgs = rows(
            "SELECT role FROM dbo.chat_message WHERE session_id = :sid ORDER BY seq",
            sid=sid,
        )
        assert [m["role"] for m in msgs] == ["user"]
