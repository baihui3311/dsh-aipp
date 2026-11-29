"""API 管理 ORM 模型（迭代 13 / 020 DDL，3 张表 + 028 日志表）：api_connector / api_endpoint / api_endpoint_grant / api_data_log。

表结构对应 scripts/ddl/020_api_mgmt_ddl.sql、scripts/ddl/028_api_data_log_ddl.sql，ORM 不建表。

红线（沿用 datasource D3-2 口径）：
- password 仅存在于 password_enc 密文内部（DPAPI CurrentUser）；
- ORM → Out 序列化走显式白名单字段映射，password_enc 永不出接口响应；
- MSSQL BIT 列比较一律 `== True`。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, ForeignKey, Index, NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, utcnow


class ApiConnector(Base):
    """API 接入程序（如金蝶云星空 kdsvc 站点）。UQ(tenant_id, code)。"""

    __tablename__ = "api_connector"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    name: Mapped[str] = mapped_column(NVARCHAR(100))
    code: Mapped[str] = mapped_column(NVARCHAR(64))           # ^[a-z0-9-]{2,64}$，保存后不可改
    base_url: Mapped[str] = mapped_column(NVARCHAR(500))      # 如 http://localhost/k3cloud
    auth_mode: Mapped[str] = mapped_column(NVARCHAR(20), default="k3cloud")  # k3cloud / m10cloud（033）
    acct_id: Mapped[Optional[str]] = mapped_column(NVARCHAR(100), default=None)
    username: Mapped[Optional[str]] = mapped_column(NVARCHAR(128), default=None)
    password_enc: Mapped[Optional[str]] = mapped_column(NVARCHAR(1000), default=None)  # 红线字段
    description: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[Optional[int]] = mapped_column(ForeignKey("sys_user.id"), default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)

    endpoints: Mapped[list["ApiEndpoint"]] = relationship(
        back_populates="connector", lazy="selectin", cascade="all, delete-orphan"
    )


class ApiEndpoint(Base):
    """接口调用定义。params_json=位置参数数组模板（元素为对象或字符串，支持 {{var}} 占位）。"""

    __tablename__ = "api_endpoint"
    __table_args__ = (Index("IX_api_endpoint_connector", "connector_id"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    connector_id: Mapped[int] = mapped_column(ForeignKey("api_connector.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(NVARCHAR(100))
    path: Mapped[str] = mapped_column(NVARCHAR(500))
    params_json: Mapped[Optional[str]] = mapped_column(NVARCHAR(None), default=None)
    description: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[Optional[int]] = mapped_column(ForeignKey("sys_user.id"), default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)

    connector: Mapped[ApiConnector] = relationship(back_populates="endpoints")
    grants: Mapped[list["ApiEndpointGrant"]] = relationship(
        back_populates="endpoint", lazy="selectin", cascade="all, delete-orphan"
    )


class ApiEndpointGrant(Base):
    """用户-接口授权行（接口级使用闸；UQ(tenant_id, user_id, endpoint_id)）。"""

    __tablename__ = "api_endpoint_grant"
    __table_args__ = (Index("IX_api_grant_endpoint", "endpoint_id"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    user_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id", ondelete="CASCADE"))
    endpoint_id: Mapped[int] = mapped_column(ForeignKey("api_endpoint.id", ondelete="CASCADE"))
    created_by: Mapped[Optional[int]] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)

    endpoint: Mapped[ApiEndpoint] = relationship(back_populates="grants")


class ApiDataLog(Base):
    """API 执行数据日志（028）：通过双闸后的每次 kdsvc 调用一行。

    record_id = 对方系统回写的新增记录表序号 ID（星空 Save → Result.Id）；
    endpoint/connector 列不挂 FK（MSSQL 多级联路径 1785），删除溯源靠 *_name 快照。
    """

    __tablename__ = "api_data_log"
    __table_args__ = (
        Index("IX_api_data_log_created", "created_at"),
        Index("IX_api_data_log_endpoint", "endpoint_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    endpoint_id: Mapped[Optional[int]] = mapped_column(default=None)
    endpoint_name: Mapped[str] = mapped_column(NVARCHAR(100))
    connector_id: Mapped[Optional[int]] = mapped_column(default=None)
    connector_name: Mapped[str] = mapped_column(NVARCHAR(100))
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("sys_user.id", ondelete="SET NULL"), default=None)
    username: Mapped[str] = mapped_column(NVARCHAR(64))
    parameters: Mapped[Optional[str]] = mapped_column(NVARCHAR(None), default=None)
    status: Mapped[str] = mapped_column(NVARCHAR(10))
    http_status: Mapped[Optional[int]] = mapped_column(default=None)
    latency_ms: Mapped[Optional[int]] = mapped_column(default=None)
    record_id: Mapped[Optional[str]] = mapped_column(NVARCHAR(100), default=None)
    business_data: Mapped[Optional[str]] = mapped_column(NVARCHAR(None), default=None)  # 写入业务数据内容快照
    response_excerpt: Mapped[Optional[str]] = mapped_column(NVARCHAR(2000), default=None)
    error_message: Mapped[Optional[str]] = mapped_column(NVARCHAR(1000), default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
