"""新会话自动起名 + 装配预取测试（codex 对照批次 N，2026-09-11）。

覆盖：
- 起名 E2E（直驱 stream_chat + drain 后台任务；TestClient 请求作用域结束会丢
  后台任务，不能走 post_sse）：首轮命名成功落库且不落 llm_call_log（task_run
  tokens 对账红线）/ 续轮不触发 / 用户中途改名 CAS 原子放弃 / LLM 失败与空结果
  静默保底 / 热开关与 env kill switch 关闭不触发 / 清洗端到端（引号/脱敏）
- _clean_generated_title 纯函数矩阵（引号/空白/脱敏/钳 30 字/空值）
- _consume_prefetch 单测：值透传 / worker 异常 None / 无预取 None / 超时回落
- 预取 worker 吞异常（future 永不 raise）+ 闸关闭不提交记忆任务
- 预取 A/B 一致性：chat_prefetch_enabled True/False 两次装配 messages/kb_meta/
  prompt_est_tokens 逐位一致（计算函数打桩保证确定性）
"""
from __future__ import annotations

import asyncio
from concurrent.futures import Future
from datetime import datetime
from types import SimpleNamespace
from typing import List, Optional

import pytest
from sqlalchemy import text

from app.core.config import settings
from app.core.database import SessionLocal
from app.schemas.chat import ChatSendIn
from app.services import chat_service, llm_gateway, sys_config_service
from app.services.llm_gateway import LlmCallError, LlmErrorType, LlmUsage, StreamResult

from tests.test_chat import FakeGateway, rows, scalar


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

LONG_INPUT = "这是一个需要自动起名的全新会话首条消息，用来验证后台并行命名与写回。"


def _demo_user_id() -> int:
    return int(scalar("SELECT id FROM dbo.sys_user WHERE username = N'demo'"))


def _prepare_new(text_in: str):
    db = SessionLocal()
    try:
        return chat_service.prepare_chat(
            db, SimpleNamespace(id=_demo_user_id(), tenant_id=1),
            ChatSendIn(session_id=None, agent_code="general-agent", input=text_in),
        )
    finally:
        db.close()


def _prepare_existing(session_id: int, text_in: str):
    db = SessionLocal()
    try:
        return chat_service.prepare_chat(
            db, SimpleNamespace(id=_demo_user_id(), tenant_id=1),
            ChatSendIn(session_id=session_id, agent_code="general-agent", input=text_in),
        )
    finally:
        db.close()


def _session_title(session_id: int):
    data = rows("SELECT title FROM dbo.chat_session WHERE id = :sid", sid=session_id)
    return data[0]["title"] if data else None


async def _drain_naming_tasks() -> None:
    """等待后台起名任务结束（E2E 直驱后；生产 loop 常驻无需此步）。"""
    for _ in range(2000):
        pending = [t for t in chat_service._NAMING_TASKS if not t.done()]
        if not pending:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("后台起名任务未在超时内结束")


def _set_naming_enabled(on: bool) -> None:
    """热开关置位（键缺失则补种，025 DDL 未跑的开发库开箱可测）+ 进程缓存失效。"""
    value = "1" if on else "0"
    db = SessionLocal()
    try:
        updated = db.execute(
            text(
                "UPDATE dbo.sys_config SET cfg_value = :v "
                "WHERE tenant_id = 1 AND group_code = N'chat' "
                "AND cfg_key = N'chat_naming_enabled'"
            ),
            {"v": value},
        ).rowcount
        if not updated:
            db.execute(
                text(
                    "INSERT INTO dbo.sys_config (tenant_id, group_code, cfg_key, "
                    "cfg_value, value_type) "
                    "VALUES (1, N'chat', N'chat_naming_enabled', :v, N'bool')"
                ),
                {"v": value},
            )
        db.commit()
    finally:
        db.close()
    sys_config_service.reset_cache()


@pytest.fixture(autouse=True)
def _restore_naming_config():
    """用例后还原 chat_naming_enabled 原值（键为本次补种则删除），保护种子铁律。"""
    db = SessionLocal()
    try:
        row = db.execute(
            text(
                "SELECT cfg_value FROM dbo.sys_config WHERE tenant_id = 1 "
                "AND group_code = N'chat' AND cfg_key = N'chat_naming_enabled'"
            )
        ).first()
    finally:
        db.close()
    yield
    db = SessionLocal()
    try:
        if row is None:
            db.execute(
                text(
                    "DELETE FROM dbo.sys_config WHERE tenant_id = 1 "
                    "AND group_code = N'chat' AND cfg_key = N'chat_naming_enabled'"
                )
            )
        else:
            db.execute(
                text(
                    "UPDATE dbo.sys_config SET cfg_value = :v WHERE tenant_id = 1 "
                    "AND group_code = N'chat' AND cfg_key = N'chat_naming_enabled'"
                ),
                {"v": row[0]},
            )
        db.commit()
    finally:
        db.close()
    sys_config_service.reset_cache()


