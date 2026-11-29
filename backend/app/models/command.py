"""命令确认分档规则 ORM（发布台版）：仅保留 CommandPolicyRule（guard_check 闸）。

session_id 原为 chat_session FK——会话域已下线，改为弱引用裸列（历史 session 规则
随对话下线不再产生，scope='global' 规则继续生效）。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class CommandPolicyRule(Base):
    """确认分档规则（codex 对照 C-3）：scene+action+table 三维匹配，'*' 通配。

    decision 取最严判定（forbidden > prompt > allow），无命中默认 prompt
    （fail-closed）；source：seed 种子 / approved 用户批准固化 / manual 预留。
    """

    __tablename__ = "command_policy_rule"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    scope: Mapped[str] = mapped_column(NVARCHAR(10))            # global / session
    session_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, default=None
    )
    scene_code: Mapped[str] = mapped_column(NVARCHAR(50))
    action: Mapped[str] = mapped_column(NVARCHAR(50))           # '*' 通配
    table_name: Mapped[str] = mapped_column(NVARCHAR(128))      # '*' 通配
    decision: Mapped[str] = mapped_column(NVARCHAR(10))         # allow / prompt / forbidden
    source: Mapped[str] = mapped_column(NVARCHAR(10))           # seed / approved / manual
    created_by: Mapped[Optional[int]] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
