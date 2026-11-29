"""安全策略 schema（迭代 5 / 契约 7.4）：PolicyOut / PolicyIn。

口径（D5-1/D5-12 同构）：
- PUT /security/policy 为全字段替换：PolicyIn 全部必填，范围校验与 005 DDL CHECK 同域
  （越界 → 40001 行内明细）；purge_last_run_at / updated_by / updated_at 不接受写入
  （extra='forbid' → pydantic extra_forbidden → 既有 validation_error_handler 统一 40001）
- 时间输出 ISO 8601 带 Z（共享约定 2，service 层经 iso_z 转换为 str，同 UserOut 先例）
"""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class PolicyIn(BaseModel):
    """安全策略全字段替换请求（范围校验=005 DDL CHECK 同域）。"""

    model_config = ConfigDict(extra="forbid")

    pwd_min_length: int = Field(ge=8, le=64)
    pwd_require_upper: bool
    pwd_require_lower: bool
    pwd_require_digit: bool
    pwd_history_count: int = Field(ge=0, le=24)   # 预留不启用（PRD D4）
    pwd_expire_days: int = Field(ge=0, le=365)    # 0=永不过期
    login_fail_threshold: int = Field(ge=3, le=10)
    login_lock_seconds: int = Field(ge=60, le=3600)
    session_retention_days: int = Field(ge=7, le=365)


class PolicyOut(BaseModel):
    """安全策略对象（契约 7.4 GET/PUT 响应 data；时间字段为 ISO 8601 带 Z 字符串）。"""

    pwd_min_length: int
    pwd_require_upper: bool
    pwd_require_lower: bool
    pwd_require_digit: bool
    pwd_history_count: int
    pwd_expire_days: int
    login_fail_threshold: int
    login_lock_seconds: int
    session_retention_days: int
    purge_last_run_at: Optional[str]
    updated_at: Optional[str]
    updated_by: Optional[int]


class PurgeIn(BaseModel):
    """会话清理请求（契约 7.4 POST /sessions/purge；dry_run 缺省 true，安全默认）。"""

    model_config = ConfigDict(extra="forbid")

    dry_run: bool = True
