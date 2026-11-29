"""工作项服务（2.1.74，dsh-superagent 对照 P1）。

工单是一等公民：kind+source_ref 唯一（一事件一工单）；状态机
open→in_progress→ended + outcome completed/closed/dropped/failed；
交付=关单 + 执行会话的 save_report 报告卡（复用 artifact，不新增审批流）。

执行链（与定时任务同构）：effect 'workitem.run' 被 Passes 认领 →
以工单 owner 实时身份 prepare_chat → drain stream_chat（300s 超时）→
模型可调 save_report 落报告卡 → 工单终态落库。

事件源→工单的桥在 event_sources.py（准入命中 auto 后才建单）。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Dict, Optional

from sqlalchemy import select

from app.core.config import settings
from app.core.database import SessionLocal, utcnow
from app.models.rbac import SysUser
from app.models.workitem import WorkItem
from app.schemas.chat import ChatSendIn
from app.services import chat_service, effect_queue
from app.services.audit_service import write_audit
from app.services.user_service import build_current_user
from app.services.task_executor import _drain_stream
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

__all__ = [
    "create_from_source",
    "get_item",
    "list_items",
    "claim",
    "complete",
    "WORK_ITEM_RUN_KIND",
]


WORK_ITEM_RUN_KIND = "workitem.run"


def create_from_source(
    kind: str,
    source_ref: int,
    title: str,
    payload: Dict[str, Any],
    *,
    agent_code: Optional[str] = None,
    owner_user_id: Optional[int] = None,
    db: Optional[Session] = None,
) -> WorkItem:
    """按事件源引用建单（幂等：已存在即返回既有行；db 传入则随调用方事务）。"""
    own = db is None
    db = db or SessionLocal()
    try:
        existing = (
            db.query(WorkItem)
            .filter(
                WorkItem.tenant_id == 1,
                WorkItem.kind == kind,
                WorkItem.source_ref == int(source_ref),
            )
            .first()
        )
        if existing is not None:
            return existing
        item = WorkItem(
            kind=kind, source_ref=int(source_ref), title=title[:200],
            payload_json=json.dumps(payload, ensure_ascii=False),
            agent_code=agent_code, owner_user_id=owner_user_id,
        )
        db.add(item)
        db.flush()
        if own:
            db.commit()
        return item
    except Exception:
        if own:
            db.rollback()
        raise
    finally:
        if own:
            db.close()


def get_item(item_id: int) -> Optional[Dict[str, Any]]:
    db = SessionLocal()
    try:
        item = db.get(WorkItem, int(item_id))
        return _out(item) if item is not None else None
    finally:
        db.close()


def list_items(
    kind: Optional[str] = None, status: Optional[str] = None, limit: int = 100
) -> list:
    db = SessionLocal()
    try:
        q = db.query(WorkItem).filter(WorkItem.tenant_id == 1)
        if kind:
            q = q.filter(WorkItem.kind == kind)
        if status:
            q = q.filter(WorkItem.status == status)
        rows = q.order_by(WorkItem.id.desc()).limit(min(limit, 200)).all()
        return [_out(r) for r in rows]
    finally:
        db.close()


def _out(item: WorkItem) -> Dict[str, Any]:
    return {
        "id": int(item.id), "kind": item.kind, "source_ref": int(item.source_ref),
        "title": item.title, "status": item.status, "outcome": item.outcome,
        "agent_code": item.agent_code, "owner_user_id": item.owner_user_id,
        "session_id": item.session_id, "summary": item.summary,
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "ended_at": item.ended_at.isoformat() if item.ended_at else None,
    }


def claim(item_id: int, session_id: int) -> bool:
    """执行会话认领（open→in_progress；幂等：已在跑返回 False）。"""
    db = SessionLocal()
    try:
        item = db.get(WorkItem, int(item_id))
        if item is None or item.status != "open":
            return False
        item.status = "in_progress"
        item.session_id = int(session_id)
        item.claimed_at = utcnow()
        item.updated_at = utcnow()
        db.commit()
        return True
    finally:
        db.close()


def complete(item_id: int, outcome: str, summary: Optional[str] = None) -> None:
    """关单（→ended + outcome；completed/closed/dropped/failed）。"""
    if outcome not in ("completed", "closed", "dropped", "failed"):
        raise ValueError(f"非法 outcome：{outcome}")
    db = SessionLocal()
    try:
        item = db.get(WorkItem, int(item_id))
        if item is None:
            return
        item.status = "ended"
        item.outcome = outcome
        if summary:
            item.summary = summary[:1000]
        item.ended_at = utcnow()
        item.updated_at = utcnow()
        db.commit()
    finally:
        db.close()


@effect_queue.register_handler(WORK_ITEM_RUN_KIND)
async def _handle_work_item_run(payload: Dict[str, Any]) -> None:
    """Passes 认领执行体：owner 实时身份 → prepare_chat → drain → 关单。

    payload {"item_id": int}。执行失败=工单 failed（不重试工单本身——
    事件源重触发或人工在管理面重跑另起单；与 D6-4 不补跑同口径）。
    """
    item_id = int(payload.get("item_id") or 0)
    started = time.monotonic()
    db = SessionLocal()
    session_id: Optional[int] = None
    kind: Optional[str] = None
    source_ref: Optional[int] = None
    owner_user_id: Optional[int] = None
    agent_code: Optional[str] = None
    title = ""
    prompt = ""
    try:
        item = db.get(WorkItem, int(item_id))
        if item is None or item.status != "open":
            logger.warning("工单不存在或已认领，跳过：item_id=%s", item_id)
            return
        kind, source_ref = item.kind, int(item.source_ref)
        owner_user_id, agent_code, title = item.owner_user_id, item.agent_code, item.title
        owner = db.get(SysUser, int(item.owner_user_id or 0))
        if owner is None or owner.status != "active":
            complete(item_id, "dropped", "工单 owner 缺失或停用，丢弃")
            return
        owner_ctx = build_current_user(db, owner, jti=f"workitem:{item_id}")
        payload_data = json.loads(item.payload_json or "{}")
        prompt = str(payload_data.get("prompt") or f"请处理工单：{item.title}")
        db.close()
        db = None

        # prepare_chat 自管 DB 会话（线程池执行同步编排，与 HTTP/定时任务同口径）
        prepared = await asyncio.to_thread(
            chat_service.prepare_chat, SessionLocal(), owner_ctx,
            ChatSendIn(
                agent_code=agent_code or "general-agent",
                input=prompt, session_id=None,
            ),
        )
        if not claim(item_id, int(prepared.session_id)):
            return
        session_id = int(prepared.session_id)
        try:
            outcome = await asyncio.wait_for(
                _drain_stream(prepared), timeout=settings.task_exec_timeout_seconds
            )
            if outcome.error_message:
                complete(item_id, "failed", outcome.error_message)
            else:
                complete(item_id, "completed",
                         f"执行会话 {session_id}（报告卡见会话产物）")
        except asyncio.TimeoutError:
            complete(item_id, "failed",
                     f"执行超时（{settings.task_exec_timeout_seconds}s）")
        adb = SessionLocal()
        try:
            write_audit(
                adb, action="workitem.run", user_id=int(owner_user_id or 0),
                target=str(item_id),
                detail={"session_id": session_id, "kind": kind,
                        "source_ref": source_ref,
                        "latency_ms": int((time.monotonic() - started) * 1000)},
            )
            adb.commit()
        finally:
            adb.close()
    except Exception:  # noqa: BLE001
        logger.exception("工单执行异常：item_id=%s", item_id)
        complete(item_id, "failed", "执行器内部错误")
    finally:
        if db is not None:
            db.close()
