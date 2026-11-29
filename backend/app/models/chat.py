"""对话记忆 ORM（发布台版）：仅保留 ChatMemory（DSH 会话记忆库存储）。

session_id 弱引用不 FK——原会话域已随 DSH 接管下线，记忆留存归应用层语义。
embedding 与 kb_chunk 同口径：bge-m3 float32x1024 小端 L2 归一化=4096 字节。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, Boolean, NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class ChatMemory(Base):
    """对话记忆（024 DDL，ADK MemoryService 对照；发布台=DSH 会话记忆库）。"""

    __tablename__ = "chat_memory"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    user_id: Mapped[int] = mapped_column()
    session_id: Mapped[Optional[int]] = mapped_column(BigInteger, default=None)
    content: Mapped[str] = mapped_column(NVARCHAR(None))
    embedding: Mapped[Optional[bytes]] = mapped_column(default=None)
    content_tokens: Mapped[Optional[int]] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    usage_count: Mapped[int] = mapped_column(default=0)
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
