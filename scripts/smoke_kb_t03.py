"""迭代 7 T03 真模型集成冒烟（主理人亲执，eng-t03 平台故障三连败后的收尾证据）。

流程：临时库 → 生成 pdf/docx/xlsx 三份真实文件 → upload_doc 上传 →
模拟认领（手动置 parsing，规避种子演示库 id=1 的 pending 文档）→
process_claimed_doc 真实管道（解析→分块→bge-m3 嵌入→落库）→
核验 done/chunk_count>0/embedding OCTET_LENGTH=4096 → pdf 时长实测 →
级联删除临时库复原 → 终态核验（演示库 pending 不动）。

运行：cd backend && CODEBUDDY_SAFE_DELETE_ENABLED=0 PYTHONPATH= \
  ../m10agent-venv/Scripts/python.exe ../scripts/smoke_kb_t03.py
"""
from __future__ import annotations

import io
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

import pyodbc  # noqa: E402
from docx import Document  # noqa: E402
from openpyxl import Workbook  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.database import SessionLocal  # noqa: E402
from app.schemas.kb import KbBaseIn  # noqa: E402
from app.services.kb_service import create_base, delete_base, upload_doc, kb_files_root  # noqa: E402
from app.services.kb_embedding_service import embedding_service  # noqa: E402
from app.services.kb_pipeline_service import process_claimed_doc  # noqa: E402
from app.models.kb import KbDoc  # noqa: E402

PY = settings.pyodbc_connect_str
EVIDENCE: list[str] = []


def ev(line: str) -> None:
    print(line)
    EVIDENCE.append(line)


def make_pdf(text: str) -> bytes:
    """最小可提取文本层的 PDF（pypdf strict=False 可重建 xref，仍按正确偏移生成）。"""
    lines = [text[i:i + 78] for i in range(0, len(text), 78)]
    stream_parts = ["BT /F1 11 Tf 72 740 Td 14 TL"]
    for ln in lines:
        safe = ln.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
        stream_parts.append(f"({safe}) Tj T*")
    stream_parts.append("ET")
    stream = "\n".join(stream_parts).encode("latin-1")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n".encode())
        out.write(body)
        out.write(b"\nendobj\n")
    xref_pos = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n".encode())
    out.write(b"0000000000 65535 f \n")
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode())
    return out.getvalue()


