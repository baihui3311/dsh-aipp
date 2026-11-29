"""用户数据范围 ORM 模型（迭代 10 / 009 DDL §5.11，1 张表）：user_data_scope。

表结构对应 scripts/ddl/009_iter10_ddl.sql，ORM 不建表。

口径（D10-4/D10-14/D10-15）：绑定即过滤（data_scope.enforce 总开关本期不消费）；
scope_json=仓库内码数组（stock）或部门 id 数组（dept，含子树展开由服务层负责）；
未绑定不过滤；范围列映射登记在 datasource_view.scope_column_json（NULL=不参与行级过滤）。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import ForeignKey, NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class UserDataScope(Base):
    """用户数据范围绑定。scope_type: stock/dept；UQ(tenant_id, user_id, datasource_id, scope_type)。"""

    __tablename__ = "user_data_scope"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    user_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    datasource_id: Mapped[int] = mapped_column(ForeignKey("datasource.id"))
    scope_type: Mapped[str] = mapped_column(NVARCHAR(20))
    scope_json: Mapped[str] = mapped_column(NVARCHAR(None))     # 值集数组（ISJSON 约束）
    created_by: Mapped[Optional[int]] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
