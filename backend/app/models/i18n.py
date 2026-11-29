"""多语言 ORM 模型（042）：sys_i18n 单表。

ns+key+locale 唯一（UQ_i18n_key，含 tenant_id）；locale 一期 zh-CN/en-US，
表结构支持任意 locale 扩展；source: seed=种子 / manual=人工维护。
ORM 不建表，表结构唯一来源 scripts/ddl/042_multiorg_i18n_ddl.sql。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class SysI18n(Base):
    """界面多语言条目（菜单/字段/按钮/提示；业务数据不翻，设计稿 §4）。"""

    __tablename__ = "sys_i18n"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    ns: Mapped[str] = mapped_column(NVARCHAR(50))            # 命名空间=模块（menu/admin/task/chat/…）
    i18n_key: Mapped[str] = mapped_column(NVARCHAR(200))     # 条目键（菜单 code / 字段约定键）
    locale: Mapped[str] = mapped_column(NVARCHAR(10))        # zh-CN / en-US
    text: Mapped[str] = mapped_column(NVARCHAR(500))
    source: Mapped[str] = mapped_column(NVARCHAR(20), default="manual")
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
