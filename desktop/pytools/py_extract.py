"""客户端本地结构化解析器（本机Agent方案A·阶段3，2.1.59）。

docx/xlsx/xls/pdf/pptx 五路全量精度提取，口径与服务器
local_file_service 逐字对齐（_fmt_cell 显示格式化、合并单元格回填、
页/工作表分组标记、READ_MAX_CHARS 截断、pdf 50 字符无文本层判扫描件）。

独立脚本零项目依赖：随桌面客户端捆绑的内嵌 Python（pytools/packages）
运行，结果 JSON 写 stdout，由 bridge.cjs 回传服务器（与 resolve 同形状）。
用法：python py_extract.py <文件路径>
"""
from __future__ import annotations

import io
import json
import sys
import time
from datetime import date, datetime
from pathlib import Path

READ_MAX_CHARS = 100_000
KB_MAX_TEXT_CHARS = 2_000_000
MIN_PDF_TEXT_CHARS = 50


def _wrap(label: str, fn, *args) -> str:
    """解析失败包装：损坏文件/伪装扩展名的 message 与服务器逐字对齐。"""
    try:
        return fn(*args)
    except ValueError:
        raise
    except Exception as exc:  # noqa: BLE001
        if label == "docx":
            raise ValueError(f"docx 解析失败：{exc}") from exc
        raise ValueError(f"{label} 解析失败（文件损坏或格式不符）：{exc}") from exc


def _finish_flat(units: list, marker: str) -> str:
    parts: list = []
    current = None
    for unit in units:
        value = unit["meta"].get(marker)
        if value is not None and value != current:
            current = value
            parts.append(f"【{'工作表：' if marker == 'sheet' else '第 '}{value}{'】' if marker == 'sheet' else ' 页】'}")
        parts.append(unit["text"])
    return "\n".join(parts)[:READ_MAX_CHARS]


def _pdf_units(raw: bytes) -> list:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(raw))
    units: list = []
    for index, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        if text:
            units.append({"text": text, "meta": {"page": index}})
    return units


def _pdf_cap(units: list) -> list:
    kept: list = []
    total = 0
    for unit in units:
        piece = len(unit["text"]) + (1 if kept else 0)
        if total + piece > KB_MAX_TEXT_CHARS:
            remaining = KB_MAX_TEXT_CHARS - total - (1 if kept else 0)
            if remaining > 0:
                kept.append({"text": unit["text"][:remaining], "meta": unit["meta"]})
            break
        kept.append(unit)
        total += piece
    return kept


def _fmt_cell(value, number_format: str) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, datetime):
        if value.hour or value.minute or value.second:
            return value.strftime("%Y-%m-%d %H:%M:%S")
        return value.strftime("%Y-%m-%d")
    if isinstance(value, date):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, float):
        if "%" in number_format:
            return f"{value * 100:.2f}%"
        return f"{value:.10g}"
    return str(value).strip()


def _extract_docx_text(path: Path) -> str:
    from docx import Document

    doc = Document(str(path))
    parts: list = []
    for para in doc.paragraphs:
        if para.text.strip():
            parts.append(para.text)
    for table in doc.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            if any(cells):
                parts.append(" | ".join(cells))
    return "\n".join(parts)[:READ_MAX_CHARS]


def _extract_xlsx_text(path: Path) -> str:
    from openpyxl import load_workbook

    workbook = load_workbook(str(path), data_only=True)
    try:
        parts: list = []
        for sheet in workbook.worksheets:
            parts.append(f"【工作表：{sheet.title}】")
            merged_fill: dict = {}
            for rng in sheet.merged_cells.ranges:
                top = sheet.cell(rng.min_row, rng.min_col)
                for row in range(rng.min_row, rng.max_row + 1):
                    for col in range(rng.min_col, rng.max_col + 1):
                        merged_fill[(row, col)] = (top.value, top.number_format or "")
            for row in sheet.iter_rows():
                cells: list = []
                for cell in row:
                    value, fmt = merged_fill.get(
                        (cell.row, cell.column), (cell.value, cell.number_format or ""))
                    cells.append(_fmt_cell(value, fmt))
                while cells and not cells[-1]:
                    cells.pop()
                if any(cells):
                    parts.append(" | ".join(cells))
    finally:
        workbook.close()
    return "\n".join(parts)[:READ_MAX_CHARS]


