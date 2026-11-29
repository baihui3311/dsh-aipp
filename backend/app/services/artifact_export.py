"""artifact 导出服务（迭代 11，用户需求 2026-09-07：结果生产物生成 HTML/Excel/Word/PPT）。

职责：
- export：data_table 产物 → html/xlsx/docx/pptx 四格式内存生成，返回 (字节, 文件名, media_type)
- 数据源与 live 拉取/回放共用 artifact_out 同一序列化函数（杜绝口径漂移，D4-8 同思路）

口径：
- 行数据为 meta_json 内嵌的 ≤100 行快照，全量导出；truncated 时四格式尾部均注明截断
- 单元格原值导出（datetime 保持 ISO 8601 UTC 原文，不做时区改写——与卡片展示的
  本地化渲染是两条口径，导出保真优先）；NULL → 空串（xlsx 空单元格）
- 依赖：openpyxl / python-docx（迭代 7 既有）+ python-pptx（迭代 11 新增，第四个正式例外）
- 文件名 = {安全化标题}_{时间戳}.{ext}，标题过滤 Windows 非法字符；Content-Disposition
  由 api 层组 ASCII fallback + RFC 5987 filename*（中文标题，前端 decodeURIComponent）
"""
from __future__ import annotations

import html as html_mod
import io
import math
import re
from datetime import datetime
from typing import Any, Dict, List, Tuple

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from pptx import Presentation
from pptx.util import Emu, Pt
from sqlalchemy.orm import Session

from app.core.errors import BizError, BizCode
from app.core.deps import CurrentUser
from app.services import artifact_service

__all__ = ["EXPORT_FORMATS", "export"]

