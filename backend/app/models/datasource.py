"""数据源 ORM 模型（迭代 3 / T01，2 张表）：datasource / datasource_view。

表结构对应 scripts/ddl/003_datasource_ddl.sql，ORM 不建表。

红线（共享约定 15/16）：
- password 仅存在于 conn_json_encrypted 密文内部（DPAPI CurrentUser，D3-2）；
- ORM → Out 序列化走显式白名单字段映射，conn_json_encrypted 永不出接口响应；
- MSSQL BIT 列比较一律 `== True`（datasource.readonly 同样遵守，迭代 1 踩坑顺延）。
"""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from sqlalchemy import BigInteger, Boolean, ForeignKey, NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, utcnow


class Datasource(Base):
    """数据源登记。status: untested/connected/error/disabled（懒心跳缓存列由 test 接口回写）。"""

    __tablename__ = "datasource"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    name: Mapped[str] = mapped_column(NVARCHAR(64))
    code: Mapped[str] = mapped_column(NVARCHAR(64))           # ^[a-z0-9-]{2,64}$，保存后不可改
    type: Mapped[str] = mapped_column(NVARCHAR(20), default="mssql")
    host: Mapped[str] = mapped_column(NVARCHAR(128))          # 明文列（非机密）
    port: Mapped[int] = mapped_column(default=1433)
    database_name: Mapped[str] = mapped_column(NVARCHAR(128))
    auth_type: Mapped[str] = mapped_column(NVARCHAR(20), default="sql")
    username: Mapped[Optional[str]] = mapped_column(NVARCHAR(128), default=None)
    conn_json_encrypted: Mapped[str] = mapped_column(NVARCHAR())  # base64(DPAPI(conn JSON))，红线字段
    readonly: Mapped[bool] = mapped_column(Boolean, default=True)  # 固定 1 不可改（D1，比较用 == True）
    status: Mapped[str] = mapped_column(NVARCHAR(20), default="untested")
    last_test_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    last_test_reason: Mapped[Optional[str]] = mapped_column(NVARCHAR(20), default=None)
    remark: Mapped[Optional[str]] = mapped_column(NVARCHAR(200), default=None)
    created_by: Mapped[Optional[int]] = mapped_column(ForeignKey("sys_user.id"), default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)

    views: Mapped[List["DatasourceView"]] = relationship(
        back_populates="datasource", lazy="selectin"
    )


class DatasourceView(Base):
    """语义视图注册表。注销=软删（status='unregistered' + unregistered_at，可重注册，D3-8）。"""

    __tablename__ = "datasource_view"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    datasource_id: Mapped[int] = mapped_column(ForeignKey("datasource.id"))
    view_name: Mapped[str] = mapped_column(NVARCHAR(260))     # 两段式 [schema.]view（正则白名单）
    display_name: Mapped[str] = mapped_column(NVARCHAR(128))
    description: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    columns_json: Mapped[Optional[str]] = mapped_column(NVARCHAR(), default=None)  # 注册时列元数据快照
    # 迭代 4（004 §5.3，R4-14 P2 预留）：列级敏感标记能力，本期仅表结构不启用
    sensitive_json: Mapped[Optional[str]] = mapped_column(NVARCHAR(), default=None)
    # 迭代 10（009 §5.11，D10-15）：范围列映射登记（如 {"stock":"仓库"}）；
    # NULL=未登记不参与行级过滤；CK_dv_scope_col 保证 ISJSON
    scope_column_json: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    status: Mapped[str] = mapped_column(NVARCHAR(20), default="active")
    registered_by: Mapped[Optional[int]] = mapped_column(ForeignKey("sys_user.id"), default=None)
    registered_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    unregistered_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)

    datasource: Mapped[Datasource] = relationship(back_populates="views")


class DatasourceGrant(Base):
    """用户-数据源授权（迭代 13 / 021 DDL）：第二道闸，决定用户可使用哪些数据源。

    第一道闸=datasource:read 权限点（既有）；持 datasource:manage 豁免本表闸。
    红线：不建 ORM relationship——数据源删除走服务层 bulk delete（同视图/模板口径），
    避免 relationship 缺 cascade 时 db.delete(parent) 对子行 SET NULL 撞 NOT NULL。
    """

    __tablename__ = "datasource_grant"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    user_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    datasource_id: Mapped[int] = mapped_column(ForeignKey("datasource.id"))
    created_by: Mapped[Optional[int]] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)


class DatasourceTableReg(Base):
    """数据表局部注册（2026-09-10 / 022 DDL）：数据表页签「局部」模式的可见表白名单。

    与 DatasourceGrant 同红线：不建 ORM relationship——数据源删除走服务层 bulk
    delete（DB 侧 ON DELETE CASCADE 兜底），避免 SET NULL 撞 NOT NULL。
    """

    __tablename__ = "datasource_table_reg"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    datasource_id: Mapped[int] = mapped_column(ForeignKey("datasource.id"))
    table_name: Mapped[str] = mapped_column(NVARCHAR(300))  # [schema.]table 白名单形态
    created_by: Mapped[Optional[int]] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
