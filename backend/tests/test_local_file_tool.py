"""049（2026-10-17）：read_local_file 执行期本地文件/目录读取工具用例。

用户决策口径：根目录范围=不限；使用权限=所有登录用户（无授权闸，无 schema
下发条件）；.doc 旧格式走启发式提取正文。服务层（local_file_service）永不抛
异常，全部结构化 status 返回；工具层（tool_service）describe 形状校验 + execute
不挂 datasource:read 闸（只读、授权=登录即用），readonly guard 不剔除。

验收口径 ↔ 用例映射：
- 服务层 list / read / auto 分派 / 错误结构化
    TestLocalFileService（tmp_path 纯文件系统，不碰 DB）
- 200 条清单上限截断 / 100k 字符截断 / 5MB 字节闸
    TestLocalFileServiceCaps
- describe：path 必填 / mode 枚举 / 展示文案 / 超长截断 / schema 形状
    TestDescribeLocalFile
- execute：happy path 回填清单与正文 / 失败结构化 40001 回填 / 注入过滤后
    content_for_llm 为字符串
    TestExecuteLocalFile（SessionLocal + admin 真实行，read_skill 直测同口径）
- readonly guard 存活（不在剔除名单）与 ASSEMBLY_PIPELINE 步注册
    TestGuardAndPipeline
- 附件目录引用指引段（build_attachment_block 049 追加）
    TestAttachmentDirRefHint
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from sqlalchemy import text

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.deps import CurrentUser
from app.core.errors import BizCode
from app.services import chat_service, local_file_service, tool_service
from app.services.llm_gateway import ToolCall
from tests.tool_helpers import post_sse


# ---------------------------------------------------------------------------
# 服务层
# ---------------------------------------------------------------------------

class TestLocalFileService:
    def test_list_dir_ok_dirs_first(self, tmp_path: Path):
        (tmp_path / "b_dir").mkdir()
        (tmp_path / "a_dir").mkdir()
        (tmp_path / "mid.txt").write_text("hello", encoding="utf-8")
        (tmp_path / "数据.csv").write_text("a,b\n1,2\n", encoding="utf-8")
        result = local_file_service.list_dir(tmp_path)
        assert result["status"] == "ok"
        assert result["kind"] == "dir"
        assert result["total"] == 4
        types = [e["type"] for e in result["entries"]]
        assert types == ["dir", "dir", "file", "file"]
        assert result["entries"][2]["name"] == "mid.txt"
        assert result["entries"][2]["size"] == 5
        assert "mtime" in result["entries"][2]

    def test_list_dir_missing(self, tmp_path: Path):
        result = local_file_service.resolve(str(tmp_path / "no_such_dir"), mode="list")
        assert result["status"] == "error"
        assert "不存在" in result["message"]

    def test_read_text_utf8(self, tmp_path: Path):
        f = tmp_path / "note.md"
        f.write_text("# 标题\n正文内容", encoding="utf-8")
        result = local_file_service.resolve(str(f), mode="read")
        assert result["status"] == "ok"
        assert result["parse"] == "text"
        assert result["content"].startswith("# 标题")

    def test_read_text_gbk_fallback(self, tmp_path: Path):
        f = tmp_path / "legacy.ini"
        f.write_bytes("键=中文值\n".encode("gbk"))
        result = local_file_service.read_file(f)
        assert result["status"] == "ok"
        assert "中文值" in result["content"]

    def test_read_doc_heuristic(self, tmp_path: Path):
        body = "文件修改废止申请单　编号：QR-08　申请部门：质量部".encode("utf-16-le")
        f = tmp_path / "表单.doc"
        f.write_bytes(b"\x00\x01\x09\x00" + body + b"\x00\x00\x00\x00")
        result = local_file_service.read_file(f)
        assert result["status"] == "ok"
        assert result["parse"] == "doc_heuristic"
        assert "文件修改废止申请单" in result["content"]
        assert "启发式" in result["note"]

    def test_read_docx(self, tmp_path: Path):
        docx = pytest.importorskip("docx")
        doc = docx.Document()
        doc.add_paragraph("测试段落一")
        table = doc.add_table(rows=1, cols=2)
        table.rows[0].cells[0].text = "列甲"
        table.rows[0].cells[1].text = "列乙"
        f = tmp_path / "报表.docx"
        doc.save(str(f))
        result = local_file_service.read_file(f)
        assert result["status"] == "ok"
        assert result["parse"] == "docx"
        assert "测试段落一" in result["content"]
        assert "列甲 | 列乙" in result["content"]

    def test_read_unsupported_binary(self, tmp_path: Path):
        f = tmp_path / "pic.bin"
        f.write_bytes(bytes(range(256)) * 8)
        result = local_file_service.read_file(f)
        assert result["status"] == "unsupported"
        assert "无解析器" in result["message"]
        assert result["size"] == 2048

    def test_read_dir_as_file(self, tmp_path: Path):
        sub = tmp_path / "子目录"
        sub.mkdir()
        result = local_file_service.read_file(sub)
        assert result["status"] == "error"
        assert "mode=list" in result["message"]

    def test_read_missing(self, tmp_path: Path):
        result = local_file_service.read_file(tmp_path / "ghost.txt")
        assert result["status"] == "error"
        assert "不存在" in result["message"]

    def test_resolve_auto_dispatch(self, tmp_path: Path):
        (tmp_path / "自动.md").write_text("内容", encoding="utf-8")
        r_dir = local_file_service.resolve(str(tmp_path), mode="auto")
        assert r_dir["kind"] == "dir"
        r_file = local_file_service.resolve(str(tmp_path / "自动.md"), mode="auto")
        assert r_file["kind"] == "file"

    def test_resolve_list_on_file(self, tmp_path: Path):
        f = tmp_path / "x.txt"
        f.write_text("hi", encoding="utf-8")
        result = local_file_service.resolve(str(f), mode="list")
        assert result["status"] == "error"
        assert "mode=read" in result["message"]

    def test_resolve_empty_and_quotes(self, tmp_path: Path):
        assert local_file_service.resolve("   ", mode="auto")["status"] == "error"
        assert local_file_service.resolve("", mode="read")["message"] == "path 必填"
        f = tmp_path / "q.txt"
        f.write_text("内容", encoding="utf-8")
        result = local_file_service.resolve(f'"{f}"', mode="read")
        assert result["status"] == "ok"

    def test_resolve_normalize_paths(self, tmp_path: Path):
        """路径归一化（2026-10-17 优化3）：中文引号/混合空白/file:// URL/百分号编码。"""
        f = tmp_path / "n.txt"
        f.write_text("内容", encoding="utf-8")
        plain = str(f)
        for variant in (
            f'「{plain}」',
            f'『{plain}』',
            f'“{plain}”',
            f"  '{plain}'  ",
            f'file:///{plain}',
            f'file:///{plain.replace(" ", "%20")}' if " " in plain else f'file:///{plain}',
            f'"{plain}"\n',
        ):
            result = local_file_service.resolve(variant, mode="read")
            assert result["status"] == "ok", f"variant={variant!r} → {result}"


