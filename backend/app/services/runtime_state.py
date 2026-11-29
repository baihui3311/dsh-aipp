"""进程运行时状态（2.1.73，dsh-superagent 对照 P0）：进程令牌 + 续读游标持久化。

- RUN_TOKEN：进程启动一次性令牌（uuid4 hex）。chat_inflight_shadow 影子行与
  sys_effect running 行都带它——重启后据此区分「本进程」与「上一进程遗留」。
- BatchResumeStore：tool_service 自动续读游标的持久替身（原进程内 dict
  `_BATCH_RESUME`，TTL 900s / 256 条上限口径不变），落 chat_batch_resume 表，
  重启不丢；DB 异常一律降级「无续读位」（工具返回首页照常工作，绝不因状态
  存储失败破坏工具执行）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import socket
import uuid
from datetime import timedelta
from typing import Any, Dict, Optional, Tuple

from sqlalchemy import delete, select, update

from app.core.config import settings
from app.core.database import SessionLocal, utcnow
from app.models.runtime import ChatBatchResume, ChatInflightShadow

logger = logging.getLogger(__name__)

# 进程启动令牌（import 时生成一次；同进程内恒定）
RUN_TOKEN: str = uuid.uuid4().hex
HOST_NAME: str = socket.gethostname()[:128]
PROCESS_PID: int = os.getpid()


# ---------------------------------------------------------------------------
# 在飞互斥影子行（尽力而为；互斥真值源仍是 chat_inflight 进程内 dict）
# ---------------------------------------------------------------------------

def shadow_upsert(session_id: int) -> None:
    """acquire 成功后登记影子行（任何异常仅落日志，绝不影响 acquire 结果）。"""
    try:
        db = SessionLocal()
        try:
            existing = db.get(ChatInflightShadow, int(session_id))
            if existing is not None:
                existing.run_token = RUN_TOKEN
                existing.host = HOST_NAME
                existing.pid = PROCESS_PID
                existing.started_at = utcnow()
            else:
                db.add(ChatInflightShadow(
                    session_id=int(session_id), run_token=RUN_TOKEN,
                    host=HOST_NAME, pid=PROCESS_PID,
                ))
            db.commit()
        finally:
            db.close()
    except Exception:  # noqa: BLE001 —— 影子登记失败不阻断对话
        logger.exception("在飞影子行登记失败：session_id=%s", session_id)


def shadow_delete(session_id: int) -> None:
    """release 时删除影子行（幂等；任何异常仅落日志）。"""
    try:
        db = SessionLocal()
        try:
            db.execute(
                delete(ChatInflightShadow).where(ChatInflightShadow.session_id == int(session_id))
            )
            db.commit()
        finally:
            db.close()
    except Exception:  # noqa: BLE001
        logger.exception("在飞影子行删除失败：session_id=%s", session_id)


def report_interrupted_inflight() -> int:
    """启动上报：上一进程遗留（run_token != 当前）的影子行 → 审计 chat.interrupted
    逐会话落库后清理；超出 TTL 的行无论归属一律清理（防呆兜底）。

    多进程部署口径：仅清理 run_token != 当前 且 started_at 已超 inflight TTL 的行
    「上报」，更年轻的他进程在飞行保留不动（其进程 release 时自会删除）——
    单进程部署（install.ps1 口径）下全部遗留行都超 TTL、都会被上报。
    返回上报条数。任何异常吞掉并返回 0（启动路径不阻断）。
    """
    reported = 0
    db = SessionLocal()
    try:
        now = utcnow()
        ttl_cutoff = now - timedelta(seconds=settings.chat_inflight_ttl_seconds)
        try:
            rows = db.execute(select(ChatInflightShadow)).scalars().all()
            from app.services.audit_service import write_audit

            for row in rows:
                mine = row.run_token == RUN_TOKEN
                expired = row.started_at is not None and row.started_at < ttl_cutoff
                if not expired and not mine:
                    continue  # 他进程较新的在飞行：保留
                if not mine:
                    write_audit(
                        db,
                        action="chat.interrupted",
                        target=str(int(row.session_id)),
                        detail={
                            "session_id": int(row.session_id),
                            "run_token": row.run_token,
                            "host": row.host,
                            "pid": row.pid,
                            "started_at": row.started_at.isoformat() if row.started_at else None,
                            "reason": "服务重启，上一轮生成中断",
                        },
                    )
                    reported += 1
                db.execute(
                    delete(ChatInflightShadow).where(
                        ChatInflightShadow.session_id == int(row.session_id)
                    )
                )
            db.commit()
        except Exception:  # noqa: BLE001
            db.rollback()
            raise
        if reported:
            logger.warning("重启中断上报 %d 个在飞会话（审计 chat.interrupted）", reported)
        return reported
    except Exception:  # noqa: BLE001 —— 启动路径绝不阻断
        logger.exception("在飞影子行重启上报失败（下轮重启再试）")
        return 0
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 续读游标持久化（tool_service `_BATCH_RESUME` 的持久替身）
# ---------------------------------------------------------------------------

_RESUME_TTL_SECONDS = 900.0  # 同原进程内 dict 口径（tool_service._BATCH_RESUME_TTL_SECONDS）


def _hash_key(session_id: int, path: str) -> str:
    return hashlib.sha256(f"{int(session_id)}\x00{path}".encode("utf-8")).hexdigest()


class BatchResumeStore:
    """chat_batch_resume 表的 dict 风格门面（键=(session_id, path)，值含 ts）。"""

    def get(self, key: Tuple[int, str]) -> Optional[Dict[str, Any]]:
        session_id, path = key
        try:
            db = SessionLocal()
            try:
                row = db.execute(
                    select(ChatBatchResume).where(
                        ChatBatchResume.session_id == int(session_id),
                        ChatBatchResume.key_hash == _hash_key(session_id, path),
                    )
                ).scalar_one_or_none()
            finally:
                db.close()
        except Exception:  # noqa: BLE001 —— 状态存储失败降级为「无续读位」
            logger.exception("续读位读取失败（降级首页重读）：session_id=%s", session_id)
            return None
        if row is None:
            return None
        now = utcnow()
        if row.expire_at is not None and row.expire_at < now:
            self.pop(key)
            return None
        payload: Dict[str, Any] = json.loads(row.payload_json)
        payload.setdefault("ts", (row.expire_at - timedelta(seconds=_RESUME_TTL_SECONDS)).timestamp())
        return payload

    def set(self, key: Tuple[int, str], value: Dict[str, Any]) -> None:
        session_id, path = key
        payload = dict(value)  # ts 一并入库存取（工具侧用 wall-clock 做 TTL 判定）
        try:
            db = SessionLocal()
            try:
                now = utcnow()
                result = db.execute(
                    update(ChatBatchResume)
                    .where(
                        ChatBatchResume.session_id == int(session_id),
                        ChatBatchResume.key_hash == _hash_key(session_id, path),
                    )
                    .values(
                        payload_json=json.dumps(payload, ensure_ascii=False),
                        path=path[:900],
                        expire_at=now + timedelta(seconds=_RESUME_TTL_SECONDS),
                        updated_at=now,
                    )
                )
                # update 未命中（新键）→ 插入；并发撞唯一索引的极端情况由下轮 set 覆盖
                if (result.rowcount or 0) == 0:
                    db.add(ChatBatchResume(
                        tenant_id=1, session_id=int(session_id),
                        key_hash=_hash_key(session_id, path), path=path[:900],
                        payload_json=json.dumps(payload, ensure_ascii=False),
                        expire_at=now + timedelta(seconds=_RESUME_TTL_SECONDS),
                        updated_at=now,
                    ))
                db.commit()
            finally:
                db.close()
        except Exception:  # noqa: BLE001
            logger.exception("续读位写入失败（自动续读本轮退化为显式 cursor）：session_id=%s", session_id)

    def pop(self, key: Tuple[int, str]) -> None:
        session_id, path = key
        try:
            db = SessionLocal()
            try:
                db.execute(
                    delete(ChatBatchResume).where(
                        ChatBatchResume.session_id == int(session_id),
                        ChatBatchResume.key_hash == _hash_key(session_id, path),
                    )
                )
                db.commit()
            finally:
                db.close()
        except Exception:  # noqa: BLE001
            logger.exception("续读位清除失败（TTL 兜底过期）：session_id=%s", session_id)

    def purge_expired(self) -> int:
        """过期行清理（Passes 循环低频调用；返回清理条数）。"""
        try:
            db = SessionLocal()
            try:
                result = db.execute(
                    delete(ChatBatchResume).where(ChatBatchResume.expire_at < utcnow())
                )
                db.commit()
                return int(result.rowcount or 0)
            finally:
                db.close()
        except Exception:  # noqa: BLE001
            logger.exception("续读位过期清理失败（下轮再试）")
            return 0


# 模块级单例（tool_service 消费）
batch_resume_store = BatchResumeStore()
