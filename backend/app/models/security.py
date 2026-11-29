"""安全策略 ORM 模型（1 张表，迭代 5 / 005 DDL §5.1）：security_policy。

口径（D5-1/D5-4，PRD D4）：
- 列式单行表：主键 tenant_id 天然保证单行，应用层只读写 tenant_id=1 一行；
  不建通用 config 键值表
- 默认值与 settings 旧硬编码完全一致（5 次/600s/8 位+大小写+数字，R1 缓释核心，
  默认行为零漂移）；运行期一律读表（经 security_service TTL 读穿缓存，T02），
  settings 常量仅为种子默认值来源与行缺失兜底
- pwd_history_count 预留不启用（启用需 pwd_history 新表，业务期）
- purge_last_run_at 为启动懒自动时间锚（D5-9），仅执行（dry_run=false）成功后回写
- MSSQL BIT 列比较一律 `== True`（pwd_require_*，迭代 1 踩坑顺延）
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, ForeignKey
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class SecurityPolicy(Base):
    """安全策略单行（tenant_id=1）。CHECK 域约束见 005 DDL（schemas 校验同域）。"""

    __tablename__ = "security_policy"

    tenant_id: Mapped[int] = mapped_column(primary_key=True)
    pwd_min_length: Mapped[int] = mapped_column(default=8)
    pwd_require_upper: Mapped[bool] = mapped_column(Boolean, default=True)
    pwd_require_lower: Mapped[bool] = mapped_column(Boolean, default=True)
    pwd_require_digit: Mapped[bool] = mapped_column(Boolean, default=True)
    # 预留不启用（PRD D4：启用需 pwd_history 新表，业务期）
    pwd_history_count: Mapped[int] = mapped_column(default=0)
    pwd_expire_days: Mapped[int] = mapped_column(default=0)  # 0=永不过期
    login_fail_threshold: Mapped[int] = mapped_column(default=5)
    login_lock_seconds: Mapped[int] = mapped_column(default=600)
    session_retention_days: Mapped[int] = mapped_column(default=30)
    # 懒自动时间锚（D5-9）：仅清理执行成功后回写，dry-run/失败不回写
    purge_last_run_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    updated_by: Mapped[Optional[int]] = mapped_column(ForeignKey("sys_user.id"), default=None)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