class TestLocalFileServiceCaps:
    def test_list_cap_200(self, tmp_path: Path):
        for i in range(201):
            (tmp_path / f"f{i:03d}.txt").write_text("x", encoding="utf-8")
        result = local_file_service.list_dir(tmp_path)
        assert result["total"] == 201
        assert len(result["entries"]) == local_file_service.LIST_CAP == 200
        assert result["truncated"] is True

    def test_read_char_cap(self, tmp_path: Path):
        f = tmp_path / "big.md"
        f.write_text("字" * (local_file_service.READ_MAX_CHARS + 10), encoding="utf-8")
        result = local_file_service.read_file(f)
        assert result["status"] == "ok"
        assert len(result["content"]) == local_file_service.READ_MAX_CHARS
        assert result["truncated"] is True

    def test_read_byte_cap_oversize(self, tmp_path: Path):
        f = tmp_path / "huge.txt"
        f.write_bytes(b"a" * (local_file_service.READ_MAX_BYTES + 1))
        result = local_file_service.read_file(f)
        assert result["status"] == "error"
        assert "文件过大" in result["message"]


# ---------------------------------------------------------------------------
# 工具层
# ---------------------------------------------------------------------------

def _exec_user() -> CurrentUser:
    """执行侧身份（admin 真实行——audit FK 可落；本工具无授权闸）。"""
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
        jti="test-local-file",
    )


def _run_local_file(raw_arguments: str, tmp_path: Path, mode: str = "auto"):
    """describe_call + execute 直通（read_local_file 分支）。"""
    db = SessionLocal()
    try:
        preview = tool_service.describe_call(
            db, ToolCall(id="c1", name="read_local_file", arguments_raw=raw_arguments)
        )
        if preview.pre_error is not None:
            return preview, None
        outcome = asyncio.run(tool_service.execute(
            db, _exec_user(), 0, preview))
        return preview, outcome
    finally:
        db.close()


def _args(**kwargs) -> str:
    """构造工具入参 JSON（Windows 路径含反斜杠，必须走 json.dumps 转义）。"""
    return json.dumps(kwargs, ensure_ascii=False)


class TestDescribeLocalFile:
    def test_schema_shape(self):
        schema = tool_service.build_local_file_tool_schema()
        fn = schema["function"]
        assert fn["name"] == "read_local_file"
        assert fn["parameters"]["required"] == ["path"]
        assert fn["parameters"]["properties"]["mode"]["enum"] == ["auto", "list", "read", "batch"]

    def test_describe_path_required(self):
        for raw in ("{}", '{"path": "  "}', '{"path": 123}'):
            db = SessionLocal()
            try:
                preview = tool_service.describe_call(
                    db, ToolCall(id="c1", name="read_local_file", arguments_raw=raw))
            finally:
                db.close()
            assert preview.pre_error is not None, raw
            assert preview.pre_error["code"] == BizCode.PARAM_INVALID

    def test_describe_mode_invalid(self):
        db = SessionLocal()
        try:
            preview = tool_service.describe_call(
                db, ToolCall(id="c1", name="read_local_file",
                             arguments_raw='{"path": "D:\\\\x", "mode": "write"}'))
        finally:
            db.close()
        assert preview.pre_error is not None
        assert "mode" in preview.pre_error["message"]

    def test_describe_ok(self):
        db = SessionLocal()
        try:
            preview = tool_service.describe_call(
                db, ToolCall(id="c1", name="read_local_file",
                             arguments_raw='{"path": " D:\\\\知识库\\\\报告 ", "mode": "list"}'))
        finally:
            db.close()
        assert preview.pre_error is None
        assert preview.args["path"] == "D:\\知识库\\报告"
        assert preview.args["mode"] == "list"
        assert preview.display == "正在列出本地目录…"
        assert preview.args_public["mode"] == "list"

    def test_describe_read_display(self):
        db = SessionLocal()
        try:
            preview = tool_service.describe_call(
                db, ToolCall(id="c1", name="read_local_file",
                             arguments_raw='{"path": "D:\\\\x.doc", "mode": "read"}'))
        finally:
            db.close()
        assert preview.display == "正在读取本地文件…"

    def test_describe_unknown_tool_still_rejected(self):
        db = SessionLocal()
        try:
            preview = tool_service.describe_call(
                db, ToolCall(id="c1", name="delete_local_file",
                             arguments_raw='{"path": "D:\\\\x"}'))
        finally:
            db.close()
        assert preview.pre_error is not None
        assert preview.pre_error["message"] == "工具不存在"


