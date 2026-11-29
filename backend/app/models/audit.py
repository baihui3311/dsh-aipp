"""审计日志 ORM 模型（1 张表，5.5 节）：audit_log。

detail_json 禁止记录密码原文与完整 token（共享约定 3）。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class AuditLog(Base):
    """审计日志。user_id 可空（登录失败场景）。"""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    user_id: Mapped[Optional[int]] = mapped_column(default=None)
    action: Mapped[str] = mapped_column(NVARCHAR(50))   # {模块}.{动词}，如 auth.login
    target: Mapped[Optional[str]] = mapped_column(NVARCHAR(200), default=None)
    detail_json: Mapped[Optional[str]] = mapped_column(NVARCHAR(None), default=None)  # NVARCHAR(MAX)
    ip: Mapped[Optional[str]] = mapped_column(NVARCHAR(45), default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