def _extract_xls_text(path: Path) -> str:
    import xlrd

    workbook = xlrd.open_workbook(str(path), formatting_info=True)

    def fmt_cell(cell) -> str:
        ctype = cell.ctype
        if ctype in (0, 6, 5):
            return ""
        if ctype == 1:
            return str(cell.value).strip()
        if ctype == 4:
            return "TRUE" if cell.value else "FALSE"
        if ctype == 3:
            dt = xlrd.xldate.xldate_as_datetime(cell.value, workbook.datemode)
            if dt.hour or dt.minute or dt.second:
                return dt.strftime("%Y-%m-%d %H:%M:%S")
            return dt.strftime("%Y-%m-%d")
        if ctype == 2:
            fmt = ""
            if cell.xf_index < len(workbook.xf_list):
                xf = workbook.xf_list[cell.xf_index]
                fm = workbook.format_map.get(xf.format_key)
                if fm:
                    fmt = fm.format_str or ""
            if "%" in fmt:
                return f"{cell.value * 100:.2f}%"
            fmt_low = fmt.lower()
            if any(key in fmt_low for key in ("yy", "h:", "年", "月", "日")):
                try:
                    dt = xlrd.xldate.xldate_as_datetime(cell.value, workbook.datemode)
                    if dt.hour or dt.minute or dt.second:
                        return dt.strftime("%Y-%m-%d %H:%M:%S")
                    return dt.strftime("%Y-%m-%d")
                except (ValueError, OverflowError):
                    pass
            return f"{cell.value:.10g}"
        return str(cell.value).strip()

    try:
        parts: list = []
        for sheet in workbook.sheets():
            parts.append(f"【工作表：{sheet.name}】")
            merged_fill: dict = {}
            for rlo, rhi, clo, chi in getattr(sheet, "merged_cells", None) or []:
                top = sheet.cell(rlo, clo)
                for r in range(rlo, rhi):
                    for c in range(clo, chi):
                        merged_fill[(r, c)] = top
            for r in range(sheet.nrows):
                cells: list = []
                for c in range(sheet.ncols):
                    cell = merged_fill.get((r, c)) or sheet.cell(r, c)
                    cells.append(fmt_cell(cell))
                while cells and not cells[-1]:
                    cells.pop()
                if any(cells):
                    parts.append(" | ".join(cells))
    finally:
        workbook.release_resources()
    return "\n".join(parts)[:READ_MAX_CHARS]


def _extract_pdf_text(raw: bytes) -> str:
    units = _pdf_cap(_pdf_units(raw))
    full_text = "\n".join(unit["text"] for unit in units)
    if len(full_text.strip()) < MIN_PDF_TEXT_CHARS:
        raise ValueError("扫描件无文本层，不支持 OCR")
    return _finish_flat(units, "page")


def _extract_pptx_text(raw: bytes) -> str:
    from pptx import Presentation

    presentation = Presentation(io.BytesIO(raw))
    parts: list = []
    for index, slide in enumerate(presentation.slides, start=1):
        page_parts: list = []
        for shape in slide.shapes:
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    cells = [cell.text.strip() for cell in row.cells]
                    if any(cells):
                        page_parts.append(" | ".join(cells))
            elif shape.has_text_frame:
                for para in shape.text_frame.paragraphs:
                    text = "".join(run.text for run in para.runs).strip()
                    if text:
                        page_parts.append(text)
        if page_parts:
            parts.append(f"【第 {index} 页】")
            parts.extend(page_parts)
    text = "\n".join(parts)[:READ_MAX_CHARS]
    if not text.strip():
        raise ValueError("pptx 无文本层（纯图片页），不支持 OCR")
    return text


def main() -> int:
    started = time.monotonic()
    if len(sys.argv) < 2:
        print(json.dumps({"status": "error", "message": "path 必填"}, ensure_ascii=False))
        return 0
    path = Path(sys.argv[1])
    ext = path.suffix.lstrip(".").lower()
    base = {"path": str(path), "ext": ext}
    try:
        size = path.stat().st_size
    except OSError as exc:
        print(json.dumps({"status": "error", "path": str(path), "message": f"文件读取失败：{exc}"}, ensure_ascii=False))
        return 0
    base["size"] = size
    try:
        if ext == "docx":
            text = _wrap("docx", _extract_docx_text, path)
            base.update({"parse": "docx"})
        elif ext == "xlsx":
            text = _wrap("xlsx", _extract_xlsx_text, path)
            base.update({"parse": "xlsx"})
        elif ext == "xls":
            text = _wrap("xls", _extract_xls_text, path)
            base.update({"parse": "xls"})
        elif ext == "pdf":
            text = _wrap("pdf", _extract_pdf_text, path.read_bytes())
            base.update({"parse": "pdf"})
        elif ext == "pptx":
            text = _wrap("pptx", _extract_pptx_text, path.read_bytes())
            base.update({"parse": "pptx"})
        else:
            print(json.dumps({"status": "error", "path": str(path),
                              "message": f".{ext or '无扩展名'} 不在客户端 Python 解析范围（docx/xlsx/xls/pdf/pptx）"}, ensure_ascii=False))
            return 0
    except Exception as exc:  # noqa: BLE001 —— 任何解析失败结构化回传，不崩进程
        print(json.dumps({"status": "error", "path": str(path),
                          "message": str(exc)}, ensure_ascii=False))
        return 0
    base.update({"status": "ok", "kind": "file", "content": text})
    if len(text) >= READ_MAX_CHARS:
        base["truncated"] = True
        base["note"] = f"内容超 {READ_MAX_CHARS} 字符已截断"
    base["latency_ms"] = int((time.monotonic() - started) * 1000)
    print(json.dumps(base, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
