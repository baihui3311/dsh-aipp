"""发布日志 ORM（发布台新增，FE-11）：一条发布动作一行。"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class PublishLog(Base):
    """发布动作日志（actor: dsh=会话发布 / ui=界面人工操作）。"""

    __tablename__ = "publish_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    entry_id: Mapped[Optional[int]] = mapped_column(BigInteger, default=None)
    action: Mapped[str] = mapped_column(NVARCHAR(20))
    actor: Mapped[str] = mapped_column(NVARCHAR(20))
    detail_json: Mapped[Optional[str]] = mapped_column(NVARCHAR(None), default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
