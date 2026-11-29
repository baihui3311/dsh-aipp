"""知识库文档管道测试（迭代 7 / T03，架构 §4.1 清单 / D7-11~D7-13/D7-17）。

覆盖：
- 分块边界（D7-11）：512 est-token/重叠 64/seq 从 1 连续/meta 来源定位/
  token_count=est 口径/单元边界不分割/长单元字符硬切
- 解析三格式：单元 meta（pdf 页/docx 段落号/xlsx sheet+行号）、<50 字符判
  「扫描件无文本层」、N6 截断标记、坏文件/伪装扩展名 ParseFailedError
- 嵌入服务（替身/stub，不载真模型）：就绪三态、batch=32 与归一化参数、
  小端 float32 恒 4096 字节、1024 维断言
- 认领 SQL 并发唯一性（双线程拾取同一 pending 仅一份）、FIFO、僵尸 parsing 回收
- 管道编排：done 全链核验、失败三注入 error_summary 非空且同库他文档无恙、
  blocked_model 双向流转、重解析幂等（旧 chunk 全删重建无重复）、文件缺失判 failed
- reparse：40903（parsing 中）、happy path + 审计 kb.reparse
- pipeline_main：非 leader 空转零拾取、leader 上任僵尸回收+串行处理（替身断言）

测试数据口径：演示文档行（id=1，pending）在模块期「泊出」pending 队列
（置 done，拆除恢复 pending——check_seed 仅断言存在性与扩展名，不受影响）；
测试库/文档行与磁盘文件由 conftest cleanup_kb_test_data 水位线清理。
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import threading

import numpy as np
import pytest
from sqlalchemy import text

from app.core.config import settings
from app.core.database import SessionLocal
from app.services import kb_pipeline_service as pipeline
from app.services.kb_chunker import chunk_units
from app.services.kb_embedding_service import EmbeddingService
from app.services.kb_parsers import (
    MIN_TEXT_CHARS,
    ParseFailedError,
    parse_document,
)
from app.services.scheduler_service import scheduler_service

KB_URL = "/api/v1/kb"


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def scalar(sql: str, **params):
    db = SessionLocal()
    try:
        return db.execute(text(sql), params).scalar()
    finally:
        db.close()


def execute(sql: str, **params) -> None:
    db = SessionLocal()
    try:
        db.execute(text(sql), params)
        db.commit()
    finally:
        db.close()


@pytest.fixture(scope="module", autouse=True)
def park_demo_doc():
    """演示文档行泊出 pending 队列（认领按 id 序，避免测试认领事与 id=1）。

    check_seed 对演示行仅断言存在性+file_ext（不涉状态）；拆除恢复 pending 种子终态。
    """
    db = SessionLocal()
    try:
        row = db.execute(
            text("SELECT d.id, d.parse_status FROM dbo.kb_doc d "
                 "JOIN dbo.kb_base b ON b.id = d.base_id "
                 "WHERE b.name = N'平台使用说明' AND d.file_ext = N'docx'")
        ).first()
    finally:
        db.close()
    demo_id, original = (int(row[0]), str(row[1])) if row else (None, None)
    if demo_id is not None:
        execute("UPDATE dbo.kb_doc SET parse_status = N'done' WHERE id = :i", i=demo_id)
    yield demo_id
    if demo_id is not None:
        execute(
            "UPDATE dbo.kb_doc SET parse_status = :s WHERE id = :i",
            s=original or "pending", i=demo_id,
        )


def _drain_pending() -> None:
    """认领类用例前置：清空遗留 pending（置 failed 测试占位，会话级水位线清理）。"""
    execute(
        "UPDATE dbo.kb_doc SET parse_status = N'failed', "
        "error_summary = N'pytest 队列排空占位' WHERE parse_status = N'pending'"
    )


def _make_docx_bytes(paragraphs: list[str]) -> bytes:
    from docx import Document

    document = Document()
    for paragraph in paragraphs:
        document.add_paragraph(paragraph)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _make_xlsx_bytes(sheets: dict[str, list[list]]) -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    first = True
    for title, rows in sheets.items():
        sheet = workbook.active if first else workbook.create_sheet()
        first = False
        sheet.title = title
        for row in rows:
            sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _make_pdf_bytes(pages: list[str]) -> bytes:
    """最小文本层 pdf（spike_kb_t01.py:195-219 同手法；Helvetica 仅支持 ASCII）。"""
    from pypdf import PdfWriter
    from pypdf.generic import (
        ArrayObject,
        DecodedStreamObject,
        DictionaryObject,
        NameObject,
    )

    writer = PdfWriter()
    for page_text in pages:
        page = writer.add_blank_page(width=612, height=792)
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 72 720 Td ({page_text}) Tj ET".encode("latin-1"))
        font = DictionaryObject()
        font.update({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        resources = DictionaryObject()
        resources.update({NameObject("/Font"): DictionaryObject()})
        font_ref = writer._add_object(font)
        resources["/Font"][NameObject("/F1")] = font_ref
        page[NameObject("/Resources")] = resources
        contents = ArrayObject()
        contents.append(writer._add_object(stream))
        page[NameObject("/Contents")] = contents
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _create_base(client, headers, name: str) -> int:
    resp = client.post(KB_URL + "/bases", json={"name": name, "description": "T03 管道用例"},
                       headers=headers)
    assert resp.status_code == 200, resp.text
    return int(resp.json()["data"]["id"])


def _upload(client, headers, base_id: int, file_name: str, data: bytes) -> int:
    resp = client.post(
        f"{KB_URL}/bases/{base_id}/docs",
        files={"file": (file_name, data, "application/octet-stream")},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    return int(resp.json()["data"]["id"])


def _doc_row(doc_id: int) -> dict:
    db = SessionLocal()
    try:
        row = db.execute(
            text("SELECT id, base_id, file_name, file_ext, storage_path, parse_status, "
                 "error_summary, chunk_count FROM dbo.kb_doc WHERE id = :i"),
            {"i": doc_id},
        ).first()
        assert row is not None
        return {
            "id": int(row[0]), "base_id": int(row[1]), "file_name": row[2],
            "file_ext": row[3], "storage_path": row[4], "parse_status": row[5],
            "error_summary": row[6], "chunk_count": int(row[7]),
        }
    finally:
        db.close()


def _claim_dict(doc_id: int) -> dict:
    row = _doc_row(doc_id)
    return {key: row[key] for key in ("id", "base_id", "file_name", "file_ext", "storage_path")}


def _chunk_rows(doc_id: int) -> list:
    db = SessionLocal()
    try:
        return db.execute(
            text("SELECT seq, content, token_count, DATALENGTH(embedding), meta_json "
                 "FROM dbo.kb_chunk WHERE doc_id = :i ORDER BY seq"),
            {"i": doc_id},
        ).all()
    finally:
        db.close()


class FakeEmbeddingService:
    """假嵌入替身（不载真模型）：确定性 1024 维 L2 归一化小端 float32 字节。"""

    def __init__(self, ready: bool = True) -> None:
        self.ready = ready
        self.embed_calls = 0

    def status(self) -> dict:
        return {
            "status": "ready" if self.ready else "not_downloaded",
            "model": "bge-m3", "dims": 1024, "error": None,
        }

    def check_ready(self) -> bool:
        return self.ready

    def embed(self, texts: list[str]) -> list[bytes]:
        self.embed_calls += 1
        return [self._blob(text) for text in texts]

    @staticmethod
    def _blob(text: str) -> bytes:
        seed = int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "little")
        vector = np.random.default_rng(seed).standard_normal(1024)
        vector = vector / np.linalg.norm(vector)
        return np.asarray(vector, dtype="<f4").tobytes()


@pytest.fixture
def fake_embedding(monkeypatch):
    """管道内嵌服务替换为替身（monkeypatch 模块级引用；用例间互不影响）。"""
    fake = FakeEmbeddingService(ready=True)
    monkeypatch.setattr(pipeline, "embedding_service", fake)
    return fake


# ---------------------------------------------------------------------------
# 1. 分块边界（D7-11）
# ---------------------------------------------------------------------------

def test_chunker_boundary_overlap_seq_meta():
    """512 est-token（1024 字符）上限/128 字符重叠/seq 从 1 连续/token_count=est/meta 定位。"""
    units = [
        {"text": "一" * 600, "meta": {"page": 1}},
        {"text": "二" * 600, "meta": {"page": 2}},
        {"text": "三" * 300, "meta": {"page": 3}},
    ]
    chunks = chunk_units(units)
    assert [c["seq"] for c in chunks] == list(range(1, len(chunks) + 1))
    assert all(len(c["content"]) <= 1024 for c in chunks)
    # token_count=est 口径（ceil(chars/2)）
    assert all(c["token_count"] == (len(c["content"]) + 1) // 2 for c in chunks)
    # 相邻块 128 字符前缀重叠（步进 896）
    for prev, nxt in zip(chunks, chunks[1:]):
        step = len(prev["content"]) - 128
        assert nxt["content"][:128] == prev["content"][step:step + 128]
    # meta=块起始命中的首个单元
    assert chunks[0]["meta"] == {"page": 1}
    assert chunks[-1]["meta"] == {"page": 2}  # 块 3 起点 1073 落在单元 2（end=1201）
    # 全覆盖：首块起于 0、末块止于文末
    assert chunks[-1]["content"].endswith("三" * 10)


def test_chunker_unit_boundary_not_split():
    """单元边界优先：单元均未超长时，切点恰落单元结束位置（页/段落不分割）。"""
    units = [{"text": "x" * 400, "meta": {"para_start": 1}},
             {"text": "y" * 400, "meta": {"para_start": 2}}]
    chunks = chunk_units(units)
    # 400+1+400=801 ≤ 1024 → 单块，不切
    assert len(chunks) == 1
    assert chunks[0]["content"] == "x" * 400 + "\n" + "y" * 400
    assert chunks[0]["meta"] == {"para_start": 1}

    units = [{"text": "x" * 700, "meta": {"para_start": 1}},
             {"text": "y" * 700, "meta": {"para_start": 2}}]
    chunks = chunk_units(units)
    # 701 > 1024 联合超长 → 首块恰止单元 1 结束（700 字符，不跨单元拼到 1024）
    assert chunks[0]["content"] == "x" * 700
    assert chunks[1]["meta"] == {"para_start": 1}  # 重叠段起点仍命中单元 1


def test_chunker_long_unit_hard_cut():
    """单单元超 1024 字符 → 字符硬切，seq 连续、重叠 128、无死循环（步进 896）。"""
    units = [{"text": "长" * 3000, "meta": {"page": 1}}]
    chunks = chunk_units(units)
    assert [c["seq"] for c in chunks] == list(range(1, len(chunks) + 1))
    assert len(chunks) == 4  # ceil((3000-128)/896)=4（首块 1024，步进 896）
    assert len(chunks[0]["content"]) == 1024
    assert chunks[1]["content"][:128] == chunks[0]["content"][-128:]
    assert "".join(c["content"] for c in chunks)  # 非空
    assert all(c["meta"] == {"page": 1} for c in chunks)
    # 末块终点=3000（起点 896×3=2688）
    assert len(chunks[-1]["content"]) == 3000 - 896 * 3


def test_chunker_empty_and_meta_formats():
    """空单元序列 → 空；xlsx meta 携带 sheet+row_start。"""
    assert chunk_units([]) == []
    chunks = chunk_units([{"text": "考勤 请假 三天以内部门负责人审批",
                           "meta": {"sheet": "制度", "row_start": 12}}])
    assert len(chunks) == 1
    assert chunks[0]["meta"] == {"sheet": "制度", "row_start": 12}
    assert chunks[0]["seq"] == 1


# ---------------------------------------------------------------------------
# 2. 解析三格式（单元 meta / <50 判扫描件 / 截断 / 损坏文件）
# ---------------------------------------------------------------------------

def test_parse_docx_units_meta():
    """docx 段落单元：空段跳号保持原段落号（para_start=原序号）。"""
    data = _make_docx_bytes(["第一段：请假审批流程说明。" * 4, "", "第三段：考勤制度说明文本。" * 4])
    result = parse_document("docx", data)
    assert [u["meta"]["para_start"] for u in result.units] == [1, 3]
    assert result.truncated is False
    assert "请假审批" in result.full_text and "考勤制度" in result.full_text


def test_parse_xlsx_units_meta():
    """xlsx 行单元：sheet 名+row_start（含表头首行）。"""
    data = _make_xlsx_bytes({
        "制度": [["章节", "内容"], ["请假", "请假审批需要部门负责人签字审批后方可生效"]],
        "考勤": [["说明", "考勤打卡每日两次，迟到早退按月统计汇总处理"]],
    })
    result = parse_document("xlsx", data)
    metas = [u["meta"] for u in result.units]
    assert {"sheet": "制度", "row_start": 1} in metas
    assert {"sheet": "制度", "row_start": 2} in metas
    assert {"sheet": "考勤", "row_start": 1} in metas
    assert "请假审批" in result.full_text


def test_parse_pdf_units_meta():
    """pdf 逐页单元：meta.page 从 1 起。"""
    data = _make_pdf_bytes([
        "Leave approval requires department manager sign before taking effect.",
        "Attendance policy requires two check-ins per workday for all staff.",
    ])
    result = parse_document("pdf", data)
    assert [u["meta"]["page"] for u in result.units] == [1, 2]
    assert "Leave approval" in result.full_text


def test_parse_md_units_meta():
    """md 逐行单元：空行跳号保持原行号（block_start=原行号），UTF-8 解码。"""
    body = (
        "# 生产工单数据字典\n\n"
        "| 字段 | 说明 |\n"
        "| FBILLNO | 单据编号 |\n"
        "| FQTY | 计划数量 |\n\n"
        "## 关联关系\n\n"
        "T_PRD_MO.FID 关联 T_PRD_MOENTRY.FID 单身明细数据行。\n"
    )
    result = parse_document("md", body.encode("utf-8"))
    assert [u["meta"]["block_start"] for u in result.units] == [1, 3, 4, 5, 7, 9]
    assert result.truncated is False
    assert "FBILLNO" in result.full_text and "关联关系" in result.full_text


def test_parse_md_bad_encoding_failed():
    """md 非 UTF-8 字节流（伪装/坏编码）→ ParseFailedError 与三格式失败口径一致。"""
    with pytest.raises(ParseFailedError, match="md 解析失败"):
        parse_document("md", b"\xff\xfe\x4d\x5a\x90\x00 bad gbk bytes \xd6\xd0\xce\xc4")
    with pytest.raises(ParseFailedError):
        parse_document("md", b"")
    # 恰达 50 字符阈值通过
    result = parse_document("md", ("字" * MIN_TEXT_CHARS).encode("utf-8"))
    assert len(result.full_text) >= MIN_TEXT_CHARS


def test_parse_scanned_low_text_failed():
    """<50 字符判 failed「扫描件无文本层，不支持 OCR」（PRD R7-09）。"""
    data = _make_docx_bytes(["太短"])
    with pytest.raises(ParseFailedError, match="扫描件无文本层，不支持 OCR"):
        parse_document("docx", data)
    # 恰达阈值通过
    data = _make_docx_bytes(["字" * MIN_TEXT_CHARS])
    result = parse_document("docx", data)
    assert len(result.full_text) >= MIN_TEXT_CHARS


def test_parse_corrupt_and_disguised_failed():
    """坏 pdf / 伪装扩展名（exe 改名）/ 空文件 → ParseFailedError 不 crash。"""
    for ext, payload in [
        ("pdf", b"not a real pdf content at all"),
        ("pdf", b"MZ\x90\x00 fake exe disguised"),
        ("docx", b"MZ\x90\x00 fake exe disguised"),
        ("xlsx", b"PK\x03\x04 broken zip tail"),
        ("docx", b""),
    ]:
        with pytest.raises(ParseFailedError) as exc_info:
            parse_document(ext, payload)
        assert str(exc_info.value).strip()


def test_parse_truncation_note(monkeypatch):
    """N6：解析文本超 kb_max_text_chars 截断并置 truncated（error_summary 管道组装）。"""
    monkeypatch.setattr(settings, "kb_max_text_chars", 120)
    data = _make_docx_bytes(["甲" * 100, "乙" * 100, "丙" * 100])
    result = parse_document("docx", data)
    assert result.truncated is True
    assert len(result.full_text) <= 120


# ---------------------------------------------------------------------------
# 3. 嵌入服务（替身/stub，不载真模型）
# ---------------------------------------------------------------------------

def test_embedding_not_downloaded(tmp_path, monkeypatch):
    """目录缺失/关键文件不全 → not_downloaded；check_ready False。"""
    monkeypatch.setattr(settings, "kb_embedding_model_dir", str(tmp_path))
    service = EmbeddingService()
    assert service.status()["status"] == "not_downloaded"
    assert service.check_ready() is False
    # 目录在但关键文件不全
    (tmp_path / "config.json").write_text("{}")
    assert EmbeddingService().status()["status"] == "not_downloaded"


def test_embedding_serialization_and_params(tmp_path, monkeypatch):
    """embed：batch=32+normalize_embeddings=True 传参、小端 float32 恒 4096 字节、归一化。"""
    for name in ("config.json", "tokenizer.json", "pytorch_model.bin"):
        (tmp_path / name).write_text("x")
    monkeypatch.setattr(settings, "kb_embedding_model_dir", str(tmp_path))

    calls = {}

    class StubModel:
        def encode(self, texts, batch_size, normalize_embeddings, show_progress_bar):
            calls["args"] = (batch_size, normalize_embeddings, show_progress_bar, len(texts))
            rows = np.ones((len(texts), 1024), dtype=np.float32)
            return rows / np.float32(np.sqrt(1024.0))  # 模拟库内归一化

    service = EmbeddingService()
    service._model = StubModel()
    blobs = service.embed(["句子甲", "句子乙"])
    assert calls["args"] == (settings.kb_embed_batch_size, True, False, 2)
    assert len(blobs) == 2
    for blob in blobs:
        assert len(blob) == 4096  # 恒 4096 字节（1024 维×4B，A1① 口径）
        vector = np.frombuffer(blob, dtype="<f4")
        assert vector.shape == (1024,)
        assert abs(float(np.linalg.norm(vector)) - 1.0) < 1e-5


def test_embedding_dims_assertion(tmp_path, monkeypatch):
    """维度 ≠1024 → RuntimeError（防模型目录指错，D7-17⑤）。"""
    for name in ("config.json", "tokenizer.json", "pytorch_model.bin"):
        (tmp_path / name).write_text("x")
    monkeypatch.setattr(settings, "kb_embedding_model_dir", str(tmp_path))

    class BadModel:
        def encode(self, texts, batch_size, normalize_embeddings, show_progress_bar):
            return np.ones((len(texts), 512), dtype=np.float32)

    service = EmbeddingService()
    service._model = BadModel()
    with pytest.raises(RuntimeError, match="维度断言失败"):
        service.embed(["x"])


def test_embedding_load_failed_cached(tmp_path, monkeypatch):
    """加载失败缓存 load_failed 不反复重试（模型对象不重复实例化）。"""
    import sys

    for name in ("config.json", "tokenizer.json", "pytorch_model.bin"):
        (tmp_path / name).write_text("x")
    monkeypatch.setattr(settings, "kb_embedding_model_dir", str(tmp_path))
    service = EmbeddingService()

    class ExplodingST:
        def __init__(self, *args, **kwargs):
            raise OSError("权重文件损坏")

    # sys.modules 注入假模块：_ensure_loaded 内 from 导入命中，不真载重库
    monkeypatch.setitem(
        sys.modules, "sentence_transformers",
        type("FakeSTModule", (), {"SentenceTransformer": ExplodingST}),
    )
    first = service.status()
    assert first["status"] == "load_failed"
    assert first["error"]
    second = service.status()
    assert second["status"] == "load_failed"  # 缓存失败态不反复重试


# ---------------------------------------------------------------------------
# 4. 认领并发唯一性 / FIFO / 僵尸回收（D7-13）
# ---------------------------------------------------------------------------

def test_claim_concurrent_unique(client, admin_headers):
    """双线程同时拾取同一 pending：仅一份成功（CTE+UPDLOCK/READPAST+OUTPUT）。"""
    _drain_pending()
    base_id = _create_base(client, admin_headers, "T03认领并发库")
    doc_id = _upload(client, admin_headers, base_id, "并发认领.docx",
                     _make_docx_bytes(["并发认领测试文本。" * 8]))
    barrier = threading.Barrier(2)
    results: list = []

    def worker():
        barrier.wait(timeout=10)
        results.append(pipeline.claim_one_pending())

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
    claimed = [r for r in results if r is not None]
    assert len(claimed) == 1, f"并发认领应仅一份成功：{results}"
    assert claimed[0]["id"] == doc_id
    assert claimed[0]["file_ext"] == "docx"
    assert _doc_row(doc_id)["parse_status"] == "parsing"


def test_claim_fifo_order(client, admin_headers):
    """队列 FIFO（ORDER BY id）：先认领低 id；队列空返回 None。"""
    _drain_pending()
    base_id = _create_base(client, admin_headers, "T03认领顺序库")
    first = _upload(client, admin_headers, base_id, "先入队.docx",
                    _make_docx_bytes(["先入队文本。" * 8]))
    second = _upload(client, admin_headers, base_id, "后入队.docx",
                     _make_docx_bytes(["后入队文本。" * 8]))
    assert pipeline.claim_one_pending()["id"] == first
    assert pipeline.claim_one_pending()["id"] == second
    assert pipeline.claim_one_pending() is None


def test_zombie_recovery(client, admin_headers):
    """僵尸 parsing（updated_at 超 600s）→ 重置 pending；新 parsing 不误回收。"""
    base_id = _create_base(client, admin_headers, "T03僵尸回收库")
    zombie = _upload(client, admin_headers, base_id, "僵尸.docx",
                     _make_docx_bytes(["僵尸文档文本。" * 8]))
    fresh = _upload(client, admin_headers, base_id, "鲜活.docx",
                    _make_docx_bytes(["鲜活在处理文本。" * 8]))
    execute("UPDATE dbo.kb_doc SET parse_status = N'parsing', "
            "updated_at = DATEADD(MINUTE, -11, SYSUTCDATETIME()) WHERE id = :i", i=zombie)
    execute("UPDATE dbo.kb_doc SET parse_status = N'parsing', "
            "updated_at = SYSUTCDATETIME() WHERE id = :i", i=fresh)
    recovered = pipeline.recover_zombie_docs()
    assert recovered == 1
    assert _doc_row(zombie)["parse_status"] == "pending"
    assert _doc_row(fresh)["parse_status"] == "parsing"


# ---------------------------------------------------------------------------
# 5. 管道编排（done 全链 / 失败三注入 / blocked 双向 / 重解析幂等）
# ---------------------------------------------------------------------------

def _claim_and_process(doc_id: int) -> None:
    """经原子认领拾取指定文档并处理（认领唯一路径，禁手工置 parsing）。"""
    claimed = pipeline.claim_one_pending()
    assert claimed is not None and claimed["id"] == doc_id, f"认领结果：{claimed}"
    pipeline.process_claimed_doc(claimed)


def test_pipeline_docx_done_full_chain(client, admin_headers, fake_embedding):
    """docx 全链：done、chunk_count>0、seq 从 1 连续、embedding 恒 4096 字节、
    token_count=est、meta ISJSON 且 para_start 定位、chunk_count=实际行数。"""
    _drain_pending()
    base_id = _create_base(client, admin_headers, "T03全链库")
    paragraphs = [f"第{n}段：请假审批流程与考勤管理制度说明文本。" * 30 for n in range(1, 6)]
    doc_id = _upload(client, admin_headers, base_id, "制度汇编.docx",
                     _make_docx_bytes(paragraphs))
    _claim_and_process(doc_id)
    row = _doc_row(doc_id)
    assert row["parse_status"] == "done"
    assert row["chunk_count"] > 0
    assert row["error_summary"] is None
    chunks = _chunk_rows(doc_id)
    assert len(chunks) == row["chunk_count"]
    assert [c[0] for c in chunks] == list(range(1, len(chunks) + 1))
    for _, content, token_count, emb_len, meta_json in chunks:
        assert emb_len == 4096
        assert token_count == (len(content) + 1) // 2
        meta = json.loads(meta_json)
        assert meta["para_start"] >= 1
    assert fake_embedding.embed_calls >= 1


def test_pipeline_three_formats_done(client, admin_headers, fake_embedding):
    """pdf/docx/xlsx 三格式管道均 done、meta 定位格式正确。"""
    _drain_pending()
    base_id = _create_base(client, admin_headers, "T03三格式库")
    pdf_id = _upload(client, admin_headers, base_id, "english_policy.pdf", _make_pdf_bytes([
        "Leave approval requires department manager sign before taking effect. " * 3,
        "Attendance policy requires two check-ins per workday for all staff. " * 3,
    ]))
    docx_id = _upload(client, admin_headers, base_id, "制度.docx",
                      _make_docx_bytes(["请假审批管理制度。" * 10] * 3))
    xlsx_id = _upload(client, admin_headers, base_id, "台账.xlsx", _make_xlsx_bytes({
        "台账": [["项目", "说明"]] + [[f"条目{n}", "考勤与请假台账记录说明文本"] for n in range(1, 8)]
    }))
    _claim_and_process(pdf_id)
    _claim_and_process(docx_id)
    _claim_and_process(xlsx_id)
    for doc_id, key in ((pdf_id, "page"), (docx_id, "para_start"), (xlsx_id, "sheet")):
        row = _doc_row(doc_id)
        assert row["parse_status"] == "done" and row["chunk_count"] > 0, row
        meta = json.loads(_chunk_rows(doc_id)[0][4])
        assert key in meta
    xlsx_meta = json.loads(_chunk_rows(xlsx_id)[0][4])
    assert "row_start" in xlsx_meta


def test_pipeline_failure_three_injections(client, admin_headers, fake_embedding):
    """失败三注入：坏 pdf/伪装扩展名/空文本 docx → failed+error_summary 非空；
    同库正常文档 done 不受影响（N4）。"""
    _drain_pending()
    base_id = _create_base(client, admin_headers, "T03失败注入库")
    bad_pdf = _upload(client, admin_headers, base_id, "损坏.pdf", b"%PDF-1.4 broken tail")
    disguised = _upload(client, admin_headers, base_id, "伪装.pdf", b"MZ\x90\x00 exe bytes")
    empty_docx = _upload(client, admin_headers, base_id, "空文本.docx",
                         _make_docx_bytes(["短"]))
    good = _upload(client, admin_headers, base_id, "正常.docx",
                   _make_docx_bytes(["正常制度文本。" * 10]))
    for doc_id in (bad_pdf, disguised, empty_docx, good):
        _claim_and_process(doc_id)
    for doc_id in (bad_pdf, disguised, empty_docx):
        row = _doc_row(doc_id)
        assert row["parse_status"] == "failed", row
        assert row["error_summary"], row
        assert _chunk_rows(doc_id) == []
    assert "扫描件无文本层" in (_doc_row(empty_docx)["error_summary"] or "")
    good_row = _doc_row(good)
    assert good_row["parse_status"] == "done" and good_row["chunk_count"] > 0


def test_pipeline_missing_file_failed(client, admin_headers, fake_embedding):
    """磁盘文件缺失 → failed 明示「文件缺失请重新上传」（D7-20①/PRD R7-08）。"""
    _drain_pending()
    base_id = _create_base(client, admin_headers, "T03文件缺失库")
    doc_id = _upload(client, admin_headers, base_id, "将消失.docx",
                     _make_docx_bytes(["文件缺失演练文本。" * 8]))
    from app.services.kb_service import kb_files_root

    disk = kb_files_root() / str(base_id)
    for path in disk.iterdir():
        path.unlink()
    _claim_and_process(doc_id)
    row = _doc_row(doc_id)
    assert row["parse_status"] == "failed"
    assert "文件缺失请重新上传" in (row["error_summary"] or "")


def test_pipeline_blocked_model_bidirectional(client, admin_headers, monkeypatch):
    """blocked_model 双向流转：模型未就绪 → blocked_model（不计 failed、不耗嵌入）；
    reparse → pending；模型恢复 → 重跑 done。"""
    _drain_pending()
    base_id = _create_base(client, admin_headers, "T03模型阻塞库")
    doc_id = _upload(client, admin_headers, base_id, "等待模型.docx",
                     _make_docx_bytes(["等待模型恢复文本。" * 8]))
    # 未就绪方向
    not_ready = FakeEmbeddingService(ready=False)
    monkeypatch.setattr(pipeline, "embedding_service", not_ready)
    _claim_and_process(doc_id)
    row = _doc_row(doc_id)
    assert row["parse_status"] == "blocked_model"
    assert not_ready.embed_calls == 0  # 前置判定拦截，未消耗嵌入
    # reparse → pending → 模型恢复 → done（服务层直调，API 层另有用例）
    db = SessionLocal()
    try:
        pipeline.reparse_doc(db, doc_id, operator_id=1, ip="127.0.0.1")
    finally:
        db.close()
    assert _doc_row(doc_id)["parse_status"] == "pending"
    ready = FakeEmbeddingService(ready=True)
    monkeypatch.setattr(pipeline, "embedding_service", ready)
    _claim_and_process(doc_id)
    row = _doc_row(doc_id)
    assert row["parse_status"] == "done" and row["chunk_count"] > 0


def test_reparse_idempotent_no_duplicate(client, admin_headers, fake_embedding):
    """重解析幂等：旧 chunk 全删重建、无重复 chunk（UQ(doc_id,seq) 兜底不失效）。"""
    _drain_pending()
    base_id = _create_base(client, admin_headers, "T03重解析库")
    doc_id = _upload(client, admin_headers, base_id, "重解析.docx",
                     _make_docx_bytes(["重解析幂等校验文本。" * 20]))
    _claim_and_process(doc_id)
    first = _chunk_rows(doc_id)
    assert first
    first_contents = sorted(c[1] for c in first)
    db = SessionLocal()
    try:
        pipeline.reparse_doc(db, doc_id, operator_id=1, ip="127.0.0.1")
    finally:
        db.close()
    row = _doc_row(doc_id)
    assert row["parse_status"] == "pending" and row["chunk_count"] == 0
    assert _chunk_rows(doc_id) == []  # 旧 chunk 全删
    _claim_and_process(doc_id)
    second = _chunk_rows(doc_id)
    assert len(second) == len(first)  # 无重复 chunk
    assert sorted(c[1] for c in second) == first_contents
    assert [c[0] for c in second] == list(range(1, len(second) + 1))


def test_pipeline_truncated_done_with_note(client, admin_headers, fake_embedding, monkeypatch):
    """N6 截断：done 但 error_summary 注明截断（共享约定 48）。"""
    monkeypatch.setattr(settings, "kb_max_text_chars", 2000)
    _drain_pending()
    base_id = _create_base(client, admin_headers, "T03截断库")
    doc_id = _upload(client, admin_headers, base_id, "超长.docx",
                     _make_docx_bytes(["甲" * 1500, "乙" * 1500]))
    _claim_and_process(doc_id)
    row = _doc_row(doc_id)
    assert row["parse_status"] == "done"
    assert "截断" in (row["error_summary"] or "")


# ---------------------------------------------------------------------------
# 6. reparse 接口（40903 / happy path + 审计）
# ---------------------------------------------------------------------------

def test_reparse_api_40903(client, admin_headers):
    """parsing 中重复点重新解析 → 40903「该文档正在处理中，请稍候」。"""
    base_id = _create_base(client, admin_headers, "T03重解析冲突库")
    doc_id = _upload(client, admin_headers, base_id, "处理中.docx",
                     _make_docx_bytes(["处理中文档文本。" * 8]))
    execute("UPDATE dbo.kb_doc SET parse_status = N'parsing' WHERE id = :i", i=doc_id)
    resp = client.post(f"{KB_URL}/docs/{doc_id}/reparse", headers=admin_headers)
    assert resp.status_code == 409
    assert resp.json()["code"] == 40903
    assert "正在处理中" in resp.json()["message"]
    assert _doc_row(doc_id)["parse_status"] == "parsing"  # 状态未被改动


def test_reparse_api_happy_and_audit(client, admin_headers, demo_headers):
    """done 文档 reparse → pending + 审计 kb.reparse 落库；demo 直调 40301。"""
    base_id = _create_base(client, admin_headers, "T03重解析审计库")
    doc_id = _upload(client, admin_headers, base_id, "审计.docx",
                     _make_docx_bytes(["审计校验文本。" * 8]))
    resp = client.post(f"{KB_URL}/docs/{doc_id}/reparse", headers=admin_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["parse_status"] == "pending"
    audit = scalar(
        "SELECT TOP (1) action FROM dbo.audit_log WHERE action = N'kb.reparse' "
        "AND target = :t ORDER BY id DESC", t=f"kb_doc:{doc_id}")
    assert audit == "kb.reparse"
    # demo 无 kb:manage 直调 40301
    resp = client.post(f"{KB_URL}/docs/{doc_id}/reparse", headers=demo_headers)
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301


def test_reparse_api_disabled_base_40001(client, admin_headers):
    """disabled 库下重解析 → 40001（§7.1 场景口径）。"""
    base_id = _create_base(client, admin_headers, "T03停用库")
    doc_id = _upload(client, admin_headers, base_id, "停用库文档.docx",
                     _make_docx_bytes(["停用库文档文本。" * 8]))
    resp = client.post(f"{KB_URL}/bases/{base_id}/toggle",
                       json={"status": "disabled"}, headers=admin_headers)
    assert resp.status_code == 200
    resp = client.post(f"{KB_URL}/docs/{doc_id}/reparse", headers=admin_headers)
    assert resp.status_code == 400
    assert resp.json()["code"] == 40001


# ---------------------------------------------------------------------------
# 7. pipeline_main 拾取循环（替身断言，D7-12）
# ---------------------------------------------------------------------------

def test_pipeline_main_non_leader_idles(monkeypatch):
    """非 leader：sleep 空转零拾取（is_leader False 时认领零调用）。"""
    calls = {"recover": 0, "claim": 0}
    monkeypatch.setattr(pipeline, "recover_zombie_docs",
                        lambda: calls.__setitem__("recover", calls["recover"] + 1) or 0)
    monkeypatch.setattr(pipeline, "claim_one_pending",
                        lambda: calls.__setitem__("claim", calls["claim"] + 1) or None)
    monkeypatch.setattr(settings, "kb_pipeline_idle_seconds", 0.02)
    monkeypatch.setattr(scheduler_service, "_is_leader", False)

    async def scenario():
        task = asyncio.create_task(pipeline.pipeline_main())
        await asyncio.sleep(0.15)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert calls == {"recover": 0, "claim": 0}


def test_pipeline_main_leader_recovers_and_processes(monkeypatch):
    """leader：上任首轮僵尸回收一次 + 认领串行处理 + 空队列空转；失 leader 复位后
    再次上任重新回收（锚点=成为 leader，D7-12③）。"""
    state = {"leader": True, "claimed": False}
    calls = {"recover": 0, "process": 0, "claim": 0}

    def fake_recover():
        calls["recover"] += 1
        return 1

    def fake_claim():
        calls["claim"] += 1
        if state["claimed"]:
            return None
        state["claimed"] = True
        return {"id": 999999, "base_id": 1, "file_name": "x.docx",
                "file_ext": "docx", "storage_path": "1/x.docx"}

    def fake_process(doc):
        calls["process"] += 1
        assert doc["id"] == 999999

    monkeypatch.setattr(pipeline, "recover_zombie_docs", fake_recover)
    monkeypatch.setattr(pipeline, "claim_one_pending", fake_claim)
    monkeypatch.setattr(pipeline, "process_claimed_doc", fake_process)
    monkeypatch.setattr(settings, "kb_pipeline_idle_seconds", 0.02)
    monkeypatch.setattr(scheduler_service, "_is_leader", True)

    async def scenario():
        task = asyncio.create_task(pipeline.pipeline_main())
        await asyncio.sleep(0.15)
        # 失 leader → 复位；再次上任 → 重新回收
        monkeypatch.setattr(scheduler_service, "_is_leader", False)
        await asyncio.sleep(0.08)
        monkeypatch.setattr(scheduler_service, "_is_leader", True)
        await asyncio.sleep(0.12)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert calls["recover"] == 2  # 两次上任各回收一次
    assert calls["process"] == 1  # 串行逐份：认领到即处理
    assert calls["claim"] >= 2
