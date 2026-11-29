"""2026-09-11：对话记忆用例（ADK 对照 MemoryService·preload_memory / 024 DDL chat_memory）。

覆盖：
- chat_memory_service：remember 落行（嵌入 4096 字节）+ recall 余弦排序；
  fail-open 三分支（未就绪/空查询/嵌入异常）→ [] 不阻断
- describe_call save_memory 分支：content 缺失 40001、超长 40001、
  args_public 仅 content_chars（全文不进审计/回填）
- execute 双向：闸关 40301 人话回填；闸开经 remember 落行带嵌入
- readonly guard：save_memory 与命令/报告/知识库写入/偏好同列写副作用剔除清单
- 对话链路装配集成：general-agent 默认关不下发不注入；UPDATE memory_enabled=1 →
  下发 save_memory schema + 【历史记忆】段注入
"""
from __future__ import annotations

import asyncio
import json

import numpy as np
import pytest
from sqlalchemy import text

from app.core.database import SessionLocal
from app.core.deps import CurrentUser
from app.services import chat_memory_service, chat_service, llm_gateway, tool_service
from app.services.llm_gateway import ToolCall, est_tokens
from tests.tool_helpers import ToolGateway, post_sse, scalar


@pytest.fixture
def tool_gateway(monkeypatch) -> ToolGateway:
    gateway = ToolGateway()
    monkeypatch.setattr(llm_gateway, "stream_chat_completion", gateway.call)
    return gateway


class FakeEmbedding:
    """测试替身：按文本映射定值向量（未映射 → 零向量），可切换未就绪/抛异常。"""

    def __init__(self):
        self.map: dict = {}
        self.ready = True
        self.raise_on_embed = False

    def check_ready(self) -> bool:
        return self.ready

    def embed(self, texts):
        if self.raise_on_embed:
            raise RuntimeError("嵌入推理故障（测试注入）")
        out = []
        for t in texts:
            vec = self.map.get(t)
            if vec is None:
                vec = np.zeros(1024, dtype="<f4")
            out.append(np.asarray(vec, dtype="<f4").tobytes())
        return out


@pytest.fixture
def fake_embedding(monkeypatch) -> FakeEmbedding:
    fake = FakeEmbedding()
    monkeypatch.setattr(chat_memory_service, "embedding_service", fake)
    return fake


@pytest.fixture
def clean_admin_memory():
    """admin 记忆清理夹具（用前先清，用后再清，防共享库残留漂移）。"""
    db = SessionLocal()
    try:
        db.execute(text(
            "DELETE FROM dbo.chat_memory WHERE user_id = "
            "(SELECT id FROM dbo.sys_user WHERE username = N'admin')"))
        db.commit()
    finally:
        db.close()
    yield
    db = SessionLocal()
    try:
        db.execute(text(
            "DELETE FROM dbo.chat_memory WHERE user_id = "
            "(SELECT id FROM dbo.sys_user WHERE username = N'admin')"))
        db.commit()
    finally:
        db.close()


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


def _memory_call(content="用户默认关注采购进度口径"):
    args = {"content": content}
    db = SessionLocal()
    try:
        return db, tool_service.describe_call(
            db, ToolCall(id="call_1", name="save_memory",
                         arguments_raw=json.dumps(args, ensure_ascii=False)))
    except BaseException:
        db.close()
        raise


def _recall_call(query="采购进度口径"):
    args = {"query": query}
    db = SessionLocal()
    try:
        return db, tool_service.describe_call(
            db, ToolCall(id="call_2", name="recall_memory",
                         arguments_raw=json.dumps(args, ensure_ascii=False)))
    except BaseException:
        db.close()
        raise


# ---------------------------------------------------------------------------
# 1. chat_memory_service 单元（嵌入替身）
# ---------------------------------------------------------------------------


