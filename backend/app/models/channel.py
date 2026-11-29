"""模型通道 ORM 模型（迭代 10 / 009 DDL §5.12，1 张表）：model_channel。

表结构对应 scripts/ddl/009_iter10_ddl.sql，ORM 不建表。

红线（D10-20/约定 62/N11）：
- key_encrypted=DPAPI CurrentUser 信封，接口零回显（仅 has_key 布尔）；
- is_default 唯一性=服务层约束（set_default 事务内清旧置新），DDL 不加复杂约束；
- 指定通道不可用不静默换路（记告警 + 50301）；
- MSSQL BIT 列比较一律 `== True`（is_default，迭代 1 踩坑顺延）。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class ModelChannel(Base):
    """模型通道。status: active/disabled/error；is_default=1 全库唯一行（服务层约束）。"""

    __tablename__ = "model_channel"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    code: Mapped[str] = mapped_column(NVARCHAR(50))             # UQ(tenant_id, code)
    name: Mapped[str] = mapped_column(NVARCHAR(100))
    provider: Mapped[str] = mapped_column(NVARCHAR(50))         # deepseek/openai-compatible/…
    base_url: Mapped[str] = mapped_column(NVARCHAR(300))
    model_name: Mapped[str] = mapped_column(NVARCHAR(100))
    key_encrypted: Mapped[str] = mapped_column(NVARCHAR(None))  # base64(DPAPI(api_key))，红线字段
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)  # 比较用 == True
    status: Mapped[str] = mapped_column(NVARCHAR(20), default="active")
    # R-codex-fix B-2（016 DDL）：流式/重试显式参数，全 NULLABLE，NULL=平台口径
    stream_idle_timeout_ms: Mapped[Optional[int]] = mapped_column(default=None)   # 流式读空闲超时；NULL=网关回退 settings.llm_read_timeout_seconds
    request_max_retries: Mapped[Optional[int]] = mapped_column(default=None)      # 同模型重试次数档位 0..4；NULL=1（现行 [主,主,回退] 链）
    last_test_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    last_error: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
