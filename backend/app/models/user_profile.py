"""用户级偏好状态 ORM 模型（1 张表，2026-09-11 / 024 DDL）：user_profile。

ADK get_user_state 对应物：跨会话共享 (tenant_id, user_id, profile_key) 用户域
状态；新建对话装配期注入 system（_asm_user_profile），save_user_pref 工具写侧
（闸=agent.user_pref_enabled）。value_json 由 CK_user_profile_json 保证 ISJSON。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class UserProfile(Base):
    """用户级偏好状态。profile_key 白名单由服务层校验（^[a-z][a-z0-9_]{0,63}$）。"""

    __tablename__ = "user_profile"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    user_id: Mapped[int] = mapped_column()
    profile_key: Mapped[str] = mapped_column(NVARCHAR(64))
    value_json: Mapped[str] = mapped_column(NVARCHAR(None))
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
