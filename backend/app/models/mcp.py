"""MCP 服务器 ORM 模型（迭代 10 / 009 DDL §5.7，1 张表）：mcp_server。

表结构对应 scripts/ddl/009_iter10_ddl.sql，ORM 不建表。

红线（约定 62）：auth_json_encrypted=DPAPI CurrentUser 信封，接口零回显（仅 has_auth 布尔）；
明文仅存在于内存，不落日志不落审计 detail。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class McpServer(Base):
    """MCP 服务器登记。status: unconfigured/connected/error（连通测试回写，D10-16）。"""

    __tablename__ = "mcp_server"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    code: Mapped[str] = mapped_column(NVARCHAR(50))             # UQ(tenant_id, code)
    name: Mapped[str] = mapped_column(NVARCHAR(100))
    endpoint: Mapped[str] = mapped_column(NVARCHAR(300))
    auth_json_encrypted: Mapped[Optional[str]] = mapped_column(NVARCHAR(None), default=None)
    status: Mapped[str] = mapped_column(NVARCHAR(20), default="unconfigured")
    last_test_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    last_error: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    tools_json: Mapped[Optional[str]] = mapped_column(NVARCHAR(None), default=None)  # P1 缓存
    # P1 定向下发（2026-10-05 / 046）：NULL=全量下发；{"user_ids":[...]}=仅名单内用户
    visibility_json: Mapped[Optional[str]] = mapped_column(NVARCHAR(None), default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
