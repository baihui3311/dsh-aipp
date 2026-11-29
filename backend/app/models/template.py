"""SQL 模板注册表 ORM 模型（1 张表，迭代 4 / 004 DDL §5.1）：sql_template。

口径（D4-9/D4-10/D4-15）：
- 命名参数化查询：admin 在数据源页注册，LLM 经 run_template 工具消费
- 红线：sql_text 仅经注册五道关（D4-9）后方可入库；执行一律 @name→? 参数绑定
  （D4-10），任何代码路径不得对 sql_text 做值级字符串拼接
- code ^[a-z0-9-]{2,64}$ 且 (datasource_id, code) 唯一，保存后不可改（应用层校验）
- status: active/disabled；删除为物理删除（D4-15，审计 template.delete 留痕）
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import ForeignKey, NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class SqlTemplate(Base):
    """SQL 模板注册表。status: active/disabled。"""

    __tablename__ = "sql_template"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    datasource_id: Mapped[int] = mapped_column(ForeignKey("datasource.id"))
    code: Mapped[str] = mapped_column(NVARCHAR(64))            # ^[a-z0-9-]{2,64}$，保存后不可改
    name: Mapped[str] = mapped_column(NVARCHAR(128))           # 中文名
    # 用途说明（≤200 字，作为工具描述下发 LLM，PRD 5.3）
    description: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    # 仅 SELECT/WITH 起始单语句，@name 命名占位（注册五道关后方可入库，红线见模块 docstring）
    sql_text: Mapped[str] = mapped_column(NVARCHAR(None))
    # [{name,type,required,pattern?,example?}]（D4-9④）
    params_json: Mapped[str] = mapped_column(NVARCHAR(None))
    status: Mapped[str] = mapped_column(NVARCHAR(20), default="active")
    created_by: Mapped[Optional[int]] = mapped_column(ForeignKey("sys_user.id"), default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