EXPORT_FORMATS: Dict[str, str] = {
    "html": "text/html; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}

_TRUNC_TIP = "注：查询结果超出内嵌上限已截断，本文件仅含内嵌的 {shown} 行。"
_PPT_MAX_DATA_ROWS = 15


def _safe_stem(title: str) -> str:
    stem = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", (title or "").strip()).strip("_")
    return (stem or "artifact")[:50]


def _cells(columns: List[Dict[str, Any]], rows: List[List[Any]]) -> Tuple[List[str], List[List[str]]]:
    headers = [str(c.get("name", "")) for c in columns]
    body = [[("" if v is None else str(v)) for v in row] for row in rows]
    return headers, body


def _meta_line(total: int, truncated: bool) -> str:
    # total = 内嵌行数（payload row_count 语义即快照行数，真实总数不在 payload 中）
    parts = [f"共 {total} 行"]
    if truncated:
        parts.append("已截断")
    parts.append(f"生成时间 {datetime.now():%Y-%m-%d %H:%M:%S}")
    parts.append("M10 Agent 导出")
    return " · ".join(parts)


# ---------------------------------------------------------------------------
# HTML（自包含单文件，内联样式，无外链）
# ---------------------------------------------------------------------------

_HTML_CSS = (
    "body{font-family:'Microsoft YaHei',system-ui,sans-serif;margin:24px;color:#1f2329;}"
    "h1{font-size:18px;margin:0 0 4px;}"
    ".meta{font-size:12px;color:#8a8f99;margin:0 0 14px;}"
    "table{border-collapse:collapse;font-size:12px;width:100%;}"
    "th,td{border:1px solid #e5e6eb;padding:6px 10px;text-align:left;vertical-align:top;}"
    "th{background:#f5f5f7;font-weight:600;white-space:nowrap;}"
    "tbody tr:nth-child(even){background:#fafafa;}"
    "td.null{color:#c0c0c5;}"
    ".trunc{margin-top:12px;font-size:12px;color:#b45309;}"
)


def _render_html(data: Dict[str, Any]) -> bytes:
    headers, body = _cells(data["columns"], data["rows"])
    shown = len(body)
    buf = io.StringIO()
    buf.write(
        '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
        f"<title>{html_mod.escape(data['title'])}</title>"
        f"<style>{_HTML_CSS}</style></head><body>"
    )
    buf.write(f"<h1>{html_mod.escape(data['title'])}</h1>")
    buf.write(
        f'<p class="meta">{html_mod.escape(_meta_line(data["row_count"], data["truncated"]))}</p>'
    )
    buf.write("<table><thead><tr>")
    buf.write("".join(f"<th>{html_mod.escape(h)}</th>" for h in headers))
    buf.write("</tr></thead><tbody>")
    for row in body:
        buf.write("<tr>")
        for v in row:
            cls = ' class="null"' if v == "" else ""
            buf.write(f"<td{cls}>{html_mod.escape(v)}</td>")
        buf.write("</tr>")
    buf.write("</tbody></table>")
    if data["truncated"]:
        buf.write(f'<p class="trunc">{html_mod.escape(_TRUNC_TIP.format(shown=shown))}</p>')
    buf.write("</body></html>")
    return buf.getvalue().encode("utf-8")


# ---------------------------------------------------------------------------
# XLSX（openpyxl：标题行样式 + 冻结首行 + 自适应列宽 + 数字列自动转数值）
# ---------------------------------------------------------------------------

_XLSX_HEADER_FILL = PatternFill("solid", fgColor="305496")
_XLSX_HEADER_FONT = Font(bold=True, color="FFFFFF")


def _as_number(v: str) -> Any:
    """数值字符串转 int/float（转不动原样返回字符串）；纯展示增强，失败静默。"""
    s = v.strip()
    if not s or len(s) > 15:
        return v
    try:
        return int(s)
    except ValueError:
        pass
    try:
        f = float(s)
        if math.isinf(f) or math.isnan(f):
            return v
        return f
    except ValueError:
        return v


def _render_xlsx(data: Dict[str, Any]) -> bytes:
    headers, body = _cells(data["columns"], data["rows"])
    wb = Workbook()
    ws = wb.active
    ws.title = _safe_stem(data["title"])[:31] or "Sheet1"
    ws.append(headers)
    for cell in ws[1]:
        cell.fill = _XLSX_HEADER_FILL
        cell.font = _XLSX_HEADER_FONT
        cell.alignment = Alignment(vertical="center")
    for row in body:
        ws.append([_as_number(v) for v in row])
    # 列宽：取该列最大字符宽（中文按 2 计），下限 8 上限 42
    for idx, h in enumerate(headers, start=1):
        width = max(
            [sum(2 if ord(ch) > 127 else 1 for ch in h)]
            + [sum(2 if ord(ch) > 127 else 1 for ch in (r[idx - 1] or "")) for r in body[:100]]
        )
        ws.column_dimensions[get_column_letter(idx)].width = min(max(width + 2, 8), 42)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{len(body) + 1}"
    if data["truncated"]:
        note = ws.cell(row=len(body) + 3, column=1, value=_TRUNC_TIP.format(shown=len(body)))
        note.font = Font(italic=True, color="B45309")
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


# ---------------------------------------------------------------------------
# DOCX（python-docx：标题 + 元信息 + Table Grid 表格，表头加粗）
# ---------------------------------------------------------------------------

def _render_docx(data: Dict[str, Any]) -> bytes:
    from docx import Document
    from docx.shared import Pt as DocxPt, RGBColor

    headers, body = _cells(data["columns"], data["rows"])
    doc = Document()
    doc.add_heading(data["title"], level=1)
    meta = doc.add_paragraph()
    run = meta.add_run(_meta_line(data["row_count"], data["truncated"]))
    run.font.size = DocxPt(9)
    run.font.color.rgb = RGBColor(0x8A, 0x8F, 0x99)

    table = doc.add_table(rows=1, cols=max(len(headers), 1))
    table.style = "Table Grid"
    for i, h in enumerate(headers):
        cell = table.rows[0].cells[i]
        cell.text = h
        cell.paragraphs[0].runs[0].font.bold = True
    for row in body:
        cells = table.add_row().cells
        for i, v in enumerate(row):
            cells[i].text = v
    if data["truncated"]:
        p = doc.add_paragraph()
        r = p.add_run(_TRUNC_TIP.format(shown=len(body)))
        r.font.size = DocxPt(9)
        r.font.color.rgb = RGBColor(0xB4, 0x53, 0x09)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


# ---------------------------------------------------------------------------
# PPTX（python-pptx：16:9 单页，标题 + 表格；超 15 行截断并加注）
# ---------------------------------------------------------------------------

def _render_pptx(data: Dict[str, Any]) -> bytes:
    headers, body = _cells(data["columns"], data["rows"])
    prs = Presentation()
    prs.slide_width = Emu(12192000)
    prs.slide_height = Emu(6858000)
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = data["title"]

    shown_rows = body[:_PPT_MAX_DATA_ROWS]
    left, top = Emu(457200), Emu(1600200)
    width, height = Emu(11277600), Emu(228600 * max(len(shown_rows) + 1, 2))
    if headers:
        shape = slide.shapes.add_table(len(shown_rows) + 1, len(headers), left, top, width, height)
        table = shape.table
        for j, h in enumerate(headers):
            para = table.cell(0, j).text_frame.paragraphs[0]
            para.text = h
            para.runs[0].font.bold = True
            para.runs[0].font.size = Pt(11)
        for i, row in enumerate(shown_rows, start=1):
            for j, v in enumerate(row):
                para = table.cell(i, j).text_frame.paragraphs[0]
                para.text = v
                para.runs[0].font.size = Pt(10)
        box_top = Emu(1600200 + 228600 * (len(shown_rows) + 1) + 91440)
        note = "查询无结果。" if not body else (
            _TRUNC_TIP.format(shown=len(shown_rows))
            if len(body) > len(shown_rows) or data["truncated"]
            else f"共 {len(body)} 行 · M10 Agent 导出"
        )
        tb = slide.shapes.add_textbox(left, box_top, width, Emu(320040))
        tb.text_frame.text = note
        tb.text_frame.paragraphs[0].runs[0].font.size = Pt(10)
    else:
        tb = slide.shapes.add_textbox(left, top, width, Emu(914400))
        tb.text_frame.text = "查询无结果。"
    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def export(db: Session, user: CurrentUser, artifact_id: int, fmt: str) -> Tuple[bytes, str, str]:
    """导出入口。校验链与 live 拉取一致（api 层 agent:chat → 服务层归属 → 数据授权闸）。

    返回 (文件字节, 文件名, media_type)；fmt 非法 → 40001。
    """
    media = EXPORT_FORMATS.get(fmt)
    if media is None:
        raise BizError(
            BizCode.PARAM_INVALID,
            f"不支持的导出格式：{fmt}（支持 {'/'.join(EXPORT_FORMATS)}）",
            400,
        )
    data = artifact_service.get_owned(db, user, artifact_id)
    renderers = {"html": _render_html, "xlsx": _render_xlsx, "docx": _render_docx, "pptx": _render_pptx}
    content = renderers[fmt](data)
    filename = f"{_safe_stem(data['title'])}_{datetime.now():%Y%m%d_%H%M%S}.{fmt}"
    return content, filename, media
