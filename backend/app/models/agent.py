"""智能体定义与版本 ORM 模型（2 张表，5.2 节）：agent / agent_version。

目录归属以 app_entry 为准，agent.category_code 仅为冗余主分类码。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class Agent(Base):
    """智能体定义。status: draft/published/offline；model=None 走全局默认模型。"""

    __tablename__ = "agent"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    code: Mapped[str] = mapped_column(NVARCHAR(64))
    name: Mapped[str] = mapped_column(NVARCHAR(100))
    category_code: Mapped[Optional[str]] = mapped_column(NVARCHAR(50), default=None)
    model: Mapped[Optional[str]] = mapped_column(NVARCHAR(100), default=None)
    system_prompt: Mapped[str] = mapped_column(NVARCHAR(None))           # NVARCHAR(MAX)
    welcome_prompt: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    guardrails_json: Mapped[Optional[str]] = mapped_column(NVARCHAR(None), default=None)
    datasource_id: Mapped[Optional[int]] = mapped_column(default=None)    # 预留：迭代 3
    # 迭代 10（009 §5.12，D10-20）：指定模型通道 code；NULL=平台默认通道（is_default=1）
    channel_code: Mapped[Optional[str]] = mapped_column(NVARCHAR(50), default=None)
    # 迭代 12（019 DDL）：save_report 报告产物工具授权开关（智能体维度单点闸，与
    # web_search 三闸解耦）；默认 1=开启，运行期能力配置（同 channel_code 口径）
    report_enabled: Mapped[bool] = mapped_column(default=True)
    # 2026-09-10（023 DDL）：save_kb_doc 知识库写入工具授权开关（智能体维度单点闸）；
    # 默认 0=关闭（写敏感操作，存量为零漂移），管理面按智能体开启
    kb_write_enabled: Mapped[bool] = mapped_column(default=False)
    # 2026-09-11（024 DDL）：save_user_pref / save_memory 对话写侧工具授权开关
    # （智能体维度单点闸，同 kb_write_enabled 口径）；默认 0=关闭（写敏感操作，
    # 存量为零漂移），管理面按智能体开启
    user_pref_enabled: Mapped[bool] = mapped_column(default=False)
    memory_enabled: Mapped[bool] = mapped_column(default=False)
    # 2026-09-18（031 DDL）：save_skill 对话生成技能包工具授权开关（智能体维度单点闸，
    # 同 kb_write_enabled 口径）；默认 0=关闭（技能包落盘 skills/ 为写敏感操作），
    # 管理面按智能体开启
    skill_write_enabled: Mapped[bool] = mapped_column(default=False)
    # 2026-09-20（036 DDL）：save_alert 对话生成业务预警工具授权开关（智能体维度
    # 单点闸，同 kb_write_enabled 口径）；默认 0=关闭（业务单据落库为写敏感操作），
    # 管理面按智能体开启
    alert_write_enabled: Mapped[bool] = mapped_column(default=False)
    # 2.1.76（060）：save_task 对话注册定时任务授权开关（默认关；第二闸=task:manage）
    task_write_enabled: Mapped[bool] = mapped_column(default=False)
    # 2026-10-02（043 DDL）：save_data_api / save_mcp_connection 对话生成授权开关
    # （智能体维度单点闸，同 skill_write_enabled 口径）；默认 0=关闭，
    # 管理面按智能体开启
    api_write_enabled: Mapped[bool] = mapped_column(default=False)
    mcp_write_enabled: Mapped[bool] = mapped_column(default=False)
    # 2026-10-17（048 DDL）：install_skill 对话安装技能包授权开关（智能体维度单点闸，
    # 同 skill_write_enabled 口径）；默认 0=关闭（安装=审核背书+启用切正式盘+授权三重
    # 写敏感操作；执行侧第二闸=用户 skill:manage 权限点），管理面按智能体开启
    skill_install_enabled: Mapped[bool] = mapped_column(default=False)
    status: Mapped[str] = mapped_column(NVARCHAR(20), default="draft")
    version: Mapped[int] = mapped_column(default=1)
    created_by: Mapped[Optional[int]] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)


class AgentVersion(Base):
    """智能体版本快照（上架/变更即快照，回滚=指向历史版本）。"""

    __tablename__ = "agent_version"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    agent_id: Mapped[int] = mapped_column()
    version: Mapped[int] = mapped_column()
    definition_json: Mapped[str] = mapped_column(NVARCHAR(None))          # NVARCHAR(MAX)
    change_note: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    created_by: Mapped[Optional[int]] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
