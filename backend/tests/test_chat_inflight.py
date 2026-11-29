"""迭代 3 / T03：P2-1 在飞互斥用例（D3-7，契约 §7.4）。

覆盖：
- 同会话在飞流生成中发第二条 → 40903「上一条回复生成中，请稍候」（流前 JSON 信封，非 SSE error）
- 40903 在 user 消息落库前拦截：库内消息序严格 user→assistant 交替（无 user,user 破缺，
  对照迭代 2 P2-1 缺陷现场）
- stream_chat 完成（done）后释放：同会话可再发
- 不同会话并行不互斥（互斥键=session_id）
- TTL 防呆：残留条目 monotonic 过期后自动失效（LocalInFlightRegistry 单测）
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from typing import List, Optional

import pytest
from sqlalchemy import text

from app.core.config import settings
from app.core.database import SessionLocal
from app.services import llm_gateway
from app.services.chat_inflight import LocalInFlightRegistry
from app.services.llm_gateway import LlmUsage, StreamResult

CHAT_URL = "/api/v1/chat/completions"


class SlowGateway:
    """慢生成 mock 网关：entered 置位后 delay 秒再产出（模拟「回复生成中」窗口）。"""

    def __init__(self, delay: float = 3.0) -> None:
        self.delay = delay
        self.entered = threading.Event()

    async def call(self, *, model, messages, on_delta, **kwargs) -> StreamResult:
        self.entered.set()
        await asyncio.sleep(self.delay)
        await on_delta("回复")
        return StreamResult(
            text="回复",
            usage=LlmUsage(prompt_tokens=5, completion_tokens=2),
            latency_ms=int(self.delay * 1000),
        )


@pytest.fixture
def slow_gateway(monkeypatch) -> SlowGateway:
    gateway = SlowGateway(delay=3.0)
    monkeypatch.setattr(llm_gateway, "stream_chat_completion", gateway.call)
    return gateway


def parse_sse(lines) -> List[dict]:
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


def post_sse(client, headers: dict, payload: dict) -> tuple:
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
        return db.execute(text(sql), params).all()
    finally:
        db.close()


def _latest_demo_session_id() -> int:
    return int(scalar(
        "SELECT MAX(id) FROM dbo.chat_session "
        "WHERE user_id = (SELECT id FROM dbo.sys_user WHERE username = N'demo')"
    ))


class TestInFlightMutex:
    """同会话在飞互斥（40903）。"""

    def test_second_same_session_40903_and_message_order(
        self, client, demo_headers, slow_gateway
    ):
        box: dict = {}

        def first():
            box["result"] = post_sse(
                client, demo_headers, {"input": "第一问", "agent_code": "general-agent"}
            )

        thread = threading.Thread(target=first)
        thread.start()
        assert slow_gateway.entered.wait(timeout=5), "首条流未进入生成中"
        session_id = _latest_demo_session_id()

        # 在飞中发第二条（同会话）→ 40903 流前 JSON 信封
        resp = client.post(
            CHAT_URL, json={"input": "第二问", "session_id": session_id}, headers=demo_headers
        )
        assert resp.status_code == 409
        assert resp.json() == {
            "code": 40903,
            "message": "上一条回复生成中，请稍候",
            "data": None,
        }

        thread.join(timeout=15)
        status, events, _ = box["result"]
        assert status == 200
        assert events[-1]["event"] == "done"

        # 消息序：40903 在 user 落库前拦截 → 严格 user→assistant（无 user,user 破缺）；
        # D4-7 明示口径：交替断言按 role∈{user,assistant} 过滤后判定（tool 行不参与交替）
        roles = [
            r[0]
            for r in rows(
                "SELECT role FROM dbo.chat_message WHERE session_id = :sid "
                "AND role IN (N'user', N'assistant') ORDER BY seq",
                sid=session_id,
            )
        ]
        assert roles == ["user", "assistant"]

        # done 后已释放：同会话可再发（slow_gateway 第二次调用仍走 mock，3s 完成）
        status2, events2, _ = post_sse(
            client, demo_headers, {"input": "第三问", "session_id": session_id}
        )
        assert status2 == 200
        assert events2[-1]["event"] == "done"
        roles = [
            r[0]
            for r in rows(
                "SELECT role FROM dbo.chat_message WHERE session_id = :sid "
                "AND role IN (N'user', N'assistant') ORDER BY seq",
                sid=session_id,
            )
        ]
        assert roles == ["user", "assistant", "user", "assistant"]

    def test_different_sessions_parallel(self, client, demo_headers, slow_gateway):
        """互斥键=session_id：同用户不同会话可并行（双标签场景）。"""
        box: dict = {}

        def first():
            box["result"] = post_sse(
                client, demo_headers, {"input": "会话A", "agent_code": "general-agent"}
            )

        thread = threading.Thread(target=first)
        thread.start()
        assert slow_gateway.entered.wait(timeout=5)

        # 并行新开一个会话（不同 session_id，不应互斥）
        status2, events2, _ = post_sse(
            client, demo_headers, {"input": "会话B", "agent_code": "general-agent"}
        )
        thread.join(timeout=15)

        status1, events1, _ = box["result"]
        assert status1 == 200 and events1[-1]["event"] == "done"
        assert status2 == 200 and events2[-1]["event"] == "done"


class TestInFlightRegistryUnit:
    """LocalInFlightRegistry 单测（TTL 防呆与释放语义）。"""

    def test_ttl_residue_auto_expire(self):
        registry = LocalInFlightRegistry(ttl_seconds=settings.chat_inflight_ttl_seconds)
        assert registry.acquire(42) is True
        assert registry.acquire(42) is False  # 占用中

        # 模拟崩溃残留：把占用时间拨到 TTL 之前 → 自动失效可再获取
        registry._items[42] = time.monotonic() - (settings.chat_inflight_ttl_seconds + 1)
        assert registry.acquire(42) is True

        registry.release(42)
        assert registry.acquire(42) is True
        registry.release(42)
        registry.release(42)  # 幂等