class TestChatMemoryService:
    def test_remember_persists_with_embedding(self, fake_embedding, clean_admin_memory):
        uid = _exec_user().id
        content = "用户默认查看 NBSLM 采购进度视图"
        mid = chat_memory_service.remember(1, uid, None, content)
        assert mid > 0
        row = scalar(
            "SELECT embedding FROM dbo.chat_memory WHERE id = :m", m=mid)
        assert row is not None and len(row) == 4096
        tokens = scalar("SELECT content_tokens FROM dbo.chat_memory WHERE id = :m", m=mid)
        assert tokens == est_tokens(content)

    def test_remember_reraises_embed_failure(self, fake_embedding, clean_admin_memory):
        fake_embedding.raise_on_embed = True
        with pytest.raises(Exception):
            chat_memory_service.remember(1, _exec_user().id, None, "x")

    def test_recall_ranks_by_cosine(self, fake_embedding, clean_admin_memory):
        uid = _exec_user().id
        vec_a = np.zeros(1024, dtype="<f4"); vec_a[0] = 1.0
        vec_b = np.zeros(1024, dtype="<f4"); vec_b[1] = 1.0
        fake_embedding.map = {
            "用户默认查看采购进度视图": vec_a,
            "用户常用出口口径为完工口径": vec_b,
            "采购进度": vec_a,
        }
        mid_a = chat_memory_service.remember(1, uid, None, "用户默认查看采购进度视图")
        mid_b = chat_memory_service.remember(1, uid, None, "用户常用出口口径为完工口径")
        db = SessionLocal()
        try:
            hits = chat_memory_service.recall(db, 1, uid, "采购进度")
        finally:
            db.close()
        assert [h["id"] for h in hits] == [mid_a, mid_b]
        assert hits[0]["score"] == pytest.approx(1.0, abs=1e-6)
        assert hits[1]["score"] == pytest.approx(0.0, abs=1e-6)
        assert hits[0]["content"] == "用户默认查看采购进度视图"

    def test_recall_top_k_cap(self, fake_embedding, clean_admin_memory):
        uid = _exec_user().id
        vec = np.zeros(1024, dtype="<f4"); vec[2] = 1.0
        fake_embedding.map = {"q": vec}
        ids = [chat_memory_service.remember(1, uid, None, f"记忆条目{i}") for i in range(7)]
        for i, content in enumerate([f"记忆条目{i}" for i in range(7)]):
            fake_embedding.map[content] = vec
        db = SessionLocal()
        try:
            hits = chat_memory_service.recall(db, 1, uid, "q", top_k=5)
        finally:
            db.close()
        assert len(hits) == 5
        # 同分并列按候选序稳定截断（id.desc 载入序），均为本人记忆
        assert {h["id"] for h in hits} <= set(ids)

    def test_recall_min_score_filters(self, fake_embedding, clean_admin_memory):
        """批次 N+2：min_score 先过滤后截 top_k；默认 None 不过滤（向后兼容）。"""
        uid = _exec_user().id
        vec_a = np.zeros(1024, dtype="<f4"); vec_a[0] = 1.0
        vec_b = np.zeros(1024, dtype="<f4"); vec_b[1] = 1.0
        fake_embedding.map = {
            "用户默认查看采购进度视图": vec_a,
            "用户常用出口口径为完工口径": vec_b,
            "采购进度": vec_a,
        }
        chat_memory_service.remember(1, uid, None, "用户默认查看采购进度视图")
        chat_memory_service.remember(1, uid, None, "用户常用出口口径为完工口径")
        db = SessionLocal()
        try:
            hits_all = chat_memory_service.recall(db, 1, uid, "采购进度")
            hits_gated = chat_memory_service.recall(
                db, 1, uid, "采购进度", min_score=chat_memory_service.RECALL_MIN_SCORE)
        finally:
            db.close()
        assert len(hits_all) == 2
        assert [h["score"] for h in hits_gated] == [pytest.approx(1.0, abs=1e-6)]
        assert hits_gated[0]["content"] == "用户默认查看采购进度视图"

    def test_recall_fail_open_not_ready(self, fake_embedding, clean_admin_memory):
        fake_embedding.ready = False
        db = SessionLocal()
        try:
            assert chat_memory_service.recall(db, 1, _exec_user().id, "查询") == []
        finally:
            db.close()

    def test_recall_fail_open_empty_query(self, fake_embedding):
        db = SessionLocal()
        try:
            assert chat_memory_service.recall(db, 1, _exec_user().id, "   ") == []
        finally:
            db.close()

    def test_recall_fail_open_embed_exception(self, fake_embedding, clean_admin_memory):
        fake_embedding.raise_on_embed = True
        db = SessionLocal()
        try:
            assert chat_memory_service.recall(db, 1, _exec_user().id, "查询") == []
        finally:
            db.close()


