"""2026-09-10：save_kb_doc 对话内知识库写入工具用例（agent.kb_write_enabled 单点闸 / 023 DDL）。

覆盖：
- describe_call save_kb_doc 分支：kb_base_id 正整数 / file_name·content 必填 40001、
  content 超上限 40001、args_public 不含 content 全文
- execute 双向：闸关 40301 人话回填；闸开走 kb_service.save_kb_doc_from_tool
  既有校验链（复用 upload_doc）+ 同步管道 fake 嵌入 → done + chunk 落库 + 磁盘 .md；
  认领失败（拾取循环已接手）跳过直通；claim_doc_by_id 单元行为
- readonly guard：save_kb_doc 与命令/报告同列写副作用剔除清单
- 对话链路装配集成：general-agent 默认关不下发；UPDATE kb_write_enabled=1 →
  末位下发且 description 内嵌 active 知识库候选清单
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.deps import CurrentUser
from app.models.kb import KbBase
from app.services import chat_service, kb_pipeline_service, kb_service, llm_gateway, tool_service
from app.services.llm_gateway import ToolCall
from tests.tool_helpers import ToolGateway, post_sse


# ---------------------------------------------------------------------------
# 夹具与工厂
# ---------------------------------------------------------------------------


@pytest.fixture
def tool_gateway(monkeypatch) -> ToolGateway:
    gateway = ToolGateway()
    monkeypatch.setattr(llm_gateway, "stream_chat_completion", gateway.call)
    return gateway


@pytest.fixture
def fake_embedding(monkeypatch):
    """管道嵌入替身（ready=True，blob 与 chunk 数对齐；不需要真向量语义）。"""

    class _Fake:
        ready = True
        embed_calls = 0

        def check_ready(self):
            return True

        def embed(self, texts):
            self.embed_calls += 1
            return [bytes(1024 * 4) for _ in texts]

    fake = _Fake()
    monkeypatch.setattr(kb_pipeline_service, "embedding_service", fake)
    return fake


@pytest.fixture
def kb_base():
    db = SessionLocal()
    base = None
    try:
        base = KbBase(
            name="kb-doc-tool-it", description="save_kb_doc 集成用临时库",
            embedding_model="bge-m3", status="active", created_by=1,
        )
        db.add(base)
        db.commit()
        db.refresh(base)
        yield int(base.id)
    finally:
        if base is not None:
            try:
                kb_service.delete_base(SessionLocal(), int(base.id), 1, "test")
            except Exception:  # noqa: BLE001 —— 清理失败不掩盖断言
                pass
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


_MD_CONTENT = (
    "# 诗兰姆生产工单数据字典\n\n"
    "| 表 | 字段 | 说明 |\n"
    "| --- | --- | --- |\n"
    "| T_PRD_MO | FBILLNO | 工单编号，格式 B3-YY-MM-DD-序号 |\n"
    "| T_PRD_MO | FDOCUMENTSTATUS | 单据状态：C=已审核 |\n"
    "| T_PRD_MOENTRY | FQTY | 计划数量 |\n"
    "| T_PRD_MOENTRY_Q | FCLOSETYPE | 结案类型：空=未结案，B/C=已结案 |\n\n"
    "## 关联关系\n\n"
    "T_PRD_MO.FID 一对多关联 T_PRD_MOENTRY.FID；T_PRD_MOENTRY.FENTRYID "
    "一对一关联 T_PRD_MOENTRY_Q.FENTRYID。\n"
)


def _preview(base_id, file_name="工单数据字典", content=_MD_CONTENT):
    args = {"kb_base_id": base_id, "file_name": file_name, "content": content}
    db = SessionLocal()
    try:
        return db, tool_service.describe_call(
            db, ToolCall(id="call_1", name="save_kb_doc",
                         arguments_raw=json.dumps(args, ensure_ascii=False))
        )
    except BaseException:
        db.close()
        raise


# ---------------------------------------------------------------------------
# 1. describe_call 形状校验
# ---------------------------------------------------------------------------


class TestDescribeKbDocCall:
    def test_missing_args_pre_error(self):
        db = SessionLocal()
        try:
            preview = tool_service.describe_call(
                db, ToolCall(id="c", name="save_kb_doc", arguments_raw="{}"))
            assert preview.pre_error is not None
            assert preview.pre_error["code"] == 40001
        finally:
            db.close()

    def test_content_over_limit_pre_error(self):
        db, preview = _preview(1, content="字" * 200_001)
        try:
            assert preview.pre_error is not None
            assert "超长" in preview.pre_error["message"]
        finally:
            db.close()

    def test_ok_args_public_excludes_content(self):
        db, preview = _preview(7)
        try:
            assert preview.pre_error is None
            assert preview.args["kb_base_id"] == 7
            assert preview.args["file_name"] == "工单数据字典"
            assert preview.args["content"] == _MD_CONTENT
            assert "content" not in preview.args_public
        finally:
            db.close()


# ---------------------------------------------------------------------------
# 2. execute：闸 + 全链落库
# ---------------------------------------------------------------------------


class TestExecuteKbDoc:
    def test_gate_closed_40301(self, kb_base):
        db, preview = _preview(kb_base)
        try:
            outcome = asyncio.run(tool_service.execute(
                db, _exec_user(), 0, preview, kb_doc_tool_enabled=False))
            assert outcome.status == "error"
            assert outcome.error["code"] == 40301
            assert "知识库写入" in outcome.error["message"]
        finally:
            db.close()

    def test_execute_full_chain_done(self, kb_base, fake_embedding):
        db, preview = _preview(kb_base)
        try:
            outcome = asyncio.run(tool_service.execute(
                db, _exec_user(), 0, preview, kb_doc_tool_enabled=True))
            assert outcome.status == "ok"
            payload = json.loads(outcome.content_for_llm)
            assert payload["status"] == "ok"
            assert payload["parse_status"] == "done"
            assert payload["file_name"] == "工单数据字典.md"
            doc_id = payload["doc_id"]
        finally:
            db.close()

        from app.models.kb import KbChunk, KbDoc

        db = SessionLocal()
        try:
            doc = db.get(KbDoc, doc_id)
            assert doc.parse_status == "done"
            assert doc.file_ext == "md"
            chunks = db.query(KbChunk).filter(KbChunk.doc_id == doc_id).all()
            assert len(chunks) >= 1
            assert all(c.embedding for c in chunks)
            disk = kb_service.kb_files_root() / doc.storage_path
            assert disk.exists()
            assert "T_PRD_MO" in disk.read_text(encoding="utf-8")
        finally:
            db.close()

    def test_execute_claim_lost_skips_pipeline(self, kb_base, monkeypatch):
        """直通竞态修复（2026-09-10 doc 20806 实证）：认领失败（拾取循环已接手）
        时跳过 process_claimed_doc，工具仍 ok、状态回读 pending、note 兜底文案。"""
        from app.models.kb import KbDoc

        def _boom(*a, **k):
            raise AssertionError("process_claimed_doc 不应在认领失败后被调用")

        monkeypatch.setattr(kb_pipeline_service, "claim_doc_by_id", lambda doc_id: False)
        monkeypatch.setattr(kb_pipeline_service, "process_claimed_doc", _boom)
        db, preview = _preview(kb_base)
        try:
            outcome = asyncio.run(tool_service.execute(
                db, _exec_user(), 0, preview, kb_doc_tool_enabled=True))
            assert outcome.status == "ok"
            payload = json.loads(outcome.content_for_llm)
            assert payload["status"] == "ok"
            assert payload["parse_status"] == "pending"
            assert "向量化未完成" in payload["note"]
            doc_id = payload["doc_id"]
            check = SessionLocal()
            try:
                assert check.get(KbDoc, doc_id).parse_status == "pending"
            finally:
                check.close()
        finally:
            db.close()


class TestClaimDocById:
    def test_claim_pending_then_lose(self, kb_base):
        """pending 行首次认领成功置 parsing；再次认领失败（非 pending 不认领）。"""
        from app.models.kb import KbDoc

        db = SessionLocal()
        doc = None
        try:
            doc = KbDoc(
                base_id=kb_base, file_name="认领测试.md", file_ext="md",
                file_size_bytes=10, storage_path=f"{kb_base}/0_claim_test.md",
                sha256="0" * 64, parse_status="pending", uploaded_by=1,
            )
            db.add(doc)
            db.commit()
            db.refresh(doc)
            doc_id = int(doc.id)
        finally:
            db.close()
        try:
            assert kb_pipeline_service.claim_doc_by_id(doc_id) is True
            check = SessionLocal()
            try:
                assert check.get(KbDoc, doc_id).parse_status == "parsing"
            finally:
                check.close()
            assert kb_pipeline_service.claim_doc_by_id(doc_id) is False
        finally:
            clean = SessionLocal()
            try:
                row = clean.get(KbDoc, doc_id)
                if row is not None:
                    clean.delete(row)
                    clean.commit()
            finally:
                clean.close()


# ---------------------------------------------------------------------------
# 3. readonly guard 剔除
# ---------------------------------------------------------------------------


class TestReadonlyGuardIncludesKbDoc:
    def test_save_kb_doc_stripped(self):
        schema = {"type": "function", "function": {"name": tool_service.KB_DOC_TOOL_NAME,
                                                   "parameters": {}}}
        tools = [schema, {"type": "function", "function": {"name": "web_search"}}]
        out, _ = chat_service._apply_readonly_guard(tools, None)
        assert [t["function"]["name"] for t in out] == ["web_search"]


# ---------------------------------------------------------------------------
# 4. 对话链路装配集成（SSE 注入期）
# ---------------------------------------------------------------------------


class TestChatInjection:
    def test_default_off_not_injected(self, client, admin_headers, tool_gateway):
        # 共享库 general-agent 的 kb_write_enabled 可能被 E2E/其他用例置 1——
        # 本用例验证「关=不下发」，钉 0 消除状态依赖，finally 恢复原值
        db = SessionLocal()
        try:
            orig = db.execute(text(
                "SELECT kb_write_enabled FROM dbo.agent WHERE code = N'general-agent'"
            )).scalar()
            db.execute(text(
                "UPDATE dbo.agent SET kb_write_enabled = 0 WHERE code = N'general-agent'"))
            db.commit()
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
            assert "save_kb_doc" not in names
        finally:
            db = SessionLocal()
            try:
                db.execute(text(
                    "UPDATE dbo.agent SET kb_write_enabled = :v WHERE code = N'general-agent'"),
                    {"v": orig})
                db.commit()
            finally:
                db.close()

    def test_enabled_injected_with_kb_candidates(self, client, admin_headers, tool_gateway,
                                                 kb_base):
        db = SessionLocal()
        try:
            db.execute(text(
                "UPDATE dbo.agent SET kb_write_enabled = 1 WHERE code = N'general-agent'"))
            db.commit()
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
            assert "save_kb_doc" in names
            schema = next(
                t["function"]
                for call in tool_gateway.calls for t in (call["tools"] or [])
                if t["function"]["name"] == "save_kb_doc"
            )
            assert schema["parameters"]["required"] == ["kb_base_id", "file_name", "content"]
            assert f"kb_base_id={kb_base}" in schema["description"]
        finally:
            db = SessionLocal()
            try:
                db.execute(text(
                    "UPDATE dbo.agent SET kb_write_enabled = 0 WHERE code = N'general-agent'"))
                db.commit()
            finally:
                db.close()