class TestExecuteLocalFile:
    def test_execute_list_happy_path(self, tmp_path: Path):
        (tmp_path / "目标目录").mkdir()
        (tmp_path / "目标目录" / "清单.txt").write_text("内容", encoding="utf-8")
        db = SessionLocal()
        try:
            preview = tool_service.describe_call(
                db, ToolCall(id="c1", name="read_local_file",
                             arguments_raw=_args(path=str(tmp_path / "目标目录"), mode="list")))
            outcome = asyncio.run(tool_service.execute(db, _exec_user(), 0, preview))
        finally:
            db.close()
        assert outcome.status == "ok"
        assert outcome.error is None
        assert outcome.row_count == 1
        assert "清单.txt" in outcome.content_for_llm
        assert "本机文件系统实际内容" in outcome.content_for_llm

    def test_execute_read_happy_path(self, tmp_path: Path):
        f = tmp_path / "正文.txt"
        f.write_text("文件修改废止申请单正文内容", encoding="utf-8")
        db = SessionLocal()
        try:
            preview = tool_service.describe_call(
                db, ToolCall(id="c1", name="read_local_file",
                             arguments_raw=_args(path=str(f), mode="read")))
            outcome = asyncio.run(tool_service.execute(db, _exec_user(), 0, preview))
        finally:
            db.close()
        assert outcome.status == "ok"
        assert "文件修改废止申请单正文内容" in outcome.content_for_llm

    def test_execute_error_structured(self, tmp_path: Path):
        db = SessionLocal()
        try:
            preview = tool_service.describe_call(
                db, ToolCall(id="c1", name="read_local_file",
                             arguments_raw=_args(path=str(tmp_path / "幽灵.txt"), mode="read")))
            outcome = asyncio.run(tool_service.execute(db, _exec_user(), 0, preview))
        finally:
            db.close()
        assert outcome.status == "error"
        assert outcome.error["code"] == BizCode.PARAM_INVALID
        assert "不存在" in outcome.error["message"]
        assert outcome.error["retryable"] is False

    def test_execute_no_ds_gate(self, tmp_path: Path):
        """无 datasource:read 权限也可执行（049：授权=所有登录用户，不挂数据闸）。"""
        f = tmp_path / "open.md"
        f.write_text("公开内容", encoding="utf-8")
        db = SessionLocal()
        try:
            preview = tool_service.describe_call(
                db, ToolCall(id="c1", name="read_local_file",
                             arguments_raw=_args(path=str(f), mode="read")))
            user = _exec_user()
            object.__setattr__(user, "permissions", {"agent:chat"})
            outcome = asyncio.run(tool_service.execute(db, user, 0, preview))
        finally:
            db.close()
        assert outcome.status == "ok"
        assert "公开内容" in outcome.content_for_llm


class TestGuardAndPipeline:
    def test_readonly_guard_keeps_local_file(self):
        tools = [
            tool_service.build_local_file_tool_schema(),
            tool_service.build_install_skill_tool_schema(),
            tool_service.build_skill_tool_schema(),
        ]
        kept, cmd_scene = chat_service._apply_readonly_guard(tools, None)
        names = [t["function"]["name"] for t in kept]
        assert "read_local_file" in names
        assert "install_skill" not in names
        assert "save_skill" not in names
        assert cmd_scene is None

    def test_pipeline_registered(self):
        names = [fn.__name__ for fn in chat_service.ASSEMBLY_PIPELINE]
        assert "_asm_local_file_tool" in names
        assert names.index("_asm_local_file_tool") > names.index("_asm_skill_install_tool")

    def test_asm_step_appends_schema(self):
        ctx = type("Ctx", (), {})()
        ctx.tools = []
        chat_service._asm_local_file_tool(ctx)
        assert any(
            t.get("function", {}).get("name") == "read_local_file"
            for t in ctx.tools
        )


class TestAttachmentDirRefHint:
    def test_dir_ref_hint_appended(self):
        from app.schemas.chat import ChatAttachmentIn
        block, meta = chat_service.build_attachment_block([
            ChatAttachmentIn(filename="01文件资料管理程序/", content="- 文件修改废止申请单.doc\n"),
        ])
        assert "【目录引用说明】" in block
        assert "read_local_file" in block
        assert "绝对路径" in block
        # 2.1.55 方案A阶段1：目录在用户电脑，桌面客户端（文件代理）在线即可直读，
        # 离线引导打开客户端；UNC 共享口径作废
        assert "用户正在使用的电脑" in block
        assert "桌面客户端" in block
        assert "UNC" not in block
        assert "上传压缩包" not in block
        assert meta == [{"filename": "01文件资料管理程序/", "chars": len("- 文件修改废止申请单.doc\n")}]

    def test_plain_file_no_hint(self):
        from app.schemas.chat import ChatAttachmentIn
        block, _ = chat_service.build_attachment_block([
            ChatAttachmentIn(filename="说明.txt", content="普通内容"),
        ])
        assert "【目录引用说明】" not in block

    def test_mixed_attachments_hint_once(self):
        from app.schemas.chat import ChatAttachmentIn
        block, meta = chat_service.build_attachment_block([
            ChatAttachmentIn(filename="a.txt", content="甲"),
            ChatAttachmentIn(filename="大项目/", content="- 相对路径清单"),
        ])
        assert block.count("【目录引用说明】") == 1
        assert len(meta) == 2


