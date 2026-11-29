"""专家中心 ORM 模型（迭代 10 / 009 DDL §5.10，2 张表）：expert / expert_skill。

表结构对应 scripts/ddl/009_iter10_ddl.sql，ORM 不建表。

口径（D10-22）：专家=会话级装配层（人设层 system_prompt 在前，业务约束层在后叠加）；
model_name=NULL 走通道解析（D10-20 顺序 expert.model_name > agent.model > channel.model_name）；
kb_base_id 单库绑定（PRD §4-T10 口径；V1.6 expert_kb 多对多表本期不建，事实校正记录②）。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import ForeignKey, NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class Expert(Base):
    """专家定义。status: active/disabled；persona_json=SOUL 卡（角色/语气/边界，ISJSON 约束）。"""

    __tablename__ = "expert"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    code: Mapped[str] = mapped_column(NVARCHAR(50))             # UQ(tenant_id, code)
    name: Mapped[str] = mapped_column(NVARCHAR(100))
    persona_json: Mapped[str] = mapped_column(NVARCHAR(None))
    system_prompt: Mapped[str] = mapped_column(NVARCHAR(None))
    model_name: Mapped[Optional[str]] = mapped_column(NVARCHAR(100), default=None)
    model_params_json: Mapped[Optional[str]] = mapped_column(NVARCHAR(None), default=None)
    kb_base_id: Mapped[Optional[int]] = mapped_column(ForeignKey("kb_base.id"), default=None)
    status: Mapped[str] = mapped_column(NVARCHAR(20), default="active")
    created_by: Mapped[Optional[int]] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)


class ExpertSkill(Base):
    """专家-技能关联（复合主键；专家绑定技能=等价预绑定技能并入 D10-21 技能集）。"""

    __tablename__ = "expert_skill"

    expert_id: Mapped[int] = mapped_column(ForeignKey("expert.id"), primary_key=True)
    skill_id: Mapped[int] = mapped_column(ForeignKey("skill.id"), primary_key=True)