class NamingAwareGateway(FakeGateway):
    """主对话沿用 FakeGateway 脚本队列；系统提示含「会话命名助手」的调用路由到
    起名行为队列（起名与主轮并发消费同一 model 队列会竞态弹出，按内容路由消除）。"""

    def __init__(self) -> None:
        super().__init__()
        self.naming_scripts: list = []
        self.naming_calls: List[list] = []
        self.naming_arrived: Optional[asyncio.Event] = None
        self.naming_gate: Optional[asyncio.Event] = None

    async def call(self, *, model, messages, on_delta, **kwargs):
        if "会话命名助手" in str(messages[0].get("content", "")):
            self.naming_calls.append([dict(m) for m in messages])
            if self.naming_arrived is not None:
                self.naming_arrived.set()
            if self.naming_gate is not None:
                await self.naming_gate.wait()
            behavior = (
                self.naming_scripts.pop(0) if self.naming_scripts
                else ("AI生成标题", 10, 5)
            )
            if isinstance(behavior, LlmCallError):
                raise behavior
            text_out, t_in, t_out = behavior
            for piece in text_out:
                await on_delta(piece)
            return StreamResult(
                text=text_out,
                usage=LlmUsage(prompt_tokens=t_in, completion_tokens=t_out),
                latency_ms=7,
            )
        return await super().call(
            model=model, messages=messages, on_delta=on_delta, **kwargs
        )


@pytest.fixture
def naming_gateway(monkeypatch) -> NamingAwareGateway:
    fake = NamingAwareGateway()
    monkeypatch.setattr(llm_gateway, "stream_chat_completion", fake.call)
    return fake


def _run_with_naming(prepared) -> None:
    """直驱 stream_chat 至 done + drain 起名任务 + 释放互斥位（请求外 E2E 模式）。"""

    async def flow():
        async for frame in chat_service.stream_chat(prepared):
            if "event: done" in frame:
                break
        await _drain_naming_tasks()

    try:
        asyncio.run(flow())
    finally:
        chat_service.inflight_registry.release(prepared.session_id)


# ---------------------------------------------------------------------------
# 1. 起名 E2E
# ---------------------------------------------------------------------------

