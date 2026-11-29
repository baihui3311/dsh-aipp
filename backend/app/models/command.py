"""受控写命令 ORM 模型（迭代 10 / 009 DDL §5.4/§5.5，2 张表；
017 DDL codex 对照 C-3 增 command_policy_rule，共 3 张表）：
write_command / demo_write_target / command_policy_rule。

表结构对应 scripts/ddl/009_iter10_ddl.sql、scripts/ddl/017_command_policy_ddl.sql，
ORM 不建表。

红线（D10-17/D10-24）：
- draft_json 内 confirm_token 服务端持有，列表/详情接口剥离后返回，零回显；
- 幂等双保险：idempotency_key UNIQUE + 状态机 CAS（draft/confirmed → 终态）；
- 执行器白名单注册制：scene_code 仅放行代码注册表（本期唯一 demo.report_write）。
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import BigInteger, ForeignKey, NVARCHAR, Numeric
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class WriteCommand(Base):
    """受控写命令两段式状态机：draft → confirmed → executed/failed；或 cancelled（含超时）。"""

    __tablename__ = "write_command"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    command_id: Mapped[str] = mapped_column(NVARCHAR(64))       # UQ，对外标识
    scene_code: Mapped[str] = mapped_column(NVARCHAR(50))       # 白名单场景（D10-24）
    agent_code: Mapped[Optional[str]] = mapped_column(NVARCHAR(50), default=None)
    # D10-13a 勘误：chat_session.id 实为 BIGINT（T01 spike 实证）
    session_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("chat_session.id"), default=None
    )
    draft_json: Mapped[str] = mapped_column(NVARCHAR(None))     # 含 confirm_token 与影响预览
    status: Mapped[str] = mapped_column(NVARCHAR(20), default="draft")
    idempotency_key: Mapped[str] = mapped_column(NVARCHAR(64))  # UQ，防重放
    created_by: Mapped[int] = mapped_column()
    confirm_by: Mapped[Optional[int]] = mapped_column(default=None)
    confirm_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    executed_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    result_json: Mapped[Optional[str]] = mapped_column(NVARCHAR(None), default=None)
    expire_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)


class DemoWriteTarget(Base):
    """沙箱演示写目标（demo.report_write 场景执行对象；平台库内沙箱，无权限面）。"""

    __tablename__ = "demo_write_target"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    work_order_no: Mapped[str] = mapped_column(NVARCHAR(50))
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    remark: Mapped[Optional[str]] = mapped_column(NVARCHAR(200), default=None)
    created_by: Mapped[Optional[int]] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)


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
        BigInteger, ForeignKey("chat_session.id"), default=None
    )
    scene_code: Mapped[str] = mapped_column(NVARCHAR(50))
    action: Mapped[str] = mapped_column(NVARCHAR(50))           # '*' 通配
    table_name: Mapped[str] = mapped_column(NVARCHAR(128))      # '*' 通配
    decision: Mapped[str] = mapped_column(NVARCHAR(10))         # allow / prompt / forbidden
    source: Mapped[str] = mapped_column(NVARCHAR(10))           # seed / approved / manual
    created_by: Mapped[Optional[int]] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
