"""2.1.51（2026-10-19）：write_local_file 本地写文件工具用例（full 档位专属）。

口径：授权=会话权限档位 full 单点（装配期仅 full 补发 schema + 指导段；执行层
二次复核 permission_mode，auto/readonly 结构化 40301）；服务层路径越界（.. /
盘符）一律拒，限额 30 文件/次、单文件 60K、总量 200K 字符；目录自动多级创建；
服务层永不抛异常，全部结构化 status 返回。

验收口径 ↔ 用例映射：
- 服务层 happy path（嵌套目录创建 + 内容落盘）/ overwrite 两种语义
    TestWriteFilesService
- 服务层拒绝面：相对根目录 / 空 files / 越界 path（..、盘符）/ 三档限额
    TestWriteFilesReject
- describe 形状校验：path 必填 / files 非空 / 展示文案
    TestDescribeWriteLocalFile
- execute：full 档 happy path 落盘 / 非 full 档 40301 / pre_error 透传
    TestExecuteWriteLocalFile
- 装配：full 补发 schema + 指导段且幂等 / auto 零变化
    TestAssemblyWriteLocalFile
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from app.core.database import SessionLocal
from app.core.deps import CurrentUser
from app.core.errors import BizCode
from app.services import chat_service, local_file_service, tool_service
from app.services.llm_gateway import ToolCall


# ---------------------------------------------------------------------------
# 服务层 local_file_service.write_files
# ---------------------------------------------------------------------------

class TestWriteFilesService:
    def test_happy_nested_dirs_created(self, tmp_path: Path):
        root = tmp_path / "wiki"
        result = local_file_service.write_files(str(root), [
            {"path": "索引.md", "content": "# 索引"},
            {"path": "子目录/内审/检查表.md", "content": "检查表正文"},
        ])
        assert result["status"] == "ok"
        assert result["mode"] == "write"
        assert result["written"] == 2 and result["exists_skipped"] == 0
        assert result["total_chars"] == len("# 索引") + len("检查表正文")
        assert (root / "索引.md").read_text(encoding="utf-8") == "# 索引"
        assert (root / "子目录" / "内审" / "检查表.md").read_text(encoding="utf-8") == "检查表正文"

    def test_overwrite_true_rewrites_false_skips(self, tmp_path: Path):
        root = tmp_path / "w"
        f = root / "a.txt"
        f.parent.mkdir(parents=True)
        f.write_text("旧版", encoding="utf-8")
        r1 = local_file_service.write_files(str(root), [{"path": "a.txt", "content": "新版"}])
        assert r1["written"] == 1
        assert f.read_text(encoding="utf-8") == "新版"
        r2 = local_file_service.write_files(
            str(root), [{"path": "a.txt", "content": "再版"}], overwrite=False)
        assert r2["written"] == 0 and r2["exists_skipped"] == 1
        assert f.read_text(encoding="utf-8") == "新版"


class TestWriteFilesReject:
    def test_relative_root_rejected(self):
        result = local_file_service.write_files("相对目录", [{"path": "a.txt", "content": "x"}])
        assert result["status"] == "error"
        assert "绝对路径" in result["message"]

    def test_empty_files_rejected(self, tmp_path: Path):
        result = local_file_service.write_files(str(tmp_path), [])
        assert result["status"] == "error"

    def test_traversal_rejected(self, tmp_path: Path):
        for bad in ("../逃逸.txt", "子/../../逃逸.txt", "C:/system32/x.txt"):
            result = local_file_service.write_files(
                str(tmp_path), [{"path": bad, "content": "x"}])
            assert result["status"] == "error", bad
            assert ".." in result["message"] or "盘符" in result["message"]
        assert not (tmp_path.parent / "逃逸.txt").exists()

    def test_max_files_rejected(self, tmp_path: Path):
        files = [{"path": f"f{i}.txt", "content": "x"} for i in range(31)]
        result = local_file_service.write_files(str(tmp_path), files)
        assert result["status"] == "error"
        assert "30" in result["message"]

    def test_single_file_over_60k_rejected(self, tmp_path: Path):
        result = local_file_service.write_files(
            str(tmp_path), [{"path": "big.txt", "content": "字" * 60_001}])
        assert result["status"] == "error"
        assert "60_000" in result["message"] or "60,000" in result["message"] \
            or "上限" in result["message"]

    def test_total_over_200k_rejected(self, tmp_path: Path):
        files = [{"path": f"f{i}.txt", "content": "字" * 50_001} for i in range(4)]
        result = local_file_service.write_files(str(tmp_path), files)
        assert result["status"] == "error"
        assert "200" in result["message"] or "上限" in result["message"]


# ---------------------------------------------------------------------------
# 工具层 describe / execute
# ---------------------------------------------------------------------------

def _exec_user() -> CurrentUser:
    """执行侧身份（admin 真实行——audit FK 可落）。"""
    from sqlalchemy import text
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
        permissions={"agent:chat", "datasource:read"},
        jti="test-write-local-file",
    )


def _run_write(path: str, files, permission_mode: str = "full", overwrite=None):
    db = SessionLocal()
    try:
        args = {"path": path, "files": files}
        if overwrite is not None:
            args["overwrite"] = overwrite
        raw = json.dumps(args, ensure_ascii=False)
        preview = tool_service.describe_call(
            db, ToolCall(id="c1", name="write_local_file", arguments_raw=raw))
        if preview.pre_error is not None:
            return preview, None
        outcome = asyncio.run(tool_service.execute(
            db, _exec_user(), 0, preview, permission_mode=permission_mode))
    finally:
        db.close()
    return preview, outcome


class TestDescribeWriteLocalFile:
    def test_missing_path(self):
        db = SessionLocal()
        try:
            preview = tool_service.describe_call(
                db, ToolCall(id="c1", name="write_local_file",
                             arguments_raw='{"files": [{"path": "a.md", "content": "x"}]}'))
        finally:
            db.close()
        assert preview.pre_error is not None
        assert "path 必填" in preview.pre_error["message"]

    def test_empty_files(self):
        db = SessionLocal()
        try:
            preview = tool_service.describe_call(
                db, ToolCall(id="c1", name="write_local_file",
                             arguments_raw='{"path": "D:\\\\w", "files": []}'))
        finally:
            db.close()
        assert preview.pre_error is not None
        assert "files 必填" in preview.pre_error["message"]

    def test_item_path_required(self):
        db = SessionLocal()
        try:
            preview = tool_service.describe_call(
                db, ToolCall(id="c1", name="write_local_file",
                             arguments_raw='{"path": "D:\\\\w", "files": [{"content": "x"}]}'))
        finally:
            db.close()
        assert preview.pre_error is not None
        assert "files[1].path" in preview.pre_error["message"]

    def test_happy_display_and_args(self):
        db = SessionLocal()
        try:
            preview = tool_service.describe_call(
                db, ToolCall(id="c1", name="write_local_file",
                             arguments_raw='{"path": "D:\\\\wiki", "files": [{"path": "a.md", "content": "正文"}]}'))
        finally:
            db.close()
        assert preview.pre_error is None
        assert preview.display == "正在写入本地文件…"
        assert preview.args["path"] == "D:\\wiki"
        assert preview.args_public == {"path": "D:\\wiki", "file_count": 1}


class TestExecuteWriteLocalFile:
    def test_full_mode_writes_disk(self, tmp_path: Path):
        root = tmp_path / "wiki"
        _, outcome = _run_write(str(root), [{"path": "索引.md", "content": "# 索引"}])
        assert outcome.status == "ok", outcome.error
        payload = json.loads(outcome.content_for_llm)
        assert payload["written"] == 1
        assert (root / "索引.md").read_text(encoding="utf-8") == "# 索引"

    def test_auto_mode_denied(self, tmp_path: Path):
        _, outcome = _run_write(
            str(tmp_path / "w"), [{"path": "a.md", "content": "x"}],
            permission_mode="auto")
        assert outcome.status == "error"
        assert outcome.error["code"] == BizCode.PERMISSION_DENIED
        assert "完全控制" in outcome.error["message"]
        assert not (tmp_path / "w").exists()

    def test_readonly_mode_denied(self, tmp_path: Path):
        _, outcome = _run_write(
            str(tmp_path / "w"), [{"path": "a.md", "content": "x"}],
            permission_mode="readonly")
        assert outcome.status == "error"
        assert outcome.error["code"] == BizCode.PERMISSION_DENIED

    def test_pre_error_passthrough_no_write(self, tmp_path: Path):
        preview, outcome = _run_write(str(tmp_path), [])
        assert preview.pre_error is not None
        assert outcome is None

    def test_service_error_structured(self, tmp_path: Path):
        _, outcome = _run_write(
            str(tmp_path), [{"path": "../逃逸.txt", "content": "x"}])
        assert outcome.status == "error"
        assert outcome.error["code"] == BizCode.PARAM_INVALID


# ---------------------------------------------------------------------------
# 装配步 full 补发
# ---------------------------------------------------------------------------

def _mk_ctx(mode: str, **flags):
    db = SessionLocal()
    ctx = chat_service._AssemblyCtx(
        db=db,
        user=SimpleNamespace(id=1, permissions=set()),
        agent=SimpleNamespace(code="a"),
        session=SimpleNamespace(id=1),
        agent_code="a",
        permissions=set(),
        perm_granted=True,
        entry_id=0,
        expert=None,
        resolved_skills=[],
        input_text="hi",
        attachments=[],
        permission_mode=mode,
        **flags,
    )
    return ctx, db


def _tool_names(ctx) -> set:
    return {t.get("function", {}).get("name") for t in (ctx.tools or [])}


class TestAssemblyWriteLocalFile:
    def test_full_appends_schema_and_segment_idempotent(self, monkeypatch):
        from app.services import web_search_service
        monkeypatch.setattr(web_search_service, "provider_available", lambda db: False)
        ctx, db = _mk_ctx("full")
        try:
            chat_service._asm_permission_mode_tools(ctx)
            assert "write_local_file" in _tool_names(ctx)
            assert ctx.write_local_file_tool_on
            assert "write_local_file" in ctx.system_prompt
            first = _tool_names(ctx)
            chat_service._asm_permission_mode_tools(ctx)
            assert _tool_names(ctx) == first
            assert len(ctx.tools) == len(first)
        finally:
            db.close()

    def test_auto_no_change(self):
        ctx, db = _mk_ctx("auto")
        try:
            chat_service._asm_permission_mode_tools(ctx)
            assert "write_local_file" not in _tool_names(ctx)
            assert not ctx.write_local_file_tool_on
            assert ctx.system_prompt == ""
        finally:
            db.close()

    def test_readonly_no_change(self):
        ctx, db = _mk_ctx("readonly")
        try:
            chat_service._asm_permission_mode_tools(ctx)
            assert "write_local_file" not in _tool_names(ctx)
            assert not ctx.write_local_file_tool_on
        finally:
            db.close()