def make_docx() -> bytes:
    doc = Document()
    doc.add_heading("M10 Agent 平台使用说明（冒烟样例）", level=1)
    for title, body in [
        ("对话功能", "平台支持与企业智能体进行多轮对话，支持流式输出与历史会话管理，"
         "用户可以在企业应用面板中选择已发布的应用入口开始提问。"),
        ("数据源", "管理员可以配置 ERP 等数据库连接器，通过视图白名单与 SQL 模板"
         "五道防线约束智能体的数据访问范围，保障生产数据安全。"),
        ("知识库", "知识库支持上传 pdf、docx、xlsx 文档，平台自动完成解析、分块与"
         "向量化，绑定智能体后在对话时自动注入相关知识片段，提升回答准确性。"),
        ("定时任务", "用户可以创建间隔、定点、Cron 三种模式的定时任务，由调度器"
         "统一选主执行，任务执行历史可追溯。"),
    ]:
        doc.add_heading(title, level=2)
        doc.add_paragraph(body)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def make_xlsx() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "平台功能"
    rows = [
        ("模块", "说明"),
        ("对话", "智能体多轮对话，支持 SSE 流式输出与历史会话"),
        ("数据源", "ERP 连接器，视图白名单与 SQL 模板五道防线"),
        ("知识库", "文档上传后自动解析分块向量化，绑定智能体注入"),
        ("定时任务", "间隔定点 Cron 三模式，选主执行，历史可追溯"),
        ("权限", "RBAC 角色权限点，元数据驱动动态目录"),
    ]
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def main() -> int:
    db = SessionLocal()
    base_id = None
    try:
        # 0. 模型就绪核验
        st = embedding_service.status()
        ev(f"[0] embedding_service.status = {json.dumps(st, ensure_ascii=False)}")
        assert st["status"] == "ready", f"模型未就绪: {st}"

        # 1. 临时库
        base = create_base(db, KbBaseIn(name="t03-smoke-临时库", description="T03 真模型冒烟，用完级联删除"), 1, "127.0.0.1")
        base_id = int(base["id"])
        ev(f"[1] 临时库已建 base_id={base_id}")

        samples = [
            ("smoke-sample.pdf", make_pdf(
                "M10 Agent platform usage guide. The platform provides multi-turn chat "
                "with enterprise agents, ERP data source connectors guarded by view "
                "whitelists, a knowledge base with automatic parsing chunking and "
                "embedding, and scheduled tasks with leader election. This paragraph "
                "exists to give the parser a real text layer of sufficient length.") * 3),
            ("smoke-sample.docx", make_docx()),
            ("smoke-sample.xlsx", make_xlsx()),
        ]

        doc_ids = []
        t_pdf = None
        for fname, data in samples:
            out = upload_doc(db, base_id, fname, data, 1, "127.0.0.1")
            doc_id = int(out["id"])
            doc_ids.append(doc_id)
            ev(f"[2] 上传 {fname} → doc_id={doc_id} pending（{len(data)} 字节）")

        # 2. 模拟认领 + 真实管道（规避 claim SQL 撞到种子演示文档 id=1）
        for doc_id, (fname, _) in zip(doc_ids, samples):
            row = db.query(KbDoc).filter(KbDoc.id == doc_id).one()
            row.parse_status = "parsing"
            db.commit()
            claimed = {"id": row.id, "base_id": row.base_id, "file_name": row.file_name,
                       "file_ext": row.file_ext, "storage_path": row.storage_path}
            t0 = time.perf_counter()
            process_claimed_doc(claimed)
            elapsed = time.perf_counter() - t0
            if fname.endswith(".pdf"):
                t_pdf = elapsed
            ev(f"[3] 管道处理 {fname} 用时 {elapsed:.2f}s")

        # 3. DB 核验
        conn = pyodbc.connect(PY)
        cur = conn.cursor()
        all_ok = True
        for doc_id, (fname, _) in zip(doc_ids, samples):
            status, chunk_count = cur.execute(
                "SELECT parse_status, chunk_count FROM kb_doc WHERE id=?", doc_id).fetchone()
            lens = [r[0] for r in cur.execute(
                "SELECT DATALENGTH(embedding) FROM kb_chunk WHERE doc_id=? ORDER BY seq", doc_id)]
            ok = status == "done" and chunk_count > 0 and lens and all(x == 4096 for x in lens)
            all_ok &= ok
            ev(f"[4] {fname}: status={status} chunk_count={chunk_count} "
               f"embedding字节={set(lens)} → {'PASS' if ok else 'FAIL'}")
        ev(f"[5] pdf 管道时长实测 = {t_pdf:.2f}s（N3 口径记录）")
        assert all_ok, "冒烟核验未全过"
        conn.close()
        ev("[6] 冒烟全部 PASS")
        return 0
    finally:
        if base_id is not None:
            try:
                delete_base(db, base_id, 1, "127.0.0.1")
                ev(f"[7] 临时库 base_id={base_id} 已级联删除")
            except Exception as exc:  # noqa: BLE001
                ev(f"[7] 临时库删除异常: {exc}")
            db.close()
            # 复原核验
            conn = pyodbc.connect(PY)
            cur = conn.cursor()
            ev(f"[8] 复原核验: 临时库残留={cur.execute('SELECT COUNT(*) FROM kb_base WHERE id=?', base_id).fetchval()}"
               f" 演示库文档={cur.execute('SELECT parse_status FROM kb_doc WHERE id=1').fetchval()}"
               f"（应=pending） kb_files目录存在={ (kb_files_root() / str(base_id)).exists() }")
            conn.close()
        log = Path(__file__).resolve().parent.parent / "logs" / "smoke_kb_t03.log"
        log.write_text("\n".join(EVIDENCE) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
