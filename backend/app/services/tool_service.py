"""工具服务（迭代 4 / T02，D4-3/D4-5/D4-6/D4-12/D4-16，共享约定 22/23/25/29）。

职责：
- build_tools：按权限动态组装 4 工具 JSON Schema（D4-3①：无 datasource:read → None
  不下发，模型根本没机会产生 tool_call；run_template description 内嵌 active 模板
  清单 Top 20 + 总数注明，R6）
- build_system_prompt：system prompt 标记段运行时裁剪（D4-3②：DS_TOOLS/NO_DS_PERM
  保留其一剔除另一；无标记段的智能体原样透传，向前兼容）
- describe_call：LLM tool_call 二次校验（不信 LLM 传参，§7.2：arguments JSON 解析
  失败 → 40001；StrictInt 语义/必填/范围；未知工具名 → 40001）+ tool_start 事件
  所需的 display / 脱敏 args 摘要（值 ≤50 字符，不含行内容/SQL/连接信息）
- execute：执行编排——权限二次复核（D4-3③ 无点 → 结构化 40301 回填）→ 分发
  （list_views/get_view_schema 纯读应用库不计 ds 桶，D4-16；query_view 走
  preview_executor 公共核心 + rl:ds 应用层计数，D4-5）→ 结果双轨（D4-6：完整数据
  自动转 artifact、LLM 只拿 ≤4000 字符摘要）→ 注入过滤（D4-12）→ tool.invoke
  审计六要素（R4-10：不含凭据/行内容/SQL 全文）

红线（共享约定 22/23）：
- 工具无任何独立 HTTP 入口；自由 SQL 永久红线——query_view 无 sql 参数
- 任何代码路径不得把全量行数据填入上送消息（LLM 只拿 ≤4000 字符摘要）
- 工具失败全走结构化回填 {code,message,retryable}（对话不中断，LLM 用人话解释），
  本期零新增 HTTP 错误码（D4-13）

迭代 10 / T10（R10-08 对话半，D10-24/§7.5/§7.12）：
- 内置工具 submit_write_command：受控写命令对话起草入口（无公开 draft API 的
  唯一对话侧通道）。下发闸=resolve_command_scene 双条件——本轮技能集命中
  SCENE_SKILL_MAP 代码注册表（「绑定 demo 场景」=绑定/唤起配套技能，种子不注册
  场景）且用户持 command:confirm 点；任一不满足 → 工具根本不下发（fail-closed，
  模型物理上无法产生 tool_call）。
- 执行=command_service.create_draft 落 write_command(draft) 两段式第一段，
  ToolOutcome.confirm_card 携带确认卡片素材（含 confirm_token/expire_at），
  chat 循环据此落 msg_type='confirm' 消息行并下发 SSE confirm 卡片事件；
  本工具永不直接执行写入（两段式不可绕过，A2④ 注入式问句对抗面）。
- 本工具不挂 datasource:read 闸（命令链权限=command:confirm 单点，D10-23）；
  execute 内 command_scene 缺失/无点 → 结构化 40301 回填（纵深防御第二道）。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import TOOL_INJECTION_PATTERNS, settings
from app.core.database import SessionLocal
from app.core.deps import CurrentUser
from app.core.errors import BizCode, BizError
from app.models.datasource import Datasource, DatasourceView
from app.models.kb import KbBase, KbDoc
from app.models.template import SqlTemplate
from app.services import alert_service, artifact_service, chat_memory_service, command_service, data_api_service, data_scope_service, datasource_service, kb_pipeline_service, kb_service, mcp_conn_service, mcp_runtime, skill_service, task_service, template_executor, user_profile_service, web_search_service
from app.services.audit_service import write_audit
from app.services.llm_gateway import ToolCall
from app.services.preview_executor import _list_tables_core, execute_table_query, execute_view_query
from app.services.rate_limiter import sliding_allow
from app.services.redact import redact_secrets
from app.services.runtime_state import batch_resume_store
from app.services.view_service import _parse_columns

logger = logging.getLogger(__name__)

__all__ = [
    "TOOL_NAMES",
    "COMMAND_TOOL_NAME",
    "WEB_SEARCH_TOOL_NAME",
    "REPORT_TOOL_NAME",
    "SKILL_TOOL_NAME",
    "INSTALL_SKILL_TOOL_NAME",
    "READ_SKILL_TOOL_NAME",
    "SCENE_SKILL_MAP",
    "CallPreview",
    "ToolOutcome",
    "build_system_prompt",
    "build_tools",
    "build_command_tool_schema",
    "build_web_search_tool_schema",
    "build_report_tool_schema",
    "build_kb_doc_tool_schema",
    "build_skill_tool_schema",
    "build_install_skill_tool_schema",
    "build_memory_tool_schema",
    "build_recall_tool_schema",
    "build_read_skill_tool_schema",
    "build_local_file_tool_schema",
    "resolve_command_scene",
    "describe_call",
    "execute",
]

TOOL_NAMES = (
    "list_views", "get_view_schema", "query_view", "run_template",
    "list_tables", "query_table",
)

# ---------------------------------------------------------------------------
# 迭代 10 / T10：内置工具 submit_write_command（受控写命令对话起草）
# ---------------------------------------------------------------------------

COMMAND_TOOL_NAME = "submit_write_command"

# ---------------------------------------------------------------------------
# 迭代 11：内置工具 web_search（联网搜索；三闸=chat:web-search 权限点 ∧
# 用户 web_search_enabled 开关 ∧ sys_config websearch.provider 可用）
# ---------------------------------------------------------------------------

WEB_SEARCH_TOOL_NAME = "web_search"
# 2.1.66：read_web_page（打开网页读正文；与 web_search 同批同闸——联网能力族）
READ_WEB_PAGE_TOOL_NAME = "read_web_page"

# ---------------------------------------------------------------------------
# 2026-09-08：内置工具 save_report（HTML 报告产物）。
# LLM 整合搜索结果产出完整单文件 HTML 后调用，服务端落 artifact(kind='report')，
# 前端报告卡 iframe 预览 + 下载；html 全文只入 meta_json，不回填 LLM 上下文。
# 迭代 12（2026-09-10）：授权改智能体维度 agent.report_enabled 单点，
# 与 web_search 三闸解耦（019 DDL）。
# ---------------------------------------------------------------------------

REPORT_TOOL_NAME = "save_report"

_REPORT_HTML_MAX_CHARS = 200_000

# ---------------------------------------------------------------------------
# 2026-09-10：内置工具 save_kb_doc（对话内知识库写入）。
# LLM 把数据库分析/联网检索整理出的数据字典等 MD 文档落知识库（kb_doc 行 +
# 落盘 pending → 同步走管道解析分块嵌入，对话内立即可检索）；
# 授权=智能体维度 agent.kb_write_enabled 单点闸（023 DDL，默认关闭——写敏感
# 操作与只读的 save_report 相反），description 内嵌 active 知识库候选清单。
# ---------------------------------------------------------------------------

KB_DOC_TOOL_NAME = "save_kb_doc"

_KB_DOC_MD_MAX_CHARS = 200_000

# ---------------------------------------------------------------------------
# 2026-09-11：内置工具 save_user_pref（ADK 对照 get_user_state / 024 DDL）。
# LLM 在对话中识别用户表达的可固化偏好（回复语言/称呼/默认数据源/口径等）落
# user_profile 表（key 白名单正则 + value ≤2000 字符），装配期 _asm_user_profile
# 每轮注入「用户偏好」system 段——跨会话用户域状态；授权=智能体维度
# agent.user_pref_enabled 单点闸（024 DDL，默认关闭）。
# ---------------------------------------------------------------------------

USER_PREF_TOOL_NAME = "save_user_pref"

_USER_PREF_VALUE_MAX_CHARS = 2000

# ---------------------------------------------------------------------------
# 2026-09-11：内置工具 save_memory（ADK 对照 MemoryService / 024 DDL chat_memory）。
# LLM 把对话中值得长期记住的结论/事实（用户口径、业务结论、常用查询路径等）落
# chat_memory（bge-m3 向量化），装配期 _asm_memory_injection 每轮语义检索注入
# ——跨会话记忆；授权=智能体维度 agent.memory_enabled 单点闸（024 DDL，默认关闭）。
# ---------------------------------------------------------------------------

MEMORY_TOOL_NAME = "save_memory"

_MEMORY_CONTENT_MAX_CHARS = 2000

# ---------------------------------------------------------------------------
# 批次 N+2（2026-09-12）：内置工具 recall_memory（ADK 对照 MemoryService 双模式
# 之 load_memory——preload 注入 top-5 是窄窗口，模型可换词深挖/显式核对记忆内容）。
# 只读工具：同 memory_enabled 单点闸（记忆链整体授权），readonly guard 不剔除、
# 不进 rescue/末工具轮收口菜单（机会性读取非交付型）。
# ---------------------------------------------------------------------------

RECALL_TOOL_NAME = "recall_memory"

_RECALL_QUERY_MAX_CHARS = 200

# ---------------------------------------------------------------------------
# 2026-09-18（031 DDL）：内置工具 save_skill（对话生成技能包）。
# LLM 把对话中沉淀的方法论/操作规程整理为 SKILL.md 正文调用本工具，服务端拼
# frontmatter → parse_skill_files 标准解析 → 静态扫描 → 暂存落盘 → 落库
# （pending+disabled，须管理面审核通过并启用后才进对话技能清单，与上传同保守
# 语义）；授权=智能体维度 agent.skill_write_enabled 单点闸（默认关闭）。
# ---------------------------------------------------------------------------

SKILL_TOOL_NAME = "save_skill"

# ---------------------------------------------------------------------------
# 2026-10-17（048 DDL）：内置工具 install_skill（对话内自主安装技能包）。
# 两用法：code=安装 save_skill 生成（或此前上传）的该 code 最新版本行；
# market_file=安装服务端技能市场目录（settings.skill_market_dir，仓库根
# skill_market/）预置的 <code>.zip 包。内核复用 upload_skill 解析四闸+静态
# 扫描+staging 两段式+enable 原子切换+使用点授权（skill_service.
# install_skill_from_tool 收口审核→启用）；授权=智能体维度
# agent.skill_install_enabled 单点闸 ∧ 操作者权限点 skill:manage（双闸，
# 审核背书=install_suite「管理员显式安装即背书」同口径）。市场目录只读、
# 文件名白名单+resolve 越界拒（不开外联通道）。
# ---------------------------------------------------------------------------

INSTALL_SKILL_TOOL_NAME = "install_skill"

# 2026-10-17（049）：内置工具 read_local_file（执行期本地文件/目录读取——目录引用
# 附件或消息中的本机绝对路径，对话中自动列出/读取；授权=所有登录用户（用户决策），
# read-only 工具不入 readonly guard 剔除名单；路径白名单=不限（用户决策），
# 仅读不写，读取失败结构化返回）。
LOCAL_FILE_TOOL_NAME = "read_local_file"
# 2.1.51 本地写文件（建目录+写文件）：仅「完全控制」档位装配与执行（full 补发，
# auto/readonly 不进工具面；执行层二次复核 permission_mode，纵深防御）
WRITE_LOCAL_FILE_TOOL_NAME = "write_local_file"

# 2026-10-02（043 DDL）：内置工具 save_data_api / save_mcp_connection（对话生成
# 对外数据出口——数据 API 与 MCP 连接；授权=智能体维度单点闸，默认关闭）。
DATA_API_TOOL_NAME = "save_data_api"
MCP_CONN_TOOL_NAME = "save_mcp_connection"

# 2026-10-03：内置工具 save_data_scope（对话登记用户数据权限绑定——数据源行级
# 过滤值集；授权=操作者权限点 scope:manage 单点闸，与管理面数据范围绑定同一
# 权限，非持权者 schema 不下发；执行层 execute 同口径复核）。
DATA_SCOPE_TOOL_NAME = "save_data_scope"

_SKILL_DESC_MAX_CHARS = 200
_SKILL_CONTENT_MAX_CHARS = 100_000
# 与 skill_package._CODE_PATTERN 同口径（code=落盘目录名安全前提）
_SKILL_CODE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,49}$")
# 048：install_skill market_file 前置形状闸——与服务端 _MARKET_ZIP_NAME_RE 同式，
# describe 期即拒绝路径分隔符等非法形态（执行期 _market_zip_path 仍兜底 fail-closed）
_MARKET_ZIP_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,49}\.zip$")

# ---------------------------------------------------------------------------
# 2026-09-20（036 DDL）：内置工具 save_alert（对话生成业务预警单据）。
# LLM 把监控看板/数据分析发现的异常结论按行整理调用本工具，服务端生成单号
# （YJ+日期+序号）落 biz_alert（表头）+ biz_alert_item（表体），默认
# unaudited+open（审核/关闭在业务预警管理面走人工流）；授权=智能体维度
# agent.alert_write_enabled 单点闸（默认关闭）。
# ---------------------------------------------------------------------------

ALERT_TOOL_NAME = "save_alert"

_ALERT_TITLE_MAX_CHARS = 200
_ALERT_SUMMARY_MAX_CHARS = 500
_ALERT_ITEM_MAX_COUNT = 100
_ALERT_ITEM_CONTENT_MAX_CHARS = 500
_ALERT_ITEM_DETAIL_MAX_CHARS = 8000

# ---------------------------------------------------------------------------
# 2.1.76（060 DDL）：内置工具 save_task（对话内创建/注册定时任务）。
# 模型把「每天/每周/每隔 N 小时替我做某件事」的诉求落成 job_task：绑定已发布的
# 企业应用条目（app_entry_id 可省略=当前会话智能体对应的已发布条目）+ 执行提示词 +
# 调度规格；调度语义由 task_service.validate_schedule 单点校验（与 HTTP 建任务同源，
# 不另立第二套口径）。授权=agent.task_write_enabled 单点闸 ∧ 用户 task:manage
# （双闸，同 install_skill 口径）；readonly 档剥离（写副作用工具）。
# ---------------------------------------------------------------------------

TASK_TOOL_NAME = "save_task"

_TASK_NAME_MAX_CHARS = 100
_TASK_INPUT_MAX_CHARS = 4000
_TASK_SCHEDULE_TYPES = ("interval_hours", "daily", "weekly")

# ---------------------------------------------------------------------------
# ADK 对照收口 #128：内置工具 read_skill（技能指令按需读取；渐进披露下发闸=
# 本轮技能清单非空——正文不随 SKILL_CONTEXT 段注入，模型按清单 code 拉取全文）
# ---------------------------------------------------------------------------

READ_SKILL_TOOL_NAME = "read_skill"

# 技能指令单页窗口（codex 对照 C-1：超限分页续读替代一刀切拒回——分页是显式
# 协议而非静默切割，fail-closed 红线保留=响应明示 next_cursor 供模型按需续读；
# cursor=十进制字符偏移，越界 40001）
_SKILL_BODY_MAX_CHARS = 20_000

# 049/2026-10-19：read_local_file 文件正文单页窗口——通用 _truncate_for_llm
# （tool_result_max_chars=4000）会把真实 docx 提取正文整体砍掉（会话 1643 实证：
# 3689 字正文 > 4000 上限，模型只拿到 truncated_for_llm=true 拿不到一个字），
# 正文改分页协议（同 read_skill 先例），走专用序列化上限不被通用收口截断。
_LOCAL_FILE_PAGE_CHARS = 20_000
_LOCAL_FILE_RESULT_MAX_CHARS = 60_000
# 2.1.72 read_web_page 网页正文分页（现场邮件 WD-1）：原 8000 字服务端截断 +
# 通用 4000 收口双重砍是"网页数据抽不全"根因；改 30K 页窗 + offset 续读 +
# 专用序列化（不走 _truncate_for_llm），对齐 read_local_file 口径
# （页窗须 < 序列化硬顶：60K 硬顶给 JSON 头/note 余量，页窗取 30K）
_WEB_PAGE_PAGE_CHARS = 30_000
_WEB_PAGE_RESULT_MAX_CHARS = 60_000
# 2.1.49 批量精读单页字符预算（正文合计；页预算须给 JSON 序列化开销与文件头
# 留余量——超 _LOCAL_FILE_RESULT_MAX_CHARS 会被 _truncate_for_llm 整体截断）。
# 48K（2026-10-19 优化：88 文件 26 页→13 页，轮数减半，重复上下文 token 约省一半）
_LOCAL_FILE_BATCH_PAGE_CHARS = 48_000
# 2.1.49 批量精读会话级续读位：模型不带 cursor 重复调用时服务端自动续读
# （2026-10-19 E2E 实证 DeepSeek 系模型 26 轮全传 cursor=None 重读第一页）。
# key=(session_id, 目录root) → {cursor, fp, ts}；读完即清除；TTL 同批量缓存。
# 2.1.73 起落库（chat_batch_resume，runtime_state.batch_resume_store）：重启不丢，
# DB 异常降级「无续读位」（显式 cursor 仍可用）
_BATCH_RESUME_TTL_SECONDS = 900.0

# 场景-技能绑定注册表（D10-24 同口径：代码注册表，种子不注册场景）：
# 「绑定 demo 场景的 agent」=本轮技能集（@唤起或预绑定）命中表内技能 code；
# 值=该技能配套的可起草场景（必须同时 ∈ command_executor.SCENE_HANDLERS，
# 否则起草期 40001 fail-closed）。本期唯一 iter10-demo-skill→demo.report_write。
SCENE_SKILL_MAP: Dict[str, str] = {
    "iter10-demo-skill": "demo.report_write",
}

# 场景确认卡片标题注册表（确认卡片素材，§7.12 content_json.title）
SCENE_TITLES: Dict[str, str] = {
    "demo.report_write": "演示报工",
}

# D4-12 注入模式清单（config 常量可调），模块加载期按 IGNORECASE 编译
_INJECTION_RES = [re.compile(pattern, re.IGNORECASE) for pattern in TOOL_INJECTION_PATTERNS]

# system prompt 标记段（D4-3/§7.4，与 004 种子同文）
_DS_TOOLS_RE = re.compile(r"[ \t]*\r?\n?[ \t]*<!--DS_TOOLS:BEGIN-->.*?<!--DS_TOOLS:END-->[ \t]*\r?\n?", re.DOTALL)
_NO_DS_PERM_RE = re.compile(r"[ \t]*\r?\n?[ \t]*<!--NO_DS_PERM:BEGIN-->.*?<!--NO_DS_PERM:END-->[ \t]*\r?\n?", re.DOTALL)

# run_template description 内嵌模板清单上限（R6：防上下文窗口挤占）
_TEMPLATE_LIST_TOP_N = 20
# tool_start args / 审计参数摘要值截断（D4-11 args 脱敏口径）
_ARG_VALUE_MAX_CHARS = 50

_ERROR_MESSAGES = {
    BizCode.PARAM_INVALID: "工具参数格式错误",
    BizCode.PERMISSION_DENIED: "当前账号未开通数据查询权限，请联系管理员开通",
    BizCode.RATE_LIMITED: "查询太频繁了，休息一下再试",
}

# 迭代 11：联网搜索链 40301 专属文案（与数据查询面区分）
_ERROR_MESSAGES_WEB_SEARCH = "当前账号未开通联网搜索，请联系管理员开通"

# 迭代 12：报告产物链 40301 专属文案（save_report 授权=智能体维度 agent.report_enabled）
_ERROR_MESSAGES_REPORT = "当前智能体未开通报告产物交付，请联系管理员在智能体管理中开启"

# 2026-09-10：知识库写入链 40301 专属文案（save_kb_doc 授权=agent.kb_write_enabled）
_ERROR_MESSAGES_KB_DOC = "当前智能体未开通知识库写入，请联系管理员在智能体管理中开启"

# 2026-09-11：用户偏好链 40301 专属文案（save_user_pref 授权=agent.user_pref_enabled）
_ERROR_MESSAGES_USER_PREF = "当前智能体未开通用户偏好记忆，请联系管理员在智能体管理中开启"

# 2026-09-11：对话记忆链 40301 专属文案（save_memory 授权=agent.memory_enabled）
_ERROR_MESSAGES_MEMORY = "当前智能体未开通对话记忆，请联系管理员在智能体管理中开启"

# 2026-09-18：技能生成链 40301 专属文案（save_skill 授权=agent.skill_write_enabled）
_ERROR_MESSAGES_SKILL = "当前智能体未开通技能生成，请联系管理员在智能体管理中开启"

# 2026-10-17（048）：技能安装链 40301 专属文案（install_skill 双闸=agent.
# skill_install_enabled ∧ 用户 skill:manage，分别一条文案供模型向用户解释缺口）
_ERROR_MESSAGES_SKILL_INSTALL = "当前智能体未开通技能安装，请联系管理员在智能体管理中开启"
_ERROR_MESSAGES_SKILL_INSTALL_PERM = "对话内安装技能需要技能管理权限（skill:manage），请联系管理员开通"
_ERROR_MESSAGES_TASK = (
    "当前智能体未开通对话内创建定时任务的能力，请联系管理员在智能体管理中开启"
    "「对话创建定时任务」（task_write_enabled）"
)
_ERROR_MESSAGES_TASK_PERM = (
    "创建定时任务需要任务管理权限（task:manage），请联系管理员开通"
)

# 2026-09-20：业务预警生成链 40301 专属文案（save_alert 授权=agent.alert_write_enabled）
_ERROR_MESSAGES_ALERT = "当前智能体未开通业务预警生成，请联系管理员在智能体管理中开启"

# 2026-10-02（043）：数据 API / MCP 连接生成链 40301 专属文案
_ERROR_MESSAGES_DATA_API = "当前智能体未开通数据 API 生成，请联系管理员在智能体管理中开启"
_ERROR_MESSAGES_MCP_CONN = "当前智能体未开通 MCP 连接生成，请联系管理员在智能体管理中开启"
_ERROR_MESSAGES_DATA_SCOPE = "当前用户无数据权限管理权限（scope:manage），无法登记数据权限绑定"

# 迭代 8（D8-9③）：使用点作用域下对象归属其他数据源的结构化 40301 回填文案
# （复用 40301 错误码，零新增；面向 LLM 解释口径，与无 datasource:read 文案区分）
_SCOPE_DENIED_MESSAGE = "该数据对象不在当前智能体的数据授权范围内"
_DS_DENIED_MESSAGE = "该数据源未授权给当前用户使用，请联系管理员在数据源管理中授权"


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------


@dataclass
class CallPreview:
    """describe_call 产出：tool_start 事件素材 + 校验结论（执行前置）。"""

    name: str
    args: Dict[str, Any]                      # 校验后的参数（StrictInt 语义）
    display: str                              # tool_start display（服务端按工具类型生成）
    args_public: Dict[str, Any]               # 脱敏参数摘要（值 ≤50 字符）
    pre_error: Optional[Dict[str, Any]] = None  # 校验期错误（execute 直接回填，不打 ERP）
    # ADK 对照收口 #127：MCP 工具注册表条目 {server_id, server_code, tool_name}
    #（命中 mcp_registry 时非 None；execute 据此走 MCP 分支）
    mcp: Optional[Dict[str, Any]] = None


@dataclass
class ToolOutcome:
    """execute 产出（chat 循环消费：SSE tool_end/artifact 事件 + tool 行落库 + 回填）。"""

    tool: str
    status: str                               # ok / error
    content_for_llm: str                      # 回填 LLM 的工具 content（≤4000 字符，已过滤）
    display: str
    args_public: Dict[str, Any] = field(default_factory=dict)
    artifact_id: Optional[int] = None
    artifact_title: Optional[str] = None      # SSE artifact 事件 title（视图/模板中文名）
    row_count: int = 0
    latency_ms: int = 0
    truncated: bool = False
    error: Optional[Dict[str, Any]] = None    # {"code":..,"message":..}（SSE tool_end 用）
    # 迭代 8（D8-9④）：meta_json tool_hits 留痕素材（执行路径可确定的归属对象；
    # 权限/校验期拒绝等未触达数据源的路径恒 None）
    ds_code: Optional[str] = None
    tpl_code: Optional[str] = None
    # 迭代 10（T12/§8）：run_template 行级过滤实际注入轮留痕素材（被改写视图名
    # 清单；未注入轮/未绑定轮/非模板工具恒 None——chat 循环据此合并 meta_json
    # scope_filtered/scope_views，零注入轮零开销）
    scope_views: Optional[List[str]] = None
    # 迭代 10（T10/§7.12）：submit_write_command 起草成功的确认卡片素材
    # {command_id,scene_code,title,params,preview,expire_at,confirm_token}——chat
    # 循环据此落 msg_type='confirm' 消息行 + SSE confirm 事件；其他工具恒 None
    confirm_card: Optional[Dict[str, Any]] = None


# ---------------------------------------------------------------------------
# 工具 schema 动态组装（D4-3①）与 prompt 标记段裁剪（D4-3②）
# ---------------------------------------------------------------------------


def build_system_prompt(base_prompt: str, has_ds_perm: bool) -> str:
    """标记段运行时裁剪：有 datasource:read → 保留 DS_TOOLS 剔除 NO_DS_PERM；反之亦然。

    两段标记均缺失的智能体原样透传（向前兼容，共享约定 28）。
    """
    if "<!--DS_TOOLS:BEGIN-->" not in base_prompt and "<!--NO_DS_PERM:BEGIN-->" not in base_prompt:
        return base_prompt
    if has_ds_perm:
        return _NO_DS_PERM_RE.sub("\n", base_prompt)
    return _DS_TOOLS_RE.sub("\n", base_prompt)


def _template_brief_lines(
    db: Session, scope_ds_id: Optional[int] = None, granted_ds: Optional[set] = None
) -> List[str]:
    """active 模板清单行（run_template description 内嵌，D4-3①；Top 20 + 总数注明，R6）。

    迭代 8（D8-9③）：scope_ds_id 非 None（使用点作用域）→ 清单同口径收口该数据源。
    迭代 13：granted_ds 非 None（非 datasource:manage 用户）→ 清单再按授权数据源过滤
    （None=manage 豁免不限；空集=一个都不可用）。
    """
    if granted_ds is not None and not granted_ds:
        return []
    query = db.query(SqlTemplate).filter(SqlTemplate.status == "active")
    if scope_ds_id is not None:
        query = query.filter(SqlTemplate.datasource_id == scope_ds_id)
    if granted_ds is not None:
        query = query.filter(SqlTemplate.datasource_id.in_(granted_ds))
    total = query.count()
    templates = (
        query.order_by(SqlTemplate.updated_at.desc())
        .limit(_TEMPLATE_LIST_TOP_N)
        .all()
    )
    lines: List[str] = []
    for tpl in templates:
        try:
            decls = json.loads(tpl.params_json)
        except (json.JSONDecodeError, TypeError):
            decls = []
        params = ",".join(
            f"{{name={d.get('name')},type={d.get('type')},required={str(bool(d.get('required'))).lower()}}}"
            for d in decls if isinstance(d, dict)
        )
        lines.append(
            f"- code={tpl.code} 名称={tpl.name} 数据源=id={tpl.datasource_id}"
            f" 用途={tpl.description or ''} 参数=[{params}]"
        )
    if total > _TEMPLATE_LIST_TOP_N:
        lines.append(f"（共 {total} 个模板，仅列最近更新 {_TEMPLATE_LIST_TOP_N} 个）")
    return lines


def _datasource_brief_lines(
    db: Session, scope_ds_id: Optional[int], granted_ds: Optional[Set[int]]
) -> List[str]:
    """list_tables description 内嵌数据源候选清单（同 _template_brief_lines 口径：
    使用点作用域收口单源；授权集合过滤；超 Top N 注明总数防上下文挤占）。"""
    rows = (
        db.query(Datasource)
        .filter(Datasource.tenant_id == 1)
        .order_by(Datasource.id.asc())
        .all()
    )
    if scope_ds_id is not None:
        rows = [d for d in rows if int(d.id) == scope_ds_id]
    if granted_ds is not None:
        rows = [d for d in rows if int(d.id) in granted_ds]
    total = len(rows)
    lines = [
        f"- id={d.id} code={d.code} 名称={d.name} 库={d.database_name}"
        for d in rows[:_TEMPLATE_LIST_TOP_N]
    ]
    if total > _TEMPLATE_LIST_TOP_N:
        lines.append(f"（共 {total} 个数据源，仅列前 {_TEMPLATE_LIST_TOP_N} 个）")
    return lines


def build_tools(
    db: Session, user: CurrentUser, scope_ds_id: Optional[int] = None
) -> Optional[List[dict]]:
    """按权限组装 4 工具 JSON Schema（D4-3①）。

    无 datasource:read 且未带使用点作用域 → None（整体不下发）。
    迭代 8（D8-9③）：scope_ds_id 非 None（使用点即数据授权）→ 工具照常下发，
    但 run_template description 内嵌模板清单收口该数据源，执行层同口径复核；
    datasource:read 用户 scope_ds_id 恒 None，行为零变化。
    """
    if "datasource:read" not in user.permissions and scope_ds_id is None:
        return None
    # 迭代 13：数据源用户授权——清单按授权数据源过滤（manage 豁免返回 None 不限）
    granted_ds = datasource_service.granted_ds_ids(db, user)
    template_lines = _template_brief_lines(db, scope_ds_id=scope_ds_id, granted_ds=granted_ds)
    template_list_text = "\n".join(template_lines) if template_lines else "（当前无可用模板）"
    # 2026-09-10 表直查：数据源候选清单内嵌 list_tables description（免注册视图直读表）
    ds_lines = _datasource_brief_lines(db, scope_ds_id=scope_ds_id, granted_ds=granted_ds)
    ds_list_text = "\n".join(ds_lines) if ds_lines else "（当前无可用数据源）"
    return [
        {"type": "function", "function": {
            "name": "list_views",
            "description": "列出当前可用的已注册数据视图（视图标识、中文名、用途说明），"
                           "每行含所属数据源（datasource_id/datasource_name）——用户指定数据来源时据此只取匹配数据源的视图。"
                           "用户提出数据查询类问题且不确定用哪个视图时，先调用本工具发现视图。",
            "parameters": {"type": "object", "properties": {}, "required": []}}},
        {"type": "function", "function": {
            "name": "get_view_schema",
            "description": "查看指定视图的列结构（列名/数据类型/是否可空）。调用 query_view 前如不了解视图结构，先调用本工具。",
            "parameters": {"type": "object", "properties": {
                "view_id": {"type": "integer", "description": "list_views 返回的视图标识"}},
                "required": ["view_id"]}}},
        {"type": "function", "function": {
            "name": "query_view",
            "description": (
                "查询指定视图的数据（只读）。单次最多返回 100 行；查询结果会自动以表格卡片"
                "完整呈现给用户，你只需基于返回摘要解读。响应含 truncated=true 时表示结果"
                "未取完，分析需要更多数据时，把响应中的 next_offset 传入 offset 参数继续"
                "查询（自愈续查）；响应含 hint 时按提示自行重试或换工具。"
            ),
            "parameters": {"type": "object", "properties": {
                "view_id": {"type": "integer", "description": "视图标识"},
                "limit": {"type": "integer", "description": "返回行数上限，1-100，默认 20；超过 100 按 100 执行"},
                "offset": {"type": "integer", "description": "跳过行数（翻页续查起点），≥0，默认 0；传上一页响应的 next_offset 以继续取后续行"}},
                "required": ["view_id"]}}},
        {"type": "function", "function": {
            "name": "run_template",
            "description": (
                "执行已注册的 SQL 模板（口径固化的参数化查询）。当前可用模板：\n"
                f"{template_list_text}\n"
                "用户问题与某模板用途匹配时优先使用模板；参数按声明类型提供。"
            ),
            "parameters": {"type": "object", "properties": {
                "template_code": {"type": "string", "description": "模板编码"},
                "params": {"type": "object", "description": "参数键值对，键为声明的参数名"}},
                "required": ["template_code", "params"]}}},
        {"type": "function", "function": {
            "name": "list_tables",
            "description": (
                "列出指定数据源中的基础表清单（表名 + 模块分布）。"
                "用户要查询的数据没有已注册视图覆盖时，先用本工具按数据源发现表。"
                "大库（数千张表）单次返回受读取上限约束、只列出部分表名："
                "先不带 keyword 调用拿模块前缀分布（modules），"
                "再按业务域带 keyword（表名子串，不区分大小写，如 SFC/MFX/QC/TOL/ENE/SRM）"
                "分批细查，直到定位目标表后用 query_table 直查数据。"
                "本工具只发现表名、不返回数据行。"
                "当前可用数据源：\n"
                f"{ds_list_text}"
            ),
            "parameters": {"type": "object", "properties": {
                "datasource_id": {"type": "integer", "description": "数据源标识（见上方可用数据源清单）"},
                "keyword": {"type": "string", "description": "可选，表名子串过滤（不区分大小写），用于大库按模块分批发现表"}},
                "required": ["datasource_id"]}}},
        {"type": "function", "function": {
            "name": "query_table",
            "description": (
                "直读指定数据源中某张表的数据（只读，免注册视图）。单次最多返回 100 行；"
                "查询结果会自动以表格卡片完整呈现给用户，你只需基于返回摘要解读。"
                "不清楚表结构时先调用 list_tables 发现表，谨慎选择行数上限。"
                "响应含 truncated=true 时表示结果未取完，分析需要更多数据时，把响应中的 "
                "next_offset 传入 offset 参数继续查询（自愈续查）；响应含 hint 时按提示"
                "自行重试或换工具。"
            ),
            "parameters": {"type": "object", "properties": {
                "datasource_id": {"type": "integer", "description": "数据源标识（见 list_tables 返回的可用数据源清单）"},
                "table": {"type": "string", "description": "表名，可含 schema 前缀（如 dbo.T_SAL_ORDER）"},
                "limit": {"type": "integer", "description": "返回行数上限，1-100，默认 20；超过 100 按 100 执行"},
                "offset": {"type": "integer", "description": "跳过行数（翻页续查起点），≥0，默认 0；传上一页响应的 next_offset 以继续取后续行"}},
                "required": ["datasource_id", "table"]}}},
    ]


# ---------------------------------------------------------------------------
# submit_write_command 下发闸与 schema（迭代 10 / T10，D10-24 fail-closed）
# ---------------------------------------------------------------------------


def resolve_command_scene(
    resolved_skill_codes: List[str],
    permissions: Any,
) -> Optional[str]:
    """命令工具下发闸（双条件取与，fail-closed）：
    ① 本轮技能集命中 SCENE_SKILL_MAP 代码注册表（「绑定 demo 场景」语义=
       绑定/唤起配套技能；命中多个时按 code 升序取首个，与技能段排序同源）；
    ② 用户持 command:confirm 点（D10-23 单点——无确认权的用户拿到卡片也
       无法拍板，工具不下发，模型根本没机会产生 tool_call）。
    任一不满足 → None（chat_service 不追加工具 schema，行为与无命令能力零差异）。
    """
    perms = set(permissions or set())
    if "command:confirm" not in perms:
        return None
    for code in sorted(resolved_skill_codes or []):
        scene = SCENE_SKILL_MAP.get(code)
        if scene is not None:
            return scene
    return None


def build_command_tool_schema() -> dict:
    """submit_write_command 工具 JSON Schema（起草即两段式第一段，永不直接执行）。"""
    return {"type": "function", "function": {
        "name": COMMAND_TOOL_NAME,
        "description": (
            "起草一条受控写入命令（演示报工场景）。调用后系统会向用户展示确认卡片，"
            "必须等用户在卡片上点击确认后命令才会真正执行；你不得绕过确认直接写入，"
            "也不得在等待确认期间重复提交相同命令。用户提出报工/写入类诉求时调用本工具。"
        ),
        "parameters": {"type": "object", "properties": {
            "work_order_no": {"type": "string", "description": "工单号，1~50 字符"},
            "qty": {"type": "number", "description": "报工数量，须大于 0"},
            "remark": {"type": "string", "description": "备注，可选，不超过 200 字符"},
        }, "required": ["work_order_no", "qty"]}}}


def build_report_tool_schema() -> dict:
    """save_report 工具 JSON Schema（报告产物：format=html 单文件 HTML / format=md
    Markdown 文档；与 web_search 同批同闸下发）。"""
    return {"type": "function", "function": {
        "name": REPORT_TOOL_NAME,
        "description": (
            "把整理好的结果/报告保存为产物文件，在对话中生成可预览、可下载的报告卡片。"
            "两种格式：format=\"html\"（默认）生成单文件 HTML 报告，html 字段传完整 HTML 文档"
            "（以 <!DOCTYPE html> 开头，内嵌全部样式，适合大屏/图文报告）；"
            "format=\"md\" 生成 Markdown 文档，html 字段传 Markdown 全文（适合制度说明、"
            "数据字典、会议纪要等文档型结果，用户可直接下载 .md 文件）。"
            "版式契约：只产数据骨架，不要自行配色板或做标题渐变——标题用 h1/h2 纯文本，"
            "表格用标准 thead/th 结构且列名一律中文业务名（禁止输出 rule_code 这类"
            "原始英文字段名），KPI 概览区用 class 含 kpi 的栅格容器（桌面三列："
            "display:grid;grid-template-columns:repeat(3,1fr)）。平台保存时会注入统一"
            "皮肤覆盖字体/标题/表格样式，深色大屏背景不受影响。"
            "调用后请再向用户简述核心结论，不要在回复中重复粘贴全文。"
            "注意：检索轮次有限，资料基本可用时请尽早调用本工具产出报告，"
            "不要把全部轮次耗在反复检索上。"
        ),
        "parameters": {"type": "object", "properties": {
            "title": {"type": "string", "description": "报告标题，1~100 字符"},
            "html": {"type": "string", "description": (
                "format=\"html\" 时：完整 HTML 文档全文（以 <!DOCTYPE html> 开头）；"
                "format=\"md\" 时：Markdown 全文。"
                "请保持精炼：建议正文 6000~30000 字符（结构清晰、要点表格化），"
                "不要为加长而堆砌，不超过 200000 字符")},
            "format": {"type": "string", "enum": ["html", "md"],
                       "description": "产物格式：html=单文件 HTML 报告（默认）；md=Markdown 文档"},
        }, "required": ["title", "html"]}}}


def build_kb_doc_tool_schema(db: Session, user=None) -> dict:
    """save_kb_doc 工具 JSON Schema（2026-09-10；description 内嵌 active 知识库候选清单，
    同 _datasource_brief_lines 口径——LLM 直接拿 kb_base_id 免猜，超 Top N 注明总数）。

    052：候选=存活（is_active）∩ 用户可见集（kb_access.visible_base_ids；user=None
    保持旧口径全量——仅测试执行器等无用户上下文场景）。排序 updated_at.desc——
    库数超 Top N 时新建/最近更新的库仍在前排（id.asc 旧口径下新库永不可见）。
    """
    query = db.query(KbBase).filter(
        KbBase.tenant_id == 1,
        KbBase.status == "active",
        KbBase.is_active == True,  # noqa: E712  MSSQL BIT 列须用 = 1
    )
    if user is not None:
        from app.services import kb_access

        visible = kb_access.visible_base_ids(db, user, "read")
        query = query.filter(KbBase.id.in_(visible))
    rows = query.order_by(KbBase.updated_at.desc(), KbBase.id.desc()).all()
    lines = [
        f"- kb_base_id={b.id} 名称={b.name}" + (f" 说明={b.description}" if b.description else "")
        for b in rows[:_TEMPLATE_LIST_TOP_N]
    ]
    if len(rows) > _TEMPLATE_LIST_TOP_N:
        lines.append(f"（共 {len(rows)} 个知识库，仅列前 {_TEMPLATE_LIST_TOP_N} 个）")
    kb_list_text = "\n".join(lines) if lines else "（当前无可用知识库）"
    return {"type": "function", "function": {
        "name": KB_DOC_TOOL_NAME,
        "description": (
            "把整理好的文档保存为 Markdown 存入知识库。当你完成数据表结构分析"
            "（结合数据库实查与联网资料）并整理出数据表/字段/关联关系等数据字典，"
            "或其他值得沉淀的资料文档后调用本工具：传入知识库、文件名与 Markdown 全文，"
            "系统会保存并向量化，稍后即可被知识库检索命中。可用知识库：\n"
            + kb_list_text
        ),
        "parameters": {"type": "object", "properties": {
            "kb_base_id": {"type": "integer", "description": "目标知识库 id（须取自上方候选清单）"},
            "file_name": {"type": "string", "description": "文档名（不含扩展名，系统自动补 .md），1~80 字符"},
            "content": {"type": "string", "description": (
                "Markdown 全文：建议用标题分层+表格描述字段，"
                "不超过 200000 字符")},
        }, "required": ["kb_base_id", "file_name", "content"]}}}


def build_skill_tool_schema() -> dict:
    """save_skill 工具 JSON Schema（2026-09-18 / 031 DDL；对话生成技能包——
    LLM 只产出 SKILL.md 正文，frontmatter 由服务端拼装，code 即技能标识）。"""
    return {"type": "function", "function": {
        "name": SKILL_TOOL_NAME,
        "description": (
            "把对话中沉淀的方法论/操作规程/口径整理成技能包（SKILL.md），"
            "提交到平台技能库。当用户明确要求「沉淀成技能/做成技能/记住这套方法"
            "以后复用」时调用本工具：code 用小写字母数字中划线命名，description "
            "一句话说明技能用途，content 为技能正文 Markdown（须自包含、脱离本"
            "对话也能执行：背景、步骤、规则、示例齐全；不要写脚本，纯指令文本）。"
            "技能提交后进入待审核状态，管理员审核通过并启用后即可在对话中按 "
            "@code 唤起。仅在用户明确要求时调用，不要臆测。"
        ),
        "parameters": {"type": "object", "properties": {
            "code": {"type": "string", "description": (
                "技能 code：小写字母/数字/中划线（首位字母或数字），1~50 字符，"
                "如 weekly-sales-review")},
            "description": {"type": "string", "description": (
                "技能用途说明，一句话，1~200 字符")},
            "content": {"type": "string", "description": (
                "SKILL.md 正文 Markdown（不含 frontmatter，服务端自动拼装）："
                "建议结构=适用场景/执行步骤/规则与约束/输出要求/示例，"
                "不超过 100000 字符")},
        }, "required": ["code", "description", "content"]}}}


def build_install_skill_tool_schema() -> dict:
    """install_skill 工具 JSON Schema（2026-10-17 / 048 DDL；对话内自主安装
    技能包——复用上传/审核/启用内核，一步装齐进入可用状态）。"""
    return {"type": "function", "function": {
        "name": INSTALL_SKILL_TOOL_NAME,
        "description": (
            "安装技能包使其立即可用（审核通过+启用+授权一步完成）。两种用法，"
            "二选一传参：① code——安装本对话或技能库中该 code 的最新技能包"
            "（如刚用 save_skill 生成、处于待审核状态的技能）；② market_file——"
            "安装服务端技能市场目录中预置的 zip 包（传 zip 文件名，包不存在时"
            "会回显可用包清单供改选）。当用户明确要求「安装/启用这个技能、把刚"
            "生成的技能装上、安装市场里的某某技能」时调用；安装成功即刻可在"
            "对话中 @code 唤起，向用户如实说明。"
        ),
        "parameters": {"type": "object", "properties": {
            "code": {"type": "string", "description": (
                "技能 code（小写字母/数字/中划线，≤50 字符）：安装技能库中该 "
                "code 最新版本行，常用于 save_skill 刚生成的技能")},
            "market_file": {"type": "string", "description": (
                "服务端技能市场目录内 zip 文件名（形如 my-skill.zip，"
                "不允许路径前缀）")},
        }, "required": []}}}


def build_task_tool_schema() -> dict:
    """save_task 工具 JSON Schema（2.1.76 / 060 DDL；对话内创建/注册定时任务）。

    调度三模式与 HTTP 建任务完全同源：interval_hours={"hours":N} /
    daily={"time":"HH:mm"} / weekly={"time":"HH:mm","weekday":1..7}（1=周一，
    服务器本地时间）；语义校验在 task_service.validate_schedule 单点做。
    """
    return {"type": "function", "function": {
        "name": TASK_TOOL_NAME,
        "description": (
            "创建一个定时任务：到点由系统以你的身份自动执行一段提示词（走对话管线，"
            "产出会话与报告卡），结果可在「任务运行记录」页查看。当用户要求"
            "「每天/每周/每隔几小时自动做某事」「定时生成周报」「到点提醒并出报告」"
            "时调用本工具。schedule_type 三选一：interval_hours=每隔 N 小时"
            "（schedule={\"hours\":N}）；daily=每日固定时刻（schedule={\"time\":\"HH:mm\"}）；"
            "weekly=每周固定时刻（schedule={\"time\":\"HH:mm\",\"weekday\":1..7}，1=周一）。"
            "time 按服务器本地时间。input_text 是每次执行时发给智能体的完整指令"
            "（含日期变量 {{today}}/{{yesterday}}/{{now}} 可用）。"
            "app_entry_id 指定用哪个企业应用（已发布智能体）执行，可省略=沿用当前"
            "对话的智能体；当前智能体未发布为应用时必须显式指定已发布的应用 id"
            "（错误回填会给出候选清单）。每人启用中任务上限 20 条。"
            "仅在用户明确要求创建定时任务时调用，不要替用户擅自建任务。"
        ),
        "parameters": {"type": "object", "properties": {
            "name": {"type": "string", "description": f"任务名称，1~{_TASK_NAME_MAX_CHARS} 字符，如「每周一系统使用周报」"},
            "schedule_type": {"type": "string", "enum": list(_TASK_SCHEDULE_TYPES),
                              "description": "调度方式"},
            "schedule": {"type": "object", "description": (
                "调度参数：interval_hours 传 {\"hours\":N}（1~168）；daily 传 "
                "{\"time\":\"HH:mm\"}；weekly 传 {\"time\":\"HH:mm\",\"weekday\":1..7}")},
            "input_text": {"type": "string", "description": (
                f"每次执行发给智能体的指令，1~{_TASK_INPUT_MAX_CHARS} 字符，"
                "需自包含（说清要查什么/产出什么/给谁看）")},
            "app_entry_id": {"type": "integer", "description": (
                "执行该任务的企业应用条目 id（可省略=当前对话智能体对应的已发布条目）")},
        }, "required": ["name", "schedule_type", "schedule", "input_text"]}}}


def build_alert_tool_schema() -> dict:
    """save_alert 工具 JSON Schema（2026-09-20 / 036 DDL；对话生成业务预警单据——
    表头 title/summary + 表体 items 明细行，单号/日期/状态由服务端生成）。"""
    return {"type": "function", "function": {
        "name": ALERT_TOOL_NAME,
        "description": (
            "把分析发现的业务异常整理成一张业务预警单据（表头+表体明细行），"
            "进入业务预警管理清单。当你在数据查询/看板分析中发现值得跟进的异常"
            "（指标越限、完工率/合格率异常、库存/交付风险等）且用户要求生成预警、"
            "登记为预警单据或提交业务预警时调用本工具：title 一句话概括预警主题，"
            "summary 可选概述，items 按异常逐行列出（content=异常摘要，detail="
            "数值/口径/建议等明细，可多行）。单据生成后为「未审核/未关闭」状态，"
            "须管理员在业务预警页面审核与关闭。仅在确有异常结论或用户明确要求时"
            "调用，不要臆测。"
        ),
        "parameters": {"type": "object", "properties": {
            "title": {"type": "string", "description": "预警主题，1~200 字符，如「3月完工率异常预警」"},
            "summary": {"type": "string", "description": "预警概述，一句话，1~500 字符，可省略"},
            "items": {"type": "array", "items": {"type": "object", "properties": {
                "content": {"type": "string", "description": "异常行摘要，1~500 字符"},
                "detail": {"type": "string", "description": "行明细（数值/口径/建议），1~8000 字符，可省略"},
            }, "required": ["content"]}, "description": "表体明细行，1~100 行"},
        }, "required": ["title", "items"]}}}


def build_data_api_tool_schema() -> dict:
    """save_data_api 工具 JSON Schema（2026-10-02 / 043 DDL；对话生成数据 API——
    把已注册视图/模板发布为对外只读 REST 端点，pending→管理面审核→active）。"""
    return {"type": "function", "function": {
        "name": DATA_API_TOOL_NAME,
        "description": (
            "把已注册的数据视图或 SQL 模板发布为一个对外只读 REST 数据接口"
            "（外部系统凭 API Key 调用，按调用者权限行级过滤）。仅在用户明确要求"
            "『做成接口/开放给外部系统/API 调用/与系统对接』时调用。只能引用"
            " list_views / run_template 里出现过的对象，禁止自造 SQL。接口生成后"
            "为「待审核」状态，须管理员在「开发 → 数据 API」审核通过并授权调用方"
            "后才可被外部调用，请向用户说明该状态，不要声称接口已立即可用。"
        ),
        "parameters": {"type": "object", "properties": {
            "name": {"type": "string", "description": "接口中文名，≤64 字"},
            "code": {"type": "string", "description": "URL 标识，^[a-z0-9_-]{2,64}$，小写，如 po-progress"},
            "description": {"type": "string", "description": "用途说明，外部开发者会看到，可省略"},
            "source_type": {"type": "string", "enum": ["view", "template"]},
            "datasource_id": {"type": "integer", "description": "数据源标识（list_views 返回）"},
            "view_id": {"type": "integer", "description": "source_type=view 时必填"},
            "template_code": {"type": "string", "description": "source_type=template 时必填"},
            "params": {"type": "array", "description": "参数声明（模板参数或视图列过滤）", "items": {
                "type": "object", "properties": {
                    "name": {"type": "string"}, "type": {"type": "string",
                        "description": "string/int/float/bool/date，默认 string"},
                    "required": {"type": "boolean"}, "desc": {"type": "string"},
                    "from_column": {"type": "string", "description": "视图源过滤列（必须来自该视图注册列）"}},
                "required": ["name"]}},
            "method": {"type": "string", "enum": ["GET", "POST"], "description": "默认 GET"},
            "max_rows": {"type": "integer", "description": "单次行上限，默认 100，硬顶 1000"},
        }, "required": ["name", "code", "source_type", "datasource_id"]}}}


def build_mcp_conn_tool_schema() -> dict:
    """save_mcp_connection 工具 JSON Schema（2026-10-02 / 043 DDL；对话生成 MCP
    连接——作用域只能来自当前用户可见集，生成即启用并一次性回明文密钥+配置片段）。"""
    return {"type": "function", "function": {
        "name": MCP_CONN_TOOL_NAME,
        "description": (
            "为用户生成一个 MCP 连接：把有权限的数据视图打包成可供 Qoder/Claude/"
            "CodeBuddy/Cursor 等客户端直连的 MCP 服务（按归属用户权限动态收敛、"
            "行级过滤自动生效、全部只读）。仅在用户明确要求『生成 MCP 连接/让我在"
            " IDE 里连数据/给某用户开连接』时调用。作用域只能来自本轮已看到的"
            "视图/模板，禁止越权；为他人生成需管理员权限。密钥仅生成当次完整显示。"
        ),
        "parameters": {"type": "object", "properties": {
            "name": {"type": "string", "description": "连接名称，≤64 字"},
            "code": {"type": "string", "description": "URL 标识，^[a-z0-9_-]{2,64}$，小写"},
            "view_ids": {"type": "array", "items": {"type": "integer"},
                "description": "作用域视图 id 清单（留空=本人全部可见视图）"},
            "template_codes": {"type": "array", "items": {"type": "string"},
                "description": "作用域模板编码清单，可省略"},
            "datasource_ids": {"type": "array", "items": {"type": "integer"},
                "description": "整数据源作用域（与 view_ids 同时给出时取交集）"},
            "owner_user_name": {"type": "string",
                "description": "仅管理员可填：为该用户名代开连接；非管理员传入将被拒绝"},
            "max_rows": {"type": "integer", "description": "单次行上限，默认 100，硬顶 1000"},
            "expire_days": {"type": "integer", "description": "有效期天数，默认 90"},
            "note": {"type": "string", "description": "备注，可省略"},
        }, "required": ["name", "code"]}}}


def build_data_scope_tool_schema() -> dict:
    """save_data_scope 工具 JSON Schema（2026-10-03；对话登记数据权限绑定——
    给指定用户在指定数据源上登记 stock/dept 行级过滤值集；覆盖式，空数组=解绑）。"""
    return {"type": "function", "function": {
        "name": DATA_SCOPE_TOOL_NAME,
        "description": (
            "为指定用户登记数据源数据权限（行级过滤绑定）：绑定后该用户在此数据源"
            "的查询、MCP 连接、数据 API 取数都会按值集自动过滤（stock=仓库等范围"
            "值；dept=部门 id，含子树展开）。仅在用户明确要求『给某用户设置/绑定"
            "数据权限/数据范围』时调用。stock 值集必须来自该数据源已登记范围列"
            "视图内的真实值（可先经 run_template/list_views 确认，传错会返回候选"
            "值集提示）；dept 值集为部门 id 整数。覆盖式：同数据源同类型重复登记"
            "=整体替换；scope_values 传空数组=解绑。绑定即生效。"
        ),
        "parameters": {"type": "object", "properties": {
            "user_name": {"type": "string", "description": "目标用户名（登录名），如 刘凯"},
            "datasource_id": {"type": "integer", "description": "数据源标识（list_views 返回）"},
            "scope_type": {"type": "string", "enum": ["stock", "dept"],
                "description": "stock=仓库等范围值；dept=部门"},
            "scope_values": {"type": "array",
                "description": "stock=范围值字符串数组；dept=部门 id 整数数组；空数组=解绑",
                "items": {}},
        }, "required": ["user_name", "datasource_id", "scope_type", "scope_values"]}}}


def build_user_pref_tool_schema() -> dict:
    """save_user_pref 工具 JSON Schema（2026-09-11；key 建议清单内嵌 description）。"""
    return {"type": "function", "function": {
        "name": USER_PREF_TOOL_NAME,
        "description": (
            "保存用户偏好（跨会话长期记忆）。当用户在对话中明确表达了可固化的"
            "个人偏好（如回复语言、称呼、默认数据源、常用口径、输出格式）时调用"
            "本工具：key 从建议清单取或按命名规则新建，value 用一句简洁陈述。"
            "保存后该偏好会注入用户后续所有会话。仅在用户明确表达或确认偏好时"
            "调用，不要臆测。建议 key：reply_language（回复语言）/ nickname（称呼）"
            "/ default_datasource（默认数据源）/ preferred_metric（常用口径）"
            "/ output_format（输出格式偏好）。"
        ),
        "parameters": {"type": "object", "properties": {
            "key": {"type": "string", "description": "偏好键：小写字母开头的 a-z0-9_ 组合，1~64 字符"},
            "value": {"type": "string", "description": "偏好值：一句简洁陈述，1~2000 字符"},
        }, "required": ["key", "value"]}}}


def build_memory_tool_schema() -> dict:
    """save_memory 工具 JSON Schema（2026-09-11；一句事实型陈述，非全文摘抄）。"""
    return {"type": "function", "function": {
        "name": MEMORY_TOOL_NAME,
        "description": (
            "保存对话记忆（跨会话长期记忆）。当对话产生值得跨会话记住的事实性结论"
            "（用户确认的口径/偏好之外的事实、业务结论、常用查询路径、重要数据的"
            "准确数值等）时调用本工具：content 用一句简洁、自包含的事实陈述"
            "（脱离本对话也能看懂），系统会向量化并在该用户后续会话按语义检索注入。"
            "仅在确有长期价值时调用，不要保存临时性/过程性信息，不要臆测。"
        ),
        "parameters": {"type": "object", "properties": {
            "content": {"type": "string", "description": "记忆内容：一句自包含的事实陈述，1~2000 字符"},
        }, "required": ["content"]}}}


def build_recall_tool_schema() -> dict:
    """recall_memory 工具 JSON Schema（批次 N+2；ADK load_memory 对照，只读检索）。"""
    return {"type": "function", "function": {
        "name": RECALL_TOOL_NAME,
        "description": (
            "检索该用户的跨会话长期记忆（此前对话中确认过的口径、业务结论、"
            "常用查询路径等事实）。当需要回忆相关背景、或用户问起之前记过的内容时"
            "调用本工具：query 用与要回忆内容语义相近的短语，可换词多次检索；"
            "返回匹配条目与相似度分数。本轮已自动注入的记忆无需重复检索。"
        ),
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "检索短语：与要回忆的内容语义相近，1~200 字符"},
        }, "required": ["query"]}}}


def build_web_search_tool_schema() -> dict:
    """web_search 工具 JSON Schema（联网搜索；下发闸由 chat_service 三闸决定）。"""
    return {"type": "function", "function": {
        "name": WEB_SEARCH_TOOL_NAME,
        "description": (
            "联网搜索：查询互联网公开信息（新闻动态、行业资讯、公开事实）。"
            "返回标题、链接与摘要列表，你应基于结果回答并注明来源；"
            "结果之外的开放信息不要编造。ERP/企业内部数据请勿使用本工具。"
            "单次搜索信息有限：重要主题应从财务、高管言论、产业链、竞品等不同角度"
            "换用多组关键词多次检索，交叉印证后再作答或产出报告。"
            "摘要只是检索线索：当某条结果对回答很关键、而摘要信息不足以支撑结论时，"
            "必须对该结果的 url 调用 read_web_page 读取整页正文后再作答，"
            "不要仅凭摘要下结论。"
        ),
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "搜索关键词，1~100 字符"},
        }, "required": ["query"]}}}


def build_read_web_page_tool_schema() -> dict:
    """read_web_page 工具 JSON Schema（2.1.66：打开网页读正文；与 web_search 同闸）。"""
    return {"type": "function", "function": {
        "name": READ_WEB_PAGE_TOOL_NAME,
        "description": (
            "打开网页并读取正文文本：url 必须是 web_search 结果中出现过的公开 http(s) 链接，"
            "需要某条搜索结果的详细内容（新闻正文、公告全文、文档说明）时调用本工具，"
            "基于读到的正文回答并注明来源；读不到或内容为空时如实说明并换其他来源，"
            "不得编造网页内容。企业内网/需要登录的页面无法读取。每次只读一个 url。"
            "正文超长时自动分页：响应含 next_offset 时，携带 offset=next_offset 继续调用"
            "本工具直至读完全文，读完全文前不得按部分内容下结论。"
        ),
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string", "description": "要读取的网页地址（公开 http/https 链接，来自 web_search 结果或用户消息）"},
            "offset": {"type": "integer", "description": "续读偏移：上一页响应的 next_offset 原样回传；首页不传"},
        }, "required": ["url"]}}}


def build_read_skill_tool_schema() -> dict:
    """read_skill 工具 JSON Schema（#128 技能指令按需读取；下发闸=本轮清单非空）。"""
    return {"type": "function", "function": {
        "name": READ_SKILL_TOOL_NAME,
        "description": (
            "读取本轮已激活技能的指令全文（SKILL.md 正文）。code 必须与"
            "技能清单中列出的 code 完全一致：需要执行某技能的指令时，先调用"
            "本工具获取全文，再严格按指令执行；未获取指令前不得臆测技能行为。"
            "超长指令自动分页：响应含 next_cursor 时，携带其原值继续调用本工具"
            "直至读完全文，读完全文前不得按部分内容执行。"
        ),
        "parameters": {"type": "object", "properties": {
            "code": {"type": "string", "description": "技能 code，须与技能清单中的 code 完全一致"},
            "cursor": {"type": "string", "description": "续读游标：上一页响应的 next_cursor 原样回传；首页不传"},
        }, "required": ["code"]}}}


