"""知识库文档管道服务（迭代 7 / T03，D7-12/D7-13/D7-17/D7-20，共享约定 47/48）。

职责：
- pipeline_main 拾取循环（D7-12）：绑定 scheduler_service.is_leader——False →
  sleep 5s 空转（零 DB 写入）；True → 上任首轮僵尸 parsing 回收（D7-13③）→
  原子认领 1 份 pending → 同步处理（解析/分块/嵌入/落库）→ 立即尝试下一份，
  空队列 sleep 5s。串行护栏天然成立：仅 leader 拾取 + 单协程逐份 = 全局同时
  仅 1 个管道（ARR×4 下其余实例循环空转）。循环内任何异常仅 logger.exception
  不退出（共享约定 47）
- 原子认领（D7-13①）：CTE+UPDLOCK/READPAST+OUTPUT 单语句认领（禁「先 SELECT
  后 UPDATE」两步），并发双拾取同一 pending 仅一份成功；UQ_kb_chunk_doc_seq
  兜底重复写（PRD R7-06 双保险）
- 管道编排：解析 → 分块 → 嵌入 batch → chunk 落库（先删旧 chunk 同事务重建，
  重跑幂等 N4）→ done+chunk_count 回写；任何异常 → failed+error_summary
  首 200 字；模型未就绪 → blocked_model（不计 failed，恢复后一键重跑）；
  单文档 failed 不影响同库其他文档
- 重解析（reparse_doc）：旧 chunk 全删 + 重置 pending + error_summary=NULL
  （幂等，无重复 chunk）；parsing 中冲突 40903；审计 kb.reparse

认领 SQL 用裸 pyodbc 直执（D7-13① 指定写法；autocommit 单语句自提交）；
其余 DB 操作走 SQLAlchemy Session（与既有服务层同风格）。
"""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

import pyodbc
from sqlalchemy import text, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal, utcnow
from app.core.errors import BizCode, BizError
from app.models.kb import KbBase, KbChunk, KbDoc
from app.services.audit_service import write_audit
from app.services.kb_chunker import chunk_units
from app.services.kb_embedding_service import (
    EmbeddingNotReadyError,
    embedding_service,
)
from app.services.kb_parsers import ParseFailedError, parse_document
from app.services.kb_service import kb_files_root

logger = logging.getLogger(__name__)

__all__ = [
    "pipeline_main",
    "claim_one_pending",
    "claim_doc_by_id",
    "recover_zombie_docs",
    "process_claimed_doc",
    "reparse_doc",
]

# 原子认领（D7-13①，2016 RTM 原生支持：CTE UPDATE + OUTPUT + 锁提示）
_CLAIM_SQL = (
    ";WITH cte AS (SELECT TOP (1) * FROM dbo.kb_doc WITH (UPDLOCK, READPAST) "
    "WHERE tenant_id = 1 AND parse_status = N'pending' ORDER BY id) "
    "UPDATE cte SET parse_status = N'parsing', updated_at = SYSUTCDATETIME() "
    "OUTPUT inserted.id, inserted.base_id, inserted.file_name, inserted.file_ext, "
    "inserted.storage_path;"
)

# 失败摘要截断长度（error_summary 首 200 字，D7-13②）
_ERROR_SUMMARY_CHARS = 200


# ---------------------------------------------------------------------------
# 原子认领与僵尸回收（D7-13）
# ---------------------------------------------------------------------------

def claim_one_pending() -> Optional[Dict[str, Any]]:
    """原子认领 1 份 pending 文档（CTE+UPDLOCK/READPAST+OUTPUT 单语句）。

    返回 {id, base_id, file_name, file_ext, storage_path}；队列空返回 None。
    并发实例/并发轮询跳过已锁行，胜出者单事务内完成 pending→parsing。
    """
    if settings.is_sqlite:
        # SQLite：单写者 + 子查询定位 + RETURNING（单语句原子认领，语义同位）
        db = SessionLocal()
        try:
            row = db.execute(text(
                "UPDATE dbo.kb_doc SET parse_status = 'parsing', updated_at = CURRENT_TIMESTAMP "
                "WHERE id = (SELECT id FROM dbo.kb_doc WHERE tenant_id = 1 "
                "AND parse_status = 'pending' ORDER BY id LIMIT 1) "
                "AND parse_status = 'pending' "
                "RETURNING id, base_id, file_name, file_ext, storage_path"
            )).mappings().first()
            db.commit()
            if row is None:
                return None
            return {
                "id": int(row["id"]),
                "base_id": int(row["base_id"]),
                "file_name": str(row["file_name"]),
                "file_ext": str(row["file_ext"]),
                "storage_path": str(row["storage_path"]),
            }
        finally:
            db.close()
    conn = pyodbc.connect(settings.pyodbc_connect_str, autocommit=True, timeout=15)
    try:
        cursor = conn.cursor()
        cursor.execute(_CLAIM_SQL)
        row = cursor.fetchone()
        if row is None:
            return None
        return {
            "id": int(row[0]),
            "base_id": int(row[1]),
            "file_name": str(row[2]),
            "file_ext": str(row[3]),
            "storage_path": str(row[4]),
        }
    finally:
        conn.close()