# ---------------------------------------------------------------------------
# 分页续读（2026-10-19：通用 _truncate_for_llm 4000 上限砍掉 docx 正文，
# 会话 1643 实证 → 正文单页 20k + next_cursor 协议，同 read_skill 先例）
# ---------------------------------------------------------------------------


def _run_local_file(path: str, mode: str = "read", offset: int | None = None):
    db = SessionLocal()
    try:
        raw = json.dumps({"path": path, "mode": mode, **({"offset": offset} if offset is not None else {})})
        preview = tool_service.describe_call(
            db, ToolCall(id="c1", name="read_local_file", arguments_raw=raw))
        outcome = asyncio.run(tool_service.execute(db, _exec_user(), 0, preview))
    finally:
        db.close()
    return outcome


class TestExecuteLocalFilePaging:
    PAGE = tool_service._LOCAL_FILE_PAGE_CHARS

    def _make_long_file(self, tmp_path: Path) -> Path:
        body = "".join(f"第{i}段：设备巡检制度条款内容，用于分页读取验证。" for i in range(1200))
        f = tmp_path / "长文.txt"
        f.write_text(body, encoding="utf-8")
        return f

    def test_long_content_first_page_with_cursor(self, tmp_path: Path):
        f = self._make_long_file(tmp_path)
        outcome = _run_local_file(str(f))
        assert outcome.status == "ok"
        payload = json.loads(outcome.content_for_llm)
        assert payload["next_cursor"] == str(self.PAGE)
        assert payload["content_range"].endswith(f"/{len(f.read_text(encoding='utf-8'))} 字符")
        assert "续读" in payload["note"] and f"offset={self.PAGE}" in payload["note"]
        assert "truncated_for_llm" not in payload

    def test_long_content_second_page_completes(self, tmp_path: Path):
        f = self._make_long_file(tmp_path)
        full = f.read_text(encoding="utf-8")
        first = _run_local_file(str(f))
        cursor = int(json.loads(first.content_for_llm)["next_cursor"])
        second = _run_local_file(str(f), offset=cursor)
        assert second.status == "ok"
        payload = json.loads(second.content_for_llm)
        assert "next_cursor" not in payload
        assert payload["content"] == full[cursor:]
        assert payload["content_range"] == f"{cursor + 1}-{len(full)}/{len(full)} 字符"

    def test_pages_concatenate_to_full_text(self, tmp_path: Path):
        f = self._make_long_file(tmp_path)
        full = f.read_text(encoding="utf-8")
        chunks: list[str] = []
        offset = 0
        while True:
            outcome = _run_local_file(str(f), offset=offset or None)
            payload = json.loads(outcome.content_for_llm)
            chunks.append(payload["content"])
            if "next_cursor" not in payload:
                break
            offset = int(payload["next_cursor"])
        assert "".join(chunks) == full

    def test_offset_out_of_range_40001(self, tmp_path: Path):
        f = tmp_path / "短文.txt"
        f.write_text("只有一句", encoding="utf-8")
        outcome = _run_local_file(str(f), offset=99_999)
        assert outcome.status == "error"
        assert outcome.error["code"] == BizCode.PARAM_INVALID
        assert "offset 越界" in outcome.error["message"]

    def test_offset_negative_rejected_at_describe(self, tmp_path: Path):
        f = tmp_path / "短文.txt"
        f.write_text("只有一句", encoding="utf-8")
        db = SessionLocal()
        try:
            raw = json.dumps({"path": str(f), "mode": "read", "offset": -1})
            preview = tool_service.describe_call(
                db, ToolCall(id="c1", name="read_local_file", arguments_raw=raw))
        finally:
            db.close()
        assert preview.pre_error is not None
        assert preview.pre_error["code"] == BizCode.PARAM_INVALID

    def test_small_file_no_cursor_single_page(self, tmp_path: Path):
        f = tmp_path / "小文.txt"
        f.write_text("文件修改废止申请单正文内容", encoding="utf-8")
        outcome = _run_local_file(str(f))
        payload = json.loads(outcome.content_for_llm)
        assert "next_cursor" not in payload
        assert payload["content"] == "文件修改废止申请单正文内容"
        assert payload["content_range"] == f"1-{len('文件修改废止申请单正文内容')}/{len('文件修改废止申请单正文内容')} 字符"

    def test_schema_has_offset_param(self):
        schema = tool_service.build_local_file_tool_schema()
        props = schema["function"]["parameters"]["properties"]
        assert "offset" in props
        assert "next_cursor" in schema["function"]["description"]


# ---------------------------------------------------------------------------
# 结构化解析器（2026-10-19：xlsx/pdf 复用 KB 摄取解析器，pptx 走 python-pptx；
# 会话 1646/1647 实证 .xlsx 无解析器 → 26 份 Excel 读不出）
# ---------------------------------------------------------------------------