def build_local_file_tool_schema() -> dict:
    """read_local_file 工具 JSON Schema（049：执行期本地文件/目录读取）。"""
    return {"type": "function", "function": {
        "name": LOCAL_FILE_TOOL_NAME,
        "description": (
            "读取用户电脑上的文件或列出目录内容（只读）。path 为绝对路径（如 D:\\…，"
            "取用户提供的路径，不要编造）。桌面客户端（文件代理）在线时，用户电脑上"
            "的文件可直接读取；离线时只能读服务器本机文件——报「路径不存在」通常"
            "意味着文件在用户电脑而桌面客户端未连接，此时提醒用户打开桌面客户端"
            "并登录即可，不要让用户复制粘贴文件内容，也不要反复对同一路径重试。"
            "典型场景：用户挂载了目录引用附件（文件名以 / 结尾的清单）、实体上传的"
            "服务端文件（附件条目带【服务端路径】）或消息中出现本机绝对路径（如 D:\\…），"
            "需要自动查看该文件夹里有什么、读取其中文件内容时调用本工具。用法："
            "目录路径用 mode=list 列出内容清单；文件路径用 mode=read 读取内容"
            "（txt/md/csv/json/代码等文本、docx、doc、xlsx/xls、pdf、pptx 均可，"
            "doc 为启发式提取可能不完整，扫描版 pdf 无文本层不支持；图片/压缩包等"
            "二进制不支持解析）。"
            "整目录精读必须用 mode=batch：一次调用即递归读取目录下全部文件（含子目录，"
            "全格式解析），path 应指向包含全部待读内容的根目录（一次调用即覆盖全部子目录），"
            "禁止对各个子目录分别调用 batch；响应含 next_cursor 时必须立即再次调用并原样"
            "回传 cursor=…，连续翻页直到 next_cursor 消失（全部读完后）再总结/交付，"
            "不要逐文件单读、不要读一部分就交差。"
            "长文件正文分页返回（单页约 2 万字符）：响应含 next_cursor 时必须再次"
            "调用并传 offset=<next_cursor> 续读，直到读完全部内容再作答，不要基于"
            "部分正文下结论。附件登记条目可能带【本机绝对路径】或【目录绝对路径】"
            "（桌面客户端登记的磁盘真实路径）——条目带绝对路径时直接按其调用本工具，"
            "目录引用按「目录绝对路径的上一级 + 相对路径」拼接即完整路径，"
            "均不要向用户询问路径；仅当条目不带任何绝对路径时才先向用户询问。"
            "附件登记涉及的目录已自动获得只读授权（无需向用户逐次确认），"
            "对这些目录及其子路径的 list/read/batch 直接执行即可。"
        ),
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "本机绝对路径（目录或文件），如 D:\\知识库\\报告"},
            "mode": {"type": "string", "enum": ["auto", "list", "read", "batch"],
                     "description": "list=列目录清单；read=读文件内容；batch=整目录递归批量精读（全部文件一次性解析，按 cursor 连续翻页）；auto=按路径类型自动（默认）"},
            "offset": {"type": "integer", "description":
                       "文件正文分页续读的字符偏移（传上次响应 next_cursor 的值；仅 mode=read 需要续读时使用）"},
            "cursor": {"type": "string", "description":
                       "批量精读续读游标（上次 batch 响应 next_cursor 原样回传，如 \"12:0\"；仅 mode=batch 使用）"},
        }, "required": ["path"]}}}


