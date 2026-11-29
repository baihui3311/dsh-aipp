"""知识库文档解析纯函数（迭代 7 / T03，架构 §4.1 / PRD R7-04/R7-09/N6）。

口径要点：
- 三格式解析单元（text, meta）：pdf=pypdf 文本层逐页（meta={"page":n}，1 起）；
  docx=python-docx 段落（meta={"para_start":n}，1 起，跳过空段但保持原段落号）；
  xlsx=openpyxl 按行拼文本（meta={"sheet":"…","row_start":n}，含表头首行，只读模式）
- 解析产物 ParseResult：units（分块输入）+ full_text（字符合并）+ truncated（截断标记）
- N6 大文件护栏：单文档解析后文本 >kb_max_text_chars(200 万) 字符截断并置
  truncated=True（error_summary 注记由管道层组装，D7-20/共享约定 48）
- 失败口径：非法文件头/损坏文件/伪装扩展名 → ParseFailedError（解析期异常，
  管道置 failed 不 crash）；解析文本 <50 字符 → ParseFailedError
  「扫描件无文本层，不支持 OCR」（PRD R7-09 风险口径，OCR 属范围红线）
- 全部函数纯函数：入参字节流，不触 DB/磁盘/单例，单测零依赖
"""
from __future__ import annotations

import io
from dataclasses import dataclass, field
from typing import Any, Dict, List

from app.core.config import settings

__all__ = [
    "ParseFailedError",
    "ParseResult",
    "parse_pdf",
    "parse_docx",
    "parse_xlsx",
    "parse_md",
    "parse_document",
]

# 解析文本最小字符数（<50 判扫描件无文本层，PRD R7-09；共享约定 48）
MIN_TEXT_CHARS = 50


class ParseFailedError(Exception):
    """解析失败（损坏文件/伪装扩展名/无文本层/未知格式）——管道置 failed 的唯一异常类型。"""


@dataclass
class ParseResult:
    """解析产物：units=分块输入单元序列；full_text=字符合并全文；truncated=N6 截断标记。"""

    units: List[Dict[str, Any]] = field(default_factory=list)
    full_text: str = ""
    truncated: bool = False


def _finish(units: List[Dict[str, Any]]) -> ParseResult:
    """汇总单元 → ParseResult（full_text 按单元顺序换行拼接；N6 截断恒 ≤ 上限）。"""
    limit = settings.kb_max_text_chars
    kept: List[Dict[str, Any]] = []
    total = 0
    truncated = False
    for unit in units:
        piece = len(unit["text"]) + (1 if kept else 0)  # +1 = 单元间换行
        if total + piece > limit:
            remaining = limit - total - (1 if kept else 0)
            if remaining > 0:
                kept.append({"text": unit["text"][:remaining], "meta": unit["meta"]})
            truncated = True
            break
        kept.append(unit)
        total += piece
    full_text = "\n".join(unit["text"] for unit in kept)
    if len(full_text.strip()) < MIN_TEXT_CHARS:
        raise ParseFailedError("扫描件无文本层，不支持 OCR")
    return ParseResult(units=kept, full_text=full_text, truncated=truncated)


def parse_pdf(data: bytes) -> ParseResult:
    """pdf：pypdf 文本层逐页抽取，单元 meta={"page":n}（n 从 1 起）。"""
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        units: List[Dict[str, Any]] = []
        for index, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            if text:
                units.append({"text": text, "meta": {"page": index}})
    except ParseFailedError:
        raise
    except Exception as exc:  # noqa: BLE001 —— 损坏文件/伪装扩展名/加密 pdf 统一判 failed
        raise ParseFailedError(f"pdf 解析失败（文件损坏或格式不符）：{exc}") from exc
    return _finish(units)


def parse_docx(data: bytes) -> ParseResult:
    """docx：python-docx 段落抽取，单元 meta={"para_start":n}（n=原段落号，1 起，空段跳号）。"""
    try:
        from docx import Document

        document = Document(io.BytesIO(data))
        units: List[Dict[str, Any]] = []
        for index, paragraph in enumerate(document.paragraphs, start=1):
            text = paragraph.text.strip()
            if text:
                units.append({"text": text, "meta": {"para_start": index}})
    except ParseFailedError:
        raise
    except Exception as exc:  # noqa: BLE001 —— 非 zip/坏 docx/伪装扩展名统一判 failed
        raise ParseFailedError(f"docx 解析失败（文件损坏或格式不符）：{exc}") from exc
    return _finish(units)


def parse_xlsx(data: bytes) -> ParseResult:
    """xlsx：openpyxl 只读按行拼文本，单元 meta={"sheet":"…","row_start":n}（含表头首行）。"""
    try:
        from openpyxl import load_workbook

        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        try:
            units: List[Dict[str, Any]] = []
            for sheet in workbook.worksheets:
                for row_index, row in enumerate(sheet.iter_rows(values_only=True), start=1):
                    cells = [str(value).strip() for value in row if value is not None and str(value).strip()]
                    if cells:
                        units.append({
                            "text": " ".join(cells),
                            "meta": {"sheet": str(sheet.title), "row_start": row_index},
                        })
        finally:
            workbook.close()
    except ParseFailedError:
        raise
    except Exception as exc:  # noqa: BLE001 —— 非 zip/坏 xlsx/伪装扩展名统一判 failed
        raise ParseFailedError(f"xlsx 解析失败（文件损坏或格式不符）：{exc}") from exc
    return _finish(units)


def parse_md(data: bytes) -> ParseResult:
    """md：UTF-8 文本逐行抽取（空行跳号），单元 meta={"block_start":n}（n=原行号，1 起）。

    行粒度与 docx 段落/xlsx 行同款（chunk_units 负责按 token 合并成块）；
    解码失败（非 UTF-8 字节流/伪装扩展名）→ ParseFailedError。
    """
    try:
        full = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ParseFailedError(f"md 解析失败（须为 UTF-8 文本）：{exc}") from exc
    units: List[Dict[str, Any]] = []
    for index, line in enumerate(full.splitlines(), start=1):
        text = line.strip()
        if text:
            units.append({"text": text, "meta": {"block_start": index}})
    return _finish(units)


_PARSERS = {"pdf": parse_pdf, "docx": parse_docx, "xlsx": parse_xlsx, "md": parse_md}


def parse_document(file_ext: str, data: bytes) -> ParseResult:
    """按扩展名分派解析（白名单 pdf/docx/xlsx 由上传链保证，此处的未知格式属防御分支）。"""
    parser = _PARSERS.get(file_ext.lower())
    if parser is None:
        raise ParseFailedError(f"不支持的文档格式：{file_ext}")
    return parser(data)