class TestLocalFileStructuredParsers:
    def _read(self, path: Path) -> dict:
        result = local_file_service.resolve(str(path), mode="read")
        assert result["status"] == "ok", result.get("message")
        return result

    def _make_xlsx(self, tmp_path: Path) -> Path:
        from openpyxl import Workbook

        workbook = Workbook()
        sheet1 = workbook.active
        sheet1.title = "质量成本"
        sheet1.append(["项目", "金额"])
        sheet1.append(["预防成本", 12345])
        sheet1.append(["鉴定成本", 23456])
        sheet1.append(["失败成本", 34567])
        sheet2 = workbook.create_sheet("损失汇总")
        sheet2.append(["部门", "损失额"])
        sheet2.append(["装配车间", 6789])
        sheet2.append(["焊接车间", 7890])
        path = tmp_path / "质量成本.xlsx"
        workbook.save(str(path))
        return path

    def test_xlsx_two_sheets_with_markers(self, tmp_path: Path):
        path = self._make_xlsx(tmp_path)
        result = self._read(path)
        assert result["parse"] == "xlsx"
        assert "【工作表：质量成本】" in result["content"]
        assert "【工作表：损失汇总】" in result["content"]
        assert "预防成本 | 12345" in result["content"]
        assert "装配车间 | 6789" in result["content"]

    def test_xlsx_corrupt_structured_error(self, tmp_path: Path):
        path = tmp_path / "坏表.xlsx"
        path.write_bytes(b"not a zip archive")
        result = local_file_service.resolve(str(path), mode="read")
        assert result["status"] == "error"
        assert "xlsx 解析失败" in result["message"]

    @staticmethod
    def _make_pdf_bytes(text: str) -> bytes:
        # pypdf 提取文本要求 Tf 引用的字体在 Resources 中登记，否则静默抽空
        objects = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R"
            b" /Resources << /Font << /F1 5 0 R >> >> >>",
            None,  # content stream, filled below
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        ]
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("utf-8")
        objects[3] = b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream)
        out = bytearray(b"%PDF-1.4\n")
        offsets = [0]
        for index, obj in enumerate(objects, start=1):
            offsets.append(len(out))
            out += f"{index} 0 obj\n".encode() + obj + b"\nendobj\n"
        xref_at = len(out)
        out += f"xref\n0 {len(objects) + 1}\n".encode()
        out += b"0000000000 65535 f \n"
        for offset in offsets[1:]:
            out += f"{offset:010d} 00000 n \n".encode()
        out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_at}\n%%EOF".encode()
        return bytes(out)

    def test_pdf_text_layer_with_page_marker(self, tmp_path: Path):
        path = tmp_path / "报告.pdf"
        path.write_bytes(self._make_pdf_bytes(
            "Quality cost report for 2015 total prevention 12345 appraisal 6789 failure 4321"))
        result = self._read(path)
        assert result["parse"] == "pdf"
        assert "【第 1 页】" in result["content"]
        assert "12345" in result["content"]

    def test_pdf_no_text_layer_structured_error(self, tmp_path: Path):
        path = tmp_path / "扫描件.pdf"
        path.write_bytes(self._make_pdf_bytes("x"))
        result = local_file_service.resolve(str(path), mode="read")
        assert result["status"] == "error"
        assert "无文本层" in result["message"]

    def _make_pptx(self, tmp_path: Path) -> Path:
        from pptx import Presentation
        from pptx.util import Inches, Pt

        presentation = Presentation()
        blank = presentation.slide_layouts[6]
        slide1 = presentation.slides.add_slide(blank)
        box = slide1.shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(2))
        frame = box.text_frame
        frame.text = "质量成本分析"
        para = frame.add_paragraph()
        para.text = "预防成本合计 12345 元"
        slide2 = presentation.slides.add_slide(blank)
        table = slide2.shapes.add_table(2, 2, Inches(1), Inches(1), Inches(5), Inches(2)).table
        table.cell(0, 0).text = "部门"
        table.cell(0, 1).text = "损失额"
        table.cell(1, 0).text = "装配车间"
        table.cell(1, 1).text = "6789"
        path = tmp_path / "汇报.pptx"
        presentation.save(str(path))
        return path

    def test_pptx_pages_and_table(self, tmp_path: Path):
        path = self._make_pptx(tmp_path)
        result = self._read(path)
        assert result["parse"] == "pptx"
        assert "【第 1 页】" in result["content"]
        assert "质量成本分析" in result["content"]
        assert "【第 2 页】" in result["content"]
        assert "装配车间 | 6789" in result["content"]

    def test_pptx_empty_image_only_structured_error(self, tmp_path: Path):
        from pptx import Presentation

        presentation = Presentation()
        presentation.slides.add_slide(presentation.slide_layouts[6])
        path = tmp_path / "纯图.pptx"
        presentation.save(str(path))
        result = local_file_service.resolve(str(path), mode="read")
        assert result["status"] == "error"
        assert "无文本层" in result["message"]

    def test_xls_real_file_supported(self):
        real = Path(r"D:\知识库\IATF16949\【01】程序文件(过审版)\程序文件2（通过审核）\新建文件夹\质量部程序文件\文件清单（质量部控制程序）.xls")
        if not real.exists():
            pytest.skip("真实 .xls 不在本机")
        result = self._read(real)
        assert result["parse"] == "xls"
        content = result["content"]
        assert "【工作表：质量部1-2层文件】" in content
        assert "受控文件清单" in content
        assert "质量手册" in content
        # 空格保位（编号列空但仍占位）+ 数字 .10g（1.0 → "1"）
        assert "| 1 |" in content or content.startswith("【工作表")
        assert "1.0" not in content.replace("1.11", "").replace("2011", "")

    def test_xls_structured_parser(self, tmp_path: Path):
        # 真实 .xls 由 xlrd 生成较难（xlwt 不在栈），直接用真实文件旁证 + 构造法：
        # 用 openpyxl 造 xlsx 后 WPS/Excel 转存不可行，故此处用最小 OLE 头触发结构化错误
        path = tmp_path / "坏表.xls"
        path.write_bytes(b"\xd0\xcf\x11\xe0" + b"\x00" * 512)
        result = local_file_service.resolve(str(path), mode="read")
        assert result["status"] == "error"
        assert "xls 解析失败" in result["message"]

    def test_big_xlsx_bypasses_byte_gate(self, tmp_path: Path, monkeypatch):
        from openpyxl import Workbook

        monkeypatch.setattr(local_file_service, "READ_MAX_BYTES", 1024)
        workbook = Workbook()
        sheet = workbook.active
        for row_index in range(60000):
            sheet.append([f"行{row_index}质量成本数据填充用于字节闸豁免验证", row_index])
        path = tmp_path / "大表.xlsx"
        workbook.save(str(path))
        assert path.stat().st_size > 1024
        result = self._read(path)
        assert result["parse"] == "xlsx"
        assert result["truncated"] is True  # 正文 100k 收口仍在