def build_write_local_file_tool_schema() -> dict:
    """2.1.51 本地写文件工具 schema（full 档位专属，_asm_permission_mode_tools 补发）：
    root + files[{path, content}] → 建目录并写 UTF-8 文件；执行层 permission_mode 二次闸。"""
    return {"type": "function", "function": {
        "name": WRITE_LOCAL_FILE_TOOL_NAME,
        "description": (
            "在本机磁盘上创建文件夹并写入文件（写操作，仅「完全控制」档位可用）。"
            "典型场景：用户要求把分析结果落成本地 wiki/ 知识库目录、生成 Markdown/"
            "HTML/CSV/JSON 等文件、在磁盘上整理目录结构。注意：本工具写本机磁盘文件，"
            "与 save_kb_doc（写平台向量知识库）是两回事——用户要「本地 wiki/文件夹/"
            "目录/文件落盘」时必须用本工具。用法：path=写入根目录（本机绝对路径，"
            "可不存在，多级目录自动创建）；files=文件数组，每项 {path: 相对根目录的"
            "文件路径（可含子目录，如 \"wiki/索引.md\"），content: 文件全文 UTF-8 文本}"
            "；单次最多 30 个文件、单文件 ≤6 万字符，超出请分多次调用。全部写完后"
            "在回复中列出实际生成的目录树与文件清单。写入实际发生在用户正在使用的"
            "电脑上：桌面客户端连接时会弹出确认窗（展示写入根目录与文件清单），"
            "用户选择「允许本次 / 本会话全部允许 / 拒绝」后才落盘；返回 status=error"
            " 且 message 含「拒绝」时表示用户已拒绝本次写入——请勿重试同一路径，"
            "先与用户确认写入意图或调整方案。"
        ),
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "写入根目录（本机绝对路径），如 D:\\知识库\\IATF16949\\wiki"},
            "files": {"type": "array", "description": "要写入的文件数组，目录不存在自动创建",
                      "items": {"type": "object", "properties": {
                          "path": {"type": "string", "description": "相对根目录的文件路径，可含子目录"},
                          "content": {"type": "string", "description": "文件全文（UTF-8 文本）"},
                      }, "required": ["path", "content"]}},
            "overwrite": {"type": "boolean", "description": "同名文件是否覆盖（默认 true）"},
        }, "required": ["path", "files"]}}}


# ---------------------------------------------------------------------------
# 参数二次校验（不信 LLM 传参，§7.2；StrictInt 语义=拒 bool/数字字符串，共享约定 30）
# ---------------------------------------------------------------------------


def _strict_int(value: Any) -> Optional[int]:
    """StrictInt 语义：仅接受真 int（拒 bool/浮点/数字字符串），不合返回 None。"""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _args_public(args: Dict[str, Any]) -> Dict[str, Any]:
    """参数脱敏摘要（D4-11：仅入参键值；字符串值截断 ≤50 字符）。"""
    public: Dict[str, Any] = {}
    for key, value in args.items():
        if isinstance(value, str):
            public[key] = value[:_ARG_VALUE_MAX_CHARS] + ("…" if len(value) > _ARG_VALUE_MAX_CHARS else "")
        elif isinstance(value, dict):
            public[key] = {
                k: (v[:_ARG_VALUE_MAX_CHARS] + ("…" if len(v) > _ARG_VALUE_MAX_CHARS else "") if isinstance(v, str) else v)
                for k, v in value.items()
            }
        else:
            public[key] = value
    return public


def _pre_error(message: str) -> Dict[str, Any]:
    return {"code": BizCode.PARAM_INVALID, "message": message, "retryable": False}


def _optional_offset(parsed: Dict[str, Any]) -> tuple:
    """offset 可选参数校验（2026-09-11 数据自愈翻页）：缺省 0；
    合法返回 (offset, None)，非法返回 (None, pre_error dict)。上限 1e8 防呆。"""
    raw = parsed.get("offset")
    if raw is None:
        return 0, None
    value = _strict_int(raw)
    if value is None or value < 0 or value > 100_000_000:
        return None, _pre_error("工具参数格式错误：offset 必须为非负整数")
    return value, None