class TestNamingE2E:
    def test_first_turn_names_session(self, naming_gateway, monkeypatch):
        monkeypatch.setenv("M10_CHAT_NAMING_DISABLED", "0")
        _set_naming_enabled(True)
        naming_gateway.set("deepseek-v4-flash", [("主回答", 100, 10)])
        prepared = _prepare_new(LONG_INPUT)
        sid = prepared.session_id

        _run_with_naming(prepared)

        assert _session_title(sid) == "AI生成标题"
        assert len(naming_gateway.naming_calls) == 1
        naming_msgs = naming_gateway.naming_calls[0]
        assert "会话命名助手" in str(naming_msgs[0].get("content", ""))
        assert naming_msgs[-1].get("content") == LONG_INPUT[:2000]
        # 红线：起名调用不落 llm_call_log（主轮 1 行=唯一记录）
        assert int(scalar(
            "SELECT COUNT(*) FROM dbo.llm_call_log WHERE session_id = :sid", sid=sid
        )) == 1

    def test_second_turn_no_rename(self, naming_gateway, monkeypatch):
        monkeypatch.setenv("M10_CHAT_NAMING_DISABLED", "0")
        _set_naming_enabled(True)
        prepared = _prepare_new(LONG_INPUT)
        sid = prepared.session_id

        _run_with_naming(prepared)
        assert len(naming_gateway.naming_calls) == 1

        prepared2 = _prepare_existing(sid, "续轮输入不触发命名")
        _run_with_naming(prepared2)
        assert len(naming_gateway.naming_calls) == 1  # 未新增起名调用
        assert _session_title(sid) == "AI生成标题"

    def test_rename_protection_cas(self, naming_gateway, monkeypatch):
        monkeypatch.setenv("M10_CHAT_NAMING_DISABLED", "0")
        _set_naming_enabled(True)
        naming_gateway.naming_arrived = asyncio.Event()
        naming_gateway.naming_gate = asyncio.Event()
        prepared = _prepare_new(LONG_INPUT)
        sid = prepared.session_id

        async def flow():
            async def rename_later():
                # 命名调用已进入（起名任务阻塞在 gate）→ 窗口内改名 → 放行
                await naming_gateway.naming_arrived.wait()
                db = SessionLocal()
                try:
                    db.execute(
                        text(
                            "UPDATE dbo.chat_session SET title = N'用户改名标题' "
                            "WHERE id = :sid"
                        ),
                        {"sid": sid},
                    )
                    db.commit()
                finally:
                    db.close()
                naming_gateway.naming_gate.set()

            renamer = asyncio.create_task(rename_later())
            async for frame in chat_service.stream_chat(prepared):
                if "event: done" in frame:
                    break
            await renamer
            await _drain_naming_tasks()

        try:
            asyncio.run(flow())
        finally:
            chat_service.inflight_registry.release(sid)

        assert _session_title(sid) == "用户改名标题"  # CAS 0 行命中 → 起名放弃
        assert len(naming_gateway.naming_calls) == 1

    def test_llm_failure_silent(self, naming_gateway, monkeypatch):
        monkeypatch.setenv("M10_CHAT_NAMING_DISABLED", "0")
        _set_naming_enabled(True)
        naming_gateway.naming_scripts = [
            LlmCallError(LlmErrorType.SERVER, "起名网关故障")
        ]
        prepared = _prepare_new(LONG_INPUT)

        _run_with_naming(prepared)  # done 正常送达=主链未受影响

        assert _session_title(prepared.session_id) == LONG_INPUT[:20]
        assert len(naming_gateway.naming_calls) == 1

    def test_empty_result_keeps_title(self, naming_gateway, monkeypatch):
        monkeypatch.setenv("M10_CHAT_NAMING_DISABLED", "0")
        _set_naming_enabled(True)
        naming_gateway.naming_scripts = [("   ", 10, 5)]
        prepared = _prepare_new(LONG_INPUT)

        _run_with_naming(prepared)

        assert _session_title(prepared.session_id) == LONG_INPUT[:20]

    def test_title_redact_and_clamp(self, naming_gateway, monkeypatch):
        monkeypatch.setenv("M10_CHAT_NAMING_DISABLED", "0")
        _set_naming_enabled(True)
        naming_gateway.naming_scripts = [("「sk-abcdefghij123456 智能问答」", 10, 5)]
        prepared = _prepare_new(LONG_INPUT)

        _run_with_naming(prepared)

        assert _session_title(prepared.session_id) == "sk-*** 智能问答"

    def test_switch_disabled(self, naming_gateway, monkeypatch):
        monkeypatch.setenv("M10_CHAT_NAMING_DISABLED", "0")
        _set_naming_enabled(False)
        prepared = _prepare_new(LONG_INPUT)

        _run_with_naming(prepared)

        assert len(naming_gateway.naming_calls) == 0
        assert _session_title(prepared.session_id) == LONG_INPUT[:20]

    def test_env_kill_switch(self, naming_gateway, monkeypatch):
        monkeypatch.setenv("M10_CHAT_NAMING_DISABLED", "1")  # conftest 缺省，显式复核
        _set_naming_enabled(True)
        prepared = _prepare_new(LONG_INPUT)

        _run_with_naming(prepared)

        assert len(naming_gateway.naming_calls) == 0


# ---------------------------------------------------------------------------
# 2. 标题清洗纯函数
# ---------------------------------------------------------------------------

class TestCleanGeneratedTitle:
    def test_strips_paired_quotes(self):
        assert chat_service._clean_generated_title('"项目周报讨论"') == "项目周报讨论"
        assert chat_service._clean_generated_title("「项目周报讨论」") == "项目周报讨论"

    def test_inline_whitespace(self):
        assert chat_service._clean_generated_title("智\n能  问答") == "智 能 问答"

    def test_redacts_secret(self):
        # sk- 密钥命中替换保前缀（redact_secrets 口径：sk-***）
        assert chat_service._clean_generated_title("sk-abcdefghij123456") == "sk-***"

    def test_clamps_30(self):
        assert len(chat_service._clean_generated_title("字" * 40)) == 30

    def test_empty_and_none(self):
        assert chat_service._clean_generated_title("   ") == ""
        assert chat_service._clean_generated_title(None) == ""


