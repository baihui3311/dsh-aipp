"""智能体管理 schema（迭代 6 / 契约 §7.2）：AgentCreateIn / AgentUpdateIn / AgentOut / AgentVersionOut。

- code 规则 `^[a-z0-9][a-z0-9-]{1,63}$`（创建后锁定；PUT 传异值 → 40001）
- guardrails_json 入参为 JSON 文本（服务层 ISJSON 等价校验，非法 40001）
- system_prompt 不含标记段时由服务层自动注入 DS_TOOLS/NO_DS_PERM 模板段（R6-02，004 同文）
- 版本快照=内容字段全量序列化（definition_json 不含 status，共享约定 46）
- skill_ids 绑定技能（技能管理面）：create 传列表即绑定；update None=不调整、[] =清空；
  服务层存在性校验（40001）；运行期能力配置（同 channel_code 口径）不入版本快照
- webapp_ids 绑定网页小程序（对称 skill_ids，012 DDL）：同 update 语义；发布网页时
  自动绑定来源智能体（弱血缘补充，用户可改绑/解绑）
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

# 智能体 code 规则（契约 §7.2；40901 重复、40001 非法）
AGENT_CODE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")

# 预绑定技能数上限（防误传大列表；运行期 resolve_skill_set 无上限约束）
MAX_SKILL_BINDINGS = 20

# 绑定网页小程序数上限（候选列表管理页分页同量级）
MAX_WEBAPP_BINDINGS = 50


class AgentCreateIn(BaseModel):
    """新建智能体请求（POST /agents；创建即 status='draft'、version=1 + v1 快照）。"""

    code: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=1, max_length=100)
    category_code: Optional[str] = Field(default=None, max_length=50)
    model: Optional[str] = Field(default=None, max_length=100)     # NULL=全局默认模型
    system_prompt: str = Field(min_length=1)
    welcome_prompt: Optional[str] = Field(default=None, max_length=500)
    guardrails_json: Optional[str] = Field(default=None)
    change_note: Optional[str] = Field(default=None, max_length=500)
    skill_ids: Optional[List[int]] = Field(default=None, max_length=MAX_SKILL_BINDINGS)
    webapp_ids: Optional[List[int]] = Field(default=None, max_length=MAX_WEBAPP_BINDINGS)
    # 2.1.68：能力授权开关创建态可配（此前创建态禁用、恒落模型默认；None=取默认）
    report_enabled: Optional[bool] = Field(default=None)
    kb_write_enabled: Optional[bool] = Field(default=None)
    user_pref_enabled: Optional[bool] = Field(default=None)
    memory_enabled: Optional[bool] = Field(default=None)
    skill_write_enabled: Optional[bool] = Field(default=None)
    skill_install_enabled: Optional[bool] = Field(default=None)
    alert_write_enabled: Optional[bool] = Field(default=None)
    task_write_enabled: Optional[bool] = Field(default=None)
    api_write_enabled: Optional[bool] = Field(default=None)
    mcp_write_enabled: Optional[bool] = Field(default=None)

    @field_validator("code")
    @classmethod
    def _code_format(cls, value: str) -> str:
        if not AGENT_CODE_PATTERN.match(value):
            raise ValueError("code 仅允许小写字母/数字/连字符，且以字母或数字开头")
        return value


class AgentUpdateIn(BaseModel):
    """修改智能体请求（PUT /agents/{id}；可编辑字段=除 code 外全部）。

    code 出现在 body 且与现值不同 → 服务层 40001「code 创建后不可修改」；
    与现值相同视为无操作字段（幂等全量表单提交容忍）。内容字段任何实际变更 →
    version+1 并写新快照（共享约定 46）。skill_ids：None/缺省=不调整绑定、
    传列表=全量替换（[] =清空）；服务层存在性校验（40001）。
    webapp_ids 同语义（对称 skill_ids，绑定网页小程序）。
    """

    code: Optional[str] = Field(default=None, max_length=64)
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    category_code: Optional[str] = Field(default=None, max_length=50)
    model: Optional[str] = Field(default=None, max_length=100)
    channel_code: Optional[str] = Field(default=None, max_length=50)  # 显式 null=回退平台默认（T09）
    # 迭代 12：save_report 报告产物工具授权开关（智能体维度；运行期能力配置，不升版本）
    report_enabled: Optional[bool] = Field(default=None)
    # 2026-09-10：save_kb_doc 知识库写入工具授权开关（智能体维度；同上口径）
    kb_write_enabled: Optional[bool] = Field(default=None)
    # 2026-09-11（024）：save_user_pref 用户偏好写入 / save_memory 对话记忆授权开关
    # （智能体维度；同上口径，默认关闭）
    user_pref_enabled: Optional[bool] = Field(default=None)
    memory_enabled: Optional[bool] = Field(default=None)
    # 2026-09-18（031）：save_skill 技能生成授权开关（智能体维度；同上口径，默认关闭）
    skill_write_enabled: Optional[bool] = Field(default=None)
    # 2026-09-20（036）：save_alert 业务预警生成授权开关（智能体维度；同上口径，默认关闭）
    alert_write_enabled: Optional[bool] = Field(default=None)
    task_write_enabled: Optional[bool] = Field(default=None)
    # 2026-10-02（043）：save_data_api / save_mcp_connection 对话生成授权开关（默认关闭）
    api_write_enabled: Optional[bool] = Field(default=None)
    mcp_write_enabled: Optional[bool] = Field(default=None)
    # 2026-10-17（048）：install_skill 对话安装技能包授权开关（智能体维度；同口径默认关闭）
    skill_install_enabled: Optional[bool] = Field(default=None)
    system_prompt: Optional[str] = Field(default=None, min_length=1)
    welcome_prompt: Optional[str] = Field(default=None, max_length=500)
    guardrails_json: Optional[str] = Field(default=None)
    change_note: Optional[str] = Field(default=None, max_length=500)
    skill_ids: Optional[List[int]] = Field(default=None, max_length=MAX_SKILL_BINDINGS)
    webapp_ids: Optional[List[int]] = Field(default=None, max_length=MAX_WEBAPP_BINDINGS)


class AgentSkillRef(BaseModel):
    """已绑定技能引用（AgentOut.skills 元素）。"""

    id: int
    code: str
    name: str


class AgentWebAppRef(BaseModel):
    """已绑定网页小程序引用（AgentOut.webapps 元素，不含 html）。"""

    id: int
    title: str


class AgentOut(BaseModel):
    """智能体列表/详情元素（契约 §7.2；entry_count=关联 app_entry 数）。

    时间字段：库内 DATETIME2(3) UTC naive，输出 ISO 8601 带 Z（服务层 iso_z 转换）。
    """

    id: int
    code: str
    name: str
    category_code: Optional[str]
    model: Optional[str]
    channel_code: Optional[str] = None  # T09：NULL=平台默认通道
    report_enabled: bool = True  # 迭代 12：save_report 授权开关（智能体维度）
    kb_write_enabled: bool = False  # 2026-09-10：save_kb_doc 授权开关（智能体维度，默认关）
    user_pref_enabled: bool = False  # 2026-09-11（024）：save_user_pref 授权开关（默认关）
    memory_enabled: bool = False  # 2026-09-11（024）：save_memory 对话记忆授权开关（默认关）
    skill_write_enabled: bool = False  # 2026-09-18（031）：save_skill 技能生成授权开关（默认关）
    alert_write_enabled: bool = False  # 2026-09-20（036）：save_alert 业务预警生成授权开关（默认关）
    task_write_enabled: bool = False  # 2.1.76（060）：save_task 对话注册定时任务授权开关（默认关）
    api_write_enabled: bool = False  # 2026-10-02（043）：save_data_api 数据 API 生成授权开关（默认关）
    mcp_write_enabled: bool = False  # 2026-10-02（043）：save_mcp_connection 连接生成授权开关（默认关）
    skill_install_enabled: bool = False  # 2026-10-17（048）：install_skill 对话安装技能包授权开关（默认关）
    status: str
    version: int
    updated_at: Optional[str]
    entry_count: int = 0
    skills: List[AgentSkillRef] = []  # 预绑定技能（运行期并入技能集，D10-21②）
    webapps: List[AgentWebAppRef] = []  # 绑定网页小程序（发布自动绑来源 + 管理面可改）


class AgentVersionOut(BaseModel):
    """智能体版本快照元素（GET /agents/{id}/versions，倒序）。"""

    version: int
    change_note: Optional[str]
    created_by: Optional[int]
    created_at: Optional[str]
    definition_json: str


# ---------------------------------------------------------------------------
# 智能体定义包（manifest v1，ADK 对照 #129：声明式装配）
# ---------------------------------------------------------------------------

# manifest 类型标识（kind 不符 → 40001，不是 M10 智能体定义包）
MANIFEST_KIND = "m10.agent"
MANIFEST_VERSION = 1


class AgentManifestAgent(BaseModel):
    """定义包 agent 段（内容字段 + guardrails 对象 + skill_codes 引用）。

    extra="forbid"（ADK config_agent_utils blocked-keys 精神：未知字段一律拒绝，
    fail-closed——定义包是跨环境便携产物，拼写错误的键宁可 40001 也不静默丢弃）。
    """

    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=1, max_length=100)
    category_code: Optional[str] = Field(default=None, max_length=50)
    model: Optional[str] = Field(default=None, max_length=100)
    system_prompt: str = Field(min_length=1)
    welcome_prompt: Optional[str] = Field(default=None, max_length=500)
    guardrails: Optional[Dict[str, Any]] = None  # 对象|null（比库内 ISJSON 更严：标量/数组拒绝）
    skill_codes: List[str] = Field(default_factory=list, max_length=MAX_SKILL_BINDINGS)

    @field_validator("code")
    @classmethod
    def _code_format(cls, value: str) -> str:
        if not AGENT_CODE_PATTERN.match(value):
            raise ValueError("code 仅允许小写字母/数字/连字符，且以字母或数字开头")
        return value

    @field_validator("skill_codes")
    @classmethod
    def _skill_codes_format(cls, value: List[str]) -> List[str]:
        for item in value:
            if not isinstance(item, str) or not item.strip() or len(item) > 100:
                raise ValueError("skill_codes 须为非空字符串（每项 ≤100 字符）")
        return value


class AgentManifestIn(BaseModel):
    """定义包导入请求体（POST /agents/import）。

    exported_at 为导出侧信息性字段（导入不消费，仅为导出文件可原样回导）。
    """

    model_config = ConfigDict(extra="forbid")

    kind: str
    manifest_version: int
    exported_at: Optional[str] = None
    agent: AgentManifestAgent

    @field_validator("kind")
    @classmethod
    def _kind(cls, value: str) -> str:
        if value != MANIFEST_KIND:
            raise ValueError(f"不是 M10 智能体定义包（kind 须为 {MANIFEST_KIND!r}）")
        return value

    @field_validator("manifest_version")
    @classmethod
    def _version(cls, value: int) -> int:
        if value != MANIFEST_VERSION:
            raise ValueError(f"定义包版本不支持（manifest_version 须为 {MANIFEST_VERSION}）")
        return value