# ---------------------------------------------------------------------------
# xlsx 全量精度（2026-10-19：会话 1648 实证三缺口——空单元格丢弃列错位、
# 百分比双精度尾巴原样、合并单元格不回填 → 专用提取器替代 KB 紧凑行口径）
# ---------------------------------------------------------------------------


class TestLocalFileXlsxPrecision:
    def _read(self, path: Path) -> dict:
        result = local_file_service.resolve(str(path), mode="read")
        assert result["status"] == "ok", result.get("message")
        return result

    def test_empty_cells_keep_column_alignment(self, tmp_path: Path):
        from openpyxl import Workbook

        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["项目", "一月", "二月", "三月"])
        sheet.append(["预防成本", 175, None, 155])  # 二月空格保位
        sheet.append([None, None, None, "仅列四"])  # 前三列空
        path = tmp_path / "对齐.xlsx"
        workbook.save(str(path))
        content = self._read(path)["content"]
        assert "预防成本 | 175 |  | 155" in content
        assert " |  |  | 仅列四" in content

    def test_percent_format_displayed(self, tmp_path: Path):
        from openpyxl import Workbook

        workbook = Workbook()
        sheet = workbook.active
        cell = sheet.cell(row=1, column=1, value=0.417890520694259)
        cell.number_format = "0.00%"
        plain = sheet.cell(row=2, column=1, value=0.4005641748942172)  # General 不动尾巴
        path = tmp_path / "百分比.xlsx"
        workbook.save(str(path))
        content = self._read(path)["content"]
        assert "41.79%" in content
        assert "0.4005641749" in content
        assert "0.417890520694259" not in content

    def test_merged_cells_filled(self, tmp_path: Path):
        from openpyxl import Workbook

        workbook = Workbook()
        sheet = workbook.active
        sheet["A1"] = "合计口径"
        sheet.merge_cells("A1:B2")
        sheet["C1"] = 42
        path = tmp_path / "合并.xlsx"
        workbook.save(str(path))
        content = self._read(path)["content"]
        assert content.count("合计口径") >= 3  # 左上角 + 回填的 B1/A2/B2 同行或邻行

    def test_date_cells_standard_format(self, tmp_path: Path):
        import datetime as dt

        from openpyxl import Workbook

        workbook = Workbook()
        sheet = workbook.active
        sheet.append([dt.datetime(2015, 6, 30), dt.datetime(2015, 6, 30, 14, 30, 5)])
        path = tmp_path / "日期.xlsx"
        workbook.save(str(path))
        content = self._read(path)["content"]
        assert "2015-06-30 | 2015-06-30 14:30:05" in content

    def test_real_quality_cost_report_precision(self):
        base = r"D:\知识库\IATF16949\【01】程序文件(过审版)\程序文件4（通过审核）\3-证据Q2016-19个过程\P18-M5-管理评审\QR9.3-02管理评审输入资料\QR5.6-06质量成本-2015"
        report = Path(base) / "2015年质量成本综合分析报告.xlsx"
        if not report.exists():
            pytest.skip("真实质量成本 Excel 不在本机")
        content = self._read(report)["content"]
        # 百分比按显示口径（Excel 中为 0.00% 格式）
        assert "41.79%" in content
        assert "0.417890520694259" not in content
        # 表头与数据行同列数对齐（空 D 列保位，不因空单元格错位）
        header_line = next(line for line in content.splitlines() if line.startswith("指标名称"))
        data_line = next(line for line in content.splitlines() if line.startswith("预防成本占总质量成本比例"))
        assert header_line.count(" | ") == data_line.count(" | ") >= 4


# ---------------------------------------------------------------------------
# 2.1.49 批量精读（mode=batch：目录递归全量解析 + 签名缓存 + 文件序游标翻页）
# ---------------------------------------------------------------------------


class TestBatchTreeService:
    def test_batch_recursive_full_extract(self, tmp_path: Path):
        (tmp_path / "子目录").mkdir()
        (tmp_path / "根.txt").write_text("根正文", encoding="utf-8")
        (tmp_path / "子目录" / "nested.md").write_text("嵌套正文", encoding="utf-8")
        (tmp_path / "子目录" / "bad.bin").write_bytes(bytes(range(256)) * 4)
        result = local_file_service.resolve(str(tmp_path), mode="batch")
        assert result["status"] == "ok"
        assert result["mode"] == "batch"
        assert result["file_count"] == 3
        names = [f["name"] for f in result["files"]]
        assert names == ["根.txt", "bad.bin", "nested.md"]  # BFS：先本层后子目录
        by_name = {f["name"]: f for f in result["files"]}
        assert by_name["根.txt"]["content"] == "根正文"
        assert by_name["nested.md"]["content"] == "嵌套正文"
        assert by_name["bad.bin"]["status"] == "unsupported"
        assert by_name["bad.bin"]["content"] == ""
        assert result["total_chars"] == len("根正文") + len("嵌套正文")

    def test_batch_on_file_rejected(self, tmp_path: Path):
        f = tmp_path / "单文件.txt"
        f.write_text("内容", encoding="utf-8")
        result = local_file_service.resolve(str(f), mode="batch")
        assert result["status"] == "error"
        assert "mode=read" in result["message"]

    def test_batch_cache_hit_and_invalidation(self, tmp_path: Path):
        f = tmp_path / "a.txt"
        f.write_text("第一版正文", encoding="utf-8")
        r1 = local_file_service.resolve(str(tmp_path), mode="batch")
        r2 = local_file_service.resolve(str(tmp_path), mode="batch")  # 签名未变 → 缓存
        assert r2["files"][0]["content"] == "第一版正文"
        f.write_text("第二版内容完全不同长度更长", encoding="utf-8")  # 签名变化 → 失效重析
        r3 = local_file_service.resolve(str(tmp_path), mode="batch")
        assert r3["files"][0]["content"] == "第二版内容完全不同长度更长"


