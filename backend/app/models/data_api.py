"""数据 API ORM 模型（043 DDL，2 张表）：data_api / data_api_grant。

口径（设计稿 20261002 §4）：
- data_api 是「已注册视图/已注册 SQL 模板」的对外只读投影——结构性禁止自由 SQL
  （CK_da_source 双列互斥约束兜底），永不持有 SQL 本体；
- source_type=view 绑 datasource_view.id：视图注销 → 接口自动 disabled（fail-closed）；
- source_type=template 绑 sql_template.id：模板改口径自动跟随（引用不是复制）；
- 留痕复用 api_data_log（source_kind='data_api' + data_api_id 弱引用），零新记录表。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, NVARCHAR
from sqlalchemy import ForeignKey, Index
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class DataApi(Base):
    """数据 API 主表。status: pending/active/disabled/rejected。"""

    __tablename__ = "data_api"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    code: Mapped[str] = mapped_column(NVARCHAR(64))            # UQ(tenant_id, code)，不可改
    name: Mapped[str] = mapped_column(NVARCHAR(128))
    description: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    source_type: Mapped[str] = mapped_column(NVARCHAR(20))     # view | template
    datasource_id: Mapped[int] = mapped_column(ForeignKey("datasource.id"))
    view_id: Mapped[Optional[int]] = mapped_column(BigInteger, default=None)
    template_id: Mapped[Optional[int]] = mapped_column(BigInteger, default=None)
    params_json: Mapped[str] = mapped_column(NVARCHAR(None))   # 参数声明数组（ISJSON 约束）
    method: Mapped[str] = mapped_column(NVARCHAR(10), default="GET")
    max_rows: Mapped[int] = mapped_column(default=100)
    status: Mapped[str] = mapped_column(NVARCHAR(20), default="pending")
    review_note: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    reviewed_by: Mapped[Optional[int]] = mapped_column(default=None)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    created_source: Mapped[str] = mapped_column(NVARCHAR(20), default="manual")
    expire_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    invoke_count: Mapped[int] = mapped_column(BigInteger, default=0)
    last_invoked_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    created_by: Mapped[Optional[int]] = mapped_column(ForeignKey("sys_user.id"), default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)

    __table_args__ = (
        Index("IX_da_status", "tenant_id", "status"),
        Index("IX_da_ds", "datasource_id"),
    )


class DataApiGrant(Base):
    """接口级用户授权（双闸第二道；持 dataapi:manage 豁免）。"""

    __tablename__ = "data_api_grant"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    user_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    data_api_id: Mapped[int] = mapped_column(ForeignKey("data_api.id"))
    created_by: Mapped[Optional[int]] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
