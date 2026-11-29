"""系统设置 ORM 模型（迭代 10 / 009 DDL §5.6，1 张表）：sys_config。

表结构对应 scripts/ddl/009_iter10_ddl.sql，ORM 不建表。

口径（D10-18）：进程内缓存 + 写路径即时失效（单实例无广播，禁 TTL 轮询）；
类型校验在写路径（value_type=int/bool/json 解析失败 40001，误值不进库不进缓存）；
种子管控 4 键禁删（command.confirm_expire_hours / data_scope.enforce /
skill.upload_max_mb / skill.zip_max_entries → 40001）。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class SysConfig(Base):
    """系统设置 KV。value_type: string/int/bool/json（CK_sys_config_vt）；
    UQ(tenant_id, group_code, cfg_key)。"""

    __tablename__ = "sys_config"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    group_code: Mapped[str] = mapped_column(NVARCHAR(50))
    cfg_key: Mapped[str] = mapped_column(NVARCHAR(100))
    cfg_value: Mapped[str] = mapped_column(NVARCHAR(None))      # NVARCHAR(MAX)，按 value_type 解析
    value_type: Mapped[str] = mapped_column(NVARCHAR(20), default="string")
    description: Mapped[Optional[str]] = mapped_column(NVARCHAR(300), default=None)
    updated_by: Mapped[Optional[int]] = mapped_column(default=None)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
