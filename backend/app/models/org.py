"""组织架构 ORM 模型（迭代 10 / 009 DDL §5.1，1 张表）：sys_dept。

表结构对应 scripts/ddl/009_iter10_ddl.sql，ORM 不建表。
leader_user_id 弱引用 sys_user.id（DDL 不加 FK 防循环，PRD T1）；
sys_user.dept_id 的 FK_sys_user_dept 由 009 DDL 补建（D10-13），rbac.SysUser 不动映射。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import ForeignKey, NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class SysDept(Base):
    """部门节点。status: active/disabled（停用仅灰显不删数据）；parent_id 自引用成树。"""

    __tablename__ = "sys_dept"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    parent_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("sys_dept.id"), default=None
    )
    code: Mapped[str] = mapped_column(NVARCHAR(50))            # 同租户唯一（UQ_sys_dept_code）
    name: Mapped[str] = mapped_column(NVARCHAR(100))
    sort: Mapped[int] = mapped_column(default=0)
    leader_user_id: Mapped[Optional[int]] = mapped_column(default=None)  # 弱引用 sys_user.id
    status: Mapped[str] = mapped_column(NVARCHAR(20), default="active")
    # 042 多组织三级：1=集团 2=公司 3=部门（根=集团；层级约束在 org_service 强校验）
    level: Mapped[int] = mapped_column(default=3)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