def claim_doc_by_id(doc_id: int) -> bool:
    """指定文档原子认领（2026-09-10 save_kb_doc 直通竞态修复）：仅当行仍为 pending
    时置 parsing（与拾取 CTE 同位语义，WHERE 条件即认领成功判据）。

    save_kb_doc 工具直通链处理前必须先认领——否则 upload_doc 提交的 pending 行会在
    直通嵌入期间被后台拾取循环并行重跑，双 _persist_chunks 并发删插撞
    UQ_kb_chunk_doc_seq，后到者把 done 覆写成 failed（doc 20806 实证）。
    认领失败（False）= 拾取循环已接手，调用方跳过直通仅回读状态。
    """
    db = SessionLocal()
    try:
        result = db.execute(
            update(KbDoc)
            .where(
                KbDoc.tenant_id == 1,
                KbDoc.id == int(doc_id),
                KbDoc.parse_status == "pending",
            )
            .values(parse_status="parsing", updated_at=utcnow())
        )
        db.commit()
        return bool(result.rowcount)
    finally:
        db.close()


def recover_zombie_docs() -> int:
    """僵尸 parsing 回收（D7-13③）：parsing 超 kb_doc_orphan_seconds(600s) → 重置
    pending，返回回收行数。锚点=leader 上任首轮（与孤儿 running 行改写同位语义，
    scheduler_service.py:387 先例）；重置后由存活实例自然拾取重跑（重跑幂等）。"""
    db = SessionLocal()
    try:
        if settings.is_sqlite:
            result = db.execute(
                text(
                    "UPDATE dbo.kb_doc SET parse_status = 'pending', "
                    "updated_at = CURRENT_TIMESTAMP "
                    "WHERE tenant_id = 1 AND parse_status = 'parsing' "
                    "AND updated_at < datetime('now', :off)"
                ),
                {"off": f"-{int(settings.kb_doc_orphan_seconds)} seconds"},
            )
        else:
            result = db.execute(
                text(
                    "UPDATE dbo.kb_doc SET parse_status = N'pending', "
                    "updated_at = SYSUTCDATETIME() "
                    "WHERE tenant_id = 1 AND parse_status = N'parsing' "
                    "AND updated_at < DATEADD(SECOND, -:orphan, SYSUTCDATETIME())"
                ),
                {"orphan": int(settings.kb_doc_orphan_seconds)},
            )
        db.commit()
        return int(result.rowcount or 0)
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 管道执行编排（解析→分块→嵌入→同事务落库→状态回写）
# ---------------------------------------------------------------------------

def _summarize_error(exc: BaseException) -> str:
    """error_summary 首 200 字（D7-13②；ParseFailedError 文案已用户可读）。"""
    message = str(exc).strip() or type(exc).__name__
    return message[:_ERROR_SUMMARY_CHARS]


def _update_doc_status(
    doc_id: int, status: str, error_summary: Optional[str] = None, chunk_count: Optional[int] = None
) -> None:
    """文档状态回写（独立会话；自身失败仅 logger.exception 不抛出——循环存活优先）。"""
    db = SessionLocal()
    try:
        values: Dict[str, Any] = {"parse_status": status, "updated_at": utcnow()}
        if error_summary is not None or status in ("failed", "done"):
            values["error_summary"] = error_summary
        if chunk_count is not None:
            values["chunk_count"] = chunk_count
        db.execute(
            update(KbDoc).where(KbDoc.tenant_id == 1, KbDoc.id == doc_id).values(**values)
        )
        db.commit()
    except Exception:  # noqa: BLE001 —— 状态回写失败仅落日志（僵尸回收兜底重跑）
        logger.exception("文档状态回写失败（doc_id=%s → %s）", doc_id, status)
    finally:
        db.close()


