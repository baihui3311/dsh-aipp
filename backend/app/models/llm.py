"""LLM 调用计量日志 ORM 模型（1 张表，迭代 2 / 002 DDL §5.1）：llm_call_log。

口径（共享约定 9/10，D2-4/D2-5）：
- 每次 provider 尝试一行：重试/回退单独成行，retry_of 链式指向上一次失败记录 id
- 红线：本表不存 prompt/响应原文、不存 API key、不存堆栈；错误细节仅 error_type 枚举
- usage 缺失走字符估算时 estimated=True（迭代 4 用量页据此区分口径）
- MSSQL BIT 列比较一律 `== True`（estimated，迭代 1 踩坑顺延）
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, Boolean, NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class LlmCallLog(Base):
    """LLM 调用计量日志。

    status: ok / error；
    error_type（脱敏枚举）: timeout / rate_limited / auth_failed / bad_request / server / unknown。
    """

    __tablename__ = "llm_call_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    user_id: Mapped[int] = mapped_column()  # 发起用户（FK → sys_user.id）
    # 所属会话（首轮创建后回填）
    session_id: Mapped[Optional[int]] = mapped_column(BigInteger, default=None)
    # 关联 assistant 消息（done 后回填；失败调用为 NULL）
    message_id: Mapped[Optional[int]] = mapped_column(BigInteger, default=None)
    provider: Mapped[str] = mapped_column(NVARCHAR(50), default="deepseek")
    model: Mapped[str] = mapped_column(NVARCHAR(100))  # 实际调用模型（flash/pro，回退留痕）
    # 迭代 10（009 §5.12，D10-20）：调用走通的通道 code（用量按通道拆分维度；存量 NULL=迁移前调用）
    channel_code: Mapped[Optional[str]] = mapped_column(NVARCHAR(50), default=None)
    attempt: Mapped[int] = mapped_column(default=1)  # 本次对话内第几次尝试（1/2/3）
    # 迭代 4（004 §5.3，D4-13）：工具循环轮次（1..max_rounds+1；既有行 DEFAULT 1 语义恰为单轮）
    round_no: Mapped[int] = mapped_column(default=1)
    # 重试链：指向上一次失败记录 id（首尝试 NULL）
    retry_of: Mapped[Optional[int]] = mapped_column(BigInteger, default=None)
    tokens_in: Mapped[Optional[int]] = mapped_column(default=None)
    tokens_out: Mapped[Optional[int]] = mapped_column(default=None)
    # True=usage 缺失走字符估算（D2-5）
    estimated: Mapped[bool] = mapped_column(Boolean, default=False)
    # 请求发出→流结束（或出错）毫秒
    latency_ms: Mapped[Optional[int]] = mapped_column(default=None)
    status: Mapped[str] = mapped_column(NVARCHAR(20))
    error_type: Mapped[Optional[str]] = mapped_column(NVARCHAR(50), default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
