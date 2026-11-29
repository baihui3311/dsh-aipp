"""长会话滚动摘要压缩测试（#125 ADK 对照收口）。

覆盖：
- 切分边界纯函数：keep 内不压 / 保留段起点对齐 user / 孤儿形态不压
- assemble_context 摘要注入位置与 est 预算核算（摘要永不被丢最旧截断）
- prepare_chat 消费：seq>summary_seq 增量历史 + 摘要 system 消息注入
- E2E：done 帧后台任务按真实 tokens 触发 → summary/summary_seq 落库 →
  下轮上下文含摘要不含已压缩段；开关关闭不触发；摘要失败静默不阻断
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import List

import pytest
from sqlalchemy import text

from app.core.config import settings
from app.core.database import SessionLocal
from app.schemas.chat import ChatSendIn
from app.services import chat_service, llm_gateway
from app.services.llm_gateway import LlmCallError, LlmErrorType

from tests.test_chat import FakeGateway, parse_sse, rows, scalar


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _msg(role: str, seq: int, content: str) -> SimpleNamespace:
    return SimpleNamespace(role=role, seq=seq, content_json=json.dumps({"text": content}))


def _turns(count: int, start_seq: int = 1) -> List[SimpleNamespace]:
    """user/assistant 交替的完整回合序列（每回合 user 起 assistant 终）。"""
    out: List[SimpleNamespace] = []
    seq = start_seq
    for i in range(count):
        out.append(_msg("user", seq, f"u{i}-{seq}"))
        seq += 1
        out.append(_msg("assistant", seq, f"a{i}-{seq}"))
        seq += 1
    return out


def _create_session_with_history(user_id: int, turn_count: int) -> int:
    """直插测试会话 + 交替历史消息（水位线夹具会话结束统一清理）。"""
    db = SessionLocal()
    try:
        result = db.execute(
            text(
                "INSERT INTO dbo.chat_session (tenant_id, user_id, agent_code, title, "
                "summary, summary_seq, status, source) "
                "OUTPUT INSERTED.id "
                "VALUES (1, :uid, N'general-agent', N'压缩测试', NULL, NULL, N'active', N'user')"
            ),
            {"uid": user_id},
        )
        session_id = result.scalar()
        seq = 1
        for i in range(turn_count):
            for role, content in (("user", f"旧问题{i}-seq{seq}"),
                                  ("assistant", f"旧回答{i}-seq{seq + 1}")):
                db.execute(
                    text(
                        "INSERT INTO dbo.chat_message (session_id, seq, role, msg_type, "
                        "content_json) VALUES (:sid, :seq, :role, N'text', :cj)"
                    ),
                    {"sid": session_id, "seq": seq, "role": role,
                     "cj": json.dumps({"text": content}, ensure_ascii=False)},
                )
                seq += 1
        db.commit()
        return int(session_id)
    finally:
        db.close()


def _get_session_row(session_id: int) -> dict:
    data = rows(
        "SELECT summary, summary_seq FROM dbo.chat_session WHERE id = :sid",
        sid=session_id,
    )
    return data[0] if data else {}


def _demo_user_id() -> int:
    return int(scalar("SELECT id FROM dbo.sys_user WHERE username = N'demo'"))


async def _drain_compaction_tasks() -> None:
    """等待后台压缩任务结束（E2E 直驱后；生产 loop 常驻无需此步）。"""
    for _ in range(2000):
        pending = [t for t in chat_service._COMPACTION_TASKS if not t.done()]
        if not pending:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("后台压缩任务未在超时内结束")


# ---------------------------------------------------------------------------
# 1. 切分边界纯函数（无 DB）
# ---------------------------------------------------------------------------

class TestBuildCompactionBoundary:
    def test_no_compact_within_keep(self):
        assert chat_service._build_compaction_boundary(_turns(3), keep=6) is None

    def test_boundary_aligns_to_full_rounds(self):
        # 5 回合=10 条，keep=4 → 起点 index6（恰好 user，无回退）
        rows_list = _turns(5)
        compact = chat_service._build_compaction_boundary(rows_list, keep=4)
        assert compact is not None
        assert compact[0].role == "user" and compact[-1].role == "assistant"
        assert [r.seq for r in compact] == [1, 2, 3, 4, 5, 6]

    def test_boundary_backtracks_to_user(self):
        # keep=3 → 起点 index7（assistant）→ 回退至 index6（user），压缩段 6 条
        rows_list = _turns(5)
        compact = chat_service._build_compaction_boundary(rows_list, keep=3)
        assert compact is not None
        assert compact[0].role == "user" and compact[-1].role == "assistant"
        assert [r.seq for r in compact] == [1, 2, 3, 4, 5, 6]

    def test_orphan_head_not_compacted(self):
        # 头部孤儿 assistant（异常数据形态）→ 压缩段无法 user 始 → 不压
        rows_list = [_msg("assistant", 1, "孤儿")] + _turns(5, start_seq=2)
        assert chat_service._build_compaction_boundary(rows_list, keep=4) is None


# ---------------------------------------------------------------------------
# 2. assemble_context 摘要注入（纯函数）
# ---------------------------------------------------------------------------

class TestAssembleContextSummary:
    def test_summary_position_between_kb_and_history(self):
        messages, truncated = chat_service.assemble_context(
            "系统提示词",
            [{"role": "user", "text": "旧问"}, {"role": "assistant", "text": "旧答"}],
            "新输入",
            injected_context="<!--KB_CONTEXT:BEGIN-->知识<!--KB_CONTEXT:END-->",
            compaction_summary="此前讨论了报表口径",
        )
        assert truncated is False
        assert messages[0]["content"] == "系统提示词"
        assert "KB_CONTEXT" in messages[1]["content"]
        assert "此前讨论了报表口径" in messages[2]["content"]
        assert messages[3] == {"role": "user", "content": "旧问"}
        assert messages[-1] == {"role": "user", "content": "新输入"}

    def test_summary_never_dropped_by_overflow(self):
        # 窗口极小：摘要超预算也不会被丢（丢的只有 history），与 injected 同待遇
        messages, truncated = chat_service.assemble_context(
            "s",
            [{"role": "user", "text": "x" * 500}, {"role": "assistant", "text": "y" * 500}],
            "新输入",
            compaction_summary="关键事实" * 50,
            window_tokens=50,
            recent_n=20,
        )
        joined = "\n".join(m["content"] for m in messages)
        assert "关键事实" in joined
        assert truncated is True


# ---------------------------------------------------------------------------
# 3. prepare_chat 消费摘要与增量历史（DB 集成）
# ---------------------------------------------------------------------------

class TestPrepareConsumesSummary:
    def test_history_filtered_and_summary_injected(self):
        user_id = _demo_user_id()
        session_id = _create_session_with_history(user_id, turn_count=4)
        db = SessionLocal()
        try:
            db.execute(
                text("UPDATE dbo.chat_session SET summary = N'此前讨论了库存口径', "
                     "summary_seq = 4 WHERE id = :sid"),
                {"sid": session_id},
            )
            db.commit()
        finally:
            db.close()

        db = SessionLocal()
        try:
            prepared = chat_service.prepare_chat(
                db, SimpleNamespace(id=user_id, tenant_id=1),
                ChatSendIn(session_id=session_id, agent_code="general-agent", input="增量问题"),
            )
        finally:
            db.close()
            chat_service.inflight_registry.release(session_id)

        texts = [str(m.get("content", "")) for m in prepared.messages]
        assert any("此前讨论了库存口径" in t for t in texts)
        # 已压缩段（seq≤4）不进上下文，增量段（seq>4）保留
        assert not any("旧问题0" in t for t in texts)
        assert not any("旧问题1" in t for t in texts)
        assert any("旧问题2" in t for t in texts)
        assert any("旧问题3" in t for t in texts)


# ---------------------------------------------------------------------------
# 4. E2E：done 后台压缩任务
# ---------------------------------------------------------------------------

class TestCompactionE2E:
    @pytest.fixture
    def gateway(self, monkeypatch):
        fake = FakeGateway()
        monkeypatch.setattr(llm_gateway, "stream_chat_completion", fake.call)
        return fake

    def _prepare_existing(self, session_id: int, text_in: str):
        db = SessionLocal()
        try:
            return chat_service.prepare_chat(
                db, SimpleNamespace(id=_demo_user_id(), tenant_id=1),
                ChatSendIn(session_id=session_id, agent_code="general-agent", input=text_in),
            )
        finally:
            db.close()

    def test_stream_triggers_compaction(self, demo_token: str, gateway,
                                        monkeypatch):
        monkeypatch.setattr(settings, "chat_compaction_trigger_tokens", 1)
        monkeypatch.setattr(settings, "chat_compaction_keep_recent", 4)
        gateway.set("deepseek-v4-flash", [
            ("增量回答", 100, 10),
            ("压缩摘要-保留关键事实", 50, 5),
        ])
        session_id = _create_session_with_history(_demo_user_id(), turn_count=4)

        prepared = self._prepare_existing(session_id, "长会话增量输入")
        try:
            async def drive():
                async for frame in chat_service.stream_chat(prepared):
                    if "event: done" in frame:
                        break
                await _drain_compaction_tasks()

            asyncio.run(drive())
        finally:
            chat_service.inflight_registry.release(session_id)

        session_row = _get_session_row(session_id)
        assert session_row["summary"] == "压缩摘要-保留关键事实"
        # 压缩段=seq1..6（8 历史+2 本轮=10 条，keep=4，起点 index6 恰 user）
        assert int(session_row["summary_seq"]) == 6

        # 下轮上下文：摘要注入 + 已压缩段不再出现
        prepared2 = self._prepare_existing(session_id, "再来一轮")
        try:
            texts = [str(m.get("content", "")) for m in prepared2.messages]
            assert any("压缩摘要-保留关键事实" in t for t in texts)
            assert not any("旧问题0" in t for t in texts)
            assert any("旧问题3" in t for t in texts)
        finally:
            chat_service.inflight_registry.release(session_id)

    def test_disabled_no_compaction(self, demo_token: str, gateway, monkeypatch):
        monkeypatch.setattr(settings, "chat_compaction_enabled", False)
        monkeypatch.setattr(settings, "chat_compaction_trigger_tokens", 1)
        gateway.set("deepseek-v4-flash", [("回答", 100, 10)])
        session_id = _create_session_with_history(_demo_user_id(), turn_count=4)

        prepared = self._prepare_existing(session_id, "开关关闭输入")
        try:
            async def drive():
                async for frame in chat_service.stream_chat(prepared):
                    if "event: done" in frame:
                        break
                await asyncio.sleep(0.05)

            asyncio.run(drive())
        finally:
            chat_service.inflight_registry.release(session_id)

        session_row = _get_session_row(session_id)
        assert session_row["summary"] is None
        assert session_row["summary_seq"] is None
        assert gateway.calls.count("deepseek-v4-flash") == 1  # 仅对话调用，无摘要调用

    def test_summary_failure_silent(self, demo_token: str, gateway, monkeypatch):
        monkeypatch.setattr(settings, "chat_compaction_trigger_tokens", 1)
        gateway.set("deepseek-v4-flash", [
            ("回答", 100, 10),
            LlmCallError(LlmErrorType.SERVER, "摘要网关故障"),
        ])
        session_id = _create_session_with_history(_demo_user_id(), turn_count=4)

        prepared = self._prepare_existing(session_id, "摘要失败输入")
        try:
            done_seen = False

            async def drive():
                nonlocal done_seen
                async for frame in chat_service.stream_chat(prepared):
                    if "event: done" in frame:
                        done_seen = True
                        break
                await _drain_compaction_tasks()

            asyncio.run(drive())
            assert done_seen
        finally:
            chat_service.inflight_registry.release(session_id)

        session_row = _get_session_row(session_id)
        assert session_row["summary"] is None
        assert session_row["summary_seq"] is None