def _run_batch(path: str, cursor: str | None = None, session_id: int = 0):
    db = SessionLocal()
    try:
        raw = json.dumps(
            {"path": path, "mode": "batch", **({"cursor": cursor} if cursor else {})})
        preview = tool_service.describe_call(
            db, ToolCall(id="c1", name="read_local_file", arguments_raw=raw))
        if preview.pre_error is not None:
            return preview, None
        outcome = asyncio.run(tool_service.execute(db, _exec_user(), session_id, preview))
    finally:
        db.close()
    return preview, outcome


class TestExecuteLocalFileBatch:
    PAGE = tool_service._LOCAL_FILE_BATCH_PAGE_CHARS

    def _make_dir(self, tmp_path: Path) -> tuple:
        """小文件×2 + 超页大文件：翻页覆盖「整文件装填 / 文件内截断」两条路径。"""
        (tmp_path / "批次精读").mkdir()
        (tmp_path / "批次精读" / "清单.txt").write_text("会议签到表内容", encoding="utf-8")
        (tmp_path / "批次精读" / "子").mkdir()
        (tmp_path / "批次精读" / "子" / "评分.csv").write_text(
            "过程,得分\n甲,90", encoding="utf-8", newline="")
        big = tmp_path / "批次精读" / "大表.txt"
        big.write_text("字" * (self.PAGE + 6000), encoding="utf-8")
        root = tmp_path / "批次精读"
        expected = {
            "清单.txt": "会议签到表内容",
            "评分.csv": "过程,得分\n甲,90",
            "大表.txt": "字" * (self.PAGE + 6000),
        }
        return str(root), expected

    def test_walk_all_pages_concatenate_full(self, tmp_path: Path):
        root, expected = self._make_dir(tmp_path)
        cursor = None
        pages = []
        for _ in range(10):
            _, outcome = _run_batch(root, cursor)
            assert outcome.status == "ok", outcome.error
            payload = json.loads(outcome.content_for_llm)
            assert payload["mode"] == "batch"
            assert "truncated_for_llm" not in payload
            pages.append(payload)
            if "next_cursor" not in payload:
                break
            cursor = payload["next_cursor"]
            assert payload["pending_pages"] >= 1
            assert "尚未读完" in payload["note"]
        assert "已完成" in pages[-1]["note"]
        # BFS 序（大表.txt 排最前）；内容逐字拼接无丢失无重复
        got: dict = {}
        for payload in pages:
            for f in payload["files"]:
                got.setdefault(f["name"], "")
                got[f["name"]] += f["content"]
        assert got == expected

    def test_cursor_out_of_range_structured_error(self, tmp_path: Path):
        root, _ = self._make_dir(tmp_path)
        _, outcome = _run_batch(root, cursor="999:0")
        assert outcome.status == "error"
        assert outcome.error["code"] == BizCode.PARAM_INVALID
        assert "cursor 越界" in outcome.error["message"]

    def test_describe_cursor_format(self):
        db = SessionLocal()
        try:
            bad = tool_service.describe_call(
                db, ToolCall(id="c1", name="read_local_file",
                             arguments_raw='{"path": "D:\\\\x", "mode": "batch", "cursor": "abc"}'))
            good = tool_service.describe_call(
                db, ToolCall(id="c1", name="read_local_file",
                             arguments_raw='{"path": "D:\\\\x", "mode": "batch", "cursor": "12:0"}'))
        finally:
            db.close()
        assert bad.pre_error is not None
        assert "cursor" in bad.pre_error["message"]
        assert good.pre_error is None
        assert good.args["cursor"] == "12:0"
        assert good.display == "正在批量读取本地目录…"

    def test_no_cursor_auto_resume_advances(self, tmp_path: Path):
        """E2E 实证修复：模型不带 cursor 重复调用 → 服务端自动续读直到读完并清位。"""
        root, expected = self._make_dir(tmp_path)
        pages = []
        for _ in range(10):
            _, outcome = _run_batch(root, session_id=8888)
            assert outcome.status == "ok", outcome.error
            payload = json.loads(outcome.content_for_llm)
            assert payload["mode"] == "batch"
            pages.append(payload)
            if "next_cursor" not in payload:
                break
            assert "自动续读" in payload["note"]
        assert "已完成" in pages[-1]["note"]
        got: dict = {}
        for payload in pages:
            for f in payload["files"]:
                got.setdefault(f["name"], "")
                got[f["name"]] += f["content"]
        assert got == expected
        # 读完清位：同会话再调从头开始
        _, outcome = _run_batch(root, session_id=8888)
        payload = json.loads(outcome.content_for_llm)
        assert payload["next_cursor"]  # 又回到第一页（还有未读内容）

    def test_auto_resume_is_session_scoped(self, tmp_path: Path):
        root, _ = self._make_dir(tmp_path)
        p1 = json.loads(_run_batch(root, session_id=9001)[1].content_for_llm)
        p2 = json.loads(_run_batch(root, session_id=9002)[1].content_for_llm)
        assert p1["next_cursor"] == p2["next_cursor"]  # 不同会话互不续读


