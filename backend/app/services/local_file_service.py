"""本地文件/目录读取服务（049，2026-10-17）。

口径要点（用户确认的安全边界）：
- 允许范围=不限根目录（用户明确选择），可用者=所有登录用户（read-only 工具，
  不入 readonly guard 剔除名单）；读取绝不写、绝不删
- 2.1.51 写入面（write_files，仅 write_local_file 工具经 full 档位闸进入）：
  root + files[{path, content}] 建目录写 UTF-8 文件，路径越界（.. / 盘符 /
  绝对子路径）一律拒；限额 30 文件/次、单文件 60K、总量 200K 字符
- list：目录清单（子目录优先，≤200 条留标记，含 type/size/mtime）
- read：文本类按 TEXT_EXTS 白名单（utf-8 → gbk → utf-16 逐级试解，≤100k 字符
  留标记）；.docx 走 python-docx（懒导入，段落+表格）；.doc（OLE 旧格式，无
  解析库）走 UTF-16LE 连续可读段启发式提取（实验实证 WPS 生成表单可恢复表头
  与字段名）；.xlsx 走全量精度提取（空单元格保位 | 连接对齐、合并单元格回填、
  百分比/日期/浮点按显示口径格式化）；.xls（BIFF 旧格式）走 xlrd 全量精度提取
  （口径同 xlsx，formatting_info 拿格式串与合并区）；.pdf 复用 KB 摄取 pypdf 逐页
  文本层；.pptx 走 python-pptx（页标记+表格）；其余二进制 → status=unsupported
  仅回报元信息并列出可解析格式
- 所有路径读取失败（不存在/无权限/即目录当文件读）→ status=error 结构化返回，
  不抛异常（execute 层直接回填）
- 本服务不做路径白名单限制（用户决策），但读取仅限普通文件系统对象；符号链接
  随 os.scandir 语义跟随，不做额外展开
"""
from __future__ import annotations

import hashlib
import io
import logging
import os
import re
import threading
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple
from urllib.parse import unquote

logger = logging.getLogger(__name__)

__all__ = ["list_dir", "read_file", "resolve", "batch_tree", "write_files"]

LIST_CAP = 200          # 目录清单条数上限（超出留标记）
READ_MAX_CHARS = 100_000  # 文本读取字符上限（与 ChatAttachmentIn content 闸同宽）
READ_MAX_BYTES = 5 * 1024 * 1024  # 原始字节读取上限（防误读超大二进制）

# 2.1.49 批量精读：mode=batch 递归枚举目录下全部文件并逐个既有解析器全量提取。
# 提取结果按「目录签名（文件清单+大小+mtime）+ TTL」进程内缓存——批量翻页每轮
# 都会重入本服务，88 文件 6.2s 的重复解析必须消掉（首轮解析后续翻页零开销）。
BATCH_CACHE_TTL_SECONDS = 900.0
_BATCH_CACHE_MAX_ENTRIES = 8
_BATCH_CACHE: Dict[str, Dict[str, Any]] = {}
_BATCH_CACHE_LOCK = threading.Lock()

# 文本类扩展名（与前端 chat-attachments TEXT_EXTS 同口径 + 常见配置/文档文本）
TEXT_EXTS = {
    "txt", "md", "markdown", "csv", "tsv", "json", "jsonl", "ndjson", "log", "xml",
    "yml", "yaml", "html", "htm", "css", "scss", "less", "js", "mjs", "cjs", "ts",
    "tsx", "jsx", "vue", "py", "sql", "java", "cs", "go", "rs", "c", "h", "cpp",
    "hpp", "sh", "bat", "ps1", "ini", "cfg", "conf", "properties", "toml", "env",
    "ipynb", "r", "gradle", "srt", "lrc",
}
DOCX_EXTS = {"docx"}
DOC_EXTS = {"doc"}
XLSX_EXTS = {"xlsx"}
XLS_EXT = {"xls"}
PDF_EXTS = {"pdf"}
PPTX_EXTS = {"pptx"}
# 结构化解析器豁免 5MB 字节闸（正文另有 READ_MAX_CHARS 收口；KB 摄取同口径全量解析）
STRUCT_EXTS = DOC_EXTS | DOCX_EXTS | XLSX_EXTS | XLS_EXT | PDF_EXTS | PPTX_EXTS

