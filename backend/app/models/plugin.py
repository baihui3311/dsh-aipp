"""插件 ORM 模型（迭代 10 / 009 DDL §5.9，1 张表）：plugin。

表结构对应 scripts/ddl/009_iter10_ddl.sql，ORM 不建表。

口径（D10-1 案 A）：插件=技能包的分发封装（manifest_json=plugin.json 原文，ISJSON 约束）；
生命周期 install → enable/disable → uninstall（联动内含技能启停，T14）。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class Plugin(Base):
    """插件登记。status: installed/enabled/disabled/uninstalled；UQ(tenant_id, code, version)。"""

    __tablename__ = "plugin"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    code: Mapped[str] = mapped_column(NVARCHAR(50))
    name: Mapped[str] = mapped_column(NVARCHAR(100))
    version: Mapped[str] = mapped_column(NVARCHAR(20), default="1.0.0")
    manifest_json: Mapped[str] = mapped_column(NVARCHAR(None))  # plugin.json 原文
    install_path: Mapped[str] = mapped_column(NVARCHAR(300))    # plugins/{code}/ 相对仓库根
    status: Mapped[str] = mapped_column(NVARCHAR(20), default="installed")
    created_by: Mapped[Optional[int]] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