def describe_call(
    db: Session, tool_call: ToolCall, mcp_registry: Optional[Dict[str, Dict[str, Any]]] = None
) -> CallPreview:
    """tool_call → 校验结论 + tool_start 素材（display/脱敏 args）。不打 ERP。

    #127：mcp_registry 命中（MCP 注册工具）→ args 仅做 dict 形状校验后透传
    （深度校验归远程服务器，值脱敏走 args_public 统一口径）；registry 未命中
    的 mcp_* 调用与未知工具同口径 40001（fail-closed）。
    """
    name = str(tool_call.name or "")
    mcp_entry = (mcp_registry or {}).get(name)
    if mcp_entry is not None:
        raw = (tool_call.arguments_raw or "").strip()
        try:
            parsed_mcp = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            return CallPreview(
                name=name, args={}, display=f"正在调用 MCP 工具 {mcp_entry['tool_name']}…",
                args_public={}, pre_error=_pre_error("工具参数格式错误"),
            )
        if not isinstance(parsed_mcp, dict):
            return CallPreview(
                name=name, args={}, display=f"正在调用 MCP 工具 {mcp_entry['tool_name']}…",
                args_public={}, pre_error=_pre_error("工具参数格式错误"),
            )
        return CallPreview(
            name=name, args=parsed_mcp,
            display=f"正在调用 MCP 工具 {mcp_entry['tool_name']}…",
            args_public=_args_public(parsed_mcp), mcp=mcp_entry,
        )
    if name not in TOOL_NAMES and name not in (
        COMMAND_TOOL_NAME, WEB_SEARCH_TOOL_NAME, READ_WEB_PAGE_TOOL_NAME,
        REPORT_TOOL_NAME, READ_SKILL_TOOL_NAME,
        KB_DOC_TOOL_NAME, USER_PREF_TOOL_NAME, MEMORY_TOOL_NAME, RECALL_TOOL_NAME,
        SKILL_TOOL_NAME, INSTALL_SKILL_TOOL_NAME, ALERT_TOOL_NAME,
        DATA_API_TOOL_NAME, MCP_CONN_TOOL_NAME, DATA_SCOPE_TOOL_NAME,
        TASK_TOOL_NAME,
        LOCAL_FILE_TOOL_NAME, WRITE_LOCAL_FILE_TOOL_NAME,
    ):
        return CallPreview(
            name=name or "unknown",
            args={},
            display=f"正在调用 {name or '未知工具'}…",
            args_public={},
            pre_error=_pre_error("工具不存在"),
        )

    # arguments_raw → dict（空串按 {} 宽容；解析失败 40001，§7.2）
    raw = (tool_call.arguments_raw or "").strip()
    try:
        parsed = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        return CallPreview(
            name=name, args={}, display=f"正在调用 {name}…", args_public={},
            pre_error=_pre_error("工具参数格式错误"),
        )
    if not isinstance(parsed, dict):
        return CallPreview(
            name=name, args={}, display=f"正在调用 {name}…", args_public={},
            pre_error=_pre_error("工具参数格式错误"),
        )

    def _view_display(view_id: Optional[int]) -> Optional[DatasourceView]:
        if view_id is None:
            return None
        view = db.get(DatasourceView, view_id)
        if view is None or view.status != "active":
            return None
        return view

    if name == "list_views":
        return CallPreview(name=name, args={}, display="正在查看可用视图…", args_public={})

    # 迭代 10 / T10：submit_write_command 形状校验（必填键存在性；值域细校
    # 由 command_executor handler.validate 在起草期二次把关——不信 LLM 传参双道）
    if name == COMMAND_TOOL_NAME:
        work_order_no = parsed.get("work_order_no")
        qty = parsed.get("qty")
        if (
            not isinstance(work_order_no, str)
            or not work_order_no.strip()
            or qty is None
            or isinstance(qty, bool)
            or not isinstance(qty, (int, float, str))
        ):
            return CallPreview(
                name=name, args={}, display="正在起草写入命令…",
                args_public=_args_public(parsed),
                pre_error=_pre_error("工具参数格式错误：work_order_no/qty 必填"),
            )
        remark = parsed.get("remark")
        args = {
            "work_order_no": work_order_no.strip(),
            "qty": qty,
            "remark": str(remark) if remark is not None else None,
        }
        return CallPreview(
            name=name, args=args, display="正在起草写入命令…",
            args_public=_args_public(args),
        )

    # 迭代 11：web_search 形状校验（query 必填非空字符串；注入过滤由 execute
    # _finish 统一覆盖——外部网页内容是 prompt 注入主战场）
    if name == WEB_SEARCH_TOOL_NAME:
        query = parsed.get("query")
        if not isinstance(query, str) or not query.strip():
            return CallPreview(
                name=name, args={}, display="正在联网搜索…",
                args_public=_args_public(parsed),
                pre_error=_pre_error("工具参数格式错误：query 必填"),
            )
        query = query.strip()[:200]
        return CallPreview(
            name=name, args={"query": query}, display="正在联网搜索…",
            args_public=_args_public({"query": query}),
        )

    # 2.1.66：read_web_page 形状校验（url 必填 http(s)；长度 ≤2048）
    if name == READ_WEB_PAGE_TOOL_NAME:
        url = parsed.get("url")
        if not isinstance(url, str) or not url.strip():
            return CallPreview(
                name=name, args={}, display="正在打开网页…",
                args_public=_args_public(parsed),
                pre_error=_pre_error("工具参数格式错误：url 必填"),
            )
        url = url.strip()[:2048]
        if not url.lower().startswith(("http://", "https://")):
            return CallPreview(
                name=name, args={}, display="正在打开网页…",
                args_public=_args_public(parsed),
                pre_error=_pre_error("工具参数格式错误：url 必须是 http/https 开头的网页地址"),
            )
        return CallPreview(
            name=name, args={"url": url, "offset": _optional_offset(parsed)[0]},
            display="正在打开网页…",
            args_public=_args_public({"url": url}),
        )

    # ADK 对照收口 #128：read_skill 形状校验（code 必填非空字符串，截 ≤50 与
    # skill code 形态上限同宽；是否在本轮清单内由 execute 以 skill_codes 闸把关）
    # codex 对照 C-1：cursor 可选续读游标（十进制字符偏移 ≤9 位；非法/负数 40001）
    if name == READ_SKILL_TOOL_NAME:
        code = parsed.get("code")
        if not isinstance(code, str) or not code.strip():
            return CallPreview(
                name=name, args={}, display="正在读取技能指令…",
                args_public=_args_public(parsed),
                pre_error=_pre_error("工具参数格式错误：code 必填"),
            )
        code = code.strip()[:50]
        args: Dict[str, Any] = {"code": code}
        cursor_raw = parsed.get("cursor")
        if cursor_raw is not None:
            if not isinstance(cursor_raw, str) or not re.fullmatch(r"\d{1,9}", cursor_raw.strip()):
                return CallPreview(
                    name=name, args={"code": code}, display="正在读取技能指令…",
                    args_public=_args_public(parsed),
                    pre_error=_pre_error("工具参数格式错误：cursor 须为上一页返回的非负整数偏移"),
                )
            args["cursor"] = int(cursor_raw.strip())
        return CallPreview(
            name=name, args=args, display="正在读取技能指令…",
            args_public=dict(args),
        )

    # 049：read_local_file 形状校验（path 必填非空 ≤500 字符；mode 枚举；实际
    # 存在性/读取失败由 local_file_service 结构化返回，describe 不打磁盘）
    if name == LOCAL_FILE_TOOL_NAME:
        path_arg = parsed.get("path")
        if not isinstance(path_arg, str) or not path_arg.strip():
            return CallPreview(
                name=name, args={}, display="正在读取本地文件…",
                args_public=_args_public(parsed),
                pre_error=_pre_error("工具参数格式错误：path 必填"),
            )
        path_arg = path_arg.strip()[:500]
        mode_arg = parsed.get("mode") or "auto"
        if mode_arg not in ("auto", "list", "read", "batch"):
            return CallPreview(
                name=name, args={"path": path_arg}, display="正在读取本地文件…",
                args_public={"path": path_arg[:50]},
                pre_error=_pre_error("工具参数格式错误：mode 仅支持 auto / list / read / batch"),
            )
        offset_arg, off_err = _optional_offset(parsed)
        if off_err is not None:
            return CallPreview(
                name=name, args={"path": path_arg}, display="正在读取本地文件…",
                args_public={"path": path_arg[:50]},
                pre_error=off_err,
            )
        # 2.1.49 批量精读续读游标："文件序号:文件内字符偏移"（首页不传）
        cursor_arg: Optional[str] = None
        if mode_arg == "batch":
            cursor_raw = parsed.get("cursor")
            if cursor_raw is not None:
                if not isinstance(cursor_raw, str) or not re.fullmatch(
                        r"\d{1,9}:\d{1,9}", cursor_raw.strip()):
                    return CallPreview(
                        name=name, args={"path": path_arg}, display="正在批量读取本地目录…",
                        args_public={"path": path_arg[:50]},
                        pre_error=_pre_error("工具参数格式错误：cursor 须为上次响应 next_cursor 原样回传（形如 \"12:0\"）"),
                    )
                cursor_arg = cursor_raw.strip()
        args = {"path": path_arg, "mode": mode_arg}
        if offset_arg:
            args["offset"] = offset_arg
        if cursor_arg:
            args["cursor"] = cursor_arg
        return CallPreview(
            name=name, args=args,
            display=("正在列出本地目录…" if mode_arg == "list"
                     else "正在批量读取本地目录…" if mode_arg == "batch"
                     else "正在读取本地文件…"),
            args_public={"path": path_arg[:50], "mode": mode_arg},
        )

    # 2.1.51 write_local_file 形状校验（path/files 轻校验——深度校验越界/限额由
    # local_file_service.write_files 结构化返回；content 全文不进 args_public）
    if name == WRITE_LOCAL_FILE_TOOL_NAME:
        wpath_arg = parsed.get("path")
        if not isinstance(wpath_arg, str) or not wpath_arg.strip():
            return CallPreview(
                name=name, args={}, display="正在写入本地文件…",
                args_public={},
                pre_error=_pre_error("工具参数格式错误：path 必填（写入根目录，本机绝对路径）"),
            )
        wfiles = parsed.get("files")
        if not isinstance(wfiles, list) or not wfiles:
            return CallPreview(
                name=name, args={"path": wpath_arg.strip()[:50]}, display="正在写入本地文件…",
                args_public={"path": wpath_arg.strip()[:50]},
                pre_error=_pre_error("工具参数格式错误：files 必填（非空数组，每项 {path, content}）"),
            )
        for i, item in enumerate(wfiles, 1):
            if not isinstance(item, dict) or not str(item.get("path") or "").strip():
                return CallPreview(
                    name=name, args={"path": wpath_arg.strip()[:50]}, display="正在写入本地文件…",
                    args_public={"path": wpath_arg.strip()[:50]},
                    pre_error=_pre_error(f"工具参数格式错误：files[{i}].path 必填"),
                )
        overwrite_arg = parsed.get("overwrite")
        args_w = {"path": wpath_arg.strip()[:500], "files": wfiles}
        if isinstance(overwrite_arg, bool):
            args_w["overwrite"] = overwrite_arg
        return CallPreview(
            name=name, args=args_w, display="正在写入本地文件…",
            args_public={"path": wpath_arg.strip()[:50], "file_count": len(wfiles)},
        )

    # 2026-09-08：save_report 形状校验（title 非空、html 须为完整 HTML 文档且
    # 不超上限；html 全文不进 args_public/回填，防上下文与审计刷屏）。
    # 2026-09-14：format=md 分支——html 字段承载 Markdown 全文，豁免完整文档校验。
    if name == REPORT_TOOL_NAME:
        title = parsed.get("title")
        html = parsed.get("html")
        fmt = parsed.get("format") or "html"
        if fmt not in ("html", "md"):
            return CallPreview(
                name=name, args={"title": title[:50] + "…" if isinstance(title, str) and len(title) > 50 else (title if isinstance(title, str) else "")},
                display="正在生成报告产物…", args_public={},
                pre_error=_pre_error("工具参数格式错误：format 仅支持 html / md"),
            )
        if not isinstance(title, str) or not title.strip() or not isinstance(html, str) or not html.strip():
            return CallPreview(
                name=name, args={}, display="正在生成报告产物…",
                args_public={"title": title[:50] + "…" if isinstance(title, str) and len(title) > 50 else (title if isinstance(title, str) else "")},
                pre_error=_pre_error("工具参数格式错误：title/html 必填"),
            )
        title = title.strip()[:100]
        body_text = html.strip()
        if fmt == "html":
            head = body_text[:200].lower()
            if "<!doctype html" not in head and "<html" not in head:
                return CallPreview(
                    name=name, args={"title": title}, display="正在生成报告产物…",
                    args_public={"title": title},
                    pre_error=_pre_error("工具参数格式错误：html 须为以 <!DOCTYPE html> 开头的完整文档（Markdown 文档请传 format=\"md\"）"),
                )
        if len(body_text) > _REPORT_HTML_MAX_CHARS:
            return CallPreview(
                name=name, args={"title": title}, display="正在生成报告产物…",
                args_public={"title": title},
                pre_error=_pre_error(f"工具参数格式错误：html 超长（>{_REPORT_HTML_MAX_CHARS} 字符）"),
            )
        return CallPreview(
            name=name, args={"title": title, "html": body_text, "format": fmt},
            display="正在生成报告产物…", args_public={"title": title},
        )

    # 2026-09-10：save_kb_doc 形状校验（kb_base_id 整数、file_name 非空、content
    # 非空且不超上限；content 全文不进 args_public，防上下文与审计刷屏）
    if name == KB_DOC_TOOL_NAME:
        kb_base_id = _strict_int(parsed.get("kb_base_id"))
        file_name = parsed.get("file_name")
        content = parsed.get("content")
        if kb_base_id is None or kb_base_id < 1:
            return CallPreview(
                name=name, args={}, display="正在保存知识文档…",
                args_public=_args_public(parsed),
                pre_error=_pre_error("工具参数格式错误：kb_base_id 必须为正整数"),
            )
        if not isinstance(file_name, str) or not file_name.strip():
            return CallPreview(
                name=name, args={"kb_base_id": kb_base_id}, display="正在保存知识文档…",
                args_public={"kb_base_id": kb_base_id},
                pre_error=_pre_error("工具参数格式错误：file_name 必填"),
            )
        if not isinstance(content, str) or not content.strip():
            return CallPreview(
                name=name, args={"kb_base_id": kb_base_id, "file_name": file_name.strip()[:80]},
                display="正在保存知识文档…",
                args_public={"kb_base_id": kb_base_id, "file_name": file_name.strip()[:80]},
                pre_error=_pre_error("工具参数格式错误：content 必填"),
            )
        if len(content) > _KB_DOC_MD_MAX_CHARS:
            return CallPreview(
                name=name, args={"kb_base_id": kb_base_id, "file_name": file_name.strip()[:80]},
                display="正在保存知识文档…",
                args_public={"kb_base_id": kb_base_id, "file_name": file_name.strip()[:80]},
                pre_error=_pre_error(f"工具参数格式错误：content 超长（>{_KB_DOC_MD_MAX_CHARS} 字符）"),
            )
        args_kb = {
            "kb_base_id": kb_base_id,
            "file_name": file_name.strip()[:80],
            "content": content,
        }
        return CallPreview(
            name=name, args=args_kb, display="正在保存知识文档…",
            args_public={"kb_base_id": kb_base_id, "file_name": file_name.strip()[:80]},
        )

    # 2026-09-18：save_skill 形状校验（code 白名单正则同 skill_package、description
    # 非空不超上限、content 非空不超上限；content 全文不进 args_public，防上下文
    # 与审计刷屏）
    # 2026-10-02（043）：save_data_api / save_mcp_connection 直通解析（宽松校验：
    # 严谨校验在 execute 分支与服务层——describe_call 只负责把 args 带进执行层；
    # 缺分支会 fall-through 到 run_template 的必填校验，导致 args 被清空 + 40001）
    # 2026-10-03：save_data_scope 同口径直通
    if name in (DATA_API_TOOL_NAME, MCP_CONN_TOOL_NAME, DATA_SCOPE_TOOL_NAME):
        if not isinstance(parsed, dict):
            parsed = {}
        display = {
            DATA_API_TOOL_NAME: "正在生成数据 API…",
            MCP_CONN_TOOL_NAME: "正在生成 MCP 连接…",
            DATA_SCOPE_TOOL_NAME: "正在登记数据权限绑定…",
        }[name]
        return CallPreview(name=name, args=parsed, display=display,
                           args_public=_args_public(parsed))

    if name == SKILL_TOOL_NAME:
        code_s = parsed.get("code")
        desc_s = parsed.get("description")
        content_s = parsed.get("content")
        code_norm = code_s.strip() if isinstance(code_s, str) else ""
        if not _SKILL_CODE_RE.fullmatch(code_norm):
            return CallPreview(
                name=name, args={}, display="正在生成技能包…",
                args_public=_args_public(parsed),
                pre_error=_pre_error(
                    "工具参数格式错误：code 须为小写字母/数字/中划线"
                    "（首位字母或数字，≤50 字符）"
                ),
            )
        desc_norm = desc_s.strip() if isinstance(desc_s, str) else ""
        if not desc_norm:
            return CallPreview(
                name=name, args={"code": code_norm}, display="正在生成技能包…",
                args_public={"code": code_norm},
                pre_error=_pre_error("工具参数格式错误：description 必填"),
            )
        desc_norm = desc_norm[:_SKILL_DESC_MAX_CHARS]
        if not isinstance(content_s, str) or not content_s.strip():
            return CallPreview(
                name=name, args={"code": code_norm}, display="正在生成技能包…",
                args_public={"code": code_norm},
                pre_error=_pre_error("工具参数格式错误：content 必填"),
            )
        if len(content_s) > _SKILL_CONTENT_MAX_CHARS:
            return CallPreview(
                name=name, args={"code": code_norm}, display="正在生成技能包…",
                args_public={"code": code_norm},
                pre_error=_pre_error(
                    f"工具参数格式错误：content 超长（>{_SKILL_CONTENT_MAX_CHARS} 字符）"
                ),
            )
        return CallPreview(
            name=name, args={"code": code_norm, "description": desc_norm,
                             "content": content_s},
            display="正在生成技能包…", args_public={"code": code_norm},
        )

    # 2026-10-17（048）：install_skill 形状校验——code/market_file 严格二选一；
    # 形态细则（市场文件白名单正则）由服务端 _market_zip_path 承担并回显可用包清单
    if name == INSTALL_SKILL_TOOL_NAME:
        code_s = parsed.get("code")
        file_s = parsed.get("market_file")
        code_norm = code_s.strip().lower() if isinstance(code_s, str) else ""
        file_norm = file_s.strip() if isinstance(file_s, str) else ""
        if bool(code_norm) == bool(file_norm):
            return CallPreview(
                name=name, args={}, display="正在安装技能包…",
                args_public=_args_public(parsed),
                pre_error=_pre_error(
                    "工具参数格式错误：须二选一传 code（小写字母/数字/中划线）"
                    "或 market_file（形如 my-skill.zip 的市场文件名）"
                ),
            )
        if code_norm:
            if not _SKILL_CODE_RE.fullmatch(code_norm):
                return CallPreview(
                    name=name, args={}, display="正在安装技能包…",
                    args_public=_args_public(parsed),
                    pre_error=_pre_error(
                        "工具参数格式错误：code 须为小写字母/数字/中划线"
                        "（首位字母或数字，≤50 字符）"
                    ),
                )
            return CallPreview(
                name=name, args={"code": code_norm},
                display="正在安装技能包…", args_public={"code": code_norm},
            )
        if not _MARKET_ZIP_NAME_RE.fullmatch(file_norm.lower()):
            return CallPreview(
                name=name, args={}, display="正在安装技能包…",
                args_public=_args_public(parsed),
                pre_error=_pre_error(
                    "工具参数格式错误：market_file 须为市场目录内的裸文件名"
                    "（小写字母/数字/中划线，≤50 字符，.zip 结尾，不含路径分隔符）"
                ),
            )
        return CallPreview(
            name=name, args={"market_file": file_norm},
            display="正在安装技能包…", args_public={"market_file": file_norm},
        )

    # 2.1.76：save_task 形状校验（name/input_text 必填与长度、schedule_type 域内、
    # schedule 必须为对象；调度语义（hours/time/weekday）交 task_service
    # .validate_schedule 单点校验，与 HTTP 建任务同源不另立口径）
    if name == TASK_TOOL_NAME:
        t_name = parsed.get("name")
        t_input = parsed.get("input_text")
        t_type = parsed.get("schedule_type")
        t_sched = parsed.get("schedule")
        t_entry = parsed.get("app_entry_id")
        if not isinstance(t_name, str) or not t_name.strip():
            return CallPreview(
                name=name, args={}, display="正在创建定时任务…",
                args_public=_args_public(parsed),
                pre_error=_pre_error("工具参数格式错误：name 必填"),
            )
        if not isinstance(t_input, str) or not t_input.strip():
            return CallPreview(
                name=name, args={}, display="正在创建定时任务…",
                args_public={"name": t_name.strip()[:_TASK_NAME_MAX_CHARS]},
                pre_error=_pre_error("工具参数格式错误：input_text 必填（每次执行要发给智能体的指令）"),
            )
        if t_type not in _TASK_SCHEDULE_TYPES:
            return CallPreview(
                name=name, args={}, display="正在创建定时任务…",
                args_public={"name": t_name.strip()[:_TASK_NAME_MAX_CHARS]},
                pre_error=_pre_error(
                    "工具参数格式错误：schedule_type 必须是 "
                    + "/".join(_TASK_SCHEDULE_TYPES)
                ),
            )
        if not isinstance(t_sched, dict):
            return CallPreview(
                name=name, args={}, display="正在创建定时任务…",
                args_public={"name": t_name.strip()[:_TASK_NAME_MAX_CHARS]},
                pre_error=_pre_error("工具参数格式错误：schedule 必须是对象（如 {\"time\":\"08:00\"}）"),
            )
        try:
            t_entry_id = None if t_entry in (None, "") else int(t_entry)
        except (TypeError, ValueError):
            return CallPreview(
                name=name, args={}, display="正在创建定时任务…",
                args_public={"name": t_name.strip()[:_TASK_NAME_MAX_CHARS]},
                pre_error=_pre_error("工具参数格式错误：app_entry_id 必须是整数"),
            )
        t_name_norm = t_name.strip()[:_TASK_NAME_MAX_CHARS]
        return CallPreview(
            name=name,
            args={
                "name": t_name_norm, "schedule_type": t_type,
                "schedule": t_sched,
                "input_text": t_input.strip()[:_TASK_INPUT_MAX_CHARS],
                "app_entry_id": t_entry_id,
            },
            display=f"正在创建定时任务「{t_name_norm[:40]}」…",
            args_public={"name": t_name_norm, "schedule_type": t_type, "schedule": t_sched},
        )

    # 2026-09-20：save_alert 形状校验（title 必填≤200；items 1~100 行、content
    # 必填≤500、detail 可选≤8000；summary 可选≤500。表体全文不进 args_public，
    # 防上下文与审计刷屏——args_public 仅带 title 与行数）
    if name == ALERT_TOOL_NAME:
        title_a = parsed.get("title")
        if not isinstance(title_a, str) or not title_a.strip():
            return CallPreview(
                name=name, args={}, display="正在生成业务预警单…",
                args_public=_args_public(parsed),
                pre_error=_pre_error("工具参数格式错误：title 必填"),
            )
        title_a = title_a.strip()[:_ALERT_TITLE_MAX_CHARS]
        items_raw = parsed.get("items")
        if not isinstance(items_raw, list) or not items_raw:
            return CallPreview(
                name=name, args={"title": title_a}, display="正在生成业务预警单…",
                args_public={"title": title_a},
                pre_error=_pre_error("工具参数格式错误：items 必填（至少 1 行明细）"),
            )
        if len(items_raw) > _ALERT_ITEM_MAX_COUNT:
            return CallPreview(
                name=name, args={"title": title_a}, display="正在生成业务预警单…",
                args_public={"title": title_a},
                pre_error=_pre_error(
                    f"工具参数格式错误：items 超限（>{_ALERT_ITEM_MAX_COUNT} 行）"
                ),
            )
        items_norm: List[Dict[str, Any]] = []
        for idx, it in enumerate(items_raw, start=1):
            if not isinstance(it, dict):
                return CallPreview(
                    name=name, args={"title": title_a}, display="正在生成业务预警单…",
                    args_public={"title": title_a},
                    pre_error=_pre_error(f"工具参数格式错误：items[{idx}] 须为对象"),
                )
            content_i = it.get("content")
            if not isinstance(content_i, str) or not content_i.strip():
                return CallPreview(
                    name=name, args={"title": title_a}, display="正在生成业务预警单…",
                    args_public={"title": title_a},
                    pre_error=_pre_error(f"工具参数格式错误：items[{idx}].content 必填"),
                )
            item_norm: Dict[str, Any] = {
                "content": content_i.strip()[:_ALERT_ITEM_CONTENT_MAX_CHARS]
            }
            detail_i = it.get("detail")
            if detail_i is not None:
                if not isinstance(detail_i, str):
                    return CallPreview(
                        name=name, args={"title": title_a}, display="正在生成业务预警单…",
                        args_public={"title": title_a},
                        pre_error=_pre_error(
                            f"工具参数格式错误：items[{idx}].detail 须为字符串"
                        ),
                    )
                detail_i = detail_i.strip()
                if len(detail_i) > _ALERT_ITEM_DETAIL_MAX_CHARS:
                    return CallPreview(
                        name=name, args={"title": title_a}, display="正在生成业务预警单…",
                        args_public={"title": title_a},
                        pre_error=_pre_error(
                            f"工具参数格式错误：items[{idx}].detail 超长"
                            f"（>{_ALERT_ITEM_DETAIL_MAX_CHARS} 字符）"
                        ),
                    )
                if detail_i:
                    item_norm["detail"] = detail_i
            items_norm.append(item_norm)
        summary_a = parsed.get("summary")
        if summary_a is not None:
            if not isinstance(summary_a, str) or not summary_a.strip():
                return CallPreview(
                    name=name, args={"title": title_a}, display="正在生成业务预警单…",
                    args_public={"title": title_a},
                    pre_error=_pre_error("工具参数格式错误：summary 须为非空字符串或省略"),
                )
            summary_a = summary_a.strip()[:_ALERT_SUMMARY_MAX_CHARS]
        args_a: Dict[str, Any] = {"title": title_a, "items": items_norm}
        if summary_a:
            args_a["summary"] = summary_a
        return CallPreview(
            name=name, args=args_a, display="正在生成业务预警单…",
            args_public={"title": title_a, "item_count": len(items_norm)},
        )

    # 2026-09-11：save_user_pref 形状校验（key 白名单正则同 user_profile_service、
    # value 非空且不超上限；value 全文不进 args_public，防审计刷屏）
    if name == USER_PREF_TOOL_NAME:
        key = parsed.get("key")
        value = parsed.get("value")
        key_norm = key.strip() if isinstance(key, str) else ""
        if not user_profile_service.PROFILE_KEY_RE.fullmatch(key_norm):
            return CallPreview(
                name=name, args={}, display="正在保存用户偏好…",
                args_public=_args_public(parsed),
                pre_error=_pre_error("工具参数格式错误：key 须为小写字母开头的 a-z0-9_ 组合，1~64 字符"),
            )
        if not isinstance(value, str) or not value.strip():
            return CallPreview(
                name=name, args={"key": key_norm}, display="正在保存用户偏好…",
                args_public={"key": key_norm},
                pre_error=_pre_error("工具参数格式错误：value 必填"),
            )
        if len(value) > _USER_PREF_VALUE_MAX_CHARS:
            return CallPreview(
                name=name, args={"key": key_norm}, display="正在保存用户偏好…",
                args_public={"key": key_norm},
                pre_error=_pre_error(f"工具参数格式错误：value 超长（>{_USER_PREF_VALUE_MAX_CHARS} 字符）"),
            )
        return CallPreview(
            name=name, args={"key": key_norm, "value": value.strip()},
            display="正在保存用户偏好…", args_public={"key": key_norm},
        )

    # 2026-09-11：save_memory 形状校验（content 非空且不超上限；content 全文不进
    # args_public，防审计刷屏——args_public 仅带字符数）
    if name == MEMORY_TOOL_NAME:
        content_mem = parsed.get("content")
        if not isinstance(content_mem, str) or not content_mem.strip():
            return CallPreview(
                name=name, args={}, display="正在保存对话记忆…",
                args_public={},
                pre_error=_pre_error("工具参数格式错误：content 必填"),
            )
        content_mem = content_mem.strip()
        if len(content_mem) > _MEMORY_CONTENT_MAX_CHARS:
            return CallPreview(
                name=name, args={}, display="正在保存对话记忆…",
                args_public={"content_chars": len(content_mem)},
                pre_error=_pre_error(
                    f"工具参数格式错误：content 超长（>{_MEMORY_CONTENT_MAX_CHARS} 字符）"
                ),
            )
        return CallPreview(
            name=name, args={"content": content_mem}, display="正在保存对话记忆…",
            args_public={"content_chars": len(content_mem)},
        )

    # 批次 N+2：recall_memory 形状校验（query 非空且不超上限；query 非敏感，
    # args_public 直通审计）
    if name == RECALL_TOOL_NAME:
        query_r = parsed.get("query")
        if not isinstance(query_r, str) or not query_r.strip():
            return CallPreview(
                name=name, args={}, display="正在检索对话记忆…",
                args_public={},
                pre_error=_pre_error("工具参数格式错误：query 必填"),
            )
        query_r = query_r.strip()
        if len(query_r) > _RECALL_QUERY_MAX_CHARS:
            return CallPreview(
                name=name, args={}, display="正在检索对话记忆…",
                args_public={"query": query_r},
                pre_error=_pre_error(
                    f"工具参数格式错误：query 超长（>{_RECALL_QUERY_MAX_CHARS} 字符）"
                ),
            )
        return CallPreview(
            name=name, args={"query": query_r}, display="正在检索对话记忆…",
            args_public={"query": query_r},
        )

    if name in ("get_view_schema", "query_view"):
        view_id = _strict_int(parsed.get("view_id"))
        if view_id is None:
            return CallPreview(
                name=name, args={}, display=f"正在调用 {name}…",
                args_public=_args_public(parsed),
                pre_error=_pre_error("工具参数格式错误：view_id 必须为整数"),
            )
        limit = 20
        if name == "query_view" and parsed.get("limit") is not None:
            maybe_limit = _strict_int(parsed.get("limit"))
            if maybe_limit is None or maybe_limit < 1:
                return CallPreview(
                    name=name, args={}, display=f"正在调用 {name}…",
                    args_public=_args_public(parsed),
                    pre_error=_pre_error("工具参数格式错误：limit 必须为正整数"),
                )
            limit = maybe_limit  # >100 由公共核心按 100 执行且 truncated=true（D4-4 裁剪语义非报错）
        offset = 0
        if name == "query_view":
            offset, offset_err = _optional_offset(parsed)
            if offset_err is not None:
                return CallPreview(
                    name=name, args={}, display=f"正在调用 {name}…",
                    args_public=_args_public(parsed),
                    pre_error=offset_err,
                )
        view = _view_display(view_id)
        if name == "get_view_schema":
            display = f"正在查看 {view.display_name} 结构…" if view else "正在查看视图结构…"
            return CallPreview(name=name, args={"view_id": view_id}, display=display,
                               args_public={"view_id": view_id})
        display = f"正在查询 {view.display_name}…" if view else "正在查询视图…"
        return CallPreview(
            name=name, args={"view_id": view_id, "limit": limit, "offset": offset},
            display=display, args_public={"view_id": view_id, "limit": limit, "offset": offset})

    # 2026-09-10 表直查：datasource_id 必填整数；query_table 另要求 table 非空字符串
    # （表名白名单形态细校归执行层 _validate_table_name，此处只做形状把关）
    if name in ("list_tables", "query_table"):
        ds_id = _strict_int(parsed.get("datasource_id"))
        if ds_id is None:
            return CallPreview(
                name=name, args={}, display=f"正在调用 {name}…",
                args_public=_args_public(parsed),
                pre_error=_pre_error("工具参数格式错误：datasource_id 必须为整数"),
            )
        limit = 20
        if name == "query_table" and parsed.get("limit") is not None:
            maybe_limit = _strict_int(parsed.get("limit"))
            if maybe_limit is None or maybe_limit < 1:
                return CallPreview(
                    name=name, args={}, display=f"正在调用 {name}…",
                    args_public=_args_public(parsed),
                    pre_error=_pre_error("工具参数格式错误：limit 必须为正整数"),
                )
            limit = maybe_limit  # >100 由公共核心按 100 执行且 truncated=true
        offset = 0
        if name == "query_table":
            offset, offset_err = _optional_offset(parsed)
            if offset_err is not None:
                return CallPreview(
                    name=name, args={}, display="正在直读数据表…",
                    args_public=_args_public(parsed),
                    pre_error=offset_err,
                )
        if name == "query_table":
            table = parsed.get("table")
            if not isinstance(table, str) or not table.strip():
                return CallPreview(
                    name=name, args={}, display="正在直读数据表…",
                    args_public=_args_public(parsed),
                    pre_error=_pre_error("工具参数格式错误：table 必填"),
                )
            table = table.strip()[:300]
            display = "正在直读数据表…"
            args = {"datasource_id": ds_id, "table": table, "limit": limit, "offset": offset}
            return CallPreview(
                name=name, args=args, display=display,
                args_public={"datasource_id": ds_id, "table": table, "limit": limit,
                             "offset": offset})
        if name == "list_tables":
            raw_kw = parsed.get("keyword")
            if raw_kw is not None and not isinstance(raw_kw, str):
                return CallPreview(
                    name=name, args={"datasource_id": ds_id}, display="正在查看数据表清单…",
                    args_public=_args_public(parsed),
                    pre_error=_pre_error("工具参数格式错误：keyword 必须为字符串"),
                )
            keyword = (raw_kw or "").strip()[:60] or None
            display = (
                f"正在按「{keyword}」查看数据表清单…" if keyword else "正在查看数据表清单…"
            )
            args = {"datasource_id": ds_id, "keyword": keyword}
            return CallPreview(name=name, args=args, display=display,
                               args_public={"datasource_id": ds_id, "keyword": keyword})

    # run_template：template_code 必填字符串、params 必填 dict
    template_code = parsed.get("template_code")
    params = parsed.get("params")
    if not isinstance(template_code, str) or not template_code.strip() or not isinstance(params, dict):
        return CallPreview(
            name=name, args={}, display="正在执行模板…",
            args_public=_args_public(parsed),
            pre_error=_pre_error("工具参数格式错误：template_code/params 必填"),
        )
    template_code = template_code.strip()
    template = (
        db.query(SqlTemplate)
        .filter(SqlTemplate.code == template_code)
        .order_by(SqlTemplate.id.asc())
        .first()
    )
    display = f"正在执行 {template.name}…" if template else "正在执行模板…"
    return CallPreview(
        name=name,
        args={"template_code": template_code, "params": params},
        display=display,
        args_public={"template_code": template_code, "params": _args_public(params)},
    )


