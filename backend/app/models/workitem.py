"""工作项与准入 ORM 模型（056 DDL，dsh-superagent 对照 P1，3 张表）。

- work_item：工单一等公民（一个事件源引用至多一张；状态 open→in_progress→ended
  + outcome completed/closed/dropped/failed；交付=关单 + 会话报告卡）；
- admission_rule：准入规则（mode observe=影子决策 / auto=接单 / off）；
- admission_log：判定留痕（observe 的 would_accept 在此可观测）。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import NVARCHAR, Index
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class WorkItem(Base):
    """工作项。kind+source_ref 唯一（一事件一工单）。"""

    __tablename__ = "work_item"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    kind: Mapped[str] = mapped_column(NVARCHAR(32))
    source_ref: Mapped[int] = mapped_column()
    title: Mapped[str] = mapped_column(NVARCHAR(200))
    payload_json: Mapped[Optional[str]] = mapped_column(NVARCHAR(None), default=None)  # MAX
    status: Mapped[str] = mapped_column(NVARCHAR(16), default="open")
    outcome: Mapped[Optional[str]] = mapped_column(NVARCHAR(16), default=None)
    agent_code: Mapped[Optional[str]] = mapped_column(NVARCHAR(64), default=None)
    owner_user_id: Mapped[Optional[int]] = mapped_column(default=None)
    session_id: Mapped[Optional[int]] = mapped_column(default=None)
    summary: Mapped[Optional[str]] = mapped_column(NVARCHAR(1000), default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    claimed_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)


class AdmissionRule(Base):
    """准入规则。match_json NULL=全匹配。"""

    __tablename__ = "admission_rule"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    kind: Mapped[str] = mapped_column(NVARCHAR(32))
    name: Mapped[str] = mapped_column(NVARCHAR(100))
    match_json: Mapped[Optional[str]] = mapped_column(NVARCHAR(None), default=None)  # MAX
    mode: Mapped[str] = mapped_column(NVARCHAR(16), default="observe")
    priority: Mapped[int] = mapped_column(default=100)
    enabled: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)


class AdmissionLog(Base):
    """准入判定留痕。observe 影子决策：decision=ignore + would_accept=1。"""

    __tablename__ = "admission_log"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    kind: Mapped[str] = mapped_column(NVARCHAR(32))
    source_ref: Mapped[int] = mapped_column()
    decision: Mapped[str] = mapped_column(NVARCHAR(16))
    would_accept: Mapped[bool] = mapped_column(default=False)
    rule_id: Mapped[Optional[int]] = mapped_column(default=None)
    reason: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)


Index("UQ_work_item_source", WorkItem.tenant_id, WorkItem.kind, WorkItem.source_ref, unique=True)
Index("IX_admission_log_kind", AdmissionLog.kind, AdmissionLog.created_at)
