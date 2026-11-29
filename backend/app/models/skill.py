"""技能包 ORM 模型（迭代 10 / 009 DDL §5.2/§5.3，2 张表）：skill / agent_skill_binding。

表结构对应 scripts/ddl/009_iter10_ddl.sql，ORM 不建表。

红线（规则 65 / N6 / D10-21）：
- scripts 本期只登记不执行（has_scripts 仅标记）；
- 使用点即授权：skill:{code}:use（type='skill'）=@候选可见性+装配闸双效；
- MSSQL BIT 列比较一律 `== True`（has_scripts，迭代 1 踩坑顺延）。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, ForeignKey, NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class Skill(Base):
    """技能包登记。source: upload/dialog/market(P2)；review_status: pending/approved/rejected；
    status: enabled/disabled（enable 前置 review_status='approved'）。"""

    __tablename__ = "skill"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    code: Mapped[str] = mapped_column(NVARCHAR(50))             # UQ(tenant_id, code, version)
    name: Mapped[str] = mapped_column(NVARCHAR(100))
    version: Mapped[str] = mapped_column(NVARCHAR(20), default="1.0.0")
    description: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    triggers_json: Mapped[Optional[str]] = mapped_column(NVARCHAR(None), default=None)
    source: Mapped[str] = mapped_column(NVARCHAR(20))
    install_path: Mapped[str] = mapped_column(NVARCHAR(300))    # skills/{code}/ 相对仓库根
    has_scripts: Mapped[bool] = mapped_column(Boolean, default=False)  # 比较用 == True
    scan_report_json: Mapped[Optional[str]] = mapped_column(NVARCHAR(None), default=None)
    review_status: Mapped[str] = mapped_column(NVARCHAR(20), default="pending")
    reviewed_by: Mapped[Optional[int]] = mapped_column(default=None)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    status: Mapped[str] = mapped_column(NVARCHAR(20), default="disabled")
    created_by: Mapped[Optional[int]] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)


class AgentSkillBinding(Base):
    """智能体预绑定技能（UQ(agent_id, skill_id)；对话轮并入 @唤起技能集，D10-21②）。"""

    __tablename__ = "agent_skill_binding"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    agent_id: Mapped[int] = mapped_column(ForeignKey("agent.id"))
    skill_id: Mapped[int] = mapped_column(ForeignKey("skill.id"))
    created_by: Mapped[Optional[int]] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