# ---------------------------------------------------------------------------
# 2. describe_call 形状校验
# ---------------------------------------------------------------------------


class TestDescribeMemoryCall:
    def test_missing_content_pre_error(self):
        db, preview = _memory_call(content="  ")
        try:
            assert preview.pre_error is not None
            assert preview.pre_error["code"] == 40001
            assert "content 必填" in preview.pre_error["message"]
        finally:
            db.close()

    def test_content_over_limit_pre_error(self):
        db, preview = _memory_call(content="字" * 2001)
        try:
            assert preview.pre_error is not None
            assert "超长" in preview.pre_error["message"]
            assert preview.args_public == {"content_chars": 2001}
        finally:
            db.close()

    def test_ok_args_public_excludes_content(self):
        db, preview = _memory_call()
        try:
            assert preview.pre_error is None
            assert preview.args == {"content": "用户默认关注采购进度口径"}
            assert "content" not in preview.args_public
            assert preview.args_public == {"content_chars": 12}
        finally:
            db.close()


# ---------------------------------------------------------------------------
# 3. execute：闸 + 落库
# ---------------------------------------------------------------------------


class TestExecuteMemory:
    def test_gate_closed_40301(self, clean_admin_memory):
        db, preview = _memory_call()
        try:
            outcome = asyncio.run(tool_service.execute(
                db, _exec_user(), 0, preview, memory_tool_enabled=False))
            assert outcome.status == "error"
            assert outcome.error["code"] == 40301
            assert "对话记忆" in outcome.error["message"]
        finally:
            db.close()

    def test_gate_open_persists(self, fake_embedding, clean_admin_memory):
        db, preview = _memory_call(content="用户默认查看 NBSLM 采购进度视图")
        try:
            outcome = asyncio.run(tool_service.execute(
                db, _exec_user(), 0, preview, memory_tool_enabled=True))
            assert outcome.status == "ok"
            payload = json.loads(outcome.content_for_llm)
            assert payload["status"] == "ok"
            assert payload["memory_id"] > 0
            memory_id = payload["memory_id"]
        finally:
            db.close()

        row = scalar("SELECT embedding FROM dbo.chat_memory WHERE id = :m", m=memory_id)
        assert row is not None and len(row) == 4096


# ---------------------------------------------------------------------------
# 3b. recall_memory（批次 N+2）：describe 形状校验 + execute 闸/检索
# ---------------------------------------------------------------------------


class TestDescribeRecallCall:
    def test_missing_query_pre_error(self):
        db, preview = _recall_call(query="  ")
        try:
            assert preview.pre_error is not None
            assert preview.pre_error["code"] == 40001
            assert "query 必填" in preview.pre_error["message"]
        finally:
            db.close()

    def test_query_over_limit_pre_error(self):
        db, preview = _recall_call(query="查" * 201)
        try:
            assert preview.pre_error is not None
            assert "超长" in preview.pre_error["message"]
            assert preview.args_public == {"query": "查" * 201}
        finally:
            db.close()

    def test_ok_args_public_passes_query(self):
        db, preview = _recall_call()
        try:
            assert preview.pre_error is None
            assert preview.args == {"query": "采购进度口径"}
            assert preview.args_public == {"query": "采购进度口径"}
            assert preview.display == "正在检索对话记忆…"
        finally:
            db.close()


