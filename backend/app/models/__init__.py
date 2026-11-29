"""ORM 模型汇总导入（发布台版：仅保留域；供元数据校验与关系注册）。

保留：agent(2) / artifact(1) / audit(1) / catalog(AppCategory·AppEntry·AppMenu，
QuickAction·UserCategory 随授权退场) / chat(ChatMemory，DSH 记忆库) /
command(CommandPolicyRule，guard 闸) / config(1) / datasource(3) / i18n(1) /
kb(3，agent_kb_binding 随绑定退场) / org(sys_dept 三级树) / template(1) /
webapp(2，agent_webapp_binding 随绑定退场)。
"""
from app.models.agent import Agent, AgentVersion
from app.models.artifact import Artifact
from app.models.audit import AuditLog
from app.models.catalog import AppCategory, AppEntry, AppMenu
from app.models.chat import ChatMemory
from app.models.command import CommandPolicyRule
from app.models.config import SysConfig
from app.models.datasource import Datasource, DatasourceGrant, DatasourceView
from app.models.i18n import SysI18n
from app.models.kb import KbBase, KbChunk, KbDoc
from app.models.org import SysDept
from app.models.template import SqlTemplate
from app.models.webapp import WebApp

__all__ = [
    "Agent",
    "AgentVersion",
    "AppCategory",
    "AppEntry",
    "AppMenu",
    "Artifact",
    "AuditLog",
    "ChatMemory",
    "CommandPolicyRule",
    "Datasource",
    "DatasourceGrant",
    "DatasourceView",
    "KbBase",
    "KbChunk",
    "KbDoc",
    "SqlTemplate",
    "SysConfig",
    "SysDept",
    "SysI18n",
    "WebApp",
]