# ---------------------------------------------------------------------------
# 结果双轨（D4-6）：≤4000 字符摘要截断 + 注入过滤（D4-12）
# ---------------------------------------------------------------------------


def _selfheal_fields(payload: Dict[str, Any]) -> None:
    """数据自愈提示（2026-09-11）：数据不全面时给 LLM 明确的继续查询路径。
    截断 → 注入 next_offset 续查坐标与用法；0 行 → 注入换口径/换工具的排查路径。
    原位注入 payload（仅 query_view/query_table 携带 offset 字段的调用方）。"""
    if not payload.get("truncated"):
        if int(payload.get("row_count") or 0) == 0:
            payload["hint"] = (
                "查询成功但返回 0 行：可能是该视图/表口径与问题不符、隐含筛选过严或该期间无数据。"
                "请先用 get_view_schema 核对列结构与取值口径，或改用 run_template 按固化口径查询，"
                "或用 list_tables 发现其他表后 query_table 直查；多角度尝试后仍无数据时如实告知用户，"
                "严禁编造数据。"
            )
        return
    offset = int(payload.get("offset") or 0)
    row_count = int(payload.get("row_count") or 0)
    next_offset = offset + row_count
    payload["next_offset"] = next_offset
    payload["hint"] = (
        f"本次返回第 {offset + 1}~{next_offset} 行，结果未取完。"
        f"分析需要更多数据时，用相同参数加 offset={next_offset} 继续查询；"
        "已足够回答时不必取全量。"
    )


def _truncate_for_llm(payload: Dict[str, Any]) -> str:
    """紧凑 JSON 摘要，整体 ≤tool_result_max_chars（4000）：超限从尾部砍 rows 采样
    直至达标并置 truncated_for_llm=true；仍超限（极端列元数据）剔除采样行兜底。
    序列化后先过 redact_secrets（B-1）：工具结果进 LLM 的唯一漏斗，上游返回中的
    密钥/令牌在计量与采样前即脱敏（只缩短不改语义，不影响截断判定）。"""
    text = redact_secrets(json.dumps(payload, ensure_ascii=False))
    limit = settings.tool_result_max_chars
    if len(text) <= limit:
        return text
    trimmed = dict(payload)
    trimmed["truncated_for_llm"] = True
    for key in ("rows", "views", "tables"):
        sample = list(trimmed.get(key) or [])
        while sample and len(json.dumps(trimmed, ensure_ascii=False)) > limit:
            sample = sample[:-1]
            trimmed[key] = sample
    text = json.dumps(trimmed, ensure_ascii=False)
    if len(text) > limit:
        # 极端兜底：采样清空后仍超限（列元数据膨胀），仅保留状态字段。
        # note 沿用 payload 自带文案（数据类工具=已落表格卡片的如实表述）；payload 无
        # note 说明本次调用不落表格卡片（list_tables/list_views/get_view_schema 等），
        # 此时若仍写「已呈现给用户」即为虚假陈述（会话 24880 实证：模型据此放弃表发现）。
        minimal = {
            "status": trimmed.get("status"),
            "row_count": trimmed.get("row_count"),
            "truncated": trimmed.get("truncated"),
            "truncated_for_llm": True,
            "note": trimmed.get("note") or (
                "结果超出模型单次读取上限，明细已省略且未生成表格卡片；"
                "请按 hint 缩小查询范围（关键词/limit/offset）后重试"
            ),
        }
        text = json.dumps(minimal, ensure_ascii=False)
    return text


_TABLE_GROUPS_MAX = 40
_TABLE_HINT_RESERVE = 320


def _table_module(name: str) -> str:
    """ERP 表模块前缀（T_<模块>_<对象> 命名惯例）：T_SFC_OperRPT → T_SFC；
    dbo.T_QC_Inspect → T_QC；不足两段时取整体。"""
    bare = str(name).split(".")[-1]
    parts = bare.split("_")
    return "_".join(parts[:2]) if len(parts) >= 2 else bare


def _build_table_digest(
    data: Dict[str, Any], *, ds_id: int, ds_code: Optional[str], keyword: Optional[str]
) -> Dict[str, Any]:
    """list_tables 结果压缩（会话 24880 病灶：1715 个表名 ≈3.4 万字符远超 4000 预算，
    整份清单被 _truncate_for_llm 极端兜底清空，模型一个表名都没拿到、误判为「清单已
    呈现给用户」，退化成翻页猜表名并连撞 40401，轮次耗尽后无产出物）。

    口径：①表名以纯字符串数组承载（同预算下密度约为对象数组的 4 倍，行数估计对
    表发现无用）；②先给模块前缀分布摘要，模型据此判断该库有哪些业务域；
    ③表名按剩余预算逐条装填，装不下的如实声明并给出带 keyword 的续查路径。
    装填后总长必然 ≤tool_result_max_chars，不经 _truncate_for_llm 二次裁剪。"""
    tables = data.get("tables") or []
    total = int(data.get("total_count") or len(tables))
    groups: Dict[str, int] = {}
    for t in tables:
        prefix = _table_module(t.get("name") or "")
        groups[prefix] = groups.get(prefix, 0) + 1
    ordered = sorted(groups.items(), key=lambda kv: (-kv[1], kv[0]))
    payload: Dict[str, Any] = {
        "status": "ok",
        "datasource_id": ds_id,
        "datasource_code": ds_code,
        "keyword": keyword,
        "table_count": len(tables),
        "total_tables": total,
        "modules": [{"prefix": p, "tables": n} for p, n in ordered[:_TABLE_GROUPS_MAX]],
        "tables": [],
        "note": "本工具只发现表名，不返回数据行、不生成表格卡片",
    }
    if len(ordered) > _TABLE_GROUPS_MAX:
        payload["modules_more"] = len(ordered) - _TABLE_GROUPS_MAX
    # hint 长度先按预留额度计入，装填后改写为实际文案（只会更短，预算安全）
    base_len = len(
        json.dumps({**payload, "hint": "x" * _TABLE_HINT_RESERVE}, ensure_ascii=False)
    )
    budget = max(0, settings.tool_result_max_chars - base_len)
    names = [str(t.get("name")) for t in tables]
    shown: List[str] = []
    used = 0
    for name in names:
        cost = len(name) + 4  # 双引号 + 逗号 + 数组开销
        if used + cost > budget:
            break
        shown.append(name)
        used += cost
    payload["tables"] = shown
    prefixes = "/".join(p for p, _ in ordered[:6])
    if not shown:
        if keyword:
            payload["hint"] = (
                f"关键词「{keyword}」在数据源 {ds_code or ds_id} 未命中任何表（全库 {total} 表）。"
                + (f"可换模块前缀细查：{prefixes}；" if prefixes else "")
                + "或去掉 keyword 回看模块分布。"
            )
        else:
            payload["hint"] = (
                f"该数据源（{ds_code or ds_id}）无可见基础表。请改用其他数据源或先注册视图。"
            )
    elif len(shown) < len(names):
        payload["hint"] = (
            f"本次命中 {len(names)} 表，受模型单次读取上限仅列出前 {len(shown)} 个表名"
            f"（按表名排序）。要继续发现，带 keyword 分批细查（子串匹配表名），"
            f"如按上方模块前缀：{prefixes}；已列出的表用 query_table 直查数据。"
        )
    else:
        payload["hint"] = (
            f"表名已全部列出（{len(shown)} 个{'，关键词 ' + keyword if keyword else ''}，"
            f"全库 {total} 表）。需要的数据没有已注册视图覆盖时，用 query_table 直查这些表。"
        )
    return payload


def _filter_injection(
    db: Session,
    *,
    user: CurrentUser,
    session_id: int,
    tool: str,
    target: Optional[str],
    text: str,
) -> str:
    """注入过滤（D4-12）：命中片段替换「[已过滤]」+ security.injection 审计
    （detail 不含原始命中内容——防审计表成为注入载体，仅记片段 sha256 前 12 位）。"""
    filtered = text
    for index, pattern in enumerate(_INJECTION_RES):
        hits: List[str] = []

        def _repl(match: re.Match, _hits: List[str] = hits) -> str:
            _hits.append(match.group(0))
            return "[已过滤]"

        filtered = pattern.sub(_repl, filtered)
        for fragment in hits:
            write_audit(
                db,
                action="security.injection",
                user_id=user.id,
                target=f"tool:{tool}",
                detail={
                    "tool": tool,
                    "target": target,
                    "pattern_idx": index,
                    "operator": user.username,
                    "session_id": session_id,
                    "fragment_sha256_12": hashlib.sha256(fragment.encode("utf-8")).hexdigest()[:12],
                },
            )
    return filtered


# ---------------------------------------------------------------------------
# tool.invoke 审计（R4-10 六要素，不含凭据/行内容/SQL 全文）
# ---------------------------------------------------------------------------


def _audit_invoke(
    db: Session,
    *,
    user: CurrentUser,
    session_id: int,
    preview: CallPreview,
    datasource: Optional[str],
    view_or_template: Optional[str],
    row_count: int,
    truncated: bool,
    latency_ms: int,
    result: Any,
) -> None:
    write_audit(
        db,
        action="tool.invoke",
        user_id=user.id,
        target=f"tool:{preview.name}",
        detail={
            "session_id": session_id,
            "tool": preview.name,
            "args": preview.args_public,
            "datasource": datasource,
            "target_object": view_or_template,
            "row_count": row_count,
            "truncated": truncated,
            "latency_ms": latency_ms,
            "result": result,
            "operator": user.username,
        },
    )


# ---------------------------------------------------------------------------
# 执行编排
# ---------------------------------------------------------------------------


def _error_outcome(
    preview: CallPreview,
    *,
    code: int,
    message: str,
    retryable: bool,
    latency_ms: int,
    detail: Optional[Dict[str, Any]] = None,
) -> ToolOutcome:
    """失败结构化回填（D4-6③，V1.6 §4.3 口径：禁堆栈透出）。
    message 过 redact_secrets（B-1）：MCP 上游错误文本等可能携带密钥材料。

    detail（GLM 大屏批次）：执行器 BizError.data 的 {"target","statement"} 直通
    客户端与 LLM——企业场景必须能回答「哪个对象失败、为什么、哪条语句」，
    仅有 code + 「查询未完成」不可接受（语句已由执行器保证零参数值、零凭据）。
    """
    message = redact_secrets(message)
    error: Dict[str, Any] = {"code": code, "message": message, "retryable": retryable}
    if isinstance(detail, dict):
        for key in ("target", "statement"):
            value = detail.get(key)
            if isinstance(value, str) and value.strip():
                error[key] = redact_secrets(value[:400])
    payload = {"status": "error", "error": error}
    return ToolOutcome(
        tool=preview.name,
        status="error",
        content_for_llm=json.dumps(payload, ensure_ascii=False),
        display=preview.display,
        args_public=preview.args_public,
        latency_ms=latency_ms,
        error=error,
    )


async def _execute_template(
    db: Session,
    user: CurrentUser,
    session_id: int,
    preview: CallPreview,
    scope_ds_id: Optional[int] = None,
) -> tuple:
    """run_template 执行（T03 接入 D4-10 管线；返回 (outcome, result, ds_code, tpl_code)）。

    分发：模板不存在/已停用 → 结构化 40001 回填（D4-10⑤）→ ds 桶应用层计数
    （D4-5，与 query_view 同桶）→ template_executor 执行 → 结果走 D4-6 双轨
    （artifact + ≤4000 字符摘要，与 query_view 同形复用）。
    迭代 8（D8-9③）：scope_ds_id 非 None 且模板归属其他数据源 → 结构化 40301 回填。
    迭代 10（T12/§8）：当前用户在该数据源的行级绑定范围经 scope_ctx 透传执行器
    （None=未绑定零改写；admin 不豁免同口径——对话数据面所见=绑定过滤结果），
    实际被改写视图名经 scope_sink 回填 ToolOutcome.scope_views 供 meta 留痕。
    """
    code = preview.args["template_code"]
    params = preview.args["params"]
    template = (
        db.query(SqlTemplate)
        .filter(SqlTemplate.code == code)
        .order_by(SqlTemplate.id.asc())
        .first()
    )
    if template is None:
        return (
            _error_outcome(preview, code=BizCode.PARAM_INVALID,
                           message=f"SQL 模板 {code} 不存在（可能已被删除），"
                                   "请改用已注册视图（list_views）或直接查数据表（list_tables/query_table）",
                           retryable=False, latency_ms=0,
                           detail={"target": f"模板 {code}"}),
            BizCode.PARAM_INVALID, None, code,
        )
    if template.status != "active":
        return (
            _error_outcome(preview, code=BizCode.PARAM_INVALID,
                           message=f"SQL 模板 {code}（{template.name}）已停用，无法执行",
                           retryable=False, latency_ms=0,
                           detail={"target": f"模板 {code}"}),
            BizCode.PARAM_INVALID, None, code,
        )
    if scope_ds_id is not None and int(template.datasource_id) != scope_ds_id:
        return (
            _error_outcome(preview, code=BizCode.PERMISSION_DENIED,
                           message=_SCOPE_DENIED_MESSAGE, retryable=False, latency_ms=0,
                           detail={"target": f"模板 {code}"}),
            BizCode.PERMISSION_DENIED, None, code,
        )
    ds = db.get(Datasource, template.datasource_id)
    if ds is None or ds.tenant_id != 1:
        return (
            _error_outcome(preview, code=BizCode.NOT_FOUND,
                           message=f"SQL 模板 {code} 所属数据源（id={template.datasource_id}）"
                                   "已不存在，请先重新配置数据源",
                           retryable=False, latency_ms=0,
                           detail={"target": f"模板 {code}"}),
            BizCode.NOT_FOUND, None, code,
        )
    # 迭代 13：数据源用户授权（第二道闸）——未授权数据源 → 结构化 40301 回填
    if not datasource_service.is_ds_use_allowed(db, user, int(template.datasource_id)):
        return (
            _error_outcome(preview, code=BizCode.PERMISSION_DENIED,
                           message=_DS_DENIED_MESSAGE, retryable=False, latency_ms=0,
                           detail={"target": f"模板 {code}"}),
            BizCode.PERMISSION_DENIED, None, code,
        )
    # ds 桶应用层计数（D4-5：与 query_view 同一桶，共享 ERP 压力闸门）
    allowed, _retry_after = sliding_allow(f"rl:ds:{user.id}", settings.ds_rate_limit_per_minute)
    if not allowed:
        return (
            _error_outcome(preview, code=BizCode.RATE_LIMITED,
                           message=f"查询太频繁了，请等待约 {_retry_after} 秒后再试",
                           retryable=True, latency_ms=0,
                           detail={"target": f"{ds.code} · 模板 {code}"}),
            BizCode.RATE_LIMITED, ds.code, code,
        )
    # 迭代 10（T12/§8）：行级过滤——当前用户在该数据源的绑定范围透传执行器
    # （resolve_scope 返回 None=未绑定，等价 scope_ctx=None 零改写路径）
    scope_ctx = data_scope_service.resolve_scope(db, user.id, int(template.datasource_id))
    scope_views: List[str] = []
    data = await template_executor.execute_template(
        db, template.datasource_id, int(template.id), params,
        scope_ctx=scope_ctx, scope_sink=scope_views,
    )
    # 双轨①：完整结果（≤100 行）自动转 artifact
    artifact_id = artifact_service.create_from_tool(
        db, user_id=user.id, session_id=session_id, title=template.name, data=data,
    )
    # 双轨②：LLM 只拿 ≤4000 字符摘要
    payload = {
        "status": "ok",
        "template": template.code,
        "name": template.name,
        "row_count": data["row_count"],
        "truncated": bool(data["truncated"]),
        "columns": [c.get("name") for c in data["columns"]],
        "rows": data["rows"],
        "note": "完整结果已以表格卡片呈现给用户",
    }
    return (
        ToolOutcome(
            tool=preview.name, status="ok",
            content_for_llm=_truncate_for_llm(payload),
            display=preview.display, args_public=preview.args_public,
            artifact_id=artifact_id,
            artifact_title=template.name,
            row_count=int(data["row_count"]),
            latency_ms=int(data["latency_ms"]),
            truncated=bool(data["truncated"]),
            scope_views=scope_views or None,
        ),
        "ok", ds.code, code,
    )


