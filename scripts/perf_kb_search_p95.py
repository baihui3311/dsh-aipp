"""迭代 7 T04 注水检索性能初测（N1/A3④：1 万 chunk P95 ≤2s 初测记录，T06 正式演练复核）。

流程：临时库（10 文档 × 1000 chunk = 10000 行，确定性随机 L2 归一化向量 4096 字节，
内容 ~500 字符制造业制度语料）→ 真模型查询向量（bge-m3 embed）→ kb_search_service.search
主流水线连测 25 轮（前 3 轮预热不计）→ P50/P95/Max 统计 → 级联删除临时库复原 →
终态核验（种子演示库不动）。证据落 logs/perf_kb_search_p95.log。

运行：cd backend && CODEBUDDY_SAFE_DELETE_ENABLED=0 PYTHONPATH= \
  ../m10agent-venv/Scripts/python.exe ../scripts/perf_kb_search_p95.py
"""
from __future__ import annotations

import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

import numpy as np  # noqa: E402
import pyodbc  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.database import SessionLocal  # noqa: E402
from app.schemas.kb import KbBaseIn  # noqa: E402
from app.services.kb_service import create_base, delete_base  # noqa: E402
from app.services.kb_embedding_service import embedding_service  # noqa: E402
from app.services import kb_search_service  # noqa: E402

PY = settings.pyodbc_connect_str
EVIDENCE: list[str] = []

CHUNK_TOTAL = 10000
DOC_COUNT = 10
PER_DOC = CHUNK_TOTAL // DOC_COUNT
ROUNDS = 25
WARMUP = 3

_TOPICS = [
    "考勤管理制度规定每日打卡两次，迟到早退按月统计汇总处理，请假审批实行分级授权。",
    "报销流程要求发票抬头与税号准确，差旅费用按职级标准执行，超标部分不予报销。",
    "安全生产责任制明确车间主任为第一责任人，设备点检每班一次并记录台账。",
    "保密管理要求技术资料分级存放，涉密文件借阅需登记审批，离职须清退全部载体。",
    "采购管理规定供应商准入评审流程，比价三家以上，合同审批后下达采购订单。",
    "质量检验规范明确来料检验抽样比例，不合格品隔离标识并启动纠正预防措施。",
    "设备维护保养计划按月度排定，关键设备备件安全库存不得低于最低保有量。",
    "人事管理制度规定试用期考核标准，转正评审由部门负责人与人力资源共同评定。",
    "加班调休管理办法明确加班申请审批流程，调休有效期六个月逾期自动作废。",
    "仓库管理规定物料先进先出，月末盘点差异率超过千分之三须提交专项报告。",
]


def ev(line: str) -> None:
    print(line, flush=True)
    EVIDENCE.append(line)


def _blob(rng: np.random.Generator) -> bytes:
    vector = rng.standard_normal(1024)
    vector = vector / np.linalg.norm(vector)
    return np.asarray(vector, dtype="<f4").tobytes()