# .doc 启发式提取：UTF-16LE 连续可读段（中文/字母/数字/常用标点/空白），
# 不足 6 字符的碎片丢弃——WordDocument 流中表头/字段名多为 UTF-16 连续存储
_DOC_RUN_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9，。：；、（）()【】《》\-\d\u3000\s]{6,}")


def _fmt_mtime(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def list_dir(path: Path) -> Dict[str, Any]:
    """目录清单（子目录优先、名称次序；≤200 条留标记）。"""
    try:
        entries = list(os.scandir(path))
    except OSError as exc:
        return {"status": "error", "path": str(path), "message": f"目录读取失败：{exc}"}
    items: List[Dict[str, Any]] = []
    for entry in entries:
        try:
            stat = entry.stat()
            items.append({
                "name": entry.name,
                "type": "dir" if entry.is_dir() else "file",
                "size": 0 if entry.is_dir() else stat.st_size,
                "mtime": _fmt_mtime(stat.st_mtime),
            })
        except OSError:
            items.append({"name": entry.name, "type": "unknown", "size": 0, "mtime": ""})
    items.sort(key=lambda x: (x["type"] != "dir", x["name"]))
    total = len(items)
    shown = items[:LIST_CAP]
    payload: Dict[str, Any] = {
        "status": "ok",
        "path": str(path),
        "kind": "dir",
        "total": total,
        "entries": shown,
    }
    if total > LIST_CAP:
        payload["truncated"] = True
        payload["note"] = f"目录共 {total} 项，仅返回前 {LIST_CAP} 项（按子目录优先+名称排序）"
    return payload


def _decode_bytes(raw: bytes) -> str:
    """utf-8 → gbk → utf-16 逐级试解（中文 Windows 环境常见编码覆盖）。"""
    for encoding in ("utf-8", "gbk", "utf-16"):
        try:
            return raw.decode(encoding)
        except (UnicodeDecodeError, UnicodeError):
            continue
    return raw.decode("utf-8", errors="replace")


def _extract_doc_text(raw: bytes) -> str:
    """.doc（OLE 旧格式）启发式提取：整文件按 UTF-16LE 试解后保留连续可读段。

    无 olefile/win32com 可用（venv 实测）；WPS/Word 生成的表单类文档正文与表头
    多以 UTF-16 连续存储，该口径实验实证可恢复（交付物清单 049 实验记录）。
    提取质量有限（表格线/样式丢失），note 明示"启发式提取，可能不完整"。
    """
    text = raw.decode("utf-16-le", errors="ignore")
    runs = _DOC_RUN_RE.findall(text)
    joined = "\n".join(run.strip() for run in runs if run.strip())
    return joined[:READ_MAX_CHARS]


def _extract_docx_text(path: Path) -> str:
    """.docx 走 python-docx（段落+表格单元格），懒导入。"""
    try:
        from docx import Document  # type: ignore
    except ImportError:
        return _extract_doc_text(path.read_bytes())  # 库缺失回落启发式（docx 非 OLE，效果有限）
    try:
        doc = Document(str(path))
    except Exception as exc:  # noqa: BLE001 —— 损坏文件结构化返回由调用方处理
        raise ValueError(f"docx 解析失败：{exc}") from exc
    parts: List[str] = []
    for para in doc.paragraphs:
        if para.text.strip():
            parts.append(para.text)
    for table in doc.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            if any(cells):
                parts.append(" | ".join(cells))
    return "\n".join(parts)[:READ_MAX_CHARS]


def _flatten_kb_units(units: List[Dict[str, Any]], marker: str) -> str:
    """kb_parsers 单元 → 正文（marker={"sheet"/"page"}：值变化时插分组标记行）。"""
    parts: List[str] = []
    current: Any = None
    for unit in units:
        meta = unit["meta"]
        value = meta.get(marker)
        if value is not None and value != current:
            current = value
            parts.append(f"【{'工作表：' if marker == 'sheet' else '第 '}{value}{'】' if marker == 'sheet' else ' 页】'}")
        parts.append(unit["text"])
    return "\n".join(parts)[:READ_MAX_CHARS]


def _fmt_cell(value: Any, number_format: str) -> str:
    """单元格值 → 显示口径字符串：百分比按格式换算、日期转标准写法、
    浮点收敛 10 位有效数字（否则 0.4005641748942172 这类双精度尾巴污染正文）。"""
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


def _extract_xlsx_text(path: Path) -> str:
    """xlsx 全量精度提取：空单元格保位对齐（| 连接）、合并单元格回填、
    数字/日期按显示口径格式化（区别于 KB 摄取的紧凑行口径）。"""
    try:
        from openpyxl import load_workbook  # type: ignore
    except ImportError:
        raise ValueError("服务器缺少 openpyxl，无法解析 .xlsx")
    try:
        workbook = load_workbook(str(path), data_only=True)
    except Exception as exc:  # noqa: BLE001 —— 损坏文件结构化返回由调用方处理
        raise ValueError(f"xlsx 解析失败（文件损坏或格式不符）：{exc}") from exc
    try:
        parts: List[str] = []
        for sheet in workbook.worksheets:
            parts.append(f"【工作表：{sheet.title}】")
            merged_fill: Dict[Any, Any] = {}
            for rng in sheet.merged_cells.ranges:
                top = sheet.cell(rng.min_row, rng.min_col)
                for row in range(rng.min_row, rng.max_row + 1):
                    for col in range(rng.min_col, rng.max_col + 1):
                        merged_fill[(row, col)] = (top.value, top.number_format or "")
            for row in sheet.iter_rows():
                cells: List[str] = []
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
    """xls（BIFF 旧格式）走 xlrd 全量精度提取，口径同 _extract_xlsx_text：
    空单元格保位 | 连接、合并单元格回填、百分比/日期/浮点按显示口径格式化。
    formatting_info=True 仅 .xls 支持（2.0.1 不支持 xlsx），可拿到 XF 格式串
    与 merged_cells；BLANK（格式在值空）与 EMPTY 同归 ""。"""
    try:
        import xlrd  # type: ignore
    except ImportError:
        raise ValueError("服务器缺少 xlrd，无法解析 .xls")
    try:
        workbook = xlrd.open_workbook(str(path), formatting_info=True)
    except Exception as exc:  # noqa: BLE001 —— 损坏文件结构化返回由调用方处理
        raise ValueError(f"xls 解析失败（文件损坏或格式不符）：{exc}") from exc

    def fmt_cell(cell: Any) -> str:
        ctype = cell.ctype
        if ctype in (0, 6, 5):  # EMPTY / BLANK / ERROR
            return ""
        if ctype == 1:  # TEXT
            return str(cell.value).strip()
        if ctype == 4:  # BOOLEAN
            return "TRUE" if cell.value else "FALSE"
        if ctype == 3:  # DATE
            dt = xlrd.xldate.xldate_as_datetime(cell.value, workbook.datemode)
            if dt.hour or dt.minute or dt.second:
                return dt.strftime("%Y-%m-%d %H:%M:%S")
            return dt.strftime("%Y-%m-%d")
        if ctype == 2:  # NUMBER：按 XF 格式串走显示口径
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
        parts: List[str] = []
        for sheet in workbook.sheets():
            parts.append(f"【工作表：{sheet.name}】")
            merged_fill: Dict[Any, Any] = {}
            for rlo, rhi, clo, chi in getattr(sheet, "merged_cells", None) or []:
                top = sheet.cell(rlo, clo)
                for r in range(rlo, rhi):
                    for c in range(clo, chi):
                        merged_fill[(r, c)] = top
            for r in range(sheet.nrows):
                cells: List[str] = []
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
    """pdf 复用 KB 摄取的 pypdf 逐页文本层解析（无文本层=扫描件 → 结构化报错）。"""
    from app.services import kb_parsers

    try:
        result = kb_parsers.parse_pdf(raw)
    except kb_parsers.ParseFailedError as exc:
        raise ValueError(str(exc)) from exc
    return _flatten_kb_units(result.units, "page")


def _extract_pptx_text(raw: bytes) -> str:
    """pptx 走 python-pptx（每页形状文本框段落 + 表格行），懒导入。"""
    try:
        from pptx import Presentation  # type: ignore
    except ImportError:
        raise ValueError("服务器缺少 python-pptx，无法解析 .pptx")
    try:
        presentation = Presentation(io.BytesIO(raw))
    except Exception as exc:  # noqa: BLE001 —— 损坏文件结构化返回由调用方处理
        raise ValueError(f"pptx 解析失败（文件损坏或格式不符）：{exc}") from exc
    parts: List[str] = []
    for index, slide in enumerate(presentation.slides, start=1):
        page_parts: List[str] = []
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


def read_file(path: Path) -> Dict[str, Any]:
    """单文件读取（文本/ docx / doc 启发式；其余二进制仅回报元信息）。"""
    if not path.is_file():
        if path.exists():
            return {"status": "error", "path": str(path), "message": "该路径是目录，请用 mode=list 列目录"}
        return {"status": "error", "path": str(path), "message": "文件不存在"}
    size = path.stat().st_size
    ext = path.suffix.lstrip(".").lower()
    base: Dict[str, Any] = {"status": "ok", "path": str(path), "kind": "file", "size": size, "ext": ext}
    if size > READ_MAX_BYTES and ext not in STRUCT_EXTS:
        base.update({"status": "error", "message": f"文件过大（{size} 字节 > {READ_MAX_BYTES}），不支持读取"})
        return base
    started = time.monotonic()
    try:
        if ext in DOC_EXTS:
            text = _extract_doc_text(path.read_bytes())
            base.update({
                "content": text,
                "parse": "doc_heuristic",
                "note": "旧版 .doc 二进制格式经启发式提取，表格线/样式丢失，内容可能不完整；请结合上下文谨慎引用",
            })
        elif ext in DOCX_EXTS:
            text = _extract_docx_text(path)
            base.update({"content": text, "parse": "docx"})
        elif ext in XLSX_EXTS:
            text = _extract_xlsx_text(path)
            base.update({"content": text, "parse": "xlsx"})
        elif ext in XLS_EXT:
            text = _extract_xls_text(path)
            base.update({"content": text, "parse": "xls"})
        elif ext in PDF_EXTS:
            text = _extract_pdf_text(path.read_bytes())
            base.update({"content": text, "parse": "pdf"})
        elif ext in PPTX_EXTS:
            text = _extract_pptx_text(path.read_bytes())
            base.update({"content": text, "parse": "pptx"})
        elif ext in TEXT_EXTS:
            text = _decode_bytes(path.read_bytes())[:READ_MAX_CHARS]
            base.update({"content": text, "parse": "text"})
        else:
            base.update({
                "status": "unsupported",
                "message": (
                    f".{ext or '无扩展名'} 为二进制格式，暂无解析器。"
                    "可解析格式：文本类（txt/md/csv/json/代码等）、docx/doc、"
                    "xlsx/xls、pdf、pptx"
                ),
            })
            return base
    except ValueError as exc:
        return {"status": "error", "path": str(path), "message": str(exc)}
    except OSError as exc:
        return {"status": "error", "path": str(path), "message": f"文件读取失败：{exc}"}
    if len(base.get("content", "")) >= READ_MAX_CHARS:
        base["truncated"] = True
        base["note"] = (base.get("note") or "") + f"内容超 {READ_MAX_CHARS} 字符已截断"
    base["latency_ms"] = int((time.monotonic() - started) * 1000)
    return base


def _walk_files(path: Path) -> List[Path]:
    """递归枚举目录下全部普通文件（BFS：先本层文件后子目录，层内名称序）。"""
    out: List[Path] = []
    queue: List[Path] = [path]
    while queue:
        cur = queue.pop(0)
        try:
            entries = sorted(
                os.scandir(cur), key=lambda e: (not e.is_dir(), e.name.lower()))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_dir():
                    queue.append(Path(entry.path))
                elif entry.is_file():
                    out.append(Path(entry.path))
            except OSError:
                continue
    return out


def _extract_tree(path: Path, files: List[Path]) -> Dict[str, Any]:
    """全量提取：逐文件走既有解析器（read_file 同口径），失败/不支持的文件
    status 照实记录、content 置空——单文件坏不掉整棵树。"""
    items: List[Dict[str, Any]] = []
    total = 0
    for f in files:
        r = read_file(f)
        content = str(r.get("content", "")) if r.get("status") == "ok" else ""
        total += len(content)
        items.append({
            "path": str(f),
            "name": f.name,
            "ext": f.suffix.lstrip(".").lower(),
            "status": str(r.get("status", "error")),
            "parse": r.get("parse"),
            "chars": len(content),
            "content": content,
        })
    return {
        "root": str(path),
        "file_count": len(items),
        "total_chars": total,
        "files": items,
    }


def batch_tree(path: Path) -> Dict[str, Any]:
    """批量精读入口：目录签名未变 → 缓存命中零解析；否则全量提取后回填缓存。"""
    files = _walk_files(path)
    signature: List[Tuple[str, int, int]] = []
    for f in files:
        try:
            st = f.stat()
            signature.append((str(f), st.st_size, int(st.st_mtime)))
        except OSError:
            signature.append((str(f), -1, 0))
    sig = tuple(signature)
    key = str(path).lower()
    now = time.monotonic()
    with _BATCH_CACHE_LOCK:
        hit = _BATCH_CACHE.get(key)
        if hit and hit["sig"] == sig and now - hit["ts"] < BATCH_CACHE_TTL_SECONDS:
            hit["ts"] = now
            return hit["data"]
    data = _extract_tree(path, files)
    data["files_fingerprint"] = hashlib.sha1(repr(sig).encode("utf-8")).hexdigest()[:12]
    with _BATCH_CACHE_LOCK:
        if len(_BATCH_CACHE) >= _BATCH_CACHE_MAX_ENTRIES:
            _BATCH_CACHE.pop(next(iter(_BATCH_CACHE)))
        _BATCH_CACHE[key] = {"sig": sig, "ts": now, "data": data}
    return data


def _normalize_path(path_str: str) -> str:
    """归一化用户/模型给的路径：空白、成对/单侧引号（含中文）、file:/// URL。"""
    clean = (path_str or "").strip()
    for quote in ('"', "'", "「", "」", "『", "』", "“", "”", "‘", "’"):
        clean = clean.replace(quote, "")
    clean = clean.strip()
    low = clean.lower()
    if low.startswith("file:///"):
        clean = unquote(clean[len("file:///"):])
    elif low.startswith("file://"):
        clean = unquote(clean[len("file://"):])
    return clean.strip()


def resolve(path_str: str, mode: str = "auto") -> Dict[str, Any]:
    """工具入口：path + mode(auto|list|read|batch) → 结构化结果（不抛异常）。"""
    clean = _normalize_path(path_str)
    if not clean:
        return {"status": "error", "message": "path 必填"}
    path = Path(clean)
    target_mode = mode
    if target_mode == "auto":
        target_mode = "list" if path.is_dir() else "read"
    if target_mode == "list":
        if not path.exists():
            return {"status": "error", "path": clean, "message": "路径不存在"}
        if not path.is_dir():
            return {"status": "error", "path": clean, "message": "该路径是文件，请用 mode=read 读文件"}
        return list_dir(path)
    if target_mode == "batch":
        if not path.exists():
            return {"status": "error", "path": clean, "message": "路径不存在"}
        if not path.is_dir():
            return {"status": "error", "path": clean,
                    "message": "mode=batch 仅支持目录（批量递归精读）；单文件请用 mode=read"}
        result = batch_tree(path)
        result["status"] = "ok"
        result["mode"] = "batch"
        return result
    return read_file(path)


# ---------------------------------------------------------------------------
# 2.1.51 write_local_file：本地写文件（建目录 + 写文件，full 档位专属）。
# ---------------------------------------------------------------------------

WRITE_MAX_FILES = 30
WRITE_MAX_FILE_CHARS = 60_000
WRITE_MAX_TOTAL_CHARS = 200_000


def write_files(root_str: str, files: Any, overwrite: bool = True) -> Dict[str, Any]:
    """write_local_file 工具入口：root + files[{path, content}] → 建目录并写文件。

    结构化返回不抛异常；目录不存在自动多级创建；文件路径必须相对根目录且不得
    越界（.. / 绝对路径 / 盘符 / 空段一律拒），杜绝写到根目录之外。
    """
    clean = _normalize_path(root_str)
    if not clean:
        return {"status": "error", "message": "path 必填（写入根目录，本机绝对路径）"}
    root = Path(clean)
    if not root.is_absolute():
        return {"status": "error", "path": clean,
                "message": "path 须为本机绝对路径（如 D:\\知识库\\wiki）"}
    if not isinstance(files, list) or not files:
        return {"status": "error", "path": clean,
                "message": "files 必填（非空数组，每项 {path, content}）"}
    if len(files) > WRITE_MAX_FILES:
        return {"status": "error", "path": clean,
                "message": f"单次最多写入 {WRITE_MAX_FILES} 个文件，超出请分多次调用"}
    parsed_items: List[tuple] = []
    total_chars = 0
    for i, item in enumerate(files, 1):
        if not isinstance(item, dict):
            return {"status": "error", "path": clean,
                    "message": f"files[{i}] 须为对象 {{path, content}}"}
        rel = _normalize_path(str(item.get("path") or "")).replace("\\", "/").strip("/")
        parts = [p for p in rel.split("/") if p and p != "."]
        if not parts:
            return {"status": "error", "path": clean,
                    "message": f"files[{i}].path 必填（相对根目录的文件路径）"}
        if any(p == ".." or ":" in p for p in parts):
            return {"status": "error", "path": clean,
                    "message": f"files[{i}].path 非法：不得包含 .. 或盘符（仅相对根目录的子路径）"}
        content = item.get("content")
        content = "" if content is None else str(content)
        if len(content) > WRITE_MAX_FILE_CHARS:
            return {"status": "error", "path": clean,
                    "message": f"files[{i}] 内容 {len(content)} 字符超单文件上限 "
                               f"{WRITE_MAX_FILE_CHARS}，请拆分文件或分多次调用"}
        total_chars += len(content)
        if total_chars > WRITE_MAX_TOTAL_CHARS:
            return {"status": "error", "path": clean,
                    "message": f"单次写入总量超 {WRITE_MAX_TOTAL_CHARS} 字符上限，请分多次调用"}
        parsed_items.append((parts, content))
    out_files: List[Dict[str, Any]] = []
    written = skipped = 0
    for (parts, content), item in zip(parsed_items, files):
        rel = "/".join(parts)
        full = root.joinpath(*parts)
        try:
            full.parent.mkdir(parents=True, exist_ok=True)
            if full.exists() and not overwrite:
                out_files.append({"path": rel, "status": "exists_skipped", "chars": 0})
                skipped += 1
                continue
            full.write_text(content, encoding="utf-8")
            out_files.append({"path": rel, "status": "written", "chars": len(content)})
            written += 1
        except OSError as exc:
            return {"status": "error", "path": clean, "files": out_files,
                    "message": f"写入 {rel} 失败：{exc}"}
    return {
        "status": "ok", "mode": "write", "root": str(root),
        "files": out_files, "written": written, "exists_skipped": skipped,
        "total_chars": total_chars,
        "note": "以上文件已实际写入本机磁盘；若本次计划写入的文件尚未全部写完，"
                "请继续调用本工具补齐剩余文件，全部完成后列出实际目录树与文件清单，"
                "再向用户总结交付",
    }