def _execute_command_draft(
    db: Session,
    user: CurrentUser,
    session_id: int,
    preview: CallPreview,
    *,
    agent_code: Optional[str],
    command_scene: Optional[str],
    permission_mode: str = "auto",
) -> ToolOutcome:
    """submit_write_command 执行（迭代 10 / T10）：起草落库 + 确认卡片素材上送。

    纵深防御两道（下发闸为第一道，本函数为第二道）：
    - command_scene 缺失（工具本不该被下发）或用户无 command:confirm 点
      → 结构化 40301 回填；
    - create_draft 内部白名单/参数校验失败（BizError 40001）→ 结构化回填，
      对话不中断（D4-13 同口径，零新增 HTTP 错误码）。
    成功 → ToolOutcome.confirm_card 携带 §7.12 卡片素材（含 confirm_token——
    仅此路径下发会话发起人；content_for_llm 只放 pending_confirm 摘要，不含 token）。
    """
    if preview.pre_error is not None:
        return _error_outcome(
            preview, code=preview.pre_error["code"],
            message=preview.pre_error["message"],
            retryable=bool(preview.pre_error.get("retryable")), latency_ms=0,
        )
    perms = set(getattr(user, "permissions", None) or set())
    if command_scene is None or "command:confirm" not in perms:
        return _error_outcome(
            preview, code=BizCode.PERMISSION_DENIED,
            message="当前账号未开通「受控命令」，请联系管理员",
            retryable=False, latency_ms=0,
        )
    try:
        draft = command_service.create_draft(
            db,
            scene_code=command_scene,
            params=preview.args,
            created_by=user.id,
            agent_code=agent_code,
            session_id=session_id,
            permission_mode=permission_mode,
        )
    except BizError as exc:
        logger.warning("命令起草被拒：scene=%s code=%s user=%s",
                       command_scene, exc.code, user.id)
        return _error_outcome(preview, code=exc.code, message=exc.message,
                              retryable=False, latency_ms=0)

    # 确认策略 allow 档（codex 对照 C-3）：免卡自动执行——复用 confirm_command
    # 全链（token/CAS/审计/执行）；执行异常降级回 pending 卡片由用户人工确认
    if draft.get("policy") == "allow":
        try:
            out = command_service.confirm_command(
                db, draft["id"], token=draft["confirm_token"],
                user_id=user.id, auto=True)
            receipt = out.get("result") if isinstance(out.get("result"), dict) else {}
            card = {
                "command_id": draft["command_id"],
                "command_pk": draft["id"],
                "scene_code": draft["scene_code"],
                "title": SCENE_TITLES.get(draft["scene_code"], draft["scene_code"]),
                "params": draft["params"],
                "status": out["status"],
                "result": receipt or None,
            }
            payload = {
                "status": out["status"],
                "command_id": draft["command_id"],
                "scene_code": draft["scene_code"],
                "auto_confirmed": True,
                "note": "该类命令在确认策略中为允许档，已按策略自动执行（无需人工确认）",
            }
            return ToolOutcome(
                tool=preview.name, status="ok",
                content_for_llm=json.dumps(payload, ensure_ascii=False),
                display=preview.display, args_public=preview.args_public,
                confirm_card=card,
            )
        except BizError:
            logger.warning("allow 档自动确认未成（降级人工卡片）：command=%s",
                           draft["command_id"])
        except Exception:  # noqa: BLE001 —— 自动链路任何意外都降级，不出卡不出错
            logger.exception("allow 档自动确认异常（降级人工卡片）：command=%s",
                             draft["command_id"])

    card = {
        "command_id": draft["command_id"],
        "command_pk": draft["id"],
        "scene_code": draft["scene_code"],
        "title": SCENE_TITLES.get(draft["scene_code"], draft["scene_code"]),
        "params": draft["params"],
        "preview": draft["preview"],
        "expire_at": draft["expire_at"],
        "confirm_token": draft["confirm_token"],
    }
    payload = {
        "status": "pending_confirm",
        "command_id": draft["command_id"],
        "scene_code": draft["scene_code"],
        "expire_at": draft["expire_at"],
        "note": "确认卡片已展示给用户；用户确认前命令不会执行，请勿重复提交相同命令",
    }
    return ToolOutcome(
        tool=preview.name, status="ok",
        content_for_llm=json.dumps(payload, ensure_ascii=False),
        display=preview.display, args_public=preview.args_public,
        confirm_card=card,
    )


def _load_kb_doc_status(doc_id: int) -> str:
    """save_kb_doc 同步管道处理后的终态回查（独立会话；异常/缺行回落 pending 保守文案）。"""
    db = SessionLocal()
    try:
        row = db.scalar(
            select(KbDoc.parse_status).where(KbDoc.tenant_id == 1, KbDoc.id == doc_id)
        )
        return str(row or "pending")
    except Exception:  # noqa: BLE001 —— 终态回查失败不阻断工具成功回填
        return "pending"
    finally:
        db.close()


