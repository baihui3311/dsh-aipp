"""会话清理服务（迭代 5 / D5-7~D5-9，契约 7.4）：dry-run/执行共用目标集 + 启动懒自动。

口径（共享约定 34/35，R2 缓释核心）：
- 目标集唯一入口 _target_sessions：status='deleted' 且 updated_at 早于 N 天前
  （N=策略行 session_retention_days，默认 30）；status 谓词硬编码字面量，
  无参数化入口——active 会话永不入目标集。dry-run 与执行共用同一目标集函数，
  仅 COUNT 与 DELETE 之差，从代码结构上保证「预告数=实际删除数」（A1④）
- 级联顺序（FK 全 NO ACTION 下唯一合法序，不可颠倒）：
  ① artifact（session_id ∈ 批次）→ ② chat_message → ③ chat_session；
  llm_call_log 与 audit_log 任何代码路径不得删除（计量与审计资产，PRD D5 红线；
  llm_call_log.session_id/message_id 无 FK，清理后成悬挂引用但统计零影响，D5-7 定稿）
- 分批 settings.purge_batch_size（200）一批，批内单事务、批间独立提交
  （单批失败不拖垮整轮，已删批不回滚）
- 执行互斥：Redis SET cleanup_lock 1 NX EX 600（10 分钟 TTL）；持锁失败 → 40903；
  Redis 不可用 → fail-open 放行（D5-8 书面记录：单进程 + UI 禁重复双闸，
  物理删除幂等无放大伤害）
- purge_last_run_at 只在执行（dry_run=false）成功后回写，dry-run 与失败均不回写
- 审计 session.purge：detail={trigger: manual|startup, dry_run, retention_days,
  sessions, messages, artifacts, operator}，仅计数不含会话内容；dry-run 也落审计
- 启动懒自动：唯一锚点=lifespan startup fire-and-forget（D5-9）；判定逻辑=纯函数
  is_purge_due（时间源可注入）；任何异常仅 logger.exception，绝不影响应用启动
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import redis
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal, utcnow
from app.core.errors import BizCode, BizError
from app.core.redis_client import get_redis
from app.models.artifact import Artifact
from app.models.chat import ChatMessage, ChatSession
from app.models.security import SecurityPolicy
from app.services import security_service
from app.services.audit_service import write_audit

logger = logging.getLogger(__name__)

_LOCK_KEY = "cleanup_lock"     # 执行互斥锁（T02 定稿键名）
_LOCK_TTL_SECONDS = 600        # 10 分钟 TTL（T02 定稿；防持锁进程崩溃后死锁）
_TENANT_ID = 1


@dataclass
class PurgeResult:
    """清理结果（契约 7.4 响应 data 主体；executed_at 由 API 层 iso_z 转换）。"""

    dry_run: bool
    retention_days: int
    sessions: int
    messages: int
    artifacts: int
    executed_at: datetime


def is_purge_due(last_run_at: Optional[datetime], now: datetime, interval_hours: int) -> bool:
    """懒自动判定纯函数（D5-9③）：NULL 或早于 now-interval_hours → 到期。

    时间源可注入（A3① 支撑）：25h 前 → True；1h 前 → False；NULL → True。
    """
    if last_run_at is None:
        return True
    return last_run_at < now - timedelta(hours=interval_hours)


def _target_sessions(db: Session, retention_days: int, now: datetime) -> List[int]:
    """目标集查询（唯一入口，dry-run/执行共用，D5-7）。

    谓词硬编码：status='deleted' AND updated_at < now - retention_days。
    """
    cutoff = now - timedelta(days=retention_days)
    stmt = select(ChatSession.id).where(
        ChatSession.tenant_id == _TENANT_ID,
        ChatSession.status == "deleted",  # 字面量硬编码，无参数化入口（共享约定 34）
        ChatSession.updated_at < cutoff,
    )
    return [int(row) for row in db.scalars(stmt).all()]


def _count_cascade(db: Session, session_ids: List[int]) -> Dict[str, int]:
    """dry-run 预览计数：会话数/消息数（含 tool 行，chat_message 全行）/artifact 数。"""
    if not session_ids:
        return {"sessions": 0, "messages": 0, "artifacts": 0}
    messages = db.scalar(
        select(func.count()).select_from(ChatMessage).where(ChatMessage.session_id.in_(session_ids))
    )
    artifacts = db.scalar(
        select(func.count()).select_from(Artifact).where(Artifact.session_id.in_(session_ids))
    )
    return {
        "sessions": len(session_ids),
        "messages": int(messages or 0),
        "artifacts": int(artifacts or 0),
    }


def _delete_cascade(db: Session, session_ids: List[int]) -> Dict[str, int]:
    """单批级联物理删除（顺序不可颠倒：artifact → chat_message → chat_session）。

    llm_call_log 与 audit_log 一律不动（共享约定 34 红线）。
    返回本批实际删除行数（rowcount）。
    """
    artifacts = db.execute(delete(Artifact).where(Artifact.session_id.in_(session_ids))).rowcount
    messages = db.execute(delete(ChatMessage).where(ChatMessage.session_id.in_(session_ids))).rowcount
    sessions = db.execute(delete(ChatSession).where(ChatSession.id.in_(session_ids))).rowcount
    return {"sessions": int(sessions), "messages": int(messages), "artifacts": int(artifacts)}


def _chunks(items: List[int], size: int) -> List[List[int]]:
    """分批（大小=settings.purge_batch_size，默认 200）。"""
    return [items[i : i + size] for i in range(0, len(items), size)]


def _audit_purge(
    db: Session,
    *,
    trigger: str,
    dry_run: bool,
    retention_days: int,
    counts: Dict[str, int],
    operator: str,
    user_id: Optional[int],
    ip: Optional[str],
) -> None:
    """session.purge 审计（D5-8③：仅计数与元信息，禁记会话内容）。"""
    write_audit(
        db,
        action="session.purge",
        user_id=user_id,
        target="chat_session",
        detail={
            "trigger": trigger,
            "dry_run": dry_run,
            "retention_days": retention_days,
            "sessions": counts["sessions"],
            "messages": counts["messages"],
            "artifacts": counts["artifacts"],
            "operator": operator,
        },
        ip=ip,
    )


def _acquire_lock() -> Optional[bool]:
    """获取执行互斥锁（cleanup_lock NX EX 600）。

    True=持锁放行（需释放）；False=他人持锁冲突（调用方抛 40903）；
    None=Redis 不可用 fail-open 放行（D5-8 书面记录；未持锁，严禁释放以免误删他方键）。
    """
    try:
        return bool(get_redis().set(_LOCK_KEY, "1", nx=True, ex=_LOCK_TTL_SECONDS))
    except redis.RedisError:
        logger.warning("cleanup_lock 获取失败（Redis 不可用），fail-open 放行执行")
        return None


def _release_lock() -> None:
    """释放互斥锁（仅真正持锁时调用；异常吞掉不掩盖主流程）。"""
    try:
        get_redis().delete(_LOCK_KEY)
    except redis.RedisError:
        pass


def purge(
    db: Session,
    *,
    dry_run: bool,
    trigger: str,
    operator: str,
    user_id: Optional[int],
    ip: Optional[str],
) -> PurgeResult:
    """清理主管线（手动 manual / 启动 startup 共用，D5-7/D5-8）。

    dry_run=True：目标集 COUNT 预览 + 审计（不加锁、不回写 purge_last_run_at）。
    dry_run=False：cleanup_lock 互斥（冲突 40903）→ 分批级联执行（批内单事务、
    批间独立提交）→ 回写 purge_last_run_at + 审计（同事务）→ 释放锁。
    """
    policy = security_service.get_policy(db)
    retention_days = int(policy.session_retention_days)
    now = utcnow()
    session_ids = _target_sessions(db, retention_days, now)

    if dry_run:
        counts = _count_cascade(db, session_ids)
        _audit_purge(
            db, trigger=trigger, dry_run=True, retention_days=retention_days,
            counts=counts, operator=operator, user_id=user_id, ip=ip,
        )
        db.commit()
        return PurgeResult(dry_run=True, retention_days=retention_days, executed_at=now, **counts)

    lock_state = _acquire_lock()
    if lock_state is False:
        raise BizError(BizCode.CHAT_IN_FLIGHT, "清理任务正在执行中，请稍候", 409)
    try:
        totals = {"sessions": 0, "messages": 0, "artifacts": 0}
        for batch in _chunks(session_ids, settings.purge_batch_size):
            deleted = _delete_cascade(db, batch)
            db.commit()  # 批间独立提交（D5-7：单批失败不拖垮整轮，已删批不回滚）
            for key in totals:
                totals[key] += deleted[key]

        # 仅执行成功后回写 purge_last_run_at（D5-8②）；审计与回写同事务
        row = db.get(SecurityPolicy, _TENANT_ID)
        if row is not None:
            row.purge_last_run_at = now
        _audit_purge(
            db, trigger=trigger, dry_run=False, retention_days=retention_days,
            counts=totals, operator=operator, user_id=user_id, ip=ip,
        )
        db.commit()
        # 回写后清缓存：get_policy 下次读穿拿到最新 purge_last_run_at（懒自动判定锚）
        security_service.reset_cache()
        return PurgeResult(dry_run=False, retention_days=retention_days, executed_at=now, **totals)
    finally:
        if lock_state is True:  # 仅真正持锁才释放（fail-open 未持锁严禁删键）
            _release_lock()


def _normalize_now(now: Optional[datetime]) -> datetime:
    """时间源规整：缺省取当前 UTC（naive，与库内 DATETIME2(3) 口径一致）；aware 转 naive。"""
    if now is None:
        return utcnow()
    if now.tzinfo is not None:
        return now.replace(tzinfo=None)
    return now


def startup_purge_check(now: Optional[datetime] = None) -> None:
    """启动懒自动入口（D5-9；lifespan startup fire-and-forget 调用）。

    读策略行 → is_purge_due 判定（间隔=settings.purge_startup_interval_hours，
    默认 24h）→ 到期则走 purge 同管线（trigger='startup'，operator='system'，
    独立 SessionLocal，复用同一 cleanup_lock 与手动触发互斥）；未到期仅 DEBUG 日志。
    任何异常仅 logger.exception 落日志，绝不抛出——应用启动永不被阻断。
    """
    try:
        moment = _normalize_now(now)
        db = SessionLocal()
        try:
            policy = security_service.get_policy(db)
            if is_purge_due(
                policy.purge_last_run_at, moment, settings.purge_startup_interval_hours
            ):
                logger.info(
                    "启动懒自动清理触发（purge_last_run_at=%s，锚间隔=%dh）",
                    policy.purge_last_run_at,
                    settings.purge_startup_interval_hours,
                )
                result = purge(
                    db, dry_run=False, trigger="startup",
                    operator="system", user_id=None, ip=None,
                )
                logger.info(
                    "启动懒自动清理完成：sessions=%d messages=%d artifacts=%d",
                    result.sessions, result.messages, result.artifacts,
                )
            else:
                logger.debug(
                    "启动懒自动清理未到期（purge_last_run_at=%s）", policy.purge_last_run_at
                )
        finally:
            db.close()
    except Exception:
        logger.exception("启动懒自动清理执行失败（不影响应用启动）")
