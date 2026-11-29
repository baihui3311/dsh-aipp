"""MCP 连接 ORM 模型（043 DDL，1 张表）：mcp_connection。

口径（设计稿 20261002 §5）：
- owner_user_id 是身份锚点——连接的权限与行级范围全按归属用户实时计算，
  连接本身不持有任何权限（fail-closed：撤权即时生效）；
- apikey_id 1:1 绑 api_key（FK ON DELETE SET NULL；服务层删连接时显式吊销 Key）；
- scope_json 是作用域白名单（数据源/视图/模板/表直查开关），生效集 =
  scope ∩ 归属用户实时可见集（mcp_conn_service.effective_scope 单点求交）。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, NVARCHAR
from sqlalchemy import ForeignKey, Index
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class McpConnection(Base):
    """MCP 连接（连接即产品）。status: active/disabled/expired。"""

    __tablename__ = "mcp_connection"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    code: Mapped[str] = mapped_column(NVARCHAR(64))            # UQ(tenant_id, code)，不可改
    name: Mapped[str] = mapped_column(NVARCHAR(128))
    owner_user_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    apikey_id: Mapped[Optional[int]] = mapped_column(ForeignKey("api_key.id"), default=None)
    scope_json: Mapped[str] = mapped_column(NVARCHAR(None))    # 作用域白名单（ISJSON 约束）
    max_rows: Mapped[int] = mapped_column(default=100)
    allow_table_direct: Mapped[bool] = mapped_column(default=False)
    status: Mapped[str] = mapped_column(NVARCHAR(20), default="active")
    expire_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    created_source: Mapped[str] = mapped_column(NVARCHAR(20), default="manual")
    call_count: Mapped[int] = mapped_column(BigInteger, default=0)
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    note: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    created_by: Mapped[Optional[int]] = mapped_column(ForeignKey("sys_user.id"), default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)

    __table_args__ = (
        Index("IX_mcp_conn_owner", "owner_user_id", "status"),
    )
