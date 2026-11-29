"""ORM 模型汇总导入（供元数据校验与关系注册）。

T02 已建：rbac（5 表）、audit（1 表）。
T03 已建：agent（2 表）、catalog（4 表）、chat（2 表，本期无接口）。
迭代 2 / T01：llm（1 表，llm_call_log）；chat_message 扩列 truncated/model。
迭代 3 / T01：datasource（2 表，datasource / datasource_view）。
迭代 4 / T01：artifact（1 表）+ template（1 表，sql_template）；
llm_call_log 扩列 round_no；datasource_view 扩列 sensitive_json。
迭代 5 / T01：security（1 表，security_policy 单行）；sys_user 扩列 pwd_changed_at。
迭代 6 / T01：task（2 表，job_task / task_run）；app_entry 应用化扩列 5 列；
chat_session 扩列 source。apscheduler_jobs 不建 ORM（JobStore 自管，共享约定 41）。
迭代 7 / T02：kb（4 表，kb_base / kb_doc / kb_chunk / agent_kb_binding）；
chat_message 扩列 meta_json（D7-19）。
迭代 10 / T02：org（1 表，sys_dept）、skill（2 表，skill / agent_skill_binding）、
command（2 表，write_command / demo_write_target）、config（1 表，sys_config）、
mcp（1 表，mcp_server）、apikey（1 表，api_key）、plugin（1 表，plugin）、
expert（2 表，expert / expert_skill）、scope（1 表，user_data_scope）、
channel（1 表，model_channel）共 13 新模型（009 DDL 同源派生，D10-25②）；
datasource_view 扩列 scope_column_json（D10-15）；agent / llm_call_log 扩列
channel_code（D10-20）；chat_session 扩列 expert_id（D10-22）。
迭代 11：webapp（1 表，webapp）；agent_webapp_binding（012 DDL，智能体绑定网页小程序）。
迭代 13：api_mgmt（3 表，api_connector / api_endpoint / api_endpoint_grant，020 DDL）；
datasource_grant（021 DDL，用户-数据源授权）。
迭代 14：chat_memory（024 DDL，对话记忆）；user_profile（024 DDL，用户级偏好状态）。
"""
from app.models.agent import Agent, AgentVersion
from app.models.api_mgmt import ApiConnector, ApiEndpoint, ApiEndpointGrant
from app.models.apikey import ApiKey
from app.models.artifact import Artifact
from app.models.audit import AuditLog
from app.models.biz_alert import BizAlert, BizAlertItem
from app.models.catalog import AppCategory, AppEntry, AppMenu, AppQuickAction
from app.models.channel import ModelChannel
from app.models.chat import ChatMemory, ChatMessage, ChatSession
from app.models.command import DemoWriteTarget, WriteCommand
from app.models.config import SysConfig
from app.models.data_api import DataApi, DataApiGrant
from app.models.datasource import Datasource, DatasourceGrant, DatasourceView
from app.models.expert import Expert, ExpertSkill
from app.models.kb import AgentKbBinding, KbBase, KbChunk, KbDoc
from app.models.llm import LlmCallLog
from app.models.mcp import McpServer
from app.models.mcp_conn import McpConnection
from app.models.org import SysDept
from app.models.plugin import Plugin
from app.models.rbac import SysPermission, SysRole, SysRolePermission, SysUser, SysUserRole
from app.models.runtime import ChatBatchResume, ChatInflightShadow, SysEffect
from app.models.scope import UserDataScope
from app.models.security import SecurityPolicy
from app.models.skill import AgentSkillBinding, Skill
from app.models.sync import SyncDatapermScheme, SyncScheme
from app.models.task import JobTask, TaskRun
from app.models.template import SqlTemplate
from app.models.user_profile import UserProfile
from app.models.webapp import AgentWebAppBinding, WebApp
from app.models.workitem import AdmissionLog, AdmissionRule, WorkItem

__all__ = [
    "Agent",
    "AdmissionLog",
    "AdmissionRule",
    "AgentKbBinding",
    "AgentSkillBinding",
    "AgentVersion",
    "AgentWebAppBinding",
    "ApiConnector",
    "ApiEndpoint",
    "ApiEndpointGrant",
    "ApiKey",
    "AppCategory",
    "AppEntry",
    "AppMenu",
    "AppQuickAction",
    "Artifact",
    "AuditLog",
    "BizAlert",
    "BizAlertItem",
    "ChatMemory",
    "ChatMessage",
    "ChatSession",
    "ChatBatchResume",
    "ChatInflightShadow",
    "DataApi",
    "DataApiGrant",
    "Datasource",
    "DatasourceGrant",
    "DatasourceView",
    "DemoWriteTarget",
    "Expert",
    "ExpertSkill",
    "JobTask",
    "KbBase",
    "KbChunk",
    "KbDoc",
    "LlmCallLog",
    "McpConnection",
    "McpServer",
    "ModelChannel",
    "Plugin",
    "SecurityPolicy",
    "Skill",
    "SqlTemplate",
    "SysConfig",
    "SysDept",
    "SysEffect",
    "SysPermission",
    "SysRole",
    "SysRolePermission",
    "SysUser",
    "SysUserRole",
    "TaskRun",
    "UserDataScope",
    "UserProfile",
    "WebApp",
    "WorkItem",
    "WriteCommand",
]