def process_claimed_doc(doc: Dict[str, Any]) -> None:
    """处理 1 份已认领（parsing）文档：解析→分块→嵌入→chunk 落库（同事务）→done。

    终态分支：
    - 模型未就绪（前置判定/嵌入期）→ blocked_model（不计 failed，恢复后可重跑）
    - 文件缺失 → failed「文件缺失请重新上传」（D7-20①/PRD R7-08）
    - 解析/分块/嵌入/落库任何异常 → failed+error_summary 首 200 字（旧 chunk 已由
      同事务回滚保留原位，重跑先删重建幂等）
    - 成功 → done+chunk_count 回写；N6 截断文档 done 但 error_summary 注明截断
    """
    doc_id = int(doc["id"])
    try:
        embedding_ready = embedding_service.check_ready()
        if not embedding_ready:
            if settings.kb_embedding_enabled:
                logger.info("嵌入模型未就绪，文档置 blocked_model（doc_id=%s，不计 failed）", doc_id)
                _update_doc_status(doc_id, "blocked_model")
                return
            # KB_EMBEDDING_ENABLED=false: 明确关闭嵌入时按「仅关键词」口径入库,
            # embedding 存 NULL(kb_chunk.embedding 本就允许 NULL, 检索侧 vector 路跳过,
            # 关键词路照常命中), 不再无限等待模型
            logger.info("嵌入已关闭，按无向量分块入库（doc_id=%s）", doc_id)
        disk_path = kb_files_root() / Path(doc["storage_path"])
        try:
            data = disk_path.read_bytes()
        except FileNotFoundError as exc:
            raise ParseFailedError("文件缺失请重新上传") from exc
        parsed = parse_document(str(doc["file_ext"]), data)
        chunks = chunk_units(parsed.units)
        if not chunks:
            raise ParseFailedError("解析产出为空，无法分块")
        blobs = (
            embedding_service.embed([chunk["content"] for chunk in chunks])
            if embedding_ready else [None] * len(chunks)
        )
        _persist_chunks(doc, chunks, blobs, truncated=parsed.truncated)
        logger.info("文档管道完成（doc_id=%s，chunks=%d）", doc_id, len(chunks))
    except EmbeddingNotReadyError:
        # 前置判定后模型掉线（竞态防御）：同 blocked_model 口径不计 failed
        logger.warning("嵌入期模型未就绪，文档置 blocked_model（doc_id=%s）", doc_id)
        _update_doc_status(doc_id, "blocked_model")
    except Exception as exc:  # noqa: BLE001 —— 单文档 failed 不影响同库其他文档（N4）
        logger.exception("文档管道失败（doc_id=%s）", doc_id)
        _update_doc_status(doc_id, "failed", error_summary=_summarize_error(exc))


