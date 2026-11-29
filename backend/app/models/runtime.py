"""运行时效果队列与状态恢复 ORM 模型（055 DDL，dsh-superagent 对照 P0，3 张表）。

- sys_effect：持久效果队（(tenant_id,kind,dedup_key) 活跃行合并，效果队列服务消费）；
- chat_inflight_shadow：在飞互斥影子行（chat_inflight acquire/release 尽力而为落库，
  重启扫描旧 run_token 行上报中断；非互斥真值源——互斥仍以进程内 dict 为准）；
- chat_batch_resume：read_local_file 自动续读游标落库（进程内 dict 的持久替身）。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import NVARCHAR, Index
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class SysEffect(Base):
    """持久效果队一行。status: pending/running/done/failed/later。"""

    __tablename__ = "sys_effect"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    kind: Mapped[str] = mapped_column(NVARCHAR(64))
    dedup_key: Mapped[str] = mapped_column(NVARCHAR(128))
    payload_json: Mapped[Optional[str]] = mapped_column(NVARCHAR(None), default=None)  # MAX
    status: Mapped[str] = mapped_column(NVARCHAR(16), default="pending")
    next_run_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    attempts: Mapped[int] = mapped_column(default=0)
    max_attempts: Mapped[int] = mapped_column(default=3)
    last_error: Mapped[Optional[str]] = mapped_column(NVARCHAR(2000), default=None)
    run_token: Mapped[Optional[str]] = mapped_column(NVARCHAR(64), default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    processed_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)


class ChatInflightShadow(Base):
    """在飞互斥影子行（session_id 唯一；run_token=进程启动令牌）。"""

    __tablename__ = "chat_inflight_shadow"

    session_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    run_token: Mapped[str] = mapped_column(NVARCHAR(64))
    host: Mapped[Optional[str]] = mapped_column(NVARCHAR(128), default=None)
    pid: Mapped[Optional[int]] = mapped_column(default=None)
    started_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)


class ChatBatchResume(Base):
    """续读游标一行（(session_id, key_hash) 唯一；key_hash=sha256(path)）。"""

    __tablename__ = "chat_batch_resume"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    session_id: Mapped[int] = mapped_column()
    key_hash: Mapped[str] = mapped_column(NVARCHAR(64))
    path: Mapped[Optional[str]] = mapped_column(NVARCHAR(900), default=None)
    payload_json: Mapped[str] = mapped_column(NVARCHAR(500))
    expire_at: Mapped[datetime] = mapped_column(DATETIME2(3))
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)


Index("UQ_chat_batch_resume_key", ChatBatchResume.session_id, ChatBatchResume.key_hash, unique=True)
