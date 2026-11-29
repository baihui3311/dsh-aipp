"""业务预警 ORM 模型（036 DDL，2 张表）：biz_alert / biz_alert_item。

表结构对应 scripts/ddl/036_biz_alert_ddl.sql，ORM 不建表。

口径（金蝶单据模式）：
- biz_alert=表头（审核×关闭双维状态：audit_status unaudited→audited 单向一次性；
  close_status open→closed 须已审核才可关闭），code=YJ+日期+序号服务层生成；
- biz_alert_item=表体（UQ(alert_id, seq) 行号连续），表头删除级联；
- agent.alert_write_enabled 为 save_alert 对话生成单点闸（默认 0，在 agent 模型）。
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Optional

from sqlalchemy import Date, ForeignKey, NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class BizAlert(Base):
    """业务预警表头。audit_status: unaudited/audited；close_status: open/closed。"""

    __tablename__ = "biz_alert"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    code: Mapped[str] = mapped_column(NVARCHAR(32))             # UQ(tenant_id, code)
    title: Mapped[str] = mapped_column(NVARCHAR(200))
    summary: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    source_type: Mapped[str] = mapped_column(NVARCHAR(20), default="chat")
    source_session_id: Mapped[Optional[int]] = mapped_column(default=None)
    alert_date: Mapped[date] = mapped_column(Date)
    audit_status: Mapped[str] = mapped_column(NVARCHAR(20), default="unaudited")
    audit_by: Mapped[Optional[int]] = mapped_column(default=None)
    audit_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    audit_remark: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    close_status: Mapped[str] = mapped_column(NVARCHAR(20), default="open")
    close_by: Mapped[Optional[int]] = mapped_column(default=None)
    close_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    close_remark: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    remark: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    created_by: Mapped[Optional[int]] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)


class BizAlertItem(Base):
    """业务预警表体明细行（UQ(alert_id, seq)；表头删除级联）。"""

    __tablename__ = "biz_alert_item"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    alert_id: Mapped[int] = mapped_column(ForeignKey("biz_alert.id"))
    seq: Mapped[int]
    content: Mapped[str] = mapped_column(NVARCHAR(500))
    detail: Mapped[Optional[str]] = mapped_column(NVARCHAR(None), default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