def _persist_chunks(
    doc: Dict[str, Any],
    chunks: List[Dict[str, Any]],
    blobs: List[Optional[bytes]],
    *,
    truncated: bool,
) -> None:
    """chunk 落库（先删旧 chunk 同事务重建=重跑幂等，N4）→ done+chunk_count 回写。

    N6 截断文档：done 但 error_summary 注明截断（共享约定 48 口径）。
    UQ_kb_chunk_doc_seq 兜底重复写（PRD R7-06 双保险）。
    """
    doc_id = int(doc["id"])
    db = SessionLocal()
    try:
        db.execute(
            KbChunk.__table__.delete().where(
                KbChunk.tenant_id == 1, KbChunk.doc_id == doc_id
            )
        )
        db.add_all([
            KbChunk(
                base_id=int(doc["base_id"]),
                doc_id=doc_id,
                seq=int(chunk["seq"]),
                content=str(chunk["content"]),
                token_count=int(chunk["token_count"]),
                embedding=blobs[index],
                meta_json=json.dumps(chunk["meta"], ensure_ascii=False),
            )
            for index, chunk in enumerate(chunks)
        ])
        error_summary = (
            f"文本超过 {settings.kb_max_text_chars} 字符上限，已截断分块"
            if truncated else None
        )
        db.execute(
            update(KbDoc)
            .where(KbDoc.tenant_id == 1, KbDoc.id == doc_id)
            .values(
                parse_status="done",
                chunk_count=len(chunks),
                error_summary=error_summary,
                updated_at=utcnow(),
            )
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 拾取循环（D7-12；lifespan fire-and-forget 挂载，M10_KB_PIPELINE_DISABLED 开关）
# ---------------------------------------------------------------------------

async def pipeline_main() -> None:
    """管道拾取循环（leader 绑定；fire-and-forget 不阻塞起监听；异常仅落日志）。

    循环体（D7-12③）：is_leader False → sleep 5s 空转（零 DB 写入）；True →
    上任首轮僵尸回收 → 原子认领 1 份 → to_thread 同步处理 → 立即下一份，
    空队列 sleep 5s。同步 DB/解析/推理均经 asyncio.to_thread 放线程池，
    不阻塞主事件循环（在线 SSE 零影响，R2 缓释）。
    """
    logger.info("知识库文档管道拾取循环已启动（leader 绑定拾取，D7-12）")
    leader_entry_done = False  # 上任首轮锚点（失leader后复位，再次上任重新回收）
    while True:
        try:
            if False:  # 同步模式：无 leader 概念（循环已不再启动，保留函数体兼容）
                leader_entry_done = False
                await asyncio.sleep(settings.kb_pipeline_idle_seconds)
                continue
            if not leader_entry_done:
                leader_entry_done = True
                try:
                    recovered = await asyncio.to_thread(recover_zombie_docs)
                    if recovered:
                        logger.warning("僵尸 parsing 回收 %d 份（重置 pending 待重跑）", recovered)
                except Exception:  # noqa: BLE001
                    logger.exception("僵尸 parsing 回收失败（认领只认 pending，安全继续）")
            claimed = await asyncio.to_thread(claim_one_pending)
            if claimed is None:
                await asyncio.sleep(settings.kb_pipeline_idle_seconds)
                continue
            await asyncio.to_thread(process_claimed_doc, claimed)
        except asyncio.CancelledError:
            # lifespan shutdown 取消：直接传播（管道无持锁资源需释放）
            raise
        except Exception:  # noqa: BLE001 —— 共享约定 47：循环内任何异常仅落日志不退出
            logger.exception("管道拾取循环单轮异常（循环保持存活）")
            await asyncio.sleep(settings.kb_pipeline_idle_seconds)


# ---------------------------------------------------------------------------
# 重解析（契约 §7.3：done/failed/blocked_model 可点；parsing 40903；审计 kb.reparse）
# ---------------------------------------------------------------------------

def reparse_doc(db: Session, doc_id: int, operator_id: int, ip: str) -> Dict[str, Any]:
    """重新解析：旧 chunk 全删 + parse_status='pending' + error_summary=NULL（幂等）。

    - 文档不存在 40401；库 disabled 40001（§7.1 场景口径）
    - parsing 中 → 40903「该文档正在处理中，请稍候」
    - pending 幂等成功（chunk 本无/全删，重置为 pending 语义不变）
    - 模型未就绪时由管道自然置 blocked_model（此处不预判，D7-13② 口径）
    """
    doc = db.get(KbDoc, int(doc_id))
    if doc is None or doc.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "资源不存在或已被删除", 404)
    base = db.get(KbBase, doc.base_id)
    if base is None or base.status != "active":
        raise BizError(BizCode.PARAM_INVALID, "知识库已停用，请先启用", 400)
    before_status = doc.parse_status
    if before_status == "parsing":
        raise BizError(BizCode.CHAT_IN_FLIGHT, "该文档正在处理中，请稍候", 409)
    db.execute(
        KbChunk.__table__.delete().where(KbChunk.tenant_id == 1, KbChunk.doc_id == doc.id)
    )
    doc.parse_status = "pending"
    doc.error_summary = None
    doc.chunk_count = 0
    doc.updated_at = utcnow()
    write_audit(
        db,
        action="kb.reparse",
        user_id=operator_id,
        target=f"kb_doc:{doc.id}",
        detail={"file_name": doc.file_name, "base_id": int(doc.base_id), "before_status": before_status},
        ip=ip,
    )
    db.commit()
    return {"id": int(doc.id), "parse_status": "pending"}