class TestExecuteRecallMemory:
    def test_gate_closed_40301(self, clean_admin_memory):
        db, preview = _recall_call()
        try:
            outcome = asyncio.run(tool_service.execute(
                db, _exec_user(), 0, preview, memory_tool_enabled=False))
            assert outcome.status == "error"
            assert outcome.error["code"] == 40301
            assert "对话记忆" in outcome.error["message"]
        finally:
            db.close()

    def test_gate_open_returns_hits(self, fake_embedding, clean_admin_memory):
        uid = _exec_user().id
        vec = np.zeros(1024, dtype="<f4"); vec[0] = 1.0
        content = "用户默认查看采购进度视图"
        fake_embedding.map = {content: vec, "采购进度": vec}
        chat_memory_service.remember(1, uid, None, content)
        db, preview = _recall_call(query="采购进度")
        try:
            outcome = asyncio.run(tool_service.execute(
                db, _exec_user(), 0, preview, memory_tool_enabled=True))
            assert outcome.status == "ok"
            payload = json.loads(outcome.content_for_llm)
            assert payload["status"] == "ok"
            assert payload["count"] == 1
            assert payload["items"][0]["content"] == content
            assert payload["items"][0]["score"] == pytest.approx(1.0, abs=1e-4)
            assert isinstance(payload["items"][0]["score"], float)
            assert payload["items"][0]["created_at"] is not None
            assert outcome.row_count == 1
        finally:
            db.close()

    def test_gate_open_zero_hits(self, fake_embedding, clean_admin_memory):
        """无记忆行 → count=0 空列表（工具路径不过滤低分——score 随行模型自判，
        零命中仅在无候选行时出现）。"""
        vec = np.zeros(1024, dtype="<f4"); vec[5] = 1.0
        fake_embedding.map = {"完全无关的问题": vec}
        db, preview = _recall_call(query="完全无关的问题")
        try:
            outcome = asyncio.run(tool_service.execute(
                db, _exec_user(), 0, preview, memory_tool_enabled=True))
            assert outcome.status == "ok"
            payload = json.loads(outcome.content_for_llm)
            assert payload == {"status": "ok", "count": 0, "items": []}
            assert outcome.row_count == 0
        finally:
            db.close()


# ---------------------------------------------------------------------------
# 4. readonly guard 剔除
# ---------------------------------------------------------------------------


class TestReadonlyGuardIncludesMemory:
    def test_save_memory_stripped(self):
        schema = {"type": "function", "function": {"name": tool_service.MEMORY_TOOL_NAME,
                                                   "parameters": {}}}
        tools = [schema, {"type": "function", "function": {"name": "web_search"}}]
        out, _ = chat_service._apply_readonly_guard(tools, None)
        assert [t["function"]["name"] for t in out] == ["web_search"]

    def test_recall_memory_not_stripped(self):
        """批次 N+2：recall_memory 只读，readonly guard 保留（写剔除清单不含它）。"""
        schema = {"type": "function", "function": {"name": tool_service.RECALL_TOOL_NAME,
                                                   "parameters": {}}}
        out, _ = chat_service._apply_readonly_guard([schema], None)
        assert [t["function"]["name"] for t in out] == [tool_service.RECALL_TOOL_NAME]


# ---------------------------------------------------------------------------
# 5. 对话链路装配集成（SSE 注入期）
# ---------------------------------------------------------------------------


def _set_agent_flag(db_value: int) -> None:
    db = SessionLocal()
    try:
        db.execute(text(
            "UPDATE dbo.agent SET memory_enabled = :v WHERE code = N'general-agent'"),
            {"v": db_value})
        db.commit()
    finally:
        db.close()