async def execute(
    db: Session,
    user: CurrentUser,
    session_id: int,
    preview: CallPreview,
    scope_ds_id: Optional[int] = None,
    agent_code: Optional[str] = None,
    command_scene: Optional[str] = None,
    web_search_enabled: bool = False,
    report_tool_enabled: bool = False,
    kb_doc_tool_enabled: bool = False,
    user_pref_tool_enabled: bool = False,
    memory_tool_enabled: bool = False,
    skill_tool_enabled: bool = False,
    skill_install_tool_enabled: bool = False,
    alert_tool_enabled: bool = False,
    task_tool_enabled: bool = False,
    data_api_tool_enabled: bool = False,
    mcp_conn_tool_enabled: bool = False,
    data_scope_tool_enabled: bool = False,
    skill_codes: Optional[Dict[str, str]] = None,
    permission_mode: str = "auto",
) -> ToolOutcome:
    """工具执行编排：权限二次复核 → 校验结论 → 分发 → 双轨 → 注入过滤 → 审计。

    任何失败都返回 ToolOutcome（status='error'，结构化回填），不向 chat 循环抛异常；
    BizError（公共核心 40401/42901/50401/50402/50000）在此映射为结构化错误。
    迭代 8（D8-9③）：scope_ds_id 非 None（使用点作用域）→ 四工具对象归属复核，
    跨数据源对象 → 结构化 40301 回填；datasource:read 用户 scope_ds_id 恒 None 零变化。
    迭代 10（T10）：submit_write_command 走命令专用分支（不挂 datasource:read
    闸——命令链权限=command:confirm 单点；agent_code/command_scene 由 chat_service
    从 prepare 产物透传，存量调用方缺省 None 行为零变化）。
    迭代 11：web_search 走联网搜索专用分支（不挂 datasource:read 闸——搜索链
    权限=chat:web-search 单点；web_search_enabled 由 chat_service 从 prepare
    产物透传，存量调用方缺省 False 行为零变化）。
    迭代 12：save_report 授权改智能体维度单点（agent.report_enabled，与
    web_search 三闸解耦）；report_tool_enabled 由 chat_service 从 prepare
    产物透传，存量调用方缺省 False 行为零变化。
    ADK 对照收口 #128：read_skill 走技能指令按需读取分支（不挂 datasource:read
    闸——技能链授权=装配期 skill:{code}:use 使用点 + 本轮清单，skill_codes 由
    chat_service 从 prepare 产物透传，存量调用方缺省 None 行为零变化）。
    """
    started = time.monotonic()
    datasource_code: Optional[str] = None
    target_object: Optional[str] = None

    def _finish(outcome: ToolOutcome, *, audit_target: Optional[str] = None,
                result: Any = "ok") -> ToolOutcome:
        outcome.latency_ms = outcome.latency_ms or int((time.monotonic() - started) * 1000)
        # 迭代 8（D8-9④）：ds_code/tpl_code 随 outcome 上送 chat 循环汇总 tool_hits
        outcome.ds_code = datasource_code
        outcome.tpl_code = target_object if preview.name == "run_template" else None
        # 注入过滤（D4-12：序列化后、回填前单点执行，4 工具全覆盖）
        outcome.content_for_llm = _filter_injection(
            db, user=user, session_id=session_id, tool=preview.name,
            target=audit_target if audit_target is not None else target_object,
            text=outcome.content_for_llm,
        )
        _audit_invoke(
            db, user=user, session_id=session_id, preview=preview,
            datasource=datasource_code, view_or_template=target_object,
            row_count=outcome.row_count, truncated=outcome.truncated,
            latency_ms=outcome.latency_ms, result=result,
        )
        db.commit()
        return outcome

    def _scope_denied() -> ToolOutcome:
        """D8-9③：scope_ds_id 非 None 但对象为其他数据源 → 结构化 40301 回填。"""
        return _finish(
            _error_outcome(preview, code=BizCode.PERMISSION_DENIED,
                           message=_SCOPE_DENIED_MESSAGE, retryable=False, latency_ms=0),
            result=BizCode.PERMISSION_DENIED,
        )

    def _ds_denied() -> ToolOutcome:
        """迭代 13：对象归属数据源未授权给当前用户 → 结构化 40301 回填。"""
        return _finish(
            _error_outcome(preview, code=BizCode.PERMISSION_DENIED,
                           message=_DS_DENIED_MESSAGE, retryable=False, latency_ms=0),
            result=BizCode.PERMISSION_DENIED,
        )

    # 迭代 10 / T10：submit_write_command 命令专用分支（置于 datasource:read
    # 闸之前——命令链权限=command:confirm，与数据查询面正交；起草审计 command.draft
    # 由 command_service 落，tool.invoke 审计由 _finish 同口径落）
    if preview.name == COMMAND_TOOL_NAME:
        outcome = _execute_command_draft(
            db, user, session_id, preview,
            agent_code=agent_code, command_scene=command_scene,
            permission_mode=permission_mode,
        )
        return _finish(outcome, result="ok" if outcome.status == "ok" else (
            outcome.error or {}
        ).get("code"))

    # 迭代 11：web_search 联网搜索分支（置于 datasource:read 闸之前——搜索链
    # 权限=chat:web-search 单点，与数据查询面正交；此处复核注入闸两条件 =
    # 执行侧纵深防御，chat_service 注入期另有 provider 三闸单点）。
    # 纯网络调用经 to_thread 卸载（不阻塞事件循环，preview_executor 同口径）；
    # 失败结构化回填 50000（人话文案来自 web_search_service，对话不中断）
    if preview.name == WEB_SEARCH_TOOL_NAME:
        if not web_search_enabled or "chat:web-search" not in user.permissions:
            return _finish(
                _error_outcome(preview, code=BizCode.PERMISSION_DENIED,
                               message=_ERROR_MESSAGES_WEB_SEARCH, retryable=False, latency_ms=0),
                result=BizCode.PERMISSION_DENIED,
            )
        provider, max_results = web_search_service.resolve_provider(db)
        outcome_ws = await asyncio.to_thread(
            web_search_service.search, provider, preview.args["query"], max_results
        )
        rows_ws = outcome_ws.get("results") or []
        if outcome_ws.get("error"):
            return _finish(
                _error_outcome(preview, code=BizCode.INTERNAL_ERROR,
                               message=str(outcome_ws["error"]), retryable=False, latency_ms=0),
                result="web_search_unavailable",
            )
        payload_ws = {
            "status": "ok",
            "query": preview.args["query"],
            "row_count": len(rows_ws),
            "results": rows_ws,
            "note": ("回答须基于以上搜索结果并注明来源标题与链接；结果之外的开放信息不要编造。"
                     "某条结果对回答关键但摘要信息不足时，对其 url 调用 read_web_page 读取整页正文"),
        }
        return _finish(ToolOutcome(
            tool=preview.name, status="ok",
            content_for_llm=_truncate_for_llm(payload_ws),
            display=preview.display, args_public=preview.args_public,
            row_count=len(rows_ws),
        ), result=payload_ws)
    # 2.1.66：read_web_page 网页正文读取分支（与 web_search 同批同闸=chat:web-search
    # 权限点 ∧ 联网开关；执行侧复核同 web_search，SSRF/内容型护栏在 web_search_service）
    if preview.name == READ_WEB_PAGE_TOOL_NAME:
        url_arg = preview.args.get("url")
        if not isinstance(url_arg, str) or not url_arg.strip():
            return _finish(
                _error_outcome(preview, code=BizCode.INTERNAL_ERROR,
                               message="网页地址缺失，请重新调用并带上 url 参数", retryable=False, latency_ms=0),
                result="read_web_page_unavailable",
            )
        if not web_search_enabled or "chat:web-search" not in user.permissions:
            return _finish(
                _error_outcome(preview, code=BizCode.PERMISSION_DENIED,
                               message=_ERROR_MESSAGES_WEB_SEARCH, retryable=False, latency_ms=0),
                result=BizCode.PERMISSION_DENIED,
            )
        outcome_page = await asyncio.to_thread(
            web_search_service.read_web_page, url_arg
        )
        if outcome_page.get("error"):
            return _finish(
                _error_outcome(preview, code=BizCode.INTERNAL_ERROR,
                               message=str(outcome_page["error"]), retryable=False, latency_ms=0),
                result="read_web_page_unavailable",
            )
        content_full = str(outcome_page.get("content") or "")
        try:
            offset_page = int(preview.args.get("offset") or 0)
        except (TypeError, ValueError):
            offset_page = 0
        if offset_page > len(content_full):
            return _finish(
                _error_outcome(preview, code=BizCode.PARAM_INVALID,
                               message=f"offset 越界（正文共 {len(content_full)} 字符）",
                               retryable=False, latency_ms=0),
                result=BizCode.PARAM_INVALID,
            )
        paged_page = content_full[offset_page:offset_page + _WEB_PAGE_PAGE_CHARS]
        payload_page = {
            "status": "ok",
            "url": url_arg,
            "title": outcome_page.get("title") or "",
            "content": paged_page,
            "note": "回答须基于以上网页正文并注明来源；正文之外的开放信息不要编造",
        }
        if offset_page + len(paged_page) < len(content_full):
            next_page = offset_page + len(paged_page)
            payload_page["next_offset"] = next_page
            payload_page["note"] = (
                f"网页正文较长，分页返回（本次 {offset_page + 1}~{next_page}，"
                f"共 {len(content_full)} 字符）；请再次调用本工具并传 "
                f"offset={next_page} 续读，读完全部内容后再作答，"
                "不要基于部分正文下结论；回答须基于网页实际内容，"
                "未提供的信息不要编造"
            )
        elif offset_page > 0:
            payload_page["note"] = "网页正文已全部读取（续读完成），请基于以上内容总结/回答"
        # 专用序列化（不走 _truncate_for_llm——4000 上限会整体砍掉网页正文）；
        # 60K 页窗 < 60K 序列化硬顶，超限兜底截断不炸流
        content_json_page = redact_secrets(json.dumps(payload_page, ensure_ascii=False))
        if len(content_json_page) > _WEB_PAGE_RESULT_MAX_CHARS:
            content_json_page = _truncate_for_llm(payload_page)
        return _finish(ToolOutcome(
            tool=preview.name, status="ok",
            content_for_llm=content_json_page,
            display=preview.display, args_public=preview.args_public,
        ), result=payload_page)

        return _finish(ToolOutcome(
            tool=preview.name, status="ok",
            content_for_llm=_truncate_for_llm(payload_ws),
            display=preview.display, args_public=preview.args_public,
            row_count=len(rows_ws),
        ))

    # 迭代 12：save_report 报告产物分支（置于 datasource:read 闸之前——授权=
    # 智能体维度 agent.report_enabled 单点，与 web_search 三闸解耦；执行侧
    # 同口径复核；html/md 全文落 artifact.meta_json，不进 content_for_llm/审计）
    if preview.name == REPORT_TOOL_NAME:
        if not report_tool_enabled:
            return _finish(
                _error_outcome(preview, code=BizCode.PERMISSION_DENIED,
                               message=_ERROR_MESSAGES_REPORT, retryable=False, latency_ms=0),
                result=BizCode.PERMISSION_DENIED,
            )
        fmt = preview.args.get("format", "html")
        if fmt == "md":
            report_id = artifact_service.create_report(
                db, user_id=user.id, session_id=session_id,
                title=preview.args["title"], md=preview.args["html"],
            )
        else:
            report_id = artifact_service.create_report(
                db, user_id=user.id, session_id=session_id,
                title=preview.args["title"], html=preview.args["html"],
            )
        payload_report = {
            "status": "ok",
            "report_id": report_id,
            "title": preview.args["title"],
            "format": fmt,
            "note": ("Markdown 文档已生成并在对话中展示为卡片，用户可下载 .md 文件；"
                     "请向用户简述核心结论，不要在回复中重复粘贴全文"
                     if fmt == "md" else
                     "报告产物已生成并在对话中展示为卡片；请向用户简述报告核心结论，"
                     "不要在回复中重复粘贴 HTML 全文"),
        }
        return _finish(ToolOutcome(
            tool=preview.name, status="ok",
            content_for_llm=_truncate_for_llm(payload_report),
            display=preview.display, args_public=preview.args_public,
            artifact_id=report_id, artifact_title=preview.args["title"],
        ))

    # 2026-09-10：save_kb_doc 知识库写入分支（置于 datasource:read 闸之前——授权=
    # 智能体维度 agent.kb_write_enabled 单点闸，执行侧同口径复核；落库走
    # kb_service.save_kb_doc_from_tool 既有校验链，同步 to_thread 走管道
    # （解析→分块→嵌入→落库）后对话内立即可检索；content 全文不进审计/回填）
    if preview.name == KB_DOC_TOOL_NAME:
        if not kb_doc_tool_enabled:
            return _finish(
                _error_outcome(preview, code=BizCode.PERMISSION_DENIED,
                               message=_ERROR_MESSAGES_KB_DOC, retryable=False, latency_ms=0),
                result=BizCode.PERMISSION_DENIED,
            )
        doc_info = kb_service.save_kb_doc_from_tool(
            db, base_id=preview.args["kb_base_id"], file_name=preview.args["file_name"],
            content=preview.args["content"], operator_id=user.id,
        )
        db.commit()
        # 直通处理前先原子认领（pending→parsing，2026-09-10 竞态修复）：不认领则
        # 嵌入期间后台拾取循环会并行重跑同一文档，双 _persist_chunks 撞
        # UQ_kb_chunk_doc_seq 后把 done 覆写成 failed（doc 20806 实证）；
        # 认领失败=拾取循环已接手，跳过直通仅回读状态（note 兜底文案不变）
        if await asyncio.to_thread(kb_pipeline_service.claim_doc_by_id, doc_info["id"]):
            # 同步管道处理（进程内 fire-and-forget 拾取循环之外的单文档直通——
            # process_claimed_doc 自开 SessionLocal 且吞一切异常置 failed）
            await asyncio.to_thread(kb_pipeline_service.process_claimed_doc, doc_info)
        final_status = _load_kb_doc_status(doc_info["id"])
        payload_kb = {
            "status": "ok",
            "doc_id": doc_info["id"],
            "file_name": preview.args["file_name"].strip()[:80] + ".md",
            "parse_status": final_status,
            "note": ("文档已保存并完成向量化，可被知识库检索命中"
                     if final_status == "done" else
                     "文档已保存，向量化未完成（稍后自动重试），请勿声称已可检索"),
        }
        return _finish(ToolOutcome(
            tool=preview.name, status="ok",
            content_for_llm=_truncate_for_llm(payload_kb),
            display=preview.display, args_public=preview.args_public,
            row_count=1,
        ))

    # 2026-09-11：save_user_pref 用户偏好分支（置于 datasource:read 闸之前——授权=
    # 智能体维度 agent.user_pref_enabled 单点闸，执行侧同口径复核；落库走
    # user_profile_service.upsert_preference（key 白名单+value 上限校验同 REST 口径）；
    # value 全文不进审计/回填）
    if preview.name == USER_PREF_TOOL_NAME:
        if not user_pref_tool_enabled:
            return _finish(
                _error_outcome(preview, code=BizCode.PERMISSION_DENIED,
                               message=_ERROR_MESSAGES_USER_PREF, retryable=False, latency_ms=0),
                result=BizCode.PERMISSION_DENIED,
            )
        user_profile_service.upsert_preference(
            db, tenant_id=user.tenant_id, user_id=user.id,
            key=preview.args["key"], value=preview.args["value"],
        )
        db.commit()
        payload_pref = {
            "status": "ok",
            "key": preview.args["key"],
            "note": "偏好已保存，将注入该用户后续所有会话；请向用户确认已记住",
        }
        return _finish(ToolOutcome(
            tool=preview.name, status="ok",
            content_for_llm=_truncate_for_llm(payload_pref),
            display=preview.display, args_public=preview.args_public,
            row_count=1,
        ))

    # 2026-09-11：save_memory 对话记忆分支（置于 datasource:read 闸之前——授权=
    # 智能体维度 agent.memory_enabled 单点闸，执行侧同口径复核；落库走
    # chat_memory_service.remember 自管会话（to_thread 卸载嵌入推理，同
    # save_kb_doc 直通口径）；content 全文不进审计/回填）
    if preview.name == MEMORY_TOOL_NAME:
        if not memory_tool_enabled:
            return _finish(
                _error_outcome(preview, code=BizCode.PERMISSION_DENIED,
                               message=_ERROR_MESSAGES_MEMORY, retryable=False, latency_ms=0),
                result=BizCode.PERMISSION_DENIED,
            )
        memory_id = await asyncio.to_thread(
            chat_memory_service.remember,
            user.tenant_id, user.id, session_id, preview.args["content"],
        )
        payload_mem = {
            "status": "ok",
            "memory_id": memory_id,
            "note": "记忆已保存，将在该用户后续会话按语义检索注入；请向用户确认已记住",
        }
        return _finish(ToolOutcome(
            tool=preview.name, status="ok",
            content_for_llm=_truncate_for_llm(payload_mem),
            display=preview.display, args_public=preview.args_public,
            row_count=1,
        ))

    # 2026-09-18：save_skill 对话生成技能包分支（置于 datasource:read 闸之前——授权=
    # 智能体维度 agent.skill_write_enabled 单点闸，执行侧同口径复核；落库走
    # skill_service.save_skill_from_tool 既有校验链（parse→静态扫描→暂存→pending
    # 落库）；content 全文不进审计/回填。BizError（扫描未通过等）结构化回填原始
    # message——模型需据禁则内容自愈重试，不能吞成 50000 通用文案）
    # 2026-10-02（043）：save_data_api 对话生成数据 API 分支（置于 datasource:read
    # 闸之前——授权=智能体维度 agent.api_write_enabled 单点闸，执行侧同口径复核；
    # 落库走 data_api_service.create_api 既有校验链（越权防线/视图模板白名单/
    # 参数校验→pending）；BizError 结构化回填原始 message 供模型自愈）
    if preview.name == DATA_API_TOOL_NAME:
        if not data_api_tool_enabled:
            return _finish(
                _error_outcome(preview, code=BizCode.PERMISSION_DENIED,
                               message=_ERROR_MESSAGES_DATA_API, retryable=False, latency_ms=0),
                result=BizCode.PERMISSION_DENIED,
            )
        missing = [k for k in ("name", "code", "source_type", "datasource_id")
                   if not preview.args.get(k)]
        if missing:
            return _finish(
                _error_outcome(preview, code=BizCode.PARAM_INVALID,
                               message=f"参数缺失：{', '.join(missing)}（调用 save_data_api 时 name/code/source_type/datasource_id 必填）",
                               retryable=False, latency_ms=0),
                result=BizCode.PARAM_INVALID,
            )
        try:
            api_info = data_api_service.create_api(
                db,
                name=preview.args["name"], code=preview.args["code"],
                source_type=preview.args["source_type"],
                datasource_id=int(preview.args["datasource_id"]),
                user=user, ip="chat-tool",
                description=preview.args.get("description"),
                view_id=preview.args.get("view_id"),
                template_code=preview.args.get("template_code"),
                params=preview.args.get("params") or [],
                method=preview.args.get("method") or "GET",
                max_rows=int(preview.args.get("max_rows") or 100),
                created_source="chat",
            )
        except BizError as exc:
            return _finish(
                _error_outcome(preview, code=exc.code, message=exc.message,
                               retryable=False, latency_ms=0),
                result=exc.code,
            )
        db.commit()
        payload_api_gen = {
            "status": "ok",
            "kind": "data_api",
            "id": api_info["id"],
            "code": api_info["code"],
            "endpoint": api_info["endpoint"],
            "example_curl": "curl -H \"X-API-Key: <你的密钥>\" \"<base_url>" + api_info["endpoint"] + "\"",
            "note": ("数据 API 已生成并进入待审核状态，管理员在「开发 → 数据 API」"
                     "审核通过并授权调用方后，外部系统即可凭 API Key 调用；"
                     "请向用户说明该状态，不要声称接口已立即可用"),
        }
        return _finish(ToolOutcome(
            tool=preview.name, status="ok",
            content_for_llm=_truncate_for_llm(payload_api_gen),
            display=preview.display, args_public=preview.args_public,
            row_count=1,
        ))

    # 2026-10-02（043）：save_mcp_connection 对话生成 MCP 连接分支（同上闸口；
    # 落库走 mcp_conn_service.create_from_tool——作用域与归属用户可见集求交、
    # 越界项剔除并点名、代开需 mcpconn:manage；明文 Key 仅本次出现在结构化回填）
    if preview.name == MCP_CONN_TOOL_NAME:
        if not mcp_conn_tool_enabled:
            return _finish(
                _error_outcome(preview, code=BizCode.PERMISSION_DENIED,
                               message=_ERROR_MESSAGES_MCP_CONN, retryable=False, latency_ms=0),
                result=BizCode.PERMISSION_DENIED,
            )
        missing = [k for k in ("name", "code") if not preview.args.get(k)]
        if missing:
            return _finish(
                _error_outcome(preview, code=BizCode.PARAM_INVALID,
                               message=f"参数缺失：{', '.join(missing)}（调用 save_mcp_connection 时 name/code 必填）",
                               retryable=False, latency_ms=0),
                result=BizCode.PARAM_INVALID,
            )
        try:
            conn_info = mcp_conn_service.create_from_tool(
                db, user, "chat-tool",
                name=preview.args["name"], code=preview.args["code"],
                view_ids=preview.args.get("view_ids"),
                template_codes=preview.args.get("template_codes"),
                datasource_ids=preview.args.get("datasource_ids"),
                owner_username=preview.args.get("owner_user_name"),
                max_rows=int(preview.args.get("max_rows") or 100),
                expire_days=preview.args.get("expire_days"),
                note=preview.args.get("note"),
            )
        except BizError as exc:
            return _finish(
                _error_outcome(preview, code=exc.code, message=exc.message,
                               retryable=False, latency_ms=0),
                result=exc.code,
            )
        db.commit()
        payload_conn_gen = {
            "status": "ok",
            "kind": "mcp_conn",
            "id": conn_info["id"],
            "code": conn_info["code"],
            "endpoint": conn_info["endpoint"],
            "api_key_once": conn_info.get("api_key_once"),
            "effective_view_count": conn_info.get("effective_view_count"),
            "expire_at": conn_info.get("expire_at"),
            "note": ("MCP 连接已生成并启用：密钥仅本次完整显示；请把端点与密钥"
                     "交给用户粘贴到客户端 mcpServers 配置；作用域=归属用户实时"
                     "权限∩连接白名单，平台撤权即时生效"),
        }
        return _finish(ToolOutcome(
            tool=preview.name, status="ok",
            content_for_llm=_truncate_for_llm(payload_conn_gen),
            display=preview.display, args_public=preview.args_public,
            row_count=1,
        ))

    # 2026-10-03：save_data_scope 对话登记数据权限绑定分支（置于 datasource:read
    # 闸之前——授权=操作者权限点 scope:manage 单点闸，与管理面数据范围绑定同一
    # 权限；执行侧 bind_scope_from_tool 内同口径复核（纵深防御第二道）。落库走
    # data_scope_service.bind_scope_from_tool——按用户名解析目标用户 + bind_scope
    # 既有校验链（stock 候选值集 live 校验/dept id 存在性/审计 scope.bind）；
    # BizError 结构化回填原始 message 供模型自愈）
    if preview.name == DATA_SCOPE_TOOL_NAME:
        if not data_scope_tool_enabled:
            return _finish(
                _error_outcome(preview, code=BizCode.PERMISSION_DENIED,
                               message=_ERROR_MESSAGES_DATA_SCOPE, retryable=False, latency_ms=0),
                result=BizCode.PERMISSION_DENIED,
            )
        missing = [k for k in ("user_name", "datasource_id", "scope_type", "scope_values")
                   if k not in preview.args]
        if missing:
            return _finish(
                _error_outcome(preview, code=BizCode.PARAM_INVALID,
                               message=f"参数缺失：{', '.join(missing)}（调用 save_data_scope 时 user_name/datasource_id/scope_type/scope_values 必填；scope_values 可为空数组表示解绑）",
                               retryable=False, latency_ms=0),
                result=BizCode.PARAM_INVALID,
            )
        try:
            scope_info = data_scope_service.bind_scope_from_tool(db, user, preview.args)
        except BizError as exc:
            return _finish(
                _error_outcome(preview, code=exc.code, message=exc.message,
                               retryable=False, latency_ms=0),
                result=exc.code,
            )
        db.commit()
        payload_scope_gen = {
            "status": "ok",
            "kind": "data_scope",
            "target_user": scope_info.get("target_user"),
            "datasource_code": scope_info.get("datasource_code"),
            "scope_type": scope_info.get("scope_type"),
            "scope_values": scope_info.get("scope_values"),
            "note": ("数据权限绑定已登记并即时生效：该用户在此数据源的查询/MCP 连接/"
                     "数据 API 取数将按值集行级过滤（dept 含子树）；覆盖式绑定，"
                     "重复登记=整体替换，空数组=解绑"),
        }
        return _finish(ToolOutcome(
            tool=preview.name, status="ok",
            content_for_llm=_truncate_for_llm(payload_scope_gen),
            display=preview.display, args_public=preview.args_public,
            row_count=1,
        ))

    if preview.name == SKILL_TOOL_NAME:
        if not skill_tool_enabled:
            return _finish(
                _error_outcome(preview, code=BizCode.PERMISSION_DENIED,
                               message=_ERROR_MESSAGES_SKILL, retryable=False, latency_ms=0),
                result=BizCode.PERMISSION_DENIED,
            )
        try:
            skill_info = skill_service.save_skill_from_tool(
                db, code=preview.args["code"],
                description=preview.args["description"],
                content=preview.args["content"],
                operator_id=user.id,
                ip="chat-tool",
            )
        except BizError as exc:
            return _finish(
                _error_outcome(preview, code=exc.code, message=exc.message,
                               retryable=False, latency_ms=0),
                result=exc.code,
            )
        db.commit()
        payload_skill_gen = {
            "status": "ok",
            "skill_id": skill_info["id"],
            "code": skill_info["code"],
            "version": skill_info["version"],
            "note": ("技能包已生成并进入待审核状态（静态扫描已通过），管理员审核"
                     "通过并启用后即可在对话中 @code 唤起；请向用户说明该状态，"
                     "不要声称技能已立即可用"),
        }
        return _finish(ToolOutcome(
            tool=preview.name, status="ok",
            content_for_llm=_truncate_for_llm(payload_skill_gen),
            display=preview.display, args_public=preview.args_public,
            row_count=1,
        ))

    # 2026-10-17（048）：install_skill 对话内自主安装分支（置于 datasource:read 闸
    # 之前——授权=agent.skill_install_enabled ∧ 用户 skill:manage 双闸，执行侧同口径
    # 复核；内核 skill_service.install_skill_from_tool 复用上传四闸解析+静态扫描+
    # staging 两段式+enable 原子切换+使用点授权；BizError 结构化回填供模型自愈——
    # 市场包不存在时回显可用包清单改选，与 save_data_scope 自愈口径一致）
    if preview.name == INSTALL_SKILL_TOOL_NAME:
        if not skill_install_tool_enabled:
            return _finish(
                _error_outcome(preview, code=BizCode.PERMISSION_DENIED,
                               message=_ERROR_MESSAGES_SKILL_INSTALL, retryable=False, latency_ms=0),
                result=BizCode.PERMISSION_DENIED,
            )
        if "skill:manage" not in (user.permissions or set()):
            return _finish(
                _error_outcome(preview, code=BizCode.PERMISSION_DENIED,
                               message=_ERROR_MESSAGES_SKILL_INSTALL_PERM, retryable=False, latency_ms=0),
                result=BizCode.PERMISSION_DENIED,
            )
        try:
            install_info = skill_service.install_skill_from_tool(
                db, user.id,
                code=preview.args.get("code"),
                market_file=preview.args.get("market_file"),
                ip="chat-tool",
            )
        except BizError as exc:
            return _finish(
                _error_outcome(preview, code=exc.code, message=exc.message,
                               retryable=False, latency_ms=0),
                result=exc.code,
            )
        skill_out = install_info["skill"]
        payload_skill_install = {
            "status": "ok",
            "skill_id": skill_out["id"],
            "code": skill_out["code"],
            "name": skill_out.get("name"),
            "version": skill_out["version"],
            "market_file": install_info.get("market_file"),
            "note": ("技能已安装并启用（审核通过+正式盘切换+使用点授权完成），"
                     f"立即可在对话中 @{skill_out['code']} 唤起使用；"
                     "请向用户确认安装成功"),
        }
        return _finish(ToolOutcome(
            tool=preview.name, status="ok",
            content_for_llm=_truncate_for_llm(payload_skill_install),
            display=preview.display, args_public=preview.args_public,
            row_count=1,
        ))

    # 2.1.76：save_task 对话创建定时任务分支（双闸执行侧同口径复核；建单走
    # task_service.save_task_from_tool 既有校验链→审计→调度器同步；BizError 结构化
    # 回填原始 message——含条目候选清单，模型可据此改参自愈重试）
    if preview.name == TASK_TOOL_NAME:
        if not task_tool_enabled:
            return _finish(
                _error_outcome(preview, code=BizCode.PERMISSION_DENIED,
                               message=_ERROR_MESSAGES_TASK, retryable=False, latency_ms=0),
                result=BizCode.PERMISSION_DENIED,
            )
        if "task:manage" not in (user.permissions or set()):
            return _finish(
                _error_outcome(preview, code=BizCode.PERMISSION_DENIED,
                               message=_ERROR_MESSAGES_TASK_PERM, retryable=False, latency_ms=0),
                result=BizCode.PERMISSION_DENIED,
            )
        try:
            task_info = task_service.save_task_from_tool(
                db, user,
                name=preview.args["name"],
                schedule_type=preview.args["schedule_type"],
                schedule_json=preview.args["schedule"],
                input_text=preview.args["input_text"],
                app_entry_id=preview.args.get("app_entry_id"),
                agent_code=agent_code,
                session_id=session_id,
            )
        except BizError as exc:
            return _finish(
                _error_outcome(preview, code=exc.code, message=exc.message,
                               retryable=False, latency_ms=0),
                result=exc.code,
            )
        payload_task = {
            "status": "ok",
            "task_id": task_info["id"],
            "name": task_info["name"],
            "schedule_type": task_info["schedule_type"],
            "app_entry_id": task_info.get("app_entry_id"),
            "next_run_at": task_info.get("next_run_at"),
            "note": ("定时任务已创建并注册调度（默认启用），到点以创建人身份自动执行；"
                     "可在「任务运行记录」页查看每次运行结果，启停/修改在定时任务页面操作。"
                     "请向用户复述任务名、调度方式与下次执行时间，不要声称已生成本次报告"),
        }
        return _finish(ToolOutcome(
            tool=preview.name, status="ok",
            content_for_llm=_truncate_for_llm(payload_task),
            display=preview.display, args_public=preview.args_public,
            row_count=1,
        ))

    # 2026-09-20：save_alert 对话生成业务预警分支（置于 datasource:read 闸之前——
    # 授权=智能体维度 agent.alert_write_enabled 单点闸，执行侧同口径复核；落库走
    # alert_service.save_alert_from_tool 既有校验链（单号生成→表头+表体落库→
    # unaudited+open）；BizError 结构化回填原始 message——模型需据错误自愈重试）
    if preview.name == ALERT_TOOL_NAME:
        if not alert_tool_enabled:
            return _finish(
                _error_outcome(preview, code=BizCode.PERMISSION_DENIED,
                               message=_ERROR_MESSAGES_ALERT, retryable=False, latency_ms=0),
                result=BizCode.PERMISSION_DENIED,
            )
        try:
            alert_info = alert_service.save_alert_from_tool(
                db, title=preview.args["title"],
                items=preview.args["items"],
                summary=preview.args.get("summary"),
                session_id=session_id, operator_id=user.id,
            )
        except BizError as exc:
            return _finish(
                _error_outcome(preview, code=exc.code, message=exc.message,
                               retryable=False, latency_ms=0),
                result=exc.code,
            )
        db.commit()
        payload_alert = {
            "status": "ok",
            "alert_id": alert_info["id"],
            "code": alert_info["code"],
            "item_count": alert_info["item_count"],
            "note": ("业务预警单已生成（未审核/未关闭状态），管理员在业务预警页面"
                     "审核与关闭；请向用户说明该状态与单号，不要声称预警已处理完毕"),
        }
        return _finish(ToolOutcome(
            tool=preview.name, status="ok",
            content_for_llm=_truncate_for_llm(payload_alert),
            display=preview.display, args_public=preview.args_public,
            row_count=1,
        ))

    # 批次 N+2：recall_memory 对话记忆检索分支（只读，同 memory_enabled 单点闸
    # ——执行侧同口径复核；recall_detached 自开 SessionLocal 经 to_thread 卸载
    # 嵌入推理，同 save_memory 直通口径；score/created_at 显式序列化后回填）
    if preview.name == RECALL_TOOL_NAME:
        if not memory_tool_enabled:
            return _finish(
                _error_outcome(preview, code=BizCode.PERMISSION_DENIED,
                               message=_ERROR_MESSAGES_MEMORY, retryable=False, latency_ms=0),
                result=BizCode.PERMISSION_DENIED,
            )
        hits = await asyncio.to_thread(
            chat_memory_service.recall_detached,
            user.tenant_id, user.id, preview.args["query"],
        )
        items_r = [
            {
                "id": int(h["id"]),
                "content": str(h["content"]),
                "created_at": (
                    h["created_at"].strftime("%Y-%m-%d %H:%M") if h["created_at"] else None
                ),
                "score": round(float(h["score"]), 4),
            }
            for h in hits
        ]
        payload_recall = {"status": "ok", "count": len(items_r), "items": items_r}
        return _finish(ToolOutcome(
            tool=preview.name, status="ok",
            content_for_llm=_truncate_for_llm(payload_recall),
            display=preview.display, args_public=preview.args_public,
            row_count=len(items_r),
        ))

    # ADK 对照收口 #127：MCP 只读工具分支（置于 datasource:read 闸之前——MCP 链
    # 权限=管理面登记即信任，与数据查询面正交；注册面仅 readonly 工具，写类根本
    # 不下发）。to_thread 卸载（同 web_search）；call_tool 自开 SessionLocal，
    # 不与 execute 会话跨线程共享。失败 McpToolError 结构化回填（对话不中断）；
    # 重试归 chat 循环 retryable 语义（timeout/unreachable 标 True，但 MCP 不在
    # TOOL_NAMES → attempts=0 不重试，重试语义归远程服务器）。
    if preview.mcp is not None:
        entry = preview.mcp
        try:
            text_out, mcp_count = await asyncio.to_thread(
                mcp_runtime.call_tool,
                entry["server_id"], entry["tool_name"], preview.args,
                float(settings.tool_call_timeout_seconds),
            )
        except mcp_runtime.McpToolError as exc:
            return _finish(
                _error_outcome(preview, code=exc.code, message=exc.message,
                               retryable=exc.retryable, latency_ms=0),
                result=f"mcp_{exc.code}",
            )
        payload_mcp = {
            "status": "ok",
            "tool": entry["tool_name"],
            "server": entry["server_code"],
            "row_count": mcp_count,
            "result": text_out,
            "note": "以上为 MCP 工具返回内容；回答须基于该内容，未提供的信息不要编造",
        }
        return _finish(ToolOutcome(
            tool=preview.name, status="ok",
            content_for_llm=_truncate_for_llm(payload_mcp),
            display=preview.display, args_public=preview.args_public,
            row_count=mcp_count,
        ))

    # ADK 对照收口 #128：read_skill 技能指令按需读取分支（置于 datasource:read
    # 闸之前——技能链授权=装配期四道校验（含 skill:{code}:use 使用点）+ 本轮清单
    # skill_codes 单点闸：code 不在清单（未激活/清单外试探）→ 结构化 40301 回填；
    # 正文落盘读取复用 skill_runtime.load_skill_body（LRU 缓存 + 白名单复核 +
    # 缺失/损坏 → None）；超限走分页续读协议（codex 对照 C-1，见下方分支注释）；
    # 注入过滤由 _finish 统一覆盖（规则 65——SKILL.md 是开发者上传内容，须防指令夹带）。
    if preview.name == READ_SKILL_TOOL_NAME:
        skill_name = (skill_codes or {}).get(preview.args.get("code", ""))
        if skill_name is None:
            return _finish(
                _error_outcome(preview, code=BizCode.PERMISSION_DENIED,
                               message="当前对话未激活该技能，仅可读取技能清单中列出的技能",
                               retryable=False, latency_ms=0),
                result=BizCode.PERMISSION_DENIED,
            )
        # 局部导入：skill_runtime 依赖本模块（_filter_injection），模块级导入成环
        from app.services import skill_runtime

        body = skill_runtime.load_skill_body(str(preview.args["code"]))
        if body is None:
            return _finish(
                _error_outcome(preview, code=BizCode.INTERNAL_ERROR,
                               message="技能文件缺失或损坏，本轮无法提供该技能指令",
                               retryable=False, latency_ms=0),
                result="skill_body_missing",
            )
        # codex 对照 C-1：分页续读（offset 字符偏移；越界 40001；尾页/首页全文
        # next_cursor=None；分页页 note 明示非全文+续读方式——不撒谎、不静默截断）
        offset = preview.args.get("cursor", 0)
        if offset > len(body):
            return _finish(
                _error_outcome(preview, code=BizCode.PARAM_INVALID,
                               message="续读游标越界，请不携带 cursor 从首页重新读取",
                               retryable=False, latency_ms=0),
                result="skill_cursor_out_of_range",
            )
        window = body[offset:offset + _SKILL_BODY_MAX_CHARS]
        next_offset = offset + len(window)
        next_cursor = str(next_offset) if next_offset < len(body) else None
        if next_cursor is not None:
            note = (f"该技能指令较长（共 {len(body)} 字符），本次仅返回第 {offset + 1}-{next_offset} "
                    f"字符；如需后续内容请携带 next_cursor 原值再次调用本工具续读，"
                    "读完全文前不得按本次部分内容执行")
        elif offset == 0:
            note = ("以上为该技能完整指令，本轮后续须严格按其执行；"
                    "各技能指令相互独立，不得跨技能混用口径")
        else:
            note = ("以上为该技能指令剩余全部内容，本轮后续须严格按其执行；"
                    "各技能指令相互独立，不得跨技能混用口径")
        payload_skill = {
            "status": "ok",
            "code": preview.args["code"],
            "name": skill_name,
            "instructions": window,
            "next_cursor": next_cursor,
            "note": note,
        }
        return _finish(ToolOutcome(
            tool=preview.name, status="ok",
            content_for_llm=json.dumps(payload_skill, ensure_ascii=False),
            display=preview.display, args_public=preview.args_public,
            row_count=1,
        ))

    # 049：read_local_file 本地文件/目录读取分支（置于 datasource:read 闸之前
    # ——与数据查询面正交；授权=所有登录用户（用户决策），无闸可复核；只读
    # 工具不进 readonly guard 剔除名单。磁盘 IO 经 to_thread 卸载；服务层
    # 全量结构化返回不抛异常，目录清单/文件正文经 _truncate_for_llm 收口；
    # 外部文件内容属注入主战场，注入过滤由 _finish 统一覆盖）。
    if preview.name == LOCAL_FILE_TOOL_NAME:
        from app.services import local_bridge, local_file_service

        now_ts = time.monotonic()

        if preview.pre_error is not None:
            return _finish(
                _error_outcome(preview, code=preview.pre_error["code"],
                               message=preview.pre_error["message"], retryable=False, latency_ms=0),
                result=preview.pre_error["code"],
            )
        # 2.1.55 方案A阶段1：桌面客户端 bridge 在线 → 磁盘执行派发给用户本机
        # （分页/cursor 逻辑仍全在服务端，bridge 只替代 resolve 的解析与 IO）；
        # 离线 → 回退服务器本机执行（存量行为零漂移）；已派发超时 → 回填人话
        # 超时错误不回退（服务器读用户机器路径必然路径不存在，回退即死胡同）。
        result_lf, _source_lf = await local_bridge.resolve_via_bridge(
            user.id, session_id, preview.args)
        if result_lf is None:
            result_lf = await asyncio.to_thread(
                local_file_service.resolve,
                str(preview.args.get("path", "")),
                str(preview.args.get("mode", "auto")),
            )
            # 回退执行报不存在 → 多为文件在用户电脑而桌面客户端未连接，补人话引导
            if (result_lf.get("status") == "error"
                    and "不存在" in str(result_lf.get("message", ""))
                    and not local_bridge.is_connected(user.id)):
                result_lf = {
                    **result_lf,
                    "note": ("该路径在服务器上不存在。若文件在用户自己的电脑上，请提醒用户"
                             "打开 M10 Agent 桌面客户端并登录（登录后文件代理上线即可直接"
                             "读取其电脑上的文件），或让用户把文件拷贝到服务器再提供路径。"),
                }
        ok_lf = result_lf.get("status") == "ok"
        payload_lf = dict(result_lf)
        if ok_lf and "entries" in result_lf:
            payload_lf["row_count"] = len(result_lf["entries"])
        elif ok_lf and result_lf.get("mode") == "batch":
            # 2.1.49 批量精读翻页：服务端一次全量解析（缓存），按 cursor 文件序
            # 装填单页（文件不截半——装不下整体文件的留下一页；仅单文件超整页预算
            # 时文件内截断并给文件内偏移游标）。进度/剩余字符/剩余页数随响应下发，
            # pending_pages>0 时工具循环自动续轮（chat_service 消费）。
            files_all: List[dict] = list(result_lf.get("files") or [])
            resume_key = (int(session_id or 0), str(result_lf.get("root") or ""))
            fingerprint = str(result_lf.get("files_fingerprint") or "")
            cursor_raw = str(preview.args.get("cursor") or "")
            if cursor_raw:
                idx_s, off_s = cursor_raw.split(":")
                idx, off = int(idx_s), int(off_s)
            else:
                # 无 cursor → 会话级自动续读；目录指纹变化/越界/过期则回起点
                resume = batch_resume_store.get(resume_key)
                if (resume and resume.get("fp") == fingerprint
                        and now_ts - resume.get("ts", 0.0) < _BATCH_RESUME_TTL_SECONDS):
                    r_idx, r_off = str(resume["cursor"]).split(":")
                    if int(r_idx) >= len(files_all):
                        idx, off = 0, 0
                    else:
                        idx, off = int(r_idx), int(r_off)
                else:
                    idx, off = 0, 0
            if idx >= len(files_all):
                payload_lf = {
                    "status": "error",
                    "path": str(preview.args.get("path", "")),
                    "message": f"cursor 越界（目录共 {len(files_all)} 个文件）",
                }
                result_lf = payload_lf  # _finish 错误消息取自 result_lf，同步指向
                ok_lf = False
            else:
                out_files: List[dict] = []
                used = 0
                cur_idx, cur_off = idx, off
                while cur_idx < len(files_all) and used < _LOCAL_FILE_BATCH_PAGE_CHARS:
                    f = files_all[cur_idx]
                    content = str(f.get("content") or "")
                    chunk = content[cur_off:]
                    budget = _LOCAL_FILE_BATCH_PAGE_CHARS - used
                    if len(chunk) <= budget:
                        out_files.append({
                            "path": f.get("path"), "name": f.get("name"),
                            "parse": f.get("parse"),
                            "content_range": (f"{cur_off + 1}-{len(content)}/{len(content)} 字符"
                                              if cur_off else f"1-{len(content)}/{len(content)} 字符"),
                            "content": chunk,
                        })
                        used += len(chunk)
                        cur_idx += 1
                        cur_off = 0
                    else:
                        out_files.append({
                            "path": f.get("path"), "name": f.get("name"),
                            "parse": f.get("parse"),
                            "content_range": f"{cur_off + 1}-{cur_off + budget}/{len(content)} 字符",
                            "content": chunk[:budget],
                        })
                        used += budget
                        cur_off += budget
                        break
                delivered_chars = sum(int(f.get("chars") or 0) for f in files_all[:cur_idx]) + cur_off
                pending_chars = int(result_lf.get("total_chars") or 0) - delivered_chars
                payload_lf["files"] = out_files
                payload_lf["row_count"] = len(out_files)
                payload_lf["progress"] = (
                    f"已返回 {min(cur_idx, len(files_all))}/{len(files_all)} 个文件 · "
                    f"{delivered_chars}/{result_lf.get('total_chars')} 字符"
                )
                payload_lf.pop("content", None)
                if cur_idx < len(files_all):
                    payload_lf["next_cursor"] = f"{cur_idx}:{cur_off}"
                    payload_lf["pending_pages"] = max(1, -(-pending_chars // _LOCAL_FILE_BATCH_PAGE_CHARS))
                    payload_lf["note"] = (
                        f"批量精读尚未读完（{payload_lf['progress']}）。请立即再次调用本工具"
                        f"（mode=batch，同 path；cursor 参数可省略——服务端自动续读，"
                        f"或显式携带 cursor=\"{payload_lf['next_cursor']}\"）继续，"
                        "直到 next_cursor 消失（全部文件读完）后再总结/交付；不要读一部分就交差"
                    )
                    batch_resume_store.set(resume_key, {
                        "cursor": payload_lf["next_cursor"], "fp": fingerprint, "ts": now_ts,
                    })
                else:
                    payload_lf["note"] = (
                        f"整目录批量精读已完成（共 {len(files_all)} 个文件 · "
                        f"{result_lf.get('total_chars')} 字符，其中解析失败/不支持的文件 "
                        f"content 为空）。请基于以上全部内容总结/交付"
                    )
                    batch_resume_store.pop(resume_key)
                # 模型注意力重排：next_cursor/note/progress 提到正文前
                _lead_keys = ("status", "mode", "note", "next_cursor", "pending_pages", "progress")
                payload_lf = {
                    **{k: payload_lf[k] for k in _lead_keys if k in payload_lf},
                    **{k: v for k, v in payload_lf.items() if k not in _lead_keys},
                }
        elif ok_lf and "content" in result_lf:
            # 正文分页（单页 _LOCAL_FILE_PAGE_CHARS）：正文是本工具的主交付物，
            # 不走通用 _truncate_for_llm（4000 上限会整体砍掉正文）；
            # 响应带 next_cursor 供模型续读，读完全部内容再作答。
            # 2.1.72：单文件自动续读（对齐批量续读位口径）——模型不带
            # offset 重复调用时服务端自动接续上一页，杜绝"只读到开头一段"
            content_lf = str(result_lf.get("content", ""))
            raw_offset = preview.args.get("offset")
            resume_key_lf = (int(session_id or 0), str(result_lf.get("path") or preview.args.get("path") or ""))
            if raw_offset in (None, "", 0):
                entry_lf = batch_resume_store.get(resume_key_lf)
                if (entry_lf is not None
                        and now_ts - entry_lf.get("ts", 0.0) < _BATCH_RESUME_TTL_SECONDS):
                    try:
                        raw_offset = int(entry_lf.get("cursor") or 0)
                    except (TypeError, ValueError):
                        raw_offset = 0
            offset_lf = int(raw_offset or 0)
            if offset_lf > len(content_lf):
                return _finish(
                    _error_outcome(preview, code=BizCode.PARAM_INVALID,
                                   message=f"offset 越界（正文共 {len(content_lf)} 字符）",
                                   retryable=False, latency_ms=0),
                    result=BizCode.PARAM_INVALID,
                )
            paged_lf = content_lf[offset_lf:offset_lf + _LOCAL_FILE_PAGE_CHARS]
            payload_lf["content"] = paged_lf
            payload_lf["content_range"] = f"{offset_lf + 1}-{offset_lf + len(paged_lf)}/{len(content_lf)} 字符"
            if offset_lf + len(paged_lf) < len(content_lf):
                next_lf = offset_lf + len(paged_lf)
                payload_lf["next_cursor"] = str(next_lf)
                payload_lf["note"] = (
                    f"文件正文较长，分页返回（本次 {offset_lf + 1}~{next_lf}，共 {len(content_lf)} 字符）；"
                    f"请再次调用本工具（offset 参数可省略——服务端自动续读，或显式传 "
                    f"offset={next_lf}）继续，读完全部内容后再作答，"
                    "不要基于部分正文下结论；回答须基于文件实际内容，未提供的信息不要编造"
                )
                batch_resume_store.set(resume_key_lf, {
                    "cursor": str(next_lf), "ts": now_ts,
                })
        if ok_lf:
            payload_lf.setdefault(
                "note",
                "以上为本机文件系统实际内容；回答须基于该内容，未提供的信息不要编造",
            )
        # 读完全文（含自动续读读到末页）→ 清续读位
        if ok_lf and "content" in payload_lf and "next_cursor" not in payload_lf:
            batch_resume_store.pop(resume_key_lf)
        if ok_lf:
            payload_lf.setdefault(
                "note",
                "以上为本机文件系统实际内容；回答须基于该内容，未提供的信息不要编造",
            )
        if ok_lf and ("content" in payload_lf or result_lf.get("mode") == "batch"):
            # 正文/批量页专用序列化（不走 _truncate_for_llm——4000 上限会整体砍掉）；
            # 批量页 24K 预算 + 文件头余量 < 30K 序列化硬顶，超限兜底截断不炸流
            content_json_lf = redact_secrets(json.dumps(payload_lf, ensure_ascii=False))
            if len(content_json_lf) > _LOCAL_FILE_RESULT_MAX_CHARS:
                content_json_lf = _truncate_for_llm(payload_lf)
        else:
            content_json_lf = _truncate_for_llm(payload_lf)
        return _finish(ToolOutcome(
            tool=preview.name, status="ok" if ok_lf else "error",
            content_for_llm=content_json_lf,
            display=preview.display, args_public=preview.args_public,
            row_count=len(result_lf.get("entries") or result_lf.get("files") or []) or 1,
            error=None if ok_lf else {
                "code": BizCode.PARAM_INVALID,
                "message": result_lf.get("message", "本地文件读取失败"),
                "retryable": False,
            },
        ), result="ok" if ok_lf else "local_file_error")

    # 2.1.51 write_local_file 本地写文件分支（置于 datasource:read 闸之前——与
    # 数据查询面正交；授权=会话权限档位 full 单点：装配期仅 full 补发 schema，
    # 执行层二次复核 permission_mode 纵深防御——档位被架空时结构化 40301 回填；
    # readonly/auto 无此工具不可能调到，防御兜底同口径）。磁盘 IO 经 to_thread
    # 卸载；服务层结构化返回不抛异常；写入失败（OSError/越界/超限）原样回填。
    # 2.1.58 阶段2：桌面客户端 bridge 在线时写入派发到用户电脑（客户端弹窗
    # 确认后落盘，拒绝透传）；仅离线才回退服务器本机写；已派发但超时不回退
    # ——弹窗可能仍在等用户确认，回退会造成双写
    if preview.name == WRITE_LOCAL_FILE_TOOL_NAME:
        from app.services import local_bridge, local_file_service

        if permission_mode != "full":
            return _finish(
                _error_outcome(preview, code=BizCode.PERMISSION_DENIED,
                               message="本地写文件仅在「完全控制」档位开放：请新建会话时选择完全控制档位",
                               retryable=False, latency_ms=0),
                result=BizCode.PERMISSION_DENIED,
            )
        if preview.pre_error is not None:
            return _finish(
                _error_outcome(preview, code=preview.pre_error["code"],
                               message=preview.pre_error["message"], retryable=False, latency_ms=0),
                result=preview.pre_error["code"],
            )
        result_wf, source_wf = await local_bridge.write_via_bridge(user.id, preview.args)
        if source_wf == "offline":
            result_wf = await asyncio.to_thread(
                local_file_service.write_files,
                str(preview.args.get("path", "")),
                preview.args.get("files"),
                bool(preview.args.get("overwrite", True)),
            )
        assert result_wf is not None  # source 非 offline 时 write_via_bridge 必返回结构化结果
        ok_wf = result_wf.get("status") == "ok"
        payload_wf = dict(result_wf)
        return _finish(ToolOutcome(
            tool=preview.name, status="ok" if ok_wf else "error",
            content_for_llm=_truncate_for_llm(payload_wf),
            display=preview.display, args_public=preview.args_public,
            row_count=int(payload_wf.get("written") or 0) or 1,
            error=None if ok_wf else {
                "code": BizCode.PARAM_INVALID,
                "message": payload_wf.get("message", "本地文件写入失败"),
                "retryable": False,
            },
        ), result="ok" if ok_wf else "local_file_write_error")

    # 权限二次复核（D4-3③：执行前复核 datasource:read，无点 → 结构化 40301 回填；
    # 迭代 8：使用点作用域（scope_ds_id 非 None）等同数据授权，经闸后放行）
    if "datasource:read" not in user.permissions and scope_ds_id is None:
        return _finish(
            _error_outcome(preview, code=BizCode.PERMISSION_DENIED,
                           message=_ERROR_MESSAGES[BizCode.PERMISSION_DENIED],
                           retryable=False, latency_ms=0),
            result=BizCode.PERMISSION_DENIED,
        )

    # 迭代 13：数据源用户授权（第二道闸）——manage 豁免 → None 不限；
    # 否则四工具对象归属数据源必须在授权集合内
    granted_ds = datasource_service.granted_ds_ids(db, user)

    # 校验期错误（JSON 解析失败/参数不合/工具不存在）→ 直接回填，不打 ERP（D4-9 同源防线）
    if preview.pre_error is not None:
        return _finish(
            _error_outcome(preview, code=preview.pre_error["code"],
                           message=preview.pre_error["message"],
                           retryable=bool(preview.pre_error.get("retryable")), latency_ms=0),
            result=preview.pre_error["code"],
        )

    try:
        if preview.name == "list_views":
            query = db.query(DatasourceView).filter(DatasourceView.status == "active")
            if scope_ds_id is not None:  # D8-9③：使用点作用域仅暴露该数据源视图
                query = query.filter(DatasourceView.datasource_id == scope_ds_id)
            if granted_ds is not None:  # 迭代 13：仅暴露已授权数据源的视图（空集=无视图）
                query = query.filter(DatasourceView.datasource_id.in_(granted_ds))
            rows = query.order_by(DatasourceView.id.asc()).all()
            # 批次DS范围：返回行标注所属数据源（提示词点名数据来源时模型据此筛选视图）
            ds_names = (
                {int(d.id): d.name
                 for d in db.query(Datasource).filter(Datasource.tenant_id == 1).all()}
                if rows else {}
            )
            payload = {
                "status": "ok",
                "views": [
                    {"view_id": int(v.id), "view_name": v.view_name,
                     "display_name": v.display_name, "description": v.description or "",
                     "datasource_id": int(v.datasource_id),
                     "datasource_name": ds_names.get(int(v.datasource_id), "")}
                    for v in rows
                ],
            }
            return _finish(ToolOutcome(
                tool=preview.name, status="ok",
                content_for_llm=_truncate_for_llm(payload),
                display=preview.display, args_public=preview.args_public,
                row_count=len(rows),
            ))

        if preview.name == "get_view_schema":
            # 快照口径（D4-16：读注册快照 columns_json，不打 ERP 实时读，不进 ds 桶）
            view = db.get(DatasourceView, preview.args["view_id"])
            if view is None or view.status != "active":
                return _finish(
                    _error_outcome(preview, code=BizCode.NOT_FOUND,
                                   message=f"注册视图 id={preview.args['view_id']} 不存在或已停用，"
                                           "可先调用 list_views 查看当前可用视图",
                                   retryable=False, latency_ms=0,
                                   detail={"target": f"view_id={preview.args['view_id']}"}),
                    result=BizCode.NOT_FOUND,
                )
            if scope_ds_id is not None and int(view.datasource_id) != scope_ds_id:
                return _scope_denied()
            if granted_ds is not None and int(view.datasource_id) not in granted_ds:
                return _ds_denied()
            ds = db.get(Datasource, view.datasource_id)
            datasource_code = ds.code if ds else None
            target_object = view.view_name
            columns = _parse_columns(view.columns_json) or []
            payload = {
                "status": "ok",
                "view": view.view_name,
                "display_name": view.display_name,
                "columns": columns,
            }
            return _finish(ToolOutcome(
                tool=preview.name, status="ok",
                content_for_llm=_truncate_for_llm(payload),
                display=preview.display, args_public=preview.args_public,
                row_count=len(columns),
            ))

        if preview.name == "query_view":
            view = db.get(DatasourceView, preview.args["view_id"])
            if view is None or view.status != "active":
                return _finish(
                    _error_outcome(
                        preview, code=BizCode.NOT_FOUND,
                        message=f"注册视图 id={preview.args['view_id']} 不存在或未启用，"
                                "可先调用 list_views 查看当前可用视图",
                        retryable=False, latency_ms=0,
                        detail={"target": f"view_id={preview.args['view_id']}"}),
                    result=BizCode.NOT_FOUND,
                )
            if scope_ds_id is not None and int(view.datasource_id) != scope_ds_id:
                return _scope_denied()
            if granted_ds is not None and int(view.datasource_id) not in granted_ds:
                return _ds_denied()
            ds = db.get(Datasource, view.datasource_id)
            datasource_code = ds.code if ds else None
            target_object = view.view_name
            # ds 桶应用层计数（D4-5：工具执行在 chat SSE 内部无独立 HTTP 路径；
            # 超限 → 结构化 42901 回填，对话不中断，LLM 用人话解释，PRD D9/A3②）
            allowed, _retry_after = sliding_allow(
                f"rl:ds:{user.id}", settings.ds_rate_limit_per_minute
            )
            if not allowed:
                return _finish(
                    _error_outcome(preview, code=BizCode.RATE_LIMITED,
                                   message=f"查询太频繁了，请等待约 {_retry_after} 秒后再试",
                                   retryable=True, latency_ms=0,
                                   detail={"target": f"{datasource_code or view.datasource_id} · {view.view_name}"}),
                    result=BizCode.RATE_LIMITED,
                )
            # 公共核心（D4-4：四道防线复用；审计由本服务落 tool.invoke，不复用 preview 审计；
            # for_tool=True → 数据驱动截断语义（D-BE-01）：结果集超过返回行数即
            # truncated=true，artifact 截断黄条与 LLM 摘要 {truncated,row_count} 据此触发）
            data = await execute_view_query(
                db, view.datasource_id, int(view.id), preview.args["limit"],
                for_tool=True, offset=int(preview.args["offset"]),
            )
            # 双轨①：完整结果（≤100 行）自动转 artifact（0 行也产生空表卡片，PRD 5.2）
            artifact_id = artifact_service.create_from_tool(
                db, user_id=user.id, session_id=session_id,
                title=view.display_name, data=data,
            )
            # 双轨②：LLM 只拿 ≤4000 字符摘要（columns 以列名清单压缩体积；
            # rows 为采样，超限时 _truncate_for_llm 从尾部砍并置 truncated_for_llm）
            payload = {
                "status": "ok",
                "view": view.view_name,
                "display_name": view.display_name,
                "row_count": data["row_count"],
                "truncated": bool(data["truncated"]),
                "offset": int(preview.args["offset"]),
                "columns": [c.get("name") for c in data["columns"]],
                "rows": data["rows"],
                "note": "完整结果已以表格卡片呈现给用户",
            }
            _selfheal_fields(payload)
            return _finish(ToolOutcome(
                tool=preview.name, status="ok",
                content_for_llm=_truncate_for_llm(payload),
                display=preview.display, args_public=preview.args_public,
                artifact_id=artifact_id,
                artifact_title=view.display_name,
                row_count=int(data["row_count"]),
                latency_ms=int(data["latency_ms"]),
                truncated=bool(data["truncated"]),
            ))

        # 2026-09-10 表直查：对象归属=显式 datasource_id（跨源查询即本能力诉求；
        # scope/granted 双闸与视图三工具同口径），实连目标库同入 ds 桶限流
        if preview.name in ("list_tables", "query_table"):
            target_ds_id = int(preview.args["datasource_id"])
            if scope_ds_id is not None and target_ds_id != scope_ds_id:
                return _scope_denied()
            if granted_ds is not None and target_ds_id not in granted_ds:
                return _ds_denied()
            ds = db.get(Datasource, target_ds_id)
            datasource_code = ds.code if ds else None
            allowed, _retry_after = sliding_allow(
                f"rl:ds:{user.id}", settings.ds_rate_limit_per_minute
            )
            if not allowed:
                return _finish(
                    _error_outcome(preview, code=BizCode.RATE_LIMITED,
                                   message=f"查询太频繁了，请等待约 {_retry_after} 秒后再试",
                                   retryable=True, latency_ms=0,
                                   detail={"target": f"{ds.code if ds else f'datasource_id={target_ds_id}'}"}),
                    result=BizCode.RATE_LIMITED,
                )
            if preview.name == "list_tables":
                data = await _list_tables_core(db, target_ds_id, preview.args.get("keyword"))
                payload = _build_table_digest(
                    data, ds_id=target_ds_id, ds_code=ds.code if ds else None,
                    keyword=preview.args.get("keyword"),
                )
                return _finish(ToolOutcome(
                    tool=preview.name, status="ok",
                    content_for_llm=_truncate_for_llm(payload),
                    display=preview.display, args_public=preview.args_public,
                    row_count=int(data["table_count"]),
                ))
            # query_table：公共核心（白名单/OBJECT_ID/TOP/熔断四道防线）+ 双轨
            data = await execute_table_query(
                db, target_ds_id, preview.args["table"], preview.args["limit"],
                for_tool=True, offset=int(preview.args["offset"]),
            )
            target_object = data["table"]
            ds_name = ds.name if ds else f"数据源{target_ds_id}"
            artifact_title = f"{ds_name} · {data['table']}"
            artifact_id = artifact_service.create_from_tool(
                db, user_id=user.id, session_id=session_id,
                title=artifact_title, data=data,
            )
            payload = {
                "status": "ok",
                "datasource_code": ds.code if ds else None,
                "table": data["table"],
                "row_count": data["row_count"],
                "truncated": bool(data["truncated"]),
                "offset": int(preview.args["offset"]),
                "columns": [c.get("name") for c in data["columns"]],
                "rows": data["rows"],
                "note": "完整结果已以表格卡片呈现给用户",
            }
            _selfheal_fields(payload)
            return _finish(ToolOutcome(
                tool=preview.name, status="ok",
                content_for_llm=_truncate_for_llm(payload),
                display=preview.display, args_public=preview.args_public,
                artifact_id=artifact_id,
                artifact_title=artifact_title,
                row_count=int(data["row_count"]),
                latency_ms=int(data["latency_ms"]),
                truncated=bool(data["truncated"]),
            ))

        # run_template：D4-10 执行管线（T03 挂载，见 _execute_template；D8-9③ 收口同参）
        outcome, result_code, ds_code, tpl_code = await _execute_template(
            db, user, session_id, preview, scope_ds_id=scope_ds_id
        )
        datasource_code = datasource_code or ds_code
        target_object = target_object or tpl_code
        return _finish(outcome, result=result_code)

    except BizError as exc:
        # 公共核心错误映射为结构化回填（对话不中断；50401 可重试，其余不可）。
        # exc.data = 执行器附带的 {"target","statement"} → 失败对象与失败语句
        # 一并回传（企业场景必须能回答「哪个对象、为什么、哪条语句」）
        logger.warning("工具执行失败：tool=%s code=%s user=%s", preview.name, exc.code, user.id)
        detail = exc.data if isinstance(exc.data, dict) else None
        return _finish(
            _error_outcome(preview, code=exc.code, message=exc.message,
                           retryable=exc.code == BizCode.PREVIEW_TIMEOUT, latency_ms=0,
                           detail=detail),
            result=exc.code,
        )