def main() -> int:
    db = SessionLocal()
    base_id = None
    try:
        status = embedding_service.status()
        ev(f"[0] embedding_service.status = {json.dumps(status, ensure_ascii=False)}")
        assert status["status"] == "ready", f"模型未就绪: {status}"

        base = create_base(db, KbBaseIn(
            name="t04-perf-注水临时库", description="T04 注水 P95 初测，用完级联删除"), 1, "127.0.0.1")
        base_id = int(base["id"])
        ev(f"[1] 临时库已建 base_id={base_id}")

        # 2. 注水：10 done 文档 × 1000 chunk（fast_executemany 批量）
        conn = pyodbc.connect(PY)
        cur = conn.cursor()
        cur.fast_executemany = True
        doc_ids = []
        for index in range(DOC_COUNT):
            cur.execute(
                "SET NOCOUNT ON; INSERT INTO dbo.kb_doc (base_id, file_name, file_ext, "
                "file_size_bytes, storage_path, parse_status, chunk_count) "
                f"VALUES (?, N'注水文档{index + 1}.docx', N'docx', 100, ?, N'done', ?); "
                "SELECT SCOPE_IDENTITY();",
                base_id, f"{base_id}/w{index + 1}.docx", PER_DOC)
            doc_ids.append(int(cur.fetchone()[0]))
        conn.commit()
        rng = np.random.default_rng(20260831)
        t0 = time.perf_counter()
        for doc_index, doc_id in enumerate(doc_ids):
            topic = _TOPICS[doc_index % len(_TOPICS)]
            rows = []
            for seq in range(1, PER_DOC + 1):
                content = f"{topic}（第{doc_index + 1}册第{seq}节）" + "补充说明文本。" * 30
                rows.append((base_id, doc_id, seq, content, (len(content) + 1) // 2,
                             _blob(rng)))
            cur.executemany(
                "INSERT INTO dbo.kb_chunk (base_id, doc_id, seq, content, token_count, "
                "embedding) VALUES (?, ?, ?, ?, ?, ?)", rows)
            conn.commit()
        ev(f"[2] 注水完成 {CHUNK_TOTAL} chunk（{DOC_COUNT} 文档 × {PER_DOC}），"
           f"用时 {time.perf_counter() - t0:.1f}s")
        total = cur.execute(
            "SELECT COUNT(*) FROM dbo.kb_chunk WHERE base_id=?", base_id).fetchval()
        ev(f"[3] DB 核验候选量 = {total}")

        # 4. 检索连测（真模型查询向量，主流水线全口径）
        queries = [
            "请假审批需要谁批准",
            "发票报销流程怎么走",
            "设备点检多久一次",
            "加班调休有效期",
            "仓库盘点差异率标准",
        ]
        latencies: list[float] = []
        for round_no in range(1, ROUNDS + 1):
            query = queries[(round_no - 1) % len(queries)]
            t_start = time.perf_counter()
            result = kb_search_service.search(db, [base_id], query, top_k=6)
            elapsed_ms = (time.perf_counter() - t_start) * 1000
            if round_no > WARMUP:
                latencies.append(elapsed_ms)
            ev(f"[4] round {round_no:02d} query={query!r} took={elapsed_ms:.0f}ms "
               f"(service={result.took_ms}ms) items={len(result.items)} "
               f"degraded={result.degraded}{' [预热]' if round_no <= WARMUP else ''}")
            assert not result.degraded, "注水全量嵌入不应降级"

        latencies.sort()
        p50 = statistics.median(latencies)
        p95 = latencies[min(len(latencies) - 1, int(np.ceil(len(latencies) * 0.95)) - 1)]
        ev(f"[5] 统计（{len(latencies)} 轮有效）：P50={p50:.0f}ms P95={p95:.0f}ms "
           f"Max={max(latencies):.0f}ms Min={min(latencies):.0f}ms")
        verdict = "PASS" if p95 <= 2000 else "FAIL"
        ev(f"[6] N1 初测判定：1 万 chunk 检索 P95={p95:.0f}ms ≤2000ms → {verdict}"
           f"（T06 正式演练复核）")
        conn.close()
        return 0 if verdict == "PASS" else 1
    finally:
        if base_id is not None:
            try:
                delete_base(db, base_id, 1, "127.0.0.1")
                ev(f"[7] 临时库 base_id={base_id} 已级联删除")
            except Exception as exc:  # noqa: BLE001
                ev(f"[7] 临时库删除异常: {exc}")
            db.close()
            conn = pyodbc.connect(PY)
            cur = conn.cursor()
            ev(f"[8] 复原核验: 临时库残留={cur.execute('SELECT COUNT(*) FROM kb_base WHERE id=?', base_id).fetchval()}"
               f" 临时chunk残留={cur.execute('SELECT COUNT(*) FROM kb_chunk WHERE base_id=?', base_id).fetchval()}"
               f" 演示库文档={cur.execute('SELECT parse_status FROM kb_doc WHERE id=1').fetchval()}（应=pending）")
            conn.close()
        log = Path(__file__).resolve().parent.parent / "logs" / "perf_kb_search_p95.log"
        log.write_text("\n".join(EVIDENCE) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
