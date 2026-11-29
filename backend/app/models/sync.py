"""同步方案 ORM 模型（迭代 15 改版 / 030 DDL）：sync_scheme 多系统用户同步方案；
032 DDL：sync_dataperm_scheme 多系统数据权限同步方案（与用户同步方案同编码对齐）。

表结构对应 scripts/ddl/030_sync_scheme_ddl.sql、scripts/ddl/032_sync_dataperm_ddl.sql，
ORM 不建表。

口径：
- source_type='k3cloud'：内置星空链路（复用 api_mgmt 接入程序，与 029 直接同步同源）；
- source_type='datasource'：MSSQL 数据源取数（object_name 表/视图 + column_map 列映射）；
- datasource_id 不挂 FK，删除溯源靠 ds_name 快照列；
- built_in=1 的内置方案（k3cloud）不可删除、code 不可改。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, Index, Integer, NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class SyncScheme(Base):
    """用户同步方案。code 与 sys_user.source 对齐（同步落地行标记来源）。"""

    __tablename__ = "sync_scheme"
    __table_args__ = (Index("UX_sync_scheme_code", "tenant_id", "code", unique=True),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    code: Mapped[str] = mapped_column(NVARCHAR(64))
    name: Mapped[str] = mapped_column(NVARCHAR(100))
    description: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    source_type: Mapped[str] = mapped_column(NVARCHAR(20))            # k3cloud / datasource
    datasource_id: Mapped[Optional[int]] = mapped_column(Integer, default=None)
    ds_name: Mapped[Optional[str]] = mapped_column(NVARCHAR(100), default=None)  # 快照
    object_name: Mapped[Optional[str]] = mapped_column(NVARCHAR(200), default=None)
    column_map: Mapped[Optional[str]] = mapped_column(NVARCHAR(None), default=None)  # NVARCHAR(MAX)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    built_in: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[Optional[int]] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None, onupdate=utcnow)


class SyncDatapermScheme(Base):
    """数据权限同步方案（032）。code 与用户同步方案对齐（派生对象=source=code 的平台用户）。

    source_type='k3cloud'：内置账套链路（ acct_id 三级定位 + 六轮安全表派生，与旧版同源）；
    source_type='m10cloud'：内置 M10 CLOUD 链路（035；授权表 BR_UserRights/B_FuncList/
    B_DataSourceList 三表探测 + FSQL 解析，生成 code=m10perm-<内码>）；
    source_type='datasource'：指定数据源直查派生——须先通过该系统安全表探测
    （T_SEC_USER/T_SEC_USERROLEMAP/T_META_OBJECTTYPE 齐备），缺表=「尚未分析接入」口径。
    """

    __tablename__ = "sync_dataperm_scheme"
    __table_args__ = (Index("UX_sync_dataperm_scheme_code", "tenant_id", "code", unique=True),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    code: Mapped[str] = mapped_column(NVARCHAR(64))
    name: Mapped[str] = mapped_column(NVARCHAR(100))
    description: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    source_type: Mapped[str] = mapped_column(NVARCHAR(20))            # k3cloud / m10cloud / datasource
    datasource_id: Mapped[Optional[int]] = mapped_column(Integer, default=None)
    ds_name: Mapped[Optional[str]] = mapped_column(NVARCHAR(100), default=None)  # 快照
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    built_in: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[Optional[int]] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None, onupdate=utcnow)