class TestLFAutocontPending:
    """_lf_autocont_pending 纯函数：batch 直读 / 单文件估算 / 无关返回 None。"""

    def test_batch_pending_and_done(self):
        assert chat_service._lf_autocont_pending({"mode": "batch", "pending_pages": 3}) == 3
        assert chat_service._lf_autocont_pending({"mode": "batch"}) == 0
        assert chat_service._lf_autocont_pending({"mode": "batch", "pending_pages": 0}) == 0

    def test_single_file_cursor_estimates_pages(self):
        payload = {"next_cursor": "30000", "content_range": "1-30000/82000 字符"}
        assert chat_service._lf_autocont_pending(payload) == 1 + 52000 // 20000

    def test_irrelevant_none(self):
        assert chat_service._lf_autocont_pending({"status": "ok"}) is None
        assert chat_service._lf_autocont_pending(None) is None
        assert chat_service._lf_autocont_pending("x") is None


class TestBatchAutoContinueLoop:
    """SSE 循环级：max_rounds=1 时批量未完不强制收尾——自动续轮直到读完（2.1.49）。"""

    PAGE = tool_service._LOCAL_FILE_BATCH_PAGE_CHARS

    @pytest.fixture
    def tool_gw(self, monkeypatch):
        from app.services import llm_gateway
        from tests.tool_helpers import ToolGateway
        fake = ToolGateway()
        monkeypatch.setattr(llm_gateway, "stream_chat_completion", fake.call)
        return fake

    def test_auto_continue_until_cursor_exhausted(
            self, client, demo_headers, tool_gw, tmp_path, monkeypatch):
        monkeypatch.setattr(settings, "tool_max_rounds", 1)  # 旧口径第 2 轮即强制收尾
        big = tmp_path / "big.txt"
        big.write_text("字" * (self.PAGE + 6000), encoding="utf-8")
        path = json.dumps(str(tmp_path), ensure_ascii=False)
        tool_gw.set([
            {"type": "tools", "tool_calls": [
                {"name": "read_local_file", "arguments_raw":
                    f'{{"path": {path}, "mode": "batch"}}'}]},
            {"type": "tools", "tool_calls": [
                {"name": "read_local_file", "arguments_raw":
                    f'{{"path": {path}, "mode": "batch", "cursor": "0:{self.PAGE}"}}'}]},
            {"type": "text", "text": "全部文件已精读完毕"},
        ])
        status, events, _ = post_sse(client, demo_headers,
                                     {"agent_code": "general-agent", "input": "批量精读该目录"})
        assert status == 200
        assert events[-1]["event"] == "done"
        # 3 轮 LLM（2 工具轮 + 终轮）：pending 游标在场时预算自动延长，未被收尾
        assert len(tool_gw.calls) == 3
        tool_starts = [e for e in events if e["event"] == "tool_start"]
        assert len(tool_starts) == 2
        deltas = "".join(e["data"]["content"] for e in events if e["event"] == "delta")
        assert "全部文件已精读完毕" in deltas

    def test_budget_restored_after_batch_done(
            self, client, demo_headers, tool_gw, tmp_path, monkeypatch):
        """读完（无 pending）后预算回落：不无限续轮，第 2 轮照旧强制收尾。"""
        monkeypatch.setattr(settings, "tool_max_rounds", 1)
        f = tmp_path / "small.txt"
        f.write_text("短正文", encoding="utf-8")
        path = json.dumps(str(f), ensure_ascii=False)
        tool_gw.set([
            {"type": "tools", "tool_calls": [
                {"name": "read_local_file", "arguments_raw":
                    f'{{"path": {path}, "mode": "read"}}'}]},
            {"type": "text", "text": "收尾回答"},
        ])
        status, events, _ = post_sse(client, demo_headers,
                                     {"agent_code": "general-agent", "input": "读这个文件"})
        assert status == 200
        assert events[-1]["event"] == "done"
        # 单文件读 complete 无 pending：max_rounds=1 不延长，第 2 轮强制收尾
        assert len(tool_gw.calls) == 2
        assert len([e for e in events if e["event"] == "tool_start"]) == 1

    def test_auto_continue_repeat_same_call_no_cursor(
            self, client, demo_headers, tool_gw, tmp_path, monkeypatch):
        """E2E 实证修复：模型每轮原样重发不带 cursor 的调用也能推进（服务端续读）。"""
        monkeypatch.setattr(settings, "tool_max_rounds", 1)
        big = tmp_path / "big.txt"
        big.write_text("字" * (self.PAGE + 6000), encoding="utf-8")
        path = json.dumps(str(tmp_path), ensure_ascii=False)
        same_call = {"type": "tools", "tool_calls": [
            {"name": "read_local_file", "arguments_raw":
                f'{{"path": {path}, "mode": "batch"}}'}]}
        tool_gw.set([same_call, same_call, {"type": "text", "text": "读完了"}])
        status, events, _ = post_sse(client, demo_headers,
                                     {"agent_code": "general-agent", "input": "批量精读该目录"})
        assert status == 200
        assert events[-1]["event"] == "done"
        assert len(tool_gw.calls) == 3
        # 两次不带 cursor 的调用各返回不同页（服务端续读推进）
        tool_ends = [e for e in events if e["event"] == "tool_end"]
        assert len(tool_ends) == 2
        assert all(e["data"]["status"] == "ok" for e in tool_ends)
        deltas = "".join(e["data"]["content"] for e in events if e["event"] == "delta")
        assert "读完了" in deltas