# ---------------------------------------------------------------------------
# 3. 预取消费与 worker
# ---------------------------------------------------------------------------

class TestConsumePrefetch:
    def test_value_passthrough(self):
        fut: Future = Future()
        fut.set_result(("seg", {"k": 1}))
        ctx = SimpleNamespace(prefetch={"rag": fut})
        assert chat_service._consume_prefetch(ctx, "rag") == ("seg", {"k": 1})

    def test_missing_key_and_no_prefetch(self):
        fut: Future = Future()
        fut.set_result("x")
        assert chat_service._consume_prefetch(SimpleNamespace(prefetch=None), "rag") is None
        assert chat_service._consume_prefetch(SimpleNamespace(prefetch={}), "rag") is None
        assert chat_service._consume_prefetch(
            SimpleNamespace(prefetch={"rag": fut}), "memory"
        ) is None

    def test_worker_exception_falls_back(self):
        fut: Future = Future()
        fut.set_exception(RuntimeError("boom"))
        ctx = SimpleNamespace(prefetch={"rag": fut})
        assert chat_service._consume_prefetch(ctx, "rag") is None

    def test_timeout_falls_back(self, monkeypatch):
        monkeypatch.setattr(settings, "chat_prefetch_wait_seconds", 0.05)
        ctx = SimpleNamespace(prefetch={"rag": Future()})  # 永不 set_result
        assert chat_service._consume_prefetch(ctx, "rag") is None


class TestPrefetchWorkers:
    def test_rag_worker_exception_never_raises(self, monkeypatch):
        def _boom(*args, **kwargs):
            raise RuntimeError("预取计算故障")

        monkeypatch.setattr(chat_service, "_compute_rag_injection", _boom)
        executor, futures = chat_service._start_assembly_prefetch(
            user=SimpleNamespace(id=1, tenant_id=1),
            agent_id=1,
            expert_base_id=None,
            memory_enabled=False,
            input_text="预取异常输入",
            session_id=1,
        )
        try:
            assert futures["rag"].result(timeout=5) is None  # worker 吞异常，future 永不 raise
            assert "memory" not in futures  # 闸关闭不提交记忆任务
        finally:
            executor.shutdown(wait=False)

    def test_memory_worker_result(self, monkeypatch):
        hits = [{"id": 101, "content": "记忆A", "created_at": datetime(2026, 9, 1, 10, 30)}]
        monkeypatch.setattr(chat_service, "_compute_memory_hits", lambda db, **k: hits)
        executor, futures = chat_service._start_assembly_prefetch(
            user=SimpleNamespace(id=1, tenant_id=1),
            agent_id=1,
            expert_base_id=None,
            memory_enabled=True,
            input_text="记忆预取输入",
            session_id=1,
        )
        try:
            assert futures["memory"].result(timeout=5) == hits
        finally:
            executor.shutdown(wait=False)


# ---------------------------------------------------------------------------
# 4. 预取 A/B 一致性（预取开=关，装配结果逐位一致）
# ---------------------------------------------------------------------------

class TestPrefetchParity:
    def test_prefetch_on_off_identical(self, monkeypatch):
        def _fake_rag(db, **kwargs):
            return ("【测试RAG段】采购流程要点", {"kb_test": "prefetch-parity"})

        def _fake_memory(db, **kwargs):
            return [{"id": 102, "content": "用户偏好简短回答",
                     "created_at": datetime(2026, 9, 1, 10, 30)}]

        monkeypatch.setattr(chat_service, "_compute_rag_injection", _fake_rag)
        monkeypatch.setattr(chat_service, "_compute_memory_hits", _fake_memory)

        def _snapshot():
            prepared = _prepare_new("预取一致性对账输入，验证两种装配路径产出逐位一致")
            try:
                return (
                    [dict(m) for m in prepared.messages],
                    prepared.kb_meta,
                    prepared.prompt_est_tokens,
                )
            finally:
                chat_service.inflight_registry.release(prepared.session_id)

        monkeypatch.setattr(settings, "chat_prefetch_enabled", True)
        on = _snapshot()
        monkeypatch.setattr(settings, "chat_prefetch_enabled", False)
        off = _snapshot()

        # 桩确实流入装配结果（对比非空洞）
        assert on[1] == {"kb_test": "prefetch-parity"}
        assert any("测试RAG段" in str(m.get("content", "")) for m in on[0])
        assert any("历史记忆" in str(m.get("content", "")) for m in on[0])
        assert on == off