def _seed_admin_memory(content: str, vec) -> None:
    uid = _exec_user().id
    db = SessionLocal()
    try:
        db.execute(text(
            "INSERT INTO dbo.chat_memory (tenant_id, user_id, session_id, content, "
            "embedding, content_tokens, created_at) "
            "VALUES (1, :u, NULL, :c, :e, :t, SYSUTCDATETIME())"),
            {"u": uid, "c": content, "e": np.asarray(vec, dtype="<f4").tobytes(),
             "t": est_tokens(content)})
        db.commit()
    finally:
        db.close()


class TestChatInjectionMemory:
    def test_default_off_not_injected(self, client, admin_headers, tool_gateway,
                                      clean_admin_memory):
        db = SessionLocal()
        try:
            orig = db.execute(text(
                "SELECT memory_enabled FROM dbo.agent WHERE code = N'general-agent'"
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
            assert "save_memory" not in names
            system_text = tool_gateway.calls[0]["messages"][0]["content"]
            assert "【历史记忆】" not in system_text
        finally:
            _set_agent_flag(orig)

    def test_enabled_schema_and_segment(self, client, admin_headers, tool_gateway,
                                        fake_embedding, clean_admin_memory):
        vec = np.zeros(1024, dtype="<f4"); vec[0] = 1.0
        content = "用户默认查看采购进度视图，口径为完工口径"
        _seed_admin_memory(content, vec)
        fake_embedding.map = {"采购进度怎么看": vec}
        db = SessionLocal()
        try:
            orig = db.execute(text(
                "SELECT memory_enabled FROM dbo.agent WHERE code = N'general-agent'"
            )).scalar()
            _set_agent_flag(1)
        finally:
            db.close()
        try:
            tool_gateway.set([{"type": "text", "text": "好的。", "t_in": 5, "t_out": 2}])
            status, events, _ = post_sse(
                client, admin_headers, {"agent_code": "general-agent",
                                        "input": "采购进度怎么看"}
            )
            assert status == 200
            names = [t["function"]["name"] for call in tool_gateway.calls
                     for t in (call["tools"] or [])]
            assert "save_memory" in names
            system_text = tool_gateway.calls[0]["messages"][0]["content"]
            assert "【历史记忆】" in system_text
            assert content in system_text
        finally:
            _set_agent_flag(orig)

    def test_enabled_low_score_not_injected(self, client, admin_headers, tool_gateway,
                                            fake_embedding, clean_admin_memory):
        """批次 N+2：闸开但余弦低于 RECALL_MIN_SCORE（正交向量=0）→ 不注入。"""
        vec_mem = np.zeros(1024, dtype="<f4"); vec_mem[1] = 1.0
        vec_q = np.zeros(1024, dtype="<f4"); vec_q[0] = 1.0
        _seed_admin_memory("用户常用出口口径为完工口径", vec_mem)
        fake_embedding.map = {"帮我看看发货时效": vec_q}
        db = SessionLocal()
        try:
            orig = db.execute(text(
                "SELECT memory_enabled FROM dbo.agent WHERE code = N'general-agent'"
            )).scalar()
            _set_agent_flag(1)
        finally:
            db.close()
        try:
            tool_gateway.set([{"type": "text", "text": "好的。", "t_in": 5, "t_out": 2}])
            status, events, _ = post_sse(
                client, admin_headers, {"agent_code": "general-agent",
                                        "input": "帮我看看发货时效"}
            )
            assert status == 200
            names = [t["function"]["name"] for call in tool_gateway.calls
                     for t in (call["tools"] or [])]
            assert "save_memory" in names and "recall_memory" in names
            system_text = tool_gateway.calls[0]["messages"][0]["content"]
            assert "【历史记忆】" not in system_text
        finally:
            _set_agent_flag(orig)
