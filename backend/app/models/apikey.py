"""API 密钥 ORM 模型（迭代 10 / 009 DDL §5.8，1 张表）：api_key。

表结构对应 scripts/ddl/009_iter10_ddl.sql，ORM 不建表。

红线（D10-19）：Key 明文仅签发响应一次展示；库内仅存 key_hash=SHA-256(明文) hex
（UQ 等值查找）与 key_prefix=明文前 12 字符（脱敏展示+定位）；scope_json=权限点 code
数组（子集收缩语义，scope∩用户实时权限双闸）。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class ApiKey(Base):
    """API 密钥。status: active/revoked；expire_at 到期即 40102（与吊销同码）。"""

    __tablename__ = "api_key"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    name: Mapped[str] = mapped_column(NVARCHAR(100))            # UQ(tenant_id, name)
    key_prefix: Mapped[str] = mapped_column(NVARCHAR(12))       # 明文前 12 字符（展示+定位）
    key_hash: Mapped[str] = mapped_column(NVARCHAR(128))        # SHA-256 hex（UQ），不回显
    scope_json: Mapped[str] = mapped_column(NVARCHAR(None))     # 权限点 code 数组（ISJSON 约束）
    expire_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    status: Mapped[str] = mapped_column(NVARCHAR(20), default="active")
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    call_count: Mapped[int] = mapped_column(BigInteger, default=0)
    created_by: Mapped[int] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    revoked_by: Mapped[Optional[int]] = mapped_column(default=None)
