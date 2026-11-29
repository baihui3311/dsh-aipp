"""对话编排服务（迭代 2 / T02；迭代 4 / T02 工具循环扩展，契约 7.2 + §7.3/§7.7；
迭代 8 / D8-9 书面例外：使用点闸 40301 + effective_ds_perm/scope_ds_id 工具收口 +
meta_json 工具留痕 tool_hits）。
迭代 10 / T06（D10-21）：技能 @唤起解析 + SKILL_CONTEXT 清单段注入（挂
prepare_chat 既有管线，DS_TOOLS/KB_CONTEXT 同位）+ meta_json 合并 skill_hits；
ADK 对照收口 #128：清单段改渐进披露（code/名称/一句话描述，正文不随段注入）+
read_skill 工具按需下发（skill_codes 清单闸透传执行侧）。
迭代 10 / T09（D10-20）：模型通道接线——prepare_chat 解析生效通道
（agent.channel_code 指定/平台默认；不可用即 50301 不静默换路，流前 JSON 信封），
_round_attempts 调 llm_gateway 透传 base_url/api_key（网关零改动），
llm_call_log 落 channel_code；模型解析顺序 agent.model > channel.model_name。
迭代 10 / T10（R10-08 对话半，D10-24/§7.12）：命令对话侧接线——prepare_chat
经 tool_service.resolve_command_scene 双条件闸（技能集命中场景注册表 ∩ 持
command:confirm 点）后追加 submit_write_command 工具 schema；stream_chat 工具
轮消费 ToolOutcome.confirm_card → 落 msg_type='confirm' assistant 消息行 +
下发 SSE confirm 卡片事件（confirm_token 仅经此路径下发会话发起人）；
apply_command_receipt 支撑确认/取消后卡片就地更新为回执（PUT 消息 content_json
终态 status/result，confirm_token 剥离作废——D10-17 用后作废口径）。
迭代 10 / T11（R10-16 对话半，D10-22，串行链 S4）：专家装配注入——ChatSendIn
+expert_id（payload 显式传 > 会话持久值 chat_session.expert_id；不存在/已停用
40001，建会话前闸不留孤儿会话）；装配顺序=expert.system_prompt 人设层在前 +
agent 业务约束层在后 + EXPERT_CONTEXT SOUL 卡段（persona 三段渲染，段标记中和
+_filter_injection 同款清洗）；expert_skill 绑定技能等价预绑定并入 D10-21 技能集
（同闸：静默忽略/40301）；expert.kb_base_id 与 agent_kb_binding 并集去重并入
KB 注入；模型解析顺序 expert.model_name > agent.model > channel.model_name；
chat_session.expert_id 持久化（显式传异值即更新），会话首绑落审计 expert.bind
（切换不重复审计）。专家入口=experts/options 闸 agent:chat，app_publish_service
零改动（附录 B 第 5 条留痕）。

处理序列（stream_chat 对应 §7.2 服务端处理序列 + 迭代 4 工具循环 D4-2）：
  prepare_chat（流前，同步）：
    1. 校验链：input trim 1~4000（40001）→ 会话归属（40401）→ agent 在线（40304）
    2. 新建会话（title=首条用户消息前 20 字）或取既有会话
    3. system prompt 标记段按权限裁剪（D4-3：DS_TOOLS/NO_DS_PERM 留一剔一）+
       上下文组装（最近 20 条 + 80% 窗口截断，D2-6）
    4. 按权限组装工具 schema（无 datasource:read → tools=None 不下发，D4-3①）
    5. user 消息落库（seq=max+1，UQ 冲突重试 3 次，D2-9）
  stream_chat（流式，异步生成器）：
    6. 工具循环 round=1..（D4-2）：每轮调网关（携带 tools）+ 轮内重试回退链
       flash→flash→pro（D2-4，每次尝试独立落 llm_call_log + round_no，D4-13）
       - 无 tool_calls = 终轮：delta 已透传，正常收尾
       - 有 tool_calls：逐条串行执行（tool_start → tool_end → [artifact] 事件，
         tool 行落库 role='tool'/msg_type='tool_call'，D4-7），assistant(tool_calls)
         + tool 结果回填工作上下文，round+1 续轮
       - round > max_rounds(=8) 时发起收尾调用且 tools=[] 强制收尾；round == max_rounds
         （末工具轮）剥离 web_search 仅留 save_report，引导模型耗尽轮次前产出报告（2026-09-08）
         （模型物理上无法再产生结构化 tool_calls，A3①「第 4 轮不发生」由此保证）
    7. 生成间隙 15s 心跳注释帧（工具执行期同一套维持，R5）
    8. 收尾：done tokens_in/tokens_out=各轮合计（D4-13）+ latency=各轮 LLM 延迟
       与工具执行延迟之和（单轮场景与迭代 2 口径等价）；
       assistant 落库后统一回填 llm_call_log.message_id（D4-13）与
       artifact.message_id（D4-6④，正常/中断两分支共用，asyncio.shield 保护）
    9. 异常分支（迭代 2 口径顺延）：
       - 客户端断开（CancelledError/GeneratorExit）：已生成部分落库 truncated=1
         + artifact/log 回填（已产出 artifact 保留，PRD R4-06）；工具在途的
         to_thread 不可取消（pyodbc 线程，最长 15s 熔断兜底），结果丢弃（D4-2）
       - 链耗尽：error 事件 50301；已下发部分落库 truncated=1

⚠ 缓冲轮 DSML 清洗（T02 spike 协议外发现，logs/t02_spike_r3_frames.jsonl）：
  强制收尾轮（tools=[]）与 rescue 轮（2026-09-12 大屏交付批次）模型仍想调工具时，
  会以**文本形式**输出 DSML 伪调用
  （<｜｜DSML｜｜tool_calls><｜｜DSML｜｜invoke name="query_view">…</｜｜DSML｜｜tool_calls>），
  不产生结构化 tool_calls 帧。该类轮不全量直播：服务端缓冲全文 → _strip_dsml 剥离
  DSML 块/孤儿标签 → 清洗后单帧 delta 下发。仅该边缘轮牺牲直播性，正常轮次全量直播。
  附录 D-4 防御：tools=[] 仍返回结构化 tool_calls（协议外）→ 忽略并按已有结果收尾。

工程取舍（迭代 2 顺延；2026-09-12 空转批次放宽第一条）：
- 某次尝试已向下游下发过 delta 再失败：链上还有下一步时不再整链放弃——截断本次
  尝试的 parts 贡献 + reset 帧通知客户端清空本轮流式文本、存量 parts 单帧重放对齐
  两端，链条继续（glm-flash 实证：报告轮 300s 空转一次即废弃 flash→flash→pro，
  永远走不到 pro）；链已尽才按"流中途失败"收尾：error 事件 + 部分落库 truncated=1
- 客户端中断时正在飞行中的尝试不落 llm_call_log（非 provider 尝试结果、usage 不可得）
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import re
import time
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from dataclasses import dataclass, field
from typing import Any, AsyncGenerator, Callable, Dict, List, Optional, Set

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.database import SessionLocal, utcnow
from app.core.deps import CurrentUser
from app.core.errors import BizCode, BizError
from app.models.agent import Agent
from app.models.catalog import AppEntry
from app.models.chat import ChatMessage, ChatSession
from app.models.command import WriteCommand
from app.models.expert import Expert, ExpertSkill
from app.models.kb import AgentKbBinding, KbBase
from app.models.llm import LlmCallLog
from app.models.skill import Skill
from app.schemas.chat import ChatAttachmentIn, ChatSendIn
from app.services import (
    app_publish_service,
    artifact_service,
    chat_memory_service,
    kb_access,
    kb_rag_service,
    llm_gateway,
    mcp_runtime,
    model_channel_service,
    skill_runtime,
    sys_config_service,
    tool_service,
    user_profile_service,
    web_search_service,
)
from app.services.audit_service import write_audit
from app.services.chat_inflight import inflight_registry
from app.services.llm_gateway import LlmCallError, LlmErrorType, LlmUsage, StreamResult, est_tokens
from app.services.model_channel_service import ChannelCtx
from app.services.redact import redact_secrets
from app.services.session_write_gate import session_write_gate
from app.services.skill_runtime import ResolvedSkill

logger = logging.getLogger(__name__)

__all__ = ["PreparedChat", "assemble_context", "prepare_chat", "stream_chat", "sse_frame", "SSE_PING"]

# SSE 心跳注释帧：生成间隙每 15s 一发，防中间层空闲断连（风险 R1/R5）
SSE_PING = ": ping\n\n"
_HEARTBEAT_SECONDS = 15.0
_SEQ_RETRY_TIMES = 3  # seq UQ 冲突重试次数（D2-9）
_TOOL_RETRY_BACKOFF_SECONDS = 0.5  # 工具受限重试退避基数（指数 ×2，上限 5s）


def _tool_timeout_outcome(
    preview: tool_service.CallPreview, timeout_seconds: int
) -> tool_service.ToolOutcome:
    """工具硬超时 → 结构化 50401 outcome（#123：retryable=True，tool_hits
    既有映射自动归 outcome='timeout'；在途线程不可杀、结果丢弃，D4-2 同款语义）。

    指名工具与参数（GLM 大屏批次）：只说「工具执行超时」无法定位是哪次查询卡住，
    args_public 本就是去密钥后的公开参数投影，可直接回显。
    """
    args_brief = "，".join(
        f"{key}={str(value)[:40]}"
        for key, value in list(preview.args_public.items())[:4]
    )
    target = f"{preview.name}({args_brief})" if args_brief else preview.name
    message = (
        f"数据工具 {target} 执行超过 {timeout_seconds} 秒未完成，已自动中止。"
        "请缩小查询范围（减小 limit、加过滤条件或改用更窄的视图）后重试"
    )
    return tool_service.ToolOutcome(
        tool=preview.name,
        status="error",
        content_for_llm=json.dumps(
            {"code": BizCode.PREVIEW_TIMEOUT, "message": message, "retryable": True},
            ensure_ascii=False,
        ),
        display=preview.display,
        args_public=preview.args_public,
        error={"code": BizCode.PREVIEW_TIMEOUT, "message": message,
               "retryable": True, "target": target},
        latency_ms=timeout_seconds * 1000,
    )


def _tool_internal_error_outcome(preview: tool_service.CallPreview) -> tool_service.ToolOutcome:
    """工具非预期异常 → 结构化 50000 outcome（execute 只捕 BizError，其余在此
    拦截回填，对话流不中断；retryable=False 永不重试）。"""
    message = "工具执行出现内部错误，请换个问法或稍后重试"
    return tool_service.ToolOutcome(
        tool=preview.name,
        status="error",
        content_for_llm=json.dumps(
            {"code": BizCode.INTERNAL_ERROR, "message": message, "retryable": False},
            ensure_ascii=False,
        ),
        display=preview.display,
        args_public=preview.args_public,
        error={"code": BizCode.INTERNAL_ERROR, "message": message, "retryable": False},
        latency_ms=0,
    )

# 可重试错误（D2-4）：timeout/rate_limited/server 重试→回退；auth_failed/bad_request 直接跳 pro；unknown 弃
_RETRYABLE = {LlmErrorType.TIMEOUT, LlmErrorType.RATE_LIMITED, LlmErrorType.SERVER}
_JUMP_TO_FALLBACK = {LlmErrorType.AUTH_FAILED, LlmErrorType.BAD_REQUEST}

_LLM_UNAVAILABLE_MESSAGE = "智能体暂时开小差了，请稍后重试"  # §7.1 统一文案（50301/50000 同口径脱敏）

# EXPERT_CONTEXT 段标记与声明文案（迭代 10 / D10-22，T11；与 DS_TOOLS/SKILL_CONTEXT/
# KB_CONTEXT 同为 HTML 注释隔离机制）
EXPERT_CONTEXT_BEGIN = "<!--EXPERT_CONTEXT:BEGIN-->"
EXPERT_CONTEXT_END = "<!--EXPERT_CONTEXT:END-->"

# DSML 伪工具调用清洗（spike 协议外发现，见模块 docstring）
_DSML_BLOCK_RE = re.compile(r"<｜｜DSML｜｜tool_calls>.*?</｜｜DSML｜｜tool_calls>", re.DOTALL)
_DSML_OPEN_MARKER = "<｜｜DSML｜｜tool_calls>"
_DSML_TAG_RE = re.compile(r"</?｜｜DSML｜｜[^>]*?>")
_BLANK_LINES_RE = re.compile(r"\n{3,}")


def _strip_dsml(text: str) -> str:
    """剥离 DSML 伪调用文本（缓冲轮专用：强制收尾轮 + rescue 轮）：成对块整体移除；
    未闭合块从标记处截断；孤儿 DSML 标签清除；收敛多余空行。"""
    cleaned = _DSML_BLOCK_RE.sub("", text)
    marker = cleaned.find(_DSML_OPEN_MARKER)
    if marker != -1:  # 未闭合块（流截断形态）：从标记处整体截断
        cleaned = cleaned[:marker]
    cleaned = _DSML_TAG_RE.sub("", cleaned)
    cleaned = _BLANK_LINES_RE.sub("\n\n", cleaned)
    return cleaned.strip()


def sse_frame(event: str, data: dict) -> str:
    """SSE 事件帧：`event: {type}\\ndata: {json}\\n\\n`（契约 7.2/§7.3）。"""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


# 报告收口指令（2026-09-08 宁波华翔二轮加固）：末工具轮剥离 web_search 时注入——
# 检索类技能证据不足时模型宁可反复检索也不交报告，显式指令 + 单工具菜单双管齐下
_CLOSING_NUDGE = (
    "联网检索阶段已结束：web_search 工具已停用，本轮唯一可用工具为 save_report 与"
    " save_kb_doc。请从中选择并立即调用：整理为完整 HTML 报告文档（以 <!DOCTYPE html>"
    " 开头，调 save_report），或把已整理的 Markdown 文档（如数据字典）存入绑定知识库"
    "（调 save_kb_doc）；证据不足的栏目标注「待核实」，严禁编造数据，"
    "严禁把 HTML 报告全文写进回复正文。"
)

# 数据会话收口指令（2026-09-12 大屏交付批次）：数据查询型会话轮数耗尽进 rescue 轮
# （已有 data_table 产物但无 HTML 报告）时注入——会话 22958/22007 同名任务实证：
# 产出大量数据表卡后模型以纯文字收尾，HTML 监控大屏不再交付。与检索版 _CLOSING_NUDGE
# 并列：明确"简单查询可直接文字收尾"，避免简单查询被强行生成报告
_DATA_CLOSING_NUDGE = (
    "数据查询阶段已结束：本轮仅 save_report 与 save_kb_doc 两个工具可用，其它工具（含 "
    "save_memory、数据查询工具）已全部停用。若本次任务属于数据分析、监控看板、"
    "报表统计类需求，请把已取得的数据综合为一份单文件 HTML 数据分析监控大屏"
    "（以 <!DOCTYPE html> 开头，含 KPI 概览卡、图表区与明细表，结论与数据一一对应，"
    "含 viewport 自适应、手机端可直接查看），调 save_report 提交；若只是简单查询，直接输出结论文字即可（不调工具即终止）。"
    "严禁把 HTML 全文写进回复正文，严禁编造数据。"
)

# 交付守则段（2026-09-12 大屏交付批次）：save_report 在场时装配期追加——数据分析/
# 监控看板/报表类任务必须以 HTML 报告（数据分析监控大屏）作为对话最终交付物。
# 运行时动态装配而非 marker 段（marker 冻结进存量 agent 快照，改常量不生效，
# 同【数据源范围】段口径）
# 2026-09-13 双看板批次扩写：①钻取由"实现细节"升为默认要求（会话 25389 实证点空类目
# 出 0 条是可用性问题，写进守则让产出侧自愈）；②"两块看板"按需求触发而非无条件——
# 报告轮各占 300s 预算与一轮轮次，强制双份会把弱模型的轮次耗在第二份上反而丢第一份。
# 2026-09-20 手机看板批次扩写：③默认双端自适应（viewport/窄屏降列/无横向溢出）；
# ④点名手机看板时按竖屏单列卡片流版式产出（仍走 save_report 单文件 HTML）。
_DELIVERY_SEGMENT = (
    "【交付守则】数据分析、监控看板、报表统计类任务：完成数据查询与解读后，"
    "必须调 save_report 交付一份单文件 HTML 数据分析监控大屏/分析报告"
    "（<!DOCTYPE html> 开头，含 KPI 概览卡、图表区与明细表，结论与数据一一对应），"
    "作为对话的最终交付物——不得只以文字总结或数据表卡收尾。\n"
    "报告里的图表要能钻取：点击图表某个类目就按该维度值过滤下方明细并显示命中条数；"
    "图表需标注该维度在明细样本中的覆盖项数（如「样本覆盖 3/7 项」），点击落在无样本的"
    "类目时就近吸附到最近的有样本类目——不得出现「提示可点击、点进去 0 条」。\n"
    "看板默认双端可看：HTML 头部须含 <meta name=\"viewport\" "
    "content=\"width=device-width, initial-scale=1\">，布局用弹性/网格随宽度自适应，"
    "窄屏（≤768px）KPI 概览卡自动降为两列或单列、明细表区域内横向滑动，"
    "在手机浏览器直接打开不出现需要缩放的横向溢出。\n"
    "当用户点名「手机看板/移动端看板/手机上查看」时，按竖屏单列卡片流排版："
    "顶部标题+数据更新时间，KPI 概览卡两列网格，图表区纵向堆叠（每个图表固定高度），"
    "明细表默认收起、点击行展开，正文不小于 14px，可点元素不小于 40px。"
    "该手机看板同样调 save_report 以单文件 HTML 交付。\n"
    "版式契约：只产数据骨架，配色与版式由平台统一模板负责——标题用 h1/h2 纯文本"
    "（不做渐变/艺术字），表格用标准 thead/th 且列名一律中文业务名"
    "（禁止输出 rule_code 这类原始英文字段名），KPI 概览区用 class 含 kpi 的栅格容器；"
    "平台保存时注入的皮肤会统一覆盖字体/标题/表格样式，不必自行配色。\n"
    "默认交付一份报告。当用户点名需要两张/多张看板（或报告）时，分别调 save_report"
    "逐份产出对应数量的报告卡，各份内容必须不同，不得把同一份 HTML 重复提交两遍；"
    "若用户同时点名「设计方案/页面版式」与「业务数据分析」两类产物，"
    "看板 1 = 设计方案（页面版式与功能区划分、视觉与交互方案，可用示意数据并标注"
    "「示意数据」）；看板 2 = 业务数据分析看板（真实查询数据 + 上述钻取）。\n"
    "简单查询（用户只要一个数字/一行结果）无需生成报告，直接文字回答。\n"
    "例外：用户点名「生成业务预警/登记预警单/提交预警」时，以 save_alert 落预警单为交付"
    "（见【预警生成】），不强制出报告卡——落单本身就是交付动作，不得用报告卡替代落单。\n"
    "规划好轮次：先完成数据查询，再预留余量生成报告（需两份时各留一轮），避免轮次耗尽无法交付。"
)

# 【预警生成】段（2026-09-20 批次3：新建对话可生成业务预警单）：save_alert 在场时
# 装配期追加——运行时动态装配而非 marker 段（同【交付守则】口径，marker 冻结进
# 存量 agent 快照改常量不生效）。预警是机会性动作（非每轮强制），守则约束的是
# 「用户点名要生成预警单时必须落单 + 落单后告知单号与后续人工审核路径」。
_ALERT_SEGMENT = (
    "【预警生成】当用户要求把异常数据生成业务预警、登记预警单据、提交预警或「整理成"
    "业务预警单」时：唯一正确的交付动作是调用 save_alert 工具落一张预警单——这不是"
    "写报告的任务，严禁改调 save_report 出报告卡，严禁只以文字总结收尾；本段优先级"
    "高于【交付守则】的报告要求。title 一句话概括预警主题，items 按异常逐行列出"
    "（content=异常摘要，detail=数值/口径/建议明细），一条异常一行、不要把多条异常"
    "合并进一行。落单成功后在回复中告知单号，并提醒：单据初始为「未审核/未关闭」，"
    "需在「开发-业务预警」页面审核与关闭。"
    "若异常不明确或数据不足以支撑结论，先向用户确认再落单，不要臆测生成。"
)

# 第二份报告收口指令（2026-09-19 会话 32197 实证）：双看板任务看板 1 已交付、
# 轮数耗尽进 rescue 轮时注入——旧 rescue 门「无报告卡才补救」是一次性的，看板 2
# 无人兜底，模型只在正文里宣称「现在交付报告二」随后被空转/收尾吞掉
_SECOND_REPORT_NUDGE = (
    "本任务用户点名需要多份看板/报告，当前已交付的报告卡数量不足：本轮唯一可用"
    "工具为 save_report，请立即调用它交付下一份报告（完整单文件 HTML，"
    "<!DOCTYPE html> 开头，含 KPI 概览卡、图表区与明细表，内容必须与已交付报告"
    "不同）。严禁复述已交付报告的内容或把 HTML 全文写进回复正文，严禁编造数据。"
)

# 多份报告意图量化（2026-09-19 会话 32197）：从用户原文判定目标报告卡数——
# 点名多张（两张看板/2份报告/两个大屏等任意近邻组合）或「第二张/第2张」→ 2；
# 设计方案/页面版式 与 业务数据分析 两类产物同现（会话 32197 口径）→ 2；
# 其余 → 1（默认一份，交付守则同口径）。上限 2：rescue 窗上限 max_rounds+2
# 只够补一份，多份目标按 2 收口
_MULTI_COUNT_RE = re.compile(
    r"两张|两个|2\s*张|2\s*个|2\s*份|两份|多张|多份|第二张|第\s*2\s*张|第二份|第\s*2\s*份"
)
_MULTI_THING_RE = re.compile(r"看板|报告|大屏|页面")
_DUAL_DESIGN_RE = re.compile(r"设计方案|页面版式|版式设计")
_DUAL_ANALYSIS_RE = re.compile(r"业务数据分析|业务数据|数据分析")


_ORDINAL_RE = re.compile(r"第二张|第\s*2\s*张|第二份|第\s*2\s*份")


def _report_target_from_input(input_text: str) -> int:
    if not input_text:
        return 1
    if _DUAL_DESIGN_RE.search(input_text) and _DUAL_ANALYSIS_RE.search(input_text):
        return 2
    if _MULTI_COUNT_RE.search(input_text) and (
        _MULTI_THING_RE.search(input_text) or _ORDINAL_RE.search(input_text)
    ):
        return 2
    return 1


# ---------------------------------------------------------------------------
# 成本分析全量指导段（2026-09-11 成本批次）：用户提问命中成本关键词时，
# _asm_cost_analysis 动态追加到 system_prompt——要求 LLM 调用全部 8 个
# nbslm-cost-* 模板以覆盖监控看板全部 11 个面板维度，杜绝"数据不全面"。
# 同时提升 max_rounds 至 14 以容纳 8 模板 + 知识工作流 + save_report。
# ---------------------------------------------------------------------------
_COST_KEYWORDS = (
    "成本", "实际成本", "成本分析", "成本项目", "完工成本",
    "成本异常", "成本预警", "在制", "制费", "费用归集",
)
_COST_TEMPLATE_CODES = (
    "nbslm-cost-period-item",   # 期间×成本项目 → 成本结构两期对比
    "nbslm-cost-org",           # 公司维度 → 公司成本对比
    "nbslm-cost-cc-top",        # 车间制费 → 车间成本TOP10
    "nbslm-cost-product-top",   # 产品成本 → 产品成本TOP10
    "nbslm-cost-io",            # 投入产出 → 直接材料投入产出
    "nbslm-cost-expense-coll",  # 费用归集 → 费用归集TOP10
    "nbslm-cost-anomaly",       # 异常明细 → 异常业务预警
    "nbslm-cost-anomaly-summary",  # 异常统计 → 异常等级饼图
)
COST_ANALYSIS_SEGMENT = (
    "<!--COST_ANALYSIS:BEGIN-->\n"
    "【成本分析全量指导】用户询问成本相关问题，你必须调用以下全部 8 个成本模板获取完整数据，"
    "缺一不可——每个模板对应监控看板的一个独立面板，遗漏任何模板都会导致看板出现空白面板"
    "（即\u201c数据不全面\u201d，严格禁止）：\n"
    "1. nbslm-cost-period-item — 期间×成本项目（完工成本构成·月度趋势 + 成本结构两期对比 + 成本项目明细表）\n"
    "2. nbslm-cost-org — 公司维度（公司成本对比）\n"
    "3. nbslm-cost-cc-top — 车间制费 TOP10（车间成本 TOP10）\n"
    "4. nbslm-cost-product-top — 产品成本 TOP10（产品成本 TOP10）\n"
    "5. nbslm-cost-io — 投入产出（直接材料投入产出）\n"
    "6. nbslm-cost-expense-coll — 费用归集 TOP10（费用归集）\n"
    "7. nbslm-cost-anomaly — 异常明细（异常业务预警明细表）\n"
    "8. nbslm-cost-anomaly-summary — 异常统计（异常等级饼图 + 规则命中柱状图）\n"
    "先用 run_template 逐个调用以上 8 个模板（无需传参或按模板声明传参），"
    "全部数据到齐后再综合解读并调 save_report 生成完整 HTML 报告。\n"
    "严禁只调部分模板就说「数据不全面」或放弃后续查询——8 个模板全部调完才算成本分析完成。\n"
    "<!--COST_ANALYSIS:END-->"
)
_COST_ANALYSIS_MAX_ROUNDS = 14  # 8 模板 + 知识工作流 2 + save_report 1 + 余量 3

# 2.1.49 批量精读自动续轮：read_local_file 响应带 pending 游标（batch 整目录
# 未读完 / 单文件正文未读完）时轮次预算按「剩余页数 + 2」动态延长——模型不必
# 交差、自动读到 next_cursor 消失为止（用户口径：轮完自动下一轮，直到结束）；
# 硬顶 80 轮防打转（正常 88 文件 ≈ 25 页读 + 2-3 交付轮，远够）
_BATCH_AUTOCONT_MAX_ROUNDS = 80


def _lf_autocont_pending(payload: object) -> Optional[int]:
    """read_local_file 响应 → 自动续轮 pending 页数（None=与本机制无关）。

    batch：pending_pages 直读（0=整目录已读完）；
    单文件分页：next_cursor 在场时按 content_range「尾-总」估剩余页（至少 1）。
    """
    if not isinstance(payload, dict):
        return None
    if payload.get("mode") == "batch":
        try:
            return max(0, int(payload.get("pending_pages") or 0))
        except (TypeError, ValueError):
            return 0
    if payload.get("next_cursor") is not None:
        rng = re.search(r"-(\d+)/(\d+)", str(payload.get("content_range") or ""))
        remain = (int(rng.group(2)) - int(rng.group(1))) if rng else 20_000
        return 1 + remain // 20_000
    return None

# 报告兜底提取（2026-09-08 宁波华翔实证）：模型终稿把 HTML 报告写进 ```html 代码块
# 而非调用 save_report 时，从终稿文本提取完整文档落为报告卡
_REPORT_BLOCK_RE = re.compile(r"```html\s*\r?\n(.*?</html>)\s*```", re.IGNORECASE | re.DOTALL)
# 兜底二段（2026-09-14 会话 27559 实证）：弱模型（deepseek-v4-flash）第二块看板既不调
# save_report 也无围栏——泄漏形态「html\n<!DOCTYPE html>…</html>」（围栏反引号缺失、
# 语言标签残迹成孤行）——退化为整文档标记匹配（DOCTYPE+<html 起始到首个 </html>，
# 前置可吞「html」残迹行避免清理后残留孤行）
_REPORT_DOC_RE = re.compile(
    r"(?:^|\n)(?:html[ \t]*\r?\n)?(<!DOCTYPE html[^>]*>\s*<html\b.*?</html>)",
    re.IGNORECASE | re.DOTALL,
)
_REPORT_BLOCK_MARKER = "（HTML 调研报告已提取为报告卡，可在上方在线预览与下载）"


async def _extract_embedded_reports(
    prepared: "PreparedChat", text: str, skip_html: Optional[str] = None
):
    """报告兜底：终稿内嵌一个或多个完整 HTML 文档（```html 围栏块或无围栏整文档）
    且本会话持有报告工具 → 逐一提取落库为报告卡。

    返回 ([(artifact_id, title), ...], 替换后文本)；无报告工具/无文档时返回 ([], 原文)。
    仅检索类会话（prepared.tools 含 save_report）生效，普通会话零影响。
    skip_html：本回合 save_report 已保存的 html 参数——终稿复述同一份文档时不建
    重卡，仅以引导语替换原文（2026-09-14 双看板批次）。
    2026-09-19 双看板回归批次：旧实现单匹配、且复述命中 skip_html 即整函数早退——
    终稿同时内嵌「复述的看板 1 + 看板 2」时第二份永远不被提取。改为全量扫描：
    围栏块优先占段，整文档匹配跳过与围栏块重叠的区段，逐份去重/落库。
    """
    if prepared.tools is None or not any(
        t.get("function", {}).get("name") == tool_service.REPORT_TOOL_NAME
        for t in prepared.tools
    ):
        return [], text
    docs: list = []  # (match_start, match_end, html)
    taken: list = []  # 围栏块已占用区段，整文档匹配须与之不重叠
    for m in _REPORT_BLOCK_RE.finditer(text):
        html = m.group(1).strip()
        if "<html" not in html.lower():
            continue
        docs.append((m.start(), m.end(), html))
        taken.append((m.start(), m.end()))
    for m in _REPORT_DOC_RE.finditer(text):
        if any(not (m.end() <= s or m.start() >= e) for s, e in taken):
            continue
        html = m.group(1).strip()
        if "<html" not in html.lower():
            continue
        docs.append((m.start(), m.end(), html))
    if not docs:
        return [], text
    docs.sort(key=lambda d: d[0])
    results: list = []
    out: list = []
    cursor = 0
    for ms, me, html in docs:
        out.append(text[cursor:ms])
        if skip_html is not None and html == skip_html.strip():
            out.append(_REPORT_BLOCK_MARKER)
        else:
            title_match = re.search(
                r"<title>(.*?)</title>", html, re.IGNORECASE | re.DOTALL
            )
            title = (title_match.group(1).strip() if title_match else "") or "调研报告"
            db = SessionLocal()
            try:
                report_id = await run_in_threadpool(
                    artifact_service.create_report, db,
                    user_id=prepared.user_id, session_id=prepared.session_id,
                    title=title, html=html,
                )
            finally:
                db.close()
            results.append((report_id, title))
            out.append(_REPORT_BLOCK_MARKER)
        cursor = me
    out.append(text[cursor:])
    return results, "".join(out)


@dataclass
class PreparedChat:
    """prepare_chat 产出（流前校验与落库已完成，纯数据，供 stream_chat 消费）。"""

    user_id: int
    tenant_id: int
    session_id: int
    agent_code: str
    is_new_session: bool
    input_text: str
    messages: List[dict]            # 上送网关的完整上下文（system+history+本轮 input）
    context_truncated: bool
    prompt_est_tokens: int          # 上送上下文 est_tokens（中断估算 tokens_in 用）
    user_message_id: int = field(default=0)
    active_model: str = field(default="")  # 当前在飞模型（中断落库 model 留痕，stream_chat 内更新）
    # 迭代 4（D4-3）：工具 schema（无 datasource:read → None 不下发）与调用方用户上下文
    tools: Optional[List[dict]] = field(default=None)
    user: Optional[CurrentUser] = field(default=None)
    # 迭代 7（D7-19）：RAG 注入留痕（有 active 绑定即落含零命中；无绑定恒 None → meta_json NULL）
    kb_meta: Optional[dict] = field(default=None)
    # 迭代 8（D8-9③）：工具收口数据源（effective 来源仅为使用点时=agent.datasource_id；
    # datasource:read 用户恒 None 零变化；None 且仅使用点命中时工具不下发）
    scope_ds_id: Optional[int] = field(default=None)
    # 迭代 8（D8-9④）：agent 有 perm entry → 每轮落 tool_hits（含空数组轮，共享约定 56）
    log_tool_hits: bool = field(default=False)
    # 迭代 10（D10-21⑤）：本轮激活技能留痕 [{code,name}]（有 @唤起或预绑定才落；
    # None → meta_json 不含 skill_hits 键，零开销）
    skill_hits: Optional[List[dict]] = field(default=None)
    # 迭代 10（D10-20，T09）：通道解析结果（base_url/api_key 透传网关，channel_code
    # 落 llm_call_log；None=未解析——仅测试手工构造场景，网关回退 settings 口径）；
    # channel_explicit=True（agent.channel_code 显式指定）轮 meta_json 留痕 channel_code
    channel: Optional[ChannelCtx] = field(default=None)
    channel_explicit: bool = field(default=False)
    # 本轮主用模型（agent.model > channel.model_name，D10-20/D10-22 顺序的 T09 部分；
    # 空串=回退 settings.llm_default_model 既有口径）
    primary_model: str = field(default="")
    # 迭代 10（T10/D10-24）：本轮可起草场景（resolve_command_scene 双条件闸产出；
    # None=命令工具未下发，执行层纵深防御同口径拒执）
    command_scene: Optional[str] = field(default=None)
    # 迭代 11：本轮联网搜索工具已下发（chat:web-search 权限点 ∧ 用户
    # web_search_enabled 开关 ∧ websearch.provider 可用，三闸取与）；执行层
    # execute 对权限点+开关做双保险复核，False=工具未下发/执行侧同口径拒执
    web_search: bool = field(default=False)
    # 迭代 12：本轮 save_report 报告产物工具已下发（智能体维度授权
    # agent.report_enabled 单点闸，与 web_search 三闸解耦）；执行层
    # execute 同口径复核，False=工具未下发/执行侧同口径拒执
    report_tool: bool = field(default=False)
    # 2026-09-10：本轮 save_kb_doc 知识库写入工具已下发（智能体维度授权
    # agent.kb_write_enabled 单点闸，默认关闭）；执行层 execute 同口径复核，
    # False=工具未下发/执行侧同口径拒执
    kb_doc_tool: bool = field(default=False)
    # 2026-09-11：本轮 save_user_pref 用户偏好写入工具已下发（智能体维度授权
    # agent.user_pref_enabled 单点闸，默认关闭）；执行层 execute 同口径复核，
    # False=工具未下发/执行侧同口径拒执
    user_pref_tool: bool = field(default=False)
    # 2026-09-11：本轮 save_memory 对话记忆写入工具已下发（智能体维度授权
    # agent.memory_enabled 单点闸，默认关闭）；执行层 execute 同口径复核，
    # False=工具未下发/执行侧同口径拒执
    memory_tool: bool = field(default=False)
    # 2026-09-18：本轮 save_skill 技能生成工具已下发（智能体维度授权
    # agent.skill_write_enabled 单点闸，默认关闭）；执行层 execute 同口径复核，
    # False=工具未下发/执行侧同口径拒执
    skill_tool: bool = field(default=False)
    # 2026-10-17（048）：本轮 install_skill 对话安装技能包工具已下发（双闸=智能体
    # agent.skill_install_enabled ∧ 用户 skill:manage）；执行层 execute 同口径复核，
    # False=工具未下发/执行侧同口径拒执
    skill_install_tool: bool = field(default=False)
    # 2026-09-20（036）：本轮 save_alert 业务预警生成工具已下发（智能体维度授权
    # agent.alert_write_enabled 单点闸，默认关闭）；执行层 execute 同口径复核，
    # False=工具未下发/执行侧同口径拒执
    alert_tool: bool = field(default=False)
    # 2.1.76（060）：本轮 save_task 对话创建定时任务工具已下发（双闸=智能体
    # agent.task_write_enabled ∧ 用户 task:manage）；执行层 execute 同口径复核
    task_tool: bool = field(default=False)
    # 2026-10-02（043）：save_data_api / save_mcp_connection 工具下发标志（同口径）
    data_api_tool: bool = field(default=False)
    mcp_conn_tool: bool = field(default=False)
    data_scope_tool: bool = field(default=False)
    # guardrails 运行期消费（ADK 对照收口 #122）：三键运行期派生值，None/False=
    # 无 guardrail 覆盖回退平台默认；readonly=True 表示写副作用工具已在
    # prepare_chat 期剔除（stream_chat 只消费 max_steps/timeout_seconds）
    guard_max_steps: Optional[int] = field(default=None)
    guard_timeout_seconds: Optional[int] = field(default=None)
    guard_readonly: bool = field(default=False)
    # 2026-10-19（051）：对话权限档位（readonly/auto/full；auto=既有行为）。
    # meta_json 每轮留痕非自动档；命令链透传 command_policy（full 档 prompt→allow）
    permission_mode: str = field(default="auto")
    # ADK 对照收口 #127：MCP 工具注册表 {external_name: {server_id, server_code,
    # tool_name}}（工具菜单为空/无 MCP 服务器 → None，链路零差异）
    mcp_registry: Optional[Dict[str, Dict[str, Any]]] = field(default=None)
    # ADK 对照收口 #128：本轮可按需读取的技能 {code: name}（渐进披露清单收录行，
    # 即 SKILL.md 落盘可用的激活技能；空 → read_skill 工具不下发、执行侧同口径拒读）
    skill_codes: Optional[Dict[str, str]] = field(default=None)


def _resolve_guardrails(agent: Optional[Agent]) -> dict:
    """agent.guardrails_json 防御性解析（guardrails 收口 #122，ADK 对照 A①）。

    历史上该列只写不读（仅入库 ISJSON 等价校验）；本期起运行期最小消费三键：
    max_steps（工具轮数上限覆盖）/ timeout_sec（工具硬超时覆盖）/ readonly
    （写副作用工具剔除）。解析防御性：空值、JSON 非法、非 dict → 一律返回
    空对象回退平台默认，guardrails 配置错误永不阻断对话。
    """
    raw = getattr(agent, "guardrails_json", None)
    if not raw:
        return {}
    try:
        obj = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return {}
    return obj if isinstance(obj, dict) else {}


def _apply_readonly_guard(
    tools: Optional[List[dict]], command_scene: Optional[str]
) -> tuple[Optional[List[dict]], Optional[str]]:
    """readonly guardrail（#122）：剔除写副作用工具（命令起草/报告产物/知识库写入/
    用户偏好/对话记忆，保留 4 数据工具与 web_search），命令场景一并置 None——执行层
    command_scene 缺失时纵深防御同口径拒执（40301）；过滤后为空 → None（纯对话形态，模型菜单无工具）。
    """
    blocked_names = {
        tool_service.COMMAND_TOOL_NAME, tool_service.REPORT_TOOL_NAME,
        tool_service.KB_DOC_TOOL_NAME, tool_service.USER_PREF_TOOL_NAME,
        tool_service.MEMORY_TOOL_NAME, tool_service.SKILL_TOOL_NAME,
        tool_service.INSTALL_SKILL_TOOL_NAME,
        tool_service.ALERT_TOOL_NAME,
        tool_service.TASK_TOOL_NAME,
        tool_service.DATA_API_TOOL_NAME, tool_service.MCP_CONN_TOOL_NAME,
        tool_service.DATA_SCOPE_TOOL_NAME,
    }
    if tools is not None:
        tools = [t for t in tools if t.get("function", {}).get("name") not in blocked_names] or None
    return tools, None


# ---------------------------------------------------------------------------
# 上下文组装（D2-6 / §7.2 算法；纯函数便于单测）
# ---------------------------------------------------------------------------

def assemble_context(
    system_prompt: str,
    history: List[dict],
    input_text: str,
    *,
    injected_context: Optional[str] = None,
    compaction_summary: Optional[str] = None,
    window_tokens: int = settings.llm_context_window_tokens,
    recent_n: int = settings.llm_context_recent_n,
    warn_ratio: float = settings.llm_context_warn_ratio,
) -> tuple[List[dict], bool]:
    """组装上送上下文并按 80% 窗口截断。

    history：按 seq 正序的 [{"role": "user"|"assistant", "text": "..."}]（调用方已过滤
    msg_type='text' 且跳过 content_json 解析失败行——tool 行天然排除，零污染，D4-7）。

    injected_context（迭代 7 / D7-18②）：KB_CONTEXT 独立 system 消息，插入
    system_prompt 之后、history 之前（不拼接进 system_prompt 文本——保持智能体定义
    资产纯净）；est 预算核算包含该段，历史截断逻辑不变，注入段永不被截断
    （预算在上游 kb_inject_budget_tokens 已封顶）。

    compaction_summary（迭代 12 / #125 ADK 对照）：长会话滚动摘要独立 system 消息，
    位置在 injected_context 之后、history 之前；est 预算核算包含该段且永不被
    丢最旧截断（丢最旧降级为摘要失效时的兜底机制）。

    算法（§7.2）：
      取最近 recent_n 条 → 从最旧端逐条丢弃，直至 est_tokens(system+注入段+摘要
      +history+本轮input) ≤ window×warn_ratio 或 history 已空（仅剩 system+注入段
      +摘要+本轮 input）
      context_truncated = (发生了丢弃) OR (丢弃后仍 >80% 窗口)
    """
    selected = list(history[-recent_n:])
    budget = int(window_tokens * warn_ratio)

    def total_est() -> int:
        return (
            est_tokens(system_prompt)
            + est_tokens(injected_context or "")
            + est_tokens(compaction_summary or "")
            + sum(est_tokens(item["text"]) for item in selected)
            + est_tokens(input_text)
        )

    dropped = False
    while selected and total_est() > budget:
        selected.pop(0)
        dropped = True
    # P0-2 回合完整性（DSH conversation-fold 的 tool-pairing 等价物，2026-10-03）：
    # 逐条丢弃后首条必须是 user——以 assistant 开头 = 上轮回复脱离提问语境（模型
    # 把半截回答当事实陈述）；M10 历史仅含 text 消息（工具中间态不落库，D4-7），
    # 无孤儿 tool 消息风险，等价保障即回合边界。压缩摘要边界（_compact_session
    # 切完整回合）与本处双闸对齐。
    while selected and selected[0]["role"] != "user":
        selected.pop(0)
        dropped = True
    context_truncated = dropped or total_est() > budget

    messages = [{"role": "system", "content": system_prompt}]
    if injected_context:
        messages.append({"role": "system", "content": injected_context})
    if compaction_summary:
        messages.append({
            "role": "system",
            "content": f"【早前对话摘要】\n{compaction_summary}\n（以上为此前对话的压缩摘要，"
                       "相关事实以此为准；最近若干轮原文随后）",
        })
    messages.extend({"role": item["role"], "content": item["text"]} for item in selected)
    messages.append({"role": "user", "content": input_text})
    return messages, context_truncated


# ---------------------------------------------------------------------------
# 用户附件（2026-09-07：选择文件/文件夹随消息发送，内容内联传输不落盘）
# ---------------------------------------------------------------------------

# 附件总字符预算（前端同口径双闸；per-file 100_000 由 schema max_length 承载）
_ATTACHMENT_TOTAL_CHARS = 200_000

# 初始状态种子 JSON 序列化上限（ADK 对照 create_session(state) / 024 DDL：
# chat_session.initial_state_json，CK_cs_initial_state 保证 ISJSON）
_SESSION_STATE_MAX_CHARS = 4096


def build_attachment_block(
    attachments: List[ChatAttachmentIn],
) -> tuple[str, List[dict]]:
    """构建附件上下文块（追加于本轮 user 消息之后）与持久化元数据（纯函数便于单测）。

    返回 (block, meta)：block 拼接进本轮 user turn 文本（est 预算由 assemble_context
    统一核算，截断只丢历史不丢附件）；meta=[{filename, chars}] 落用户消息 content_json
    （不含正文——回放气泡展示附件名，正文仅在发送轮进入 LLM 上下文）。

    2026-10-17（049）：目录引用附件（文件名以 / 结尾，048 口径只挂路径清单不上传
    内容）追加指引——目录来自用户电脑，仅用户与服务器同机且提供绝对路径时可调用
    read_local_file 自动列出/读取，跨机时引导用户直接上传文件/压缩包。
    """
    parts = [f"【用户附件】以下是用户随本轮消息上传的 {len(attachments)} 个文件内容："]
    meta: List[dict] = []
    for i, att in enumerate(attachments, 1):
        parts.append(f"\n--- 附件 {i}：{att.filename} ---\n{att.content}")
        meta.append({"filename": att.filename, "chars": len(att.content)})
    if any(att.filename.endswith("/") for att in attachments):
        parts.append(
            "\n【目录引用说明】以上以 / 结尾的附件为目录引用（仅相对路径清单，未上传文件内容）。"
            "该目录在用户正在使用的电脑上。用户桌面客户端（文件代理）在线时可直接读取。"
            "附件条目带【目录绝对路径】时（桌面客户端登记的磁盘真实路径）：文件完整"
            "绝对路径 = 该路径的上一级 + \"/\" + 文件相对路径（相对路径首段即目录名），"
            "直接调用 read_local_file（mode=list）列出目录内容，不要向用户询问路径；"
            "目录引用涉及的目录已自动获得只读授权，无需向用户逐次确认即可读取；"
            "用户要求精读/分析整个文件夹时，用（mode=batch）对包含全部子目录的根目录"
            "一次递归读取全部文件（禁止对各个子目录分别调用 batch）并按 cursor 连续"
            "翻页读完（响应带 next_cursor 就继续调用直到消失，系统会自动保障轮次），"
            "读完再总结/交付，不要逐文件单读、不要读一部分就交差；按需读单文件时用"
            "（mode=read）。文件引用条目带【本机绝对路径】时同理直接读取，不询问。"
            "仅当条目不带任何绝对路径时，才先向用户询问该文件夹的完整路径。"
            "若读取报「路径不存在」，多为桌面客户端未连接（文件代理离线）——提醒用户"
            "打开 M10 Agent 桌面客户端并登录即可，或让用户把文件拷贝到服务器。"
            "附件口径为本地应用、不上传服务器。"
        )
    return "\n".join(parts), meta


# ---------------------------------------------------------------------------
# 消息落库（seq=max+1，UQ 冲突重试 3 次，D2-9）
# ---------------------------------------------------------------------------

def _insert_message(
    db: Session,
    *,
    session_id: int,
    role: str,
    text: str = "",
    msg_type: str = "text",
    content: Optional[dict] = None,
    tokens_in: Optional[int] = None,
    tokens_out: Optional[int] = None,
    latency_ms: Optional[int] = None,
    truncated: bool = False,
    model: Optional[str] = None,
    meta: Optional[dict] = None,
) -> ChatMessage:
    """插入一条消息并刷新会话 updated_at（同会话写锁串行化，#124）。

    msg_type='text'（默认）：content_json={"text": text}；
    msg_type='tool_call'（D4-7）：content_json=content（工具调用记录结构，role='tool'）。
    meta（迭代 7 / D7-19）：RAG 注入留痕四字段 → meta_json 列（None → NULL 零开销）。

    写锁（ADK 对照收口 #124）：user/partial/tool/confirm/final 全部消息路径的
    「SELECT max(seq)+1 → flush → commit」临界区经 session_write_gate 串行化
    （同会话互斥、异会话并行）——消除在飞互斥 TTL 过期后双流并发写同一会话的
    seq 竞态窗口；UQ 冲突重试保留作多 worker 部署形态纵深防御。
    """
    if content is not None:
        content_json = json.dumps(content, ensure_ascii=False)
    else:
        content_json = json.dumps({"text": text}, ensure_ascii=False)
    meta_json = json.dumps(meta, ensure_ascii=False) if meta is not None else None
    with session_write_gate.guard(session_id):
        return _insert_message_locked(
            db,
            session_id=session_id,
            role=role,
            msg_type=msg_type,
            content_json=content_json,
            meta_json=meta_json,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            latency_ms=latency_ms,
            truncated=truncated,
            model=model,
        )


def _insert_message_locked(
    db: Session,
    *,
    session_id: int,
    role: str,
    msg_type: str,
    content_json: str,
    meta_json: Optional[str],
    tokens_in: Optional[int],
    tokens_out: Optional[int],
    latency_ms: Optional[int],
    truncated: bool,
    model: Optional[str],
) -> ChatMessage:
    """写锁临界区体（seq=max+1 → UQ 冲突抖动重试 → 刷新会话 updated_at → commit）。"""
    last_error: Optional[IntegrityError] = None
    for _ in range(_SEQ_RETRY_TIMES):
        next_seq = (
            db.query(func.max(ChatMessage.seq))
            .filter(ChatMessage.session_id == session_id)
            .scalar()
            or 0
        ) + 1
        message = ChatMessage(
            session_id=session_id,
            seq=next_seq,
            role=role,
            msg_type=msg_type,
            content_json=content_json,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            latency_ms=latency_ms,
            truncated=truncated,
            model=model,
            meta_json=meta_json,
        )
        db.add(message)
        try:
            db.flush()
        except IntegrityError as exc:
            # 双击/双标签页并发：唯一约束冲突 → 回滚本次插入，随机抖动退避后
            # 重取 max(seq)+1 重写（退避错峰可显著降低连续碰撞概率）
            db.rollback()
            last_error = exc
            logger.warning("seq 并发冲突，重试：session_id=%s seq=%s", session_id, next_seq)
            time.sleep(random.uniform(0.01, 0.05))
            continue
        db.execute(
            update(ChatSession)
            .where(ChatSession.id == session_id)
            .values(updated_at=utcnow())
        )
        db.commit()
        return message
    logger.error("seq 冲突重试 %d 次仍失败：session_id=%s", _SEQ_RETRY_TIMES, session_id)
    raise BizError(BizCode.INTERNAL_ERROR, "服务器内部错误，请稍后重试", 500) from last_error


def _write_call_log(
    db: Session,
    *,
    user_id: int,
    tenant_id: int,
    session_id: int,
    model: str,
    attempt: int,
    retry_of: Optional[int],
    status: str,
    round_no: int = 1,
    error_type: Optional[str] = None,
    tokens_in: Optional[int] = None,
    tokens_out: Optional[int] = None,
    estimated: bool = False,
    latency_ms: Optional[int] = None,
    channel_code: Optional[str] = None,
) -> int:
    """落一行 llm_call_log（每次 provider 尝试一行，共享约定 10；round_no=工具循环
    轮次 1..N，D4-13；attempt=轮内重试序号，retry_of 轮内链式；
    channel_code=本次调用归属模型通道，迭代 10 / D10-20）。返回行 id。"""
    row = LlmCallLog(
        tenant_id=tenant_id,
        user_id=user_id,
        session_id=session_id,
        model=model,
        attempt=attempt,
        retry_of=retry_of,
        round_no=round_no,
        status=status,
        error_type=error_type,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        estimated=estimated,
        latency_ms=latency_ms,
        channel_code=channel_code,
    )
    db.add(row)
    db.commit()
    return int(row.id)


# ---------------------------------------------------------------------------
# 流前准备（同步；校验失败抛 BizError → JSON 信封，契约共享约定 8）
# ---------------------------------------------------------------------------

def _load_online_agent(db: Session, agent_code: str) -> Agent:
    """校验智能体在线：agent.status='published' 且存在 publish_status='published' 的
    app_entry，否则 40304（R2-11；不存在按同码处理，不暴露存在性细节）。"""
    agent = db.query(Agent).filter(Agent.code == agent_code).first()
    if agent is None or agent.status != "published":
        raise BizError(BizCode.AGENT_OFFLINE, "该智能体已下线，本会话仅供回看", 403)
    entry = (
        db.query(AppEntry)
        .filter(AppEntry.agent_code == agent_code, AppEntry.publish_status == "published")
        .first()
    )
    if entry is None:
        raise BizError(BizCode.AGENT_OFFLINE, "该智能体已下线，本会话仅供回看", 403)
    return agent


# ---------------------------------------------------------------------------
# 专家装配（迭代 10 / D10-22，T11；函数级注入先例=skill_runtime 同款，零新管线）
# ---------------------------------------------------------------------------

def _load_active_expert(db: Session, expert_id: int) -> Expert:
    """装载本轮生效专家：不存在/已停用 → 40001（建会话前闸，与 3.5/3.6 同口径）。

    存在性不敏感（experts/options 对 agent:chat 用户全量可见，附录 B 第 5 条），
    不存在与停用同码 40001 不同文案（任务卡口径：禁用专家 40001）。
    """
    expert = db.get(Expert, expert_id)
    if expert is None or expert.tenant_id != 1:
        raise BizError(BizCode.PARAM_INVALID, "专家不存在，请重新选择", 400)
    if expert.status != "active":
        raise BizError(BizCode.PARAM_INVALID, "该专家已停用，请重新选择", 400)
    return expert


def _merge_expert_skills(
    db: Session,
    expert: Expert,
    resolved: List[ResolvedSkill],
    permissions: set,
) -> List[ResolvedSkill]:
    """专家绑定技能并入本轮技能集（D10-22：expert_skill=等价预绑定技能并入
    D10-21 技能集）。

    同闸同口径（规则 66「使用点即授权」不区分来源）：不存在/未启用/未审核 →
    静默忽略；可用但未持 skill:{code}:use → 40301。按 code 去重升序（多技能段
    排序口径与 resolve_skill_set 同源）。usable 行查询与
    skill_runtime._latest_usable 同口径（T06 资产只读，文件边界内复刻）。
    """
    bound_ids = [
        row[0]
        for row in db.execute(
            select(ExpertSkill.skill_id).where(ExpertSkill.expert_id == expert.id)
        ).all()
    ]
    if not bound_ids:
        return resolved
    expert_codes = {
        row[0]
        for row in db.execute(
            select(Skill.code).where(Skill.tenant_id == 1, Skill.id.in_(bound_ids))
        ).all()
    }
    merged = {skill.code: skill for skill in resolved}
    for code in sorted(expert_codes - merged.keys()):
        row = db.execute(
            select(Skill)
            .where(
                Skill.tenant_id == 1,
                Skill.code == code,
                Skill.status == "enabled",
                Skill.review_status == "approved",
            )
            .order_by(Skill.id.desc())
        ).scalars().first()
        if row is None:
            continue  # 静默忽略（视同未绑定，防试探存在性——D10-21② 顺延）
        if f"skill:{row.code}:use" not in permissions:
            raise BizError(
                BizCode.PERMISSION_DENIED,
                f"当前账号未开通技能「{row.name}」，请联系管理员",
                403,
            )
        merged[row.code] = ResolvedSkill(
            code=row.code, name=row.name, description=(row.description or "").strip(),
        )
    return [merged[code] for code in sorted(merged)]


def _build_expert_context(
    db: Session,
    user: CurrentUser,
    session_id: int,
    expert: Expert,
) -> Optional[str]:
    """装配 EXPERT_CONTEXT SOUL 卡段（persona_json 三段渲染，D10-22）。

    防线与 SKILL_CONTEXT 同款（规则 65 顺延）：段标记串扰中和（persona 文本内
    EXPERT_CONTEXT 标记先行剔除）+ tool_service._filter_injection 注入清洗；
    persona_json 解析失败 → WARN + None（降级无 SOUL 段不 crash，A3② 同口径）。
    """
    try:
        persona = json.loads(expert.persona_json)
    except (json.JSONDecodeError, TypeError):
        logger.warning("专家 persona_json 解析失败，本轮跳过 SOUL 段：expert_id=%s", expert.id)
        return None
    sections: List[str] = []
    for key, label in (("role", "角色"), ("tone", "语气风格"), ("boundary", "边界")):
        value = str(persona.get(key) or "")
        value = value.replace(EXPERT_CONTEXT_BEGIN, "").replace(EXPERT_CONTEXT_END, "")
        cleaned = tool_service._filter_injection(
            db,
            user=user,
            session_id=session_id,
            tool=f"expert:{expert.code}",
            target=f"expert:{expert.code}",
            text=value,
        )
        sections.append(f"## {label}\n{cleaned}")
    return (
        f"{EXPERT_CONTEXT_BEGIN}\n"
        f"以下为当前会话绑定专家「{expert.name}」的人设卡（SOUL），须在本会话全程严格遵守：\n"
        + "\n\n".join(sections)
        + f"\n{EXPERT_CONTEXT_END}"
    )


# ---------------------------------------------------------------------------
# 装配区 processor 管线（ADK 对照 #130，参照 ADK single_flow.py：顺序即语义）：
# prepare_chat 内联装配次序抽成 16 步有序列表，此后新增/删减装配环节=在
# ASSEMBLY_PIPELINE 插/删一项，不再改 prepare_chat 核心。纪律：
#   - 每步单一职责，签名统一 (ctx) -> None；_AssemblyCtx 每请求新建（禁止模块级单例）
#   - 既有助手（_resolve_guardrails/_apply_readonly_guard/_build_expert_context/
#     assemble_context 等）签名不动，步做薄壳；模块全局名调用保 monkeypatch 缝
#   - tools 的 None 语义=无步命中不下发（stream_chat force_final 判据），不得归一化空列表
# ---------------------------------------------------------------------------


@dataclass
class _AssemblyCtx:
    """单轮装配上下文：输入区由 prepare_chat 前置闸置入（步只读），装配区字段由各步依序读写。"""

    # -- 输入区（前置闸产出） --
    db: Session
    user: CurrentUser
    agent: Agent
    session: ChatSession
    agent_code: str
    permissions: Set[str]
    perm_granted: bool
    entry_id: Optional[int]
    expert: Optional[Expert]
    resolved_skills: List[Skill]
    input_text: str
    attachments: List[ChatAttachmentIn]
    # 2026-10-19（051）：对话权限档位（readonly/auto/full；auto=既有行为），由
    # prepare_chat 解析（新建=入参、续聊=会话持久值）后置入只读输入区
    permission_mode: str = "auto"
    # -- 装配区（各步产出；默认值=零命中/未下发既有语义） --
    has_ds_perm: bool = False
    effective_ds_perm: bool = False
    scope_ds_id: Optional[int] = None
    system_prompt: str = ""
    skill_hits: Optional[List[dict]] = None
    skill_codes: Optional[Dict[str, str]] = None
    guard_max_steps: Optional[int] = None
    guard_timeout_seconds: Optional[int] = None
    guard_readonly: bool = False
    tools: Optional[List[dict]] = None
    command_scene: Optional[str] = None
    web_search_on: bool = False
    report_tool_on: bool = False
    kb_doc_tool_on: bool = False
    user_pref_tool_on: bool = False
    memory_tool_on: bool = False
    skill_tool_on: bool = False
    skill_install_tool_on: bool = False
    alert_tool_on: bool = False
    task_tool_on: bool = False
    write_local_file_tool_on: bool = False
    data_api_tool_on: bool = False
    mcp_conn_tool_on: bool = False
    data_scope_tool_on: bool = False
    mcp_registry: Optional[Dict[str, Dict[str, Any]]] = None
    history: List[dict] = field(default_factory=list)
    injected_context: Optional[str] = None
    kb_meta: Optional[dict] = None
    user_turn_text: str = ""
    attachment_meta: Optional[List[dict]] = None
    image_parts: List[dict] = field(default_factory=list)
    compaction_summary: Optional[str] = None
    messages: List[dict] = field(default_factory=list)
    context_truncated: bool = False
    # 装配预取（codex 对照批次 N）：key→Future，由 prepare_chat 启动、消费步读取；
    # None=未预取（开关关闭/启动失败），消费步回落原串行计算
    prefetch: Optional[Dict[str, Any]] = None


def _asm_permissions_scope(ctx: _AssemblyCtx) -> None:
    """步 1 权限动态判定（D4-3 + 迭代 8 / D8-9③）：permissions 实时装配（deps 每请求
    读库，US-8 加点即生效）；getattr 兜底兼容测试替身（无 permissions 属性的
    SimpleNamespace 按无权限处理）。

    effective_ds_perm = datasource:read 或 使用点命中（D8-9③ 使用点即数据授权）；
    来源仅为使用点时 scope_ds_id=agent.datasource_id（工具收口该数据源），
    agent 未绑数据源 → 工具不下发；持 datasource:read 用户恒不收口（零变化）。

    entry_id 闸口（迭代 6 / D6-12）：命中 published entry（须归属当前 agent）且
    tools_enabled=0 的「纯对话应用」→ effective_ds_perm=False（工具不下发 +
    system prompt 按无权限裁剪，复用 D4-3 同一管线，闸口只在工具装配单点生效）；
    entry 未传/不存在/已下线/归属不符 → 忽略 entry 上下文回落 agent 级默认
    （存量调用零变化，R2-11 口径顺延）。
    """
    has_ds_perm = "datasource:read" in ctx.permissions
    effective_ds_perm = has_ds_perm or ctx.perm_granted
    scope_ds_id: Optional[int] = None
    if effective_ds_perm and not has_ds_perm:
        scope_ds_id = ctx.agent.datasource_id
        if scope_ds_id is None:
            effective_ds_perm = False
    if ctx.entry_id is not None:
        entry = (
            ctx.db.query(AppEntry)
            .filter(
                AppEntry.id == ctx.entry_id,
                AppEntry.agent_code == ctx.agent_code,
                AppEntry.publish_status == "published",
            )
            .first()
        )
        if entry is not None and entry.tools_enabled == False:  # noqa: E712  MSSQL BIT 列须用 = 0
            effective_ds_perm = False
            scope_ds_id = None
    ctx.has_ds_perm = has_ds_perm
    ctx.effective_ds_perm = effective_ds_perm
    ctx.scope_ds_id = scope_ds_id


def _asm_system_prompt_base(ctx: _AssemblyCtx) -> None:
    """步 2 system prompt 标记段裁剪（留一剔一；无标记段智能体原样透传，向前兼容）。"""
    ctx.system_prompt = tool_service.build_system_prompt(
        ctx.agent.system_prompt, ctx.effective_ds_perm
    )


# {user.key} 占位符（ADK Instruction templating 对照 / 024 批次5）：key 白名单与
# user_profile_service 同口径（小写字母开头，小写字母/数字/下划线 ≤63）
_USER_PLACEHOLDER_RE = re.compile(r"\{user\.([a-z][a-z0-9_]{0,63})\}")


def _resolve_user_placeholders(prompt: str, values: Dict[str, Any]) -> str:
    """行级解析 system prompt 中 {user.key} 占位符（024 批次5①）。

    行内全部键有值 → 原位替换（值 str() 直取，长度预算由 assemble_context 统一兜底）；
    任一键无值 → 整行剔除（{key?} 可选段语义，ADK optional placeholder 对照）；
    无占位符行原样保留。单趟解析不回扫（替换值内再含 {user. 不展开，防循环注入）。
    """
    out: List[str] = []
    for line in prompt.split("\n"):
        keys = _USER_PLACEHOLDER_RE.findall(line)
        if not keys:
            out.append(line)
        elif all(k in values for k in keys):
            out.append(_USER_PLACEHOLDER_RE.sub(
                lambda m: str(values[m.group(1)]), line))
        # 任一键无值 → 整行剔除（{key?} 语义）
    return "\n".join(out)


def _asm_user_profile(ctx: _AssemblyCtx) -> None:
    """步 2b 用户偏好注入（ADK 对照 get_user_state / 024）：读 user_profile 全部键
    拼「用户偏好」system 段追加在基础 prompt 之后（expert 前置层随后叠加在前、
    SKILL_CONTEXT 在后——C3 三段拼接序顺延不变）；无偏好行零注入（存量调用零漂移）。
    值展示截断 200 字符（防长偏好挤占上下文，截断预算由 assemble_context 统一兜底）。

    批次5①：同步解析 system_prompt 中 {user.key} 占位符（ADK Instruction
    templating 对照）——行级替换，任一键无值整行剔除（{key?} 语义）；
    prompt 无占位符零开销直通。
    """
    rows = user_profile_service.list_preferences(ctx.db, ctx.user.tenant_id, ctx.user.id)
    values = {r["key"]: r["value"] for r in rows}
    if "{user." in ctx.system_prompt:
        ctx.system_prompt = _resolve_user_placeholders(ctx.system_prompt, values)
    if not rows:
        return
    lines = [
        f"- {r['key']}: {str(r['value'])[:200]}"
        for r in rows[:20]
    ]
    ctx.system_prompt = (
        f"{ctx.system_prompt}\n\n【用户偏好】\n" + "\n".join(lines)
        + "\n（以上为该用户的个人偏好，回答时遵循；与业务事实冲突时以事实为准）"
    )


def _asm_expert_context(ctx: _AssemblyCtx) -> None:
    """步 3 专家人设层叠加（D10-22，T11）：expert.system_prompt 在前、agent 业务约束
    层在后（V1.6 §6.4「叠加」口径）；随后追加 EXPERT_CONTEXT SOUL 卡段——
    段序先于此后的 SKILL_CONTEXT（D10-22 装配顺序），裁剪预算核算同源
    （est 计入 system_prompt 总长，assemble_context 统一截断）。
    """
    if ctx.expert is not None:
        ctx.system_prompt = f"{ctx.expert.system_prompt}\n\n{ctx.system_prompt}"
        expert_segment = _build_expert_context(ctx.db, ctx.user, int(ctx.session.id), ctx.expert)
        if expert_segment:
            ctx.system_prompt = f"{ctx.system_prompt}\n\n{expert_segment}"


def _asm_skill_context(ctx: _AssemblyCtx) -> None:
    """步 4 技能清单注入（迭代 10 / D10-21③，T06；#128 渐进披露）：SKILL_CONTEXT
    标记段追加裁剪后 system_prompt——每技能一行 code/名称/一句话描述，
    SKILL.md 正文不再随段注入（模型按清单调 read_skill 工具按需拉取）；
    文件缺失/损坏技能从清单剔除（降级跳过不 crash）；skill_hits 留痕随
    PreparedChat 进 meta_json（空技能集恒 None 零开销）；skill_codes=
    清单实际收录技能（read_skill 下发闸与执行闸同源单点）。
    """
    skill_hits: Optional[List[dict]] = None
    skill_codes: Optional[Dict[str, str]] = None
    if ctx.resolved_skills:
        skill_segment, skill_hits, readable_skills = skill_runtime.build_skill_context(
            ctx.db, ctx.user, int(ctx.session.id), ctx.resolved_skills
        )
        if skill_segment:
            ctx.system_prompt = f"{ctx.system_prompt}\n\n{skill_segment}"
        if readable_skills:
            skill_codes = {s["code"]: s["name"] for s in readable_skills}
    ctx.skill_hits = skill_hits
    ctx.skill_codes = skill_codes


def _asm_guardrails(ctx: _AssemblyCtx) -> None:
    """步 5 guardrails 运行期消费（ADK 对照收口 #122）：三键解析并钳制——
    max_steps 工具轮数上限覆盖（clamp 1..20）、timeout_sec 工具硬超时
    覆盖（clamp 5..600，喂 stream_chat）、readonly=True 剔除写副作用
    工具（步 11）；值型不合/越界一律忽略或钳制，配置错误永不阻断对话。
    """
    guardrails = _resolve_guardrails(ctx.agent)
    guard_max_steps = guardrails.get("max_steps")
    if isinstance(guard_max_steps, bool) or not isinstance(guard_max_steps, int):
        guard_max_steps = None
    else:
        guard_max_steps = max(1, min(20, guard_max_steps))
    guard_timeout = guardrails.get("timeout_sec")
    if isinstance(guard_timeout, bool) or not isinstance(guard_timeout, (int, float)):
        guard_timeout = None
    else:
        guard_timeout = max(5, min(600, int(guard_timeout)))
    ctx.guard_max_steps = guard_max_steps
    ctx.guard_timeout_seconds = guard_timeout
    # 2026-10-19（051）：readonly 档位与 agent guardrails.readonly 同效（档位即请求级
    # readonly guardrail；写工具剔除在步 11、联网补剔在步 11c）
    ctx.guard_readonly = guardrails.get("readonly") is True or ctx.permission_mode == "readonly"


def _asm_cost_analysis(ctx: _AssemblyCtx) -> None:
    """步 5b 成本分析全量指导（2026-09-11）：用户输入命中成本关键词时，
    动态追加 COST_ANALYSIS_SEGMENT 到 system_prompt 并提升 guard_max_steps
    至 14（8 模板 + 知识工作流 + save_report + 余量），确保 LLM 有足够轮次
    调用全部 8 个 nbslm-cost-* 模板，杜绝"数据不全面"。
    非成本场景零开销跳过。
    """
    if not any(kw in ctx.input_text for kw in _COST_KEYWORDS):
        return
    if "<!--COST_ANALYSIS:BEGIN-->" in ctx.system_prompt:
        return
    ctx.system_prompt = ctx.system_prompt + "\n\n" + COST_ANALYSIS_SEGMENT
    if ctx.guard_max_steps is None or ctx.guard_max_steps < _COST_ANALYSIS_MAX_ROUNDS:
        ctx.guard_max_steps = _COST_ANALYSIS_MAX_ROUNDS


def _asm_ds_tools(ctx: _AssemblyCtx) -> None:
    """步 6 工具 schema 组装（无点/纯对话应用 → None 不下发，模型根本没机会产生
    tool_call；使用点作用域 → build_tools 内模板清单收口 scope_ds_id，
    执行层同口径复核）。
    """
    ctx.tools = (
        tool_service.build_tools(ctx.db, ctx.user, scope_ds_id=ctx.scope_ds_id)
        if (hasattr(ctx.user, "permissions") and ctx.effective_ds_perm)
        else None
    )


_DS_SCOPE_SEGMENT = (
    "【数据源范围】用户提示中指定数据来源（如「基于M10数据库」「只用XX库」「不要用XX」）时：\n"
    "1. 只在你有权限的数据源范围内把指代匹配到唯一数据源"
    "（工具说明与发现结果中给出的数据源即你有权限的数据源，"
    "按名称/库名等字样匹配，如「M10数据库」对应名称或库名含 M10 的数据源）；\n"
    "2. 其后所有数据查询工具（list_tables/query_table 直查、query_view 视图、"
    "run_template 模板）仅限该数据源——视图与模板的所属数据源已在发现结果中标注，"
    "所属不符的严禁调用，严禁跨库混查；\n"
    "3. 指代在你的有权限数据源中无法唯一匹配时，先向用户列出候选并确认；"
    "指代指向的数据源你无权限时，如实告知无权限并停止，严禁拿其他数据源顶替。\n"
    "用户未指定数据来源时不受上述限制，按视图/模板用途与数据相关度自行选择。"
)


def _asm_ds_scope(ctx: _AssemblyCtx) -> None:
    """步 6b 数据源范围守则注入：会话 22958 病灶——提示词写明「基于M10数据库」
    仍混查 NBSLM/采购库。根因有二：模型只有数据源清单（list_tables 说明）却无范围
    约束规则；视图/模板发现结果不标所属数据源，规则无从执行。本步持数据权限 →
    system_prompt 追加【数据源范围】段（静态规则，清单仍由工具说明承载）；
    视图/模板所属标注由 tool_service 侧补齐。无权限零注入（存量零漂移）。
    """
    if not ctx.effective_ds_perm:
        return
    ctx.system_prompt = f"{ctx.system_prompt}\n\n{_DS_SCOPE_SEGMENT}"


def _asm_command_tool(ctx: _AssemblyCtx) -> None:
    """步 7 命令工具下发（迭代 10 / T10，D10-24/§7.5）：resolve_command_scene 双条件
    闸（本轮技能集命中 SCENE_SKILL_MAP 场景注册表 ∩ 持 command:confirm 点）
    → 追加 submit_write_command schema；与 ds 四工具正交（命令链不挂
    datasource:read 闸，demo 用户仅持 command:confirm 即可起草）。
    """
    command_scene = tool_service.resolve_command_scene(
        [skill.code for skill in ctx.resolved_skills], ctx.permissions
    )
    if command_scene is not None:
        ctx.tools = (ctx.tools or []) + [tool_service.build_command_tool_schema()]
    ctx.command_scene = command_scene


def _asm_web_search_tools(ctx: _AssemblyCtx) -> None:
    """步 8 联网搜索工具下发（迭代 11）：三闸取与，fail-closed——① 用户持
    chat:web-search 权限点（角色授权）② 用户 web_search_enabled 开关
    （build_current_user 实时装配，切开关即时生效）③ sys_config
    websearch.provider 可用（none=停用，热读 D10-18）。任一不满足 →
    不追加 web_search schema，模型根本没机会产生 tool_call。
    执行层 execute 内另有权限+开关双保险复核（纵深防御第二道）。
    """
    web_search_on = (
        "chat:web-search" in ctx.permissions
        and bool(getattr(ctx.user, "web_search_enabled", False))
        and web_search_service.provider_available(ctx.db)
    )
    if web_search_on:
        ctx.tools = (ctx.tools or []) + [
            tool_service.build_web_search_tool_schema(),
            tool_service.build_read_web_page_tool_schema(),
        ]
    ctx.web_search_on = web_search_on


def _asm_report_tool(ctx: _AssemblyCtx) -> None:
    """步 8b save_report 报告产物工具下发（迭代 12 / 019 DDL）：智能体维度单点闸
    （agent.report_enabled，管理面按智能体授权，默认开启）——与 web_search 三闸
    解耦（2026-09-10 拍板：不联网的大屏生成场景不必开联网闸）。False → 不追加
    schema，模型没有机会产生 tool_call；执行层 execute 内同口径复核
    （report_tool_enabled，纵深防御第二道）。readonly guard（步 11）仍会剔除
    （写副作用工具既有语义）。旧版随 web_search 下发的存量行为由 DDL 默认 1 承接。
    """
    report_tool_on = bool(getattr(ctx.agent, "report_enabled", True))
    if report_tool_on:
        ctx.tools = (ctx.tools or []) + [tool_service.build_report_tool_schema()]
    ctx.report_tool_on = report_tool_on


def _asm_delivery(ctx: _AssemblyCtx) -> None:
    """步 8b+ 交付守则段（2026-09-12 大屏交付批次）：save_report 下发在场
    （ctx.report_tool_on，步 8b 产出）→ system_prompt 追加【交付守则】——数据分析/
    监控看板/报表类任务必须以单文件 HTML 报告（数据分析监控大屏）收尾。只读
    ctx.report_tool_on，追加不读前序产物（C12，与 C11 同性质）。
    2026-09-13 扩写：守则含图表钻取要求 + 双看板按需求触发（用户同时点名两类产物才调两次
    save_report）。已知降级：rescue 补交轮条件是"本回合无 report 产物"，轮次耗尽时第一张
    已出而第二张未出 → 第二张不再获补交机会，需用户追问才会补交（平台不保证模型主动说明缺口）。"""
    if not ctx.report_tool_on:
        return
    ctx.system_prompt = f"{ctx.system_prompt}\n\n{_DELIVERY_SEGMENT}"


def _asm_kb_doc_tool(ctx: _AssemblyCtx) -> None:
    """步 8c save_kb_doc 知识库写入工具下发（2026-09-10 / 023 DDL）：智能体维度单点闸
    （agent.kb_write_enabled，管理面按智能体授权，默认关闭——写敏感操作与只读的
    save_report 相反）。False → 不追加 schema，模型没有机会产生 tool_call；
    执行层 execute 内同口径复核（kb_doc_tool_enabled，纵深防御第二道）。
    readonly guard（步 11）仍会剔除（写副作用工具既有语义）。
    """
    kb_doc_tool_on = bool(getattr(ctx.agent, "kb_write_enabled", False))
    if kb_doc_tool_on:
        ctx.tools = (ctx.tools or []) + [
            tool_service.build_kb_doc_tool_schema(ctx.db, user=ctx.user)
        ]
    ctx.kb_doc_tool_on = kb_doc_tool_on


def _asm_user_pref_tool(ctx: _AssemblyCtx) -> None:
    """步 8d save_user_pref 用户偏好写入工具下发（2026-09-11 / 024 DDL）：智能体维度
    单点闸（agent.user_pref_enabled，管理面按智能体授权，默认关闭——写敏感操作与
    save_report 相反）。False → 不追加 schema，模型没有机会产生 tool_call；
    执行层 execute 内同口径复核（user_pref_tool_enabled，纵深防御第二道）。
    readonly guard（步 11）仍会剔除（写副作用工具既有语义）；非交付型工具不进
    rescue/收口菜单（save_report/save_kb_doc 专属语义，偏好保存是机会性动作）。
    """
    user_pref_tool_on = bool(getattr(ctx.agent, "user_pref_enabled", False))
    if user_pref_tool_on:
        ctx.tools = (ctx.tools or []) + [tool_service.build_user_pref_tool_schema()]
    ctx.user_pref_tool_on = user_pref_tool_on


def _asm_memory_tool(ctx: _AssemblyCtx) -> None:
    """步 8e 记忆工具下发（2026-09-11 / 024 DDL，ADK 对照 MemoryService；批次 N+2
    扩双模式）：智能体维度单点闸（agent.memory_enabled，管理面按智能体授权，
    默认关闭——写敏感操作与 save_report 相反）。开启时同时下发 save_memory（写，
    ADK 记忆沉淀）与 recall_memory（只读检索，ADK load_memory 对照——preload 注入
    top-5 是窄窗口，模型可换词深挖/显式核对）。False → 不追加 schema，模型没有
    机会产生 tool_call；执行层 execute 内同口径复核（memory_tool_enabled，纵深
    防御第二道）。readonly guard（步 11）只剔除 save_memory（recall_memory 只读
    保留）；仅 save_memory 进 rescue/末工具轮收口菜单（交付型语义，检索是机会性
    读取）。
    """
    memory_tool_on = bool(getattr(ctx.agent, "memory_enabled", False))
    if memory_tool_on:
        ctx.tools = (ctx.tools or []) + [
            tool_service.build_memory_tool_schema(),
            tool_service.build_recall_tool_schema(),
        ]
    ctx.memory_tool_on = memory_tool_on


def _asm_skill_tool(ctx: _AssemblyCtx) -> None:
    """步 8f save_skill 对话生成技能包工具下发（2026-09-18 / 031 DDL）：智能体维度
    单点闸（agent.skill_write_enabled，管理面按智能体授权，默认关闭——技能包落盘
    skills/ 属写敏感操作）。False → 不追加 schema，模型没有机会产生 tool_call；
    执行层 execute 内同口径复核（skill_tool_enabled，纵深防御第二道）。
    readonly guard（步 11）仍会剔除（写副作用工具既有语义）；机会性动作不进
    rescue/收口菜单（同 save_user_pref 口径）。
    """
    skill_tool_on = bool(getattr(ctx.agent, "skill_write_enabled", False))
    if skill_tool_on:
        ctx.tools = (ctx.tools or []) + [tool_service.build_skill_tool_schema()]
    ctx.skill_tool_on = skill_tool_on


def _asm_skill_install_tool(ctx: _AssemblyCtx) -> None:
    """步 8f2 install_skill 对话内自主安装技能包工具下发（2026-10-17 / 048 DDL）：
    双闸取与=智能体维度 agent.skill_install_enabled（管理面按智能体授权，默认关闭）
    ∧ 操作者权限点 skill:manage（与管理面上传/审核/启用同一权限=安装意图背书，
    同 expert_suite「管理员显式安装即背书」口径）——任一不满足不下发 schema；
    执行层 execute 内同口径复核（skill_install_tool_enabled + skill:manage，
    纵深防御第二道）。readonly guard（步 11）仍会剔除（写副作用工具既有语义）；
    机会性动作不进 rescue/收口菜单（同 save_skill 口径）。
    """
    on = bool(getattr(ctx.agent, "skill_install_enabled", False)) and \
        "skill:manage" in (ctx.permissions or set())
    if on:
        ctx.tools = (ctx.tools or []) + [tool_service.build_install_skill_tool_schema()]
    ctx.skill_install_tool_on = on


def _asm_local_file_tool(ctx: _AssemblyCtx) -> None:
    """步 8f3 read_local_file 本地文件/目录读取工具下发（2026-10-17 / 049）：
    目录引用附件（048 口径：选文件夹只挂路径清单不上传内容）或消息含本机绝对
    路径时，执行期自动列出目录/读取文件正文。用户决策：根目录范围=不限、
    使用权限=所有登录用户（无授权闸，只读不入 readonly guard 剔除名单）、
    .doc 旧格式启发式解析正文。服务层永不抛错（结构化 status/message 返回）。
    """
    ctx.tools = (ctx.tools or []) + [tool_service.build_local_file_tool_schema()]


def _asm_alert_tool(ctx: _AssemblyCtx) -> None:
    """步 8g save_alert 对话生成业务预警工具下发（2026-09-20 / 036 DDL）：智能体维度
    单点闸（agent.alert_write_enabled，管理面按智能体授权，默认关闭——业务单据落库
    属写敏感操作）。False → 不追加 schema，模型没有机会产生 tool_call；执行层
    execute 内同口径复核（alert_tool_enabled，纵深防御第二道）。
    readonly guard（步 11）仍会剔除（写副作用工具既有语义）；机会性动作不进
    rescue/收口菜单（同 save_skill 口径）。
    2026-09-20 批次3：开启时追加【预警生成】段（C13 同性质——只读本步产物追加
    system_prompt，不读前序产物），点名生成预警单必须落单并告知单号/审核路径。
    """
    alert_tool_on = bool(getattr(ctx.agent, "alert_write_enabled", False))
    if alert_tool_on:
        ctx.tools = (ctx.tools or []) + [tool_service.build_alert_tool_schema()]
        ctx.system_prompt = f"{ctx.system_prompt}\n\n{_ALERT_SEGMENT}"
    ctx.alert_tool_on = alert_tool_on


_TASK_SEGMENT = (
    "【定时任务创建】用户明确要求「每天/每周/每隔几小时自动做某事」时，用 save_task "
    "建任务：先确认调度方式与执行内容，input_text 要写成脱离本次对话也能独立执行的"
    "完整指令（可用 {{today}}/{{yesterday}}/{{now}} 日期变量）。一次只建一条，建完"
    "复述任务名/调度/下次执行时间，并告知可在「任务运行记录」页查看每次结果；"
    "未经用户明确要求不得创建。"
)


def _asm_task_tool(ctx: _AssemblyCtx) -> None:
    """步 8g2 save_task 对话创建定时任务工具下发（2.1.76 / 060 DDL）：双闸取与——
    智能体维度 agent.task_write_enabled（管理面按智能体授权，默认关闭）∧ 用户持
    task:manage（与 HTTP 建任务同一权限点，防对话内绕过管理面建单）。
    False → 不追加 schema；执行层 execute 内同口径双重复核（纵深防御第二道）。
    readonly guard（步 11）仍会剔除（写副作用工具既有语义）。
    """
    task_tool_on = bool(
        getattr(ctx.agent, "task_write_enabled", False)
        and "task:manage" in (ctx.permissions or set())
    )
    if task_tool_on:
        ctx.tools = (ctx.tools or []) + [tool_service.build_task_tool_schema()]
        ctx.system_prompt = f"{ctx.system_prompt}\n\n{_TASK_SEGMENT}"
    ctx.task_tool_on = task_tool_on


def _asm_data_api_tool(ctx: _AssemblyCtx) -> None:
    """步 8h save_data_api 数据 API 生成工具下发（2026-10-02 / 043 DDL）：智能体
    维度单点闸（agent.api_write_enabled，默认关闭——对外数据出口属写敏感操作）。
    False → 不追加 schema；执行层 execute 内同口径复核（纵深防御第二道）。
    readonly guard（步 11）仍会剔除；机会性动作不进 rescue/收口菜单。
    """
    on = bool(getattr(ctx.agent, "api_write_enabled", False))
    if on:
        ctx.tools = (ctx.tools or []) + [tool_service.build_data_api_tool_schema()]
    ctx.data_api_tool_on = on


def _asm_mcp_conn_tool(ctx: _AssemblyCtx) -> None:
    """步 8i save_mcp_connection MCP 连接生成工具下发（2026-10-02 / 043 DDL）：
    智能体维度单点闸（agent.mcp_write_enabled，默认关闭——连接即对外数据通道）。
    语义同 _asm_data_api_tool；readonly guard 剔除；不进 rescue/收口菜单。
    """
    on = bool(getattr(ctx.agent, "mcp_write_enabled", False))
    if on:
        ctx.tools = (ctx.tools or []) + [tool_service.build_mcp_conn_tool_schema()]
    ctx.mcp_conn_tool_on = on


def _asm_data_scope_tool(ctx: _AssemblyCtx) -> None:
    """步 8j save_data_scope 数据权限绑定工具下发（2026-10-03）：操作者权限点
    单点闸（scope:manage，与管理面数据范围绑定 PUT /users/{id}/data-scopes 同一
    权限）——纯管理能力，非持权者不下发 schema；执行层 execute 内同口径复核
    （纵深防御第二道）。readonly guard（步 11）仍会剔除；不进 rescue/收口菜单。
    """
    on = "scope:manage" in (ctx.permissions or set())
    if on:
        ctx.tools = (ctx.tools or []) + [tool_service.build_data_scope_tool_schema()]
    ctx.data_scope_tool_on = on


def _asm_mcp_tools(ctx: _AssemblyCtx) -> None:
    """步 9 MCP 工具下发（ADK 对照收口 #127）：connected 且已拉取工具清单
    （tools_json 缓存）的服务器，readonly 启发工具注册为
    mcp_{code}_{tool}——写类不注册（R10-19 fail-closed），未拉清单
    不注册（清单缓存闸）。无 MCP 服务器/全不可注册 → (None, {}) 零开销。
    """
    mcp_tools, mcp_registry = mcp_runtime.build_mcp_tools(ctx.db, user_id=ctx.user.id)
    if mcp_tools:
        ctx.tools = (ctx.tools or []) + mcp_tools
        # P1（2026-10-05）：MCP 回连工具下发时，用户可能无 datasource:read——
        # 静态「未开通数据查询权限」段与实际可用的 mcp 取数工具矛盾（模型会保守
        # 拒答）。有 MCP 工具在场即剔除该段，取数口径由 MCP 连接语义接管。
        ctx.system_prompt = tool_service._NO_DS_PERM_RE.sub("\n", ctx.system_prompt)
    ctx.mcp_registry = mcp_registry


def _asm_read_skill_tool(ctx: _AssemblyCtx) -> None:
    """步 10 read_skill 工具下发（ADK 对照收口 #128 渐进披露）：本轮技能清单非空
    （有落盘可用的激活技能）→ 追加 read_skill schema——正文不随清单注入，
    模型按清单 code 按需拉取指令全文；执行侧 execute 以 skill_codes 为闸
    （同源单点，纵深一致）。
    """
    if ctx.skill_codes:
        ctx.tools = (ctx.tools or []) + [tool_service.build_read_skill_tool_schema()]


def _asm_readonly_guard(ctx: _AssemblyCtx) -> None:
    """步 11 readonly guardrail（ADK 对照收口 #122）：剔除写副作用工具，命令场景
    一并置 None（_apply_readonly_guard 纯函数，见定义处）；居步 6-10 之后——
    剔除对象由前序步写入；web_search_on 标志不随剔除回写（既有语义勿顺手修）。
    """
    if ctx.guard_readonly:
        ctx.tools, ctx.command_scene = _apply_readonly_guard(ctx.tools, ctx.command_scene)


# 2.1.51 本地写文件指导段（full 档补发 write_local_file 时追加）：消歧「平台 KB
# ≠ 本地 wiki 目录」——会话 3081 实证模型把「生成知识库/wiki」全部理解成
# save_kb_doc 落平台库，物理 wiki/ 目录始终不生成
_WRITE_LOCAL_SEGMENT = (
    "【本地文件写入指导】你已获本地写文件能力 write_local_file（本机磁盘建目录+写文件，"
    "UTF-8）。口径：save_kb_doc 落平台向量知识库（网页端可检索），write_local_file 落"
    "本机磁盘（用户可在资源管理器打开）——两者是不同的产物。当用户要求「生成知识库/"
    "wiki/文档目录/把结果导出成文件/落盘」且语境指向本地文件时，必须调用 "
    "write_local_file 实际生成：path=写入根目录（本机绝对路径，目录自动创建，如 "
    "D:\\知识库\\IATF16949\\wiki），files 数组一次传全部文件（每项 {path: 相对路径可含"
    "子目录, content: 文件全文}）；单次最多 30 个文件、单文件 ≤6 万字符，超出分多次"
    "调用。写完后向用户列出实际生成的目录树与文件清单，不得只在回复正文描述而不调用。"
)


def _asm_permission_mode_tools(ctx: _AssemblyCtx) -> None:
    """步 11c 对话权限档位工具面（2026-10-19 / 051，Codex 三档权限对照）：
    - readonly：写工具已由步 11 剔除，此处补剔 web_search（只读档不含联网）并
      置 web_search_on=False（执行层同口径拒执，纵深防御）；
    - full：会话内临时开智能体维度写工具闸（不动 agent 表列，会话结束即失效）
      ——report/kb_doc/user_pref/memory/skill/alert 六组补发 schema 并置标志；
      2.1.51 增补 write_local_file 本地写文件（建目录+写文件，档位单点授权，
      执行层二次复核 permission_mode）并追本地写入指导段（消歧平台 KB ≠ 本地
      wiki 目录）；管理面五工具 install_skill/save_task/save_data_api/
      save_mcp_connection/save_data_scope 不覆盖（RBAC 权限点 + agent 闸硬约束，
      档位不得架空——建任务/装技能等同管理面写操作，须管理员按智能体显式授权）；
      web_search 补开仍要求权限点 ∧ provider 可用（用户开关被显式选档压过——
      选「完全控制」即用户意愿表达）；report/alert 新开时补追对应指导段
      （C12/C13 同性质）；
    - auto：零变化（存量行为）。居步 11 后——full 补发的 schema 不被剔除。
    """
    if ctx.permission_mode == "readonly":
        if ctx.tools is not None:
            stripped = {tool_service.WEB_SEARCH_TOOL_NAME, tool_service.READ_WEB_PAGE_TOOL_NAME}
            ctx.tools = [
                t for t in ctx.tools
                if t.get("function", {}).get("name") not in stripped
            ] or None
        ctx.web_search_on = False
        return
    if ctx.permission_mode != "full":
        return
    if not ctx.report_tool_on:
        ctx.tools = (ctx.tools or []) + [tool_service.build_report_tool_schema()]
        ctx.report_tool_on = True
        ctx.system_prompt = f"{ctx.system_prompt}\n\n{_DELIVERY_SEGMENT}"
    if not ctx.kb_doc_tool_on:
        ctx.tools = (ctx.tools or []) + [
            tool_service.build_kb_doc_tool_schema(ctx.db, user=ctx.user)
        ]
        ctx.kb_doc_tool_on = True
    if not ctx.user_pref_tool_on:
        ctx.tools = (ctx.tools or []) + [tool_service.build_user_pref_tool_schema()]
        ctx.user_pref_tool_on = True
    if not ctx.memory_tool_on:
        ctx.tools = (ctx.tools or []) + [
            tool_service.build_memory_tool_schema(),
            tool_service.build_recall_tool_schema(),
        ]
        ctx.memory_tool_on = True
    if not ctx.skill_tool_on:
        ctx.tools = (ctx.tools or []) + [tool_service.build_skill_tool_schema()]
        ctx.skill_tool_on = True
    if not ctx.alert_tool_on:
        ctx.tools = (ctx.tools or []) + [tool_service.build_alert_tool_schema()]
        ctx.alert_tool_on = True
        ctx.system_prompt = f"{ctx.system_prompt}\n\n{_ALERT_SEGMENT}"
    # 2.1.51 本地写文件：full 档专属（无 agent 闸——档位即授权，执行层二次复核）
    if not ctx.write_local_file_tool_on:
        ctx.tools = (ctx.tools or []) + [tool_service.build_write_local_file_tool_schema()]
        ctx.write_local_file_tool_on = True
        ctx.system_prompt = f"{ctx.system_prompt}\n\n{_WRITE_LOCAL_SEGMENT}"
    if (
        not ctx.web_search_on
        and "chat:web-search" in ctx.permissions
        and web_search_service.provider_available(ctx.db)
    ):
        ctx.tools = (ctx.tools or []) + [
            tool_service.build_web_search_tool_schema(),
            tool_service.build_read_web_page_tool_schema(),
        ]
        ctx.web_search_on = True


def _asm_initial_state(ctx: _AssemblyCtx) -> None:
    """步 11b 会话背景注入（ADK 对照 create_session(state) / 024）：会话
    initial_state_json 非空 → 拼「会话背景」段追加 system_prompt 末尾（先于 history——
    背景属会话级事实，模型先读背景再看历史）；续聊轮持续注入保持上下文在场；
    无种子/解析失败零注入（存量会话零漂移）。仅收 str/int/float/bool 值
    （prepare_chat 已同口径校验，此处防御性跳过其余类型）。
    """
    raw = getattr(ctx.session, "initial_state_json", None)
    if not raw:
        return
    try:
        obj = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return
    if not isinstance(obj, dict) or not obj:
        return
    lines: List[str] = []
    for key, value in list(obj.items())[:20]:
        if isinstance(value, bool):
            shown = "true" if value else "false"
        elif isinstance(value, (int, float)):
            shown = str(value)
        elif isinstance(value, str):
            shown = value[:200]
        else:
            continue
        lines.append(f"- {key}: {shown}")
    if lines:
        ctx.system_prompt = (
            f"{ctx.system_prompt}\n\n【会话背景】\n" + "\n".join(lines)
            + "\n（以上为发起本会话时携带的背景信息，回答时参考）"
        )


def _asm_history(ctx: _AssemblyCtx) -> None:
    """步 12 历史消息（排除本轮）：role∈{user,assistant} 且 msg_type='text'，seq 倒序取
    最近 recent_n 条后反转正序；tool 行（msg_type='tool_call'）天然排除（D4-7）；
    content_json 解析失败行跳过（防御，§7.2，异常处置留步内不上提管线级）；
    已压缩段过滤（#125 ADK 对照）：seq > summary_seq（该段事实由
    compaction_summary 摘要消息承载，不重复进上下文）；NULL=从未压缩全量。
    撤回墓碑（2026-09-11 / 024 chat_message.hidden）：hidden=1 行不进上下文
    （与 list_messages/export 同口径）。
    """
    query = ctx.db.query(ChatMessage).filter(
        ChatMessage.session_id == ctx.session.id,
        ChatMessage.role.in_(("user", "assistant")),
        ChatMessage.msg_type == "text",
        ChatMessage.seq > (ctx.session.summary_seq or 0),
        ChatMessage.hidden == False,
    )
    rows = query.order_by(ChatMessage.seq.desc()).limit(settings.llm_context_recent_n).all()
    history: List[dict] = []
    for row in reversed(rows):
        try:
            text = json.loads(row.content_json)["text"]
        except (json.JSONDecodeError, KeyError, TypeError):
            logger.warning("跳过 content_json 解析失败的消息行：id=%s", row.id)
            continue
        # P1-3 模型可见修复（DSH repair.ts 对照，2026-10-03）：truncated=1（中断/
        # 链耗尽部分落库）的 assistant 消息注入断点标记——模型知道上文在此被打断，
        # 而非把半截文本当完整结论接话；标记只进 LLM 上下文，回放/前端展示读原文
        suffix = ""
        if row.role == "assistant" and bool(getattr(row, "truncated", False)):
            suffix = "\n\n（注：此回复因中断未完整生成，以上为已生成部分）"
        history.append({"role": row.role, "text": str(text) + suffix})
    # 尾随 user 无回复（中断时零文本产出 → assistant 行缺失）：合成 assistant 标记
    # 隔开，避免「历史尾 user + 本轮 input user」连续两轮提问且上一问在语境中蒸发
    if history and history[-1]["role"] == "user":
        history.append({
            "role": "assistant",
            "text": "（上一轮回复因对话中断未生成）",
        })
    ctx.history = history


def _compute_rag_injection(
    db: Session,
    *,
    agent_id: int,
    session_id: int,
    expert_base_id: Optional[int],
    user: CurrentUser,
    input_text: str,
) -> tuple[Optional[str], Optional[dict]]:
    """RAG 注入重计算（步 13 步体抽纯函数，codex 对照批次 N 预取复用）：
    返回 (segment, meta)，无 active 绑定 / 注入 None → (None, None)。

    052 知识库权限增强（人侧双闸，库可见性归口 kb_access）：
    ① kb:use（或 kb:manage）功能闸——不持则整轮不注入（历史行为零漂移：
       r_admin/r_user/r_app_user 种子已全持 kb:use）；
    ② 库级可见性交集——绑定库 ∩ kb_access.visible_base_ids(read)；不可见库
       静默剔除且不回显库名，meta 落 kb_skipped_invisible 供前端提示；
    ③ 文档级可见集（visible_doc_ids）传入检索管线候选阶段过滤。
    """
    bound_base_ids = [
        int(row[0])
        for row in db.query(AgentKbBinding.base_id)
        .join(KbBase, KbBase.id == AgentKbBinding.base_id)
        .filter(
            AgentKbBinding.tenant_id == 1,
            AgentKbBinding.agent_id == agent_id,
            KbBase.status == "active",
            KbBase.is_active == True,  # noqa: E712  # 052：软删库不注入
        )
        .all()
    ]
    if expert_base_id is not None and expert_base_id not in bound_base_ids:
        expert_base_active = (
            db.query(KbBase)
            .filter(KbBase.id == expert_base_id, KbBase.status == "active", KbBase.is_active == True)  # noqa: E712
            .first()
        )
        if expert_base_active is not None:
            bound_base_ids.append(expert_base_id)
    if not bound_base_ids:
        return None, None

    # 052 ①：功能闸（无 kb:use 且无 kb:manage → 不注入照常对话；
    # 防御式读取——测试 SimpleNamespace mock 用户可能缺 permissions 属性）
    user_perms = getattr(user, "permissions", None) or set()
    if "kb:use" not in user_perms and "kb:manage" not in user_perms:
        return None, None
    # 052 ②：库级可见性交集（不可见库静默剔除，不泄露存在性）
    visible = kb_access.visible_base_ids(db, user, "read")
    skipped_invisible = any(bid not in visible for bid in bound_base_ids)
    bound_base_ids = [bid for bid in bound_base_ids if bid in visible]
    if not bound_base_ids:
        return None, None
    # 052 ③：文档级可见集（候选阶段过滤，检索管线零分叉复用）
    doc_ids_allowed = sorted(kb_access.visible_doc_ids(db, user, bound_base_ids))
    injection = kb_rag_service.build_injection(
        db, user, session_id, bound_base_ids, input_text, doc_ids_allowed=doc_ids_allowed
    )
    if injection is None:
        return None, None
    meta = dict(injection.meta or {})
    if skipped_invisible:
        meta["kb_skipped_invisible"] = True
    return injection.segment, meta


def _compute_memory_hits(
    db: Session,
    *,
    memory_enabled: bool,
    tenant_id: int,
    user_id: int,
    input_text: str,
) -> List[dict]:
    """记忆召回重计算（步 13b 步体抽纯函数，codex 对照批次 N 预取复用）：
    闸关闭 / 零命中 / 异常 → []（fail-open 与步内原口径一致）。
    批次 N+2：注入路径过 RECALL_MIN_SCORE 最低余弦门槛（挡无关记忆的每轮垃圾税；
    工具路径 recall_memory 不过滤，模型看 score 自判）。"""
    if not memory_enabled:
        return []
    try:
        return list(chat_memory_service.recall(
            db, tenant_id, user_id, input_text,
            min_score=chat_memory_service.RECALL_MIN_SCORE,
        ))
    except Exception:  # noqa: BLE001 —— 记忆注入失败永不阻断对话（fail-open）
        logger.exception("历史记忆检索异常（本轮跳过注入）")
        return []


def _start_assembly_prefetch(
    *,
    user: CurrentUser,
    agent_id: int,
    expert_base_id: Optional[int],
    memory_enabled: bool,
    input_text: str,
    session_id: int,
) -> tuple[ThreadPoolExecutor, Dict[str, Future]]:
    """装配预取启动（codex 对照批次 N，对齐 Codex 并行装配）：RAG/记忆两个重 IO 步
    （本地 embedding 推理 + chunk 检索）与管线前段并行计算。每 worker 自开
    SessionLocal（SQLAlchemy Session 非线程安全，kb_rag_service 先例）且只收原始
    类型参数；异常吞掉返回 None → 消费点回落串行（行为零变化）。"""
    executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="asm-prefetch")

    def _rag_worker():
        db = SessionLocal()
        try:
            return _compute_rag_injection(
                db,
                agent_id=agent_id,
                session_id=session_id,
                expert_base_id=expert_base_id,
                user=user,
                input_text=input_text,
            )
        except Exception:  # noqa: BLE001
            logger.exception("装配预取 RAG 失败（消费点回落串行）")
            return None
        finally:
            db.close()

    def _memory_worker():
        db = SessionLocal()
        try:
            return _compute_memory_hits(
                db,
                memory_enabled=True,
                tenant_id=user.tenant_id,
                user_id=user.id,
                input_text=input_text,
            )
        except Exception:  # noqa: BLE001
            logger.exception("装配预取记忆失败（消费点回落串行）")
            return None
        finally:
            db.close()

    futures: Dict[str, Future] = {"rag": executor.submit(_rag_worker)}
    if memory_enabled:
        futures["memory"] = executor.submit(_memory_worker)
    return executor, futures


def _consume_prefetch(ctx: _AssemblyCtx, key: str) -> Optional[Any]:
    """消费预取结果：键缺失（未预取/开关关闭/闸未提交/worker 失败）或等待超时
    → None，消费步回落原串行计算路径（行为零变化兜底）。"""
    if not ctx.prefetch:
        return None
    future = ctx.prefetch.get(key)
    if future is None:
        return None
    try:
        return future.result(timeout=settings.chat_prefetch_wait_seconds)
    except FuturesTimeoutError:
        logger.warning(
            "装配预取 %s 超 %ss 等待上限，回落串行",
            key, settings.chat_prefetch_wait_seconds,
        )
        return None
    except Exception:  # noqa: BLE001
        logger.exception("装配预取 %s 结果异常，回落串行", key)
        return None


def _asm_rag_injection(ctx: _AssemblyCtx) -> None:
    """步 13 RAG 注入（迭代 7 / D7-18①）：绑定库 ∩ active → build_injection
    （检索+过滤+组段在 3s 内层线程护栏内，超时/异常 → 不注入照常对话 N2）；
    有 active 绑定即产 kb_meta（含零命中轮，D7-19），无绑定恒 None 零开销。

    专家绑定库并入（D10-22，T11）：expert.kb_base_id 与 agent_kb_binding
    并集去重（active 同口径——非 active 库不注入，绑定保留）；kb_rag_service
    .build_injection 复用零改动。

    只读 ctx.input_text 纯文本——RAG 查询不含附件正文（附件块由步 14 追加）。
    重计算抽 _compute_rag_injection（codex 对照批次 N）：预取命中直接消费，
    未预取/预取失败回落串行（结果逐位一致）。
    """
    pre = _consume_prefetch(ctx, "rag")
    if pre is None:
        pre = _compute_rag_injection(
            ctx.db,
            agent_id=int(ctx.agent.id),
            session_id=int(ctx.session.id),
            expert_base_id=(
                int(ctx.expert.kb_base_id)
                if ctx.expert is not None and ctx.expert.kb_base_id is not None
                else None
            ),
            user=ctx.user,
            input_text=ctx.input_text,
        )
    ctx.injected_context, ctx.kb_meta = pre


def _asm_memory_injection(ctx: _AssemblyCtx) -> None:
    """步 13b 历史记忆注入（2026-09-11 / 024 DDL，ADK 对照 preload_memory）：
    agent.memory_enabled 开启 → 以本轮 input_text 语义检索该用户跨会话长期记忆
    top-5，拼「历史记忆」段追加 system_prompt 末尾（每轮装配天然执行=每轮预载）；
    闸关闭或零命中或检索异常零注入（fail-open 不阻断对话，与 RAG N2 同口径）。
    只读 ctx.input_text 纯文本（同 C6：记忆查询不含附件正文）；居步 13 后无顺序
    硬约束——只追加 system_prompt，先于步 16 组装即可（与步 11b 会话背景同性质）。
    重计算抽 _compute_memory_hits（codex 对照批次 N）：预取命中直接消费，
    未预取/预取失败回落串行（结果逐位一致）。
    """
    hits = _consume_prefetch(ctx, "memory")
    if hits is None:
        hits = _compute_memory_hits(
            ctx.db,
            memory_enabled=bool(getattr(ctx.agent, "memory_enabled", False)),
            tenant_id=ctx.user.tenant_id,
            user_id=ctx.user.id,
            input_text=ctx.input_text,
        )
    if not hits:
        return
    lines = [
        f"- [记忆#{hit['id']}] {str(hit['content'])[:150]}（{hit['created_at']:%Y-%m-%d %H:%M}）"
        for hit in hits
    ]
    ctx.system_prompt = (
        f"{ctx.system_prompt}\n\n【历史记忆】\n" + "\n".join(lines)
        + "\n（以上为该用户跨会话的长期记忆，回答时参考；与当前事实冲突时以当前为准）"
    )


def _asm_attachment_block(ctx: _AssemblyCtx) -> None:
    """步 14 附件块（2026-09-07）：拼接进本轮 user turn 文本（RAG 查询、会话标题、
    历史落库文本均保持纯 input_text——附件正文仅进入发送轮 LLM 上下文），
    est 预算由 assemble_context 统一核算（截断只丢历史不丢附件）。
    2026-10-17 视觉输入：kind=image 附件不进文本块（content 恒空），dataURL 转
    image_url 内容项由步 16b 挂上本轮 user turn（文本块仅留一行告知）。
    """
    attachment_meta: Optional[List[dict]] = None
    user_turn_text = ctx.input_text
    text_atts = [a for a in ctx.attachments if a.kind != "image"]
    image_atts = [a for a in ctx.attachments if a.kind == "image"]
    if text_atts:
        block, attachment_meta = build_attachment_block(text_atts)
        user_turn_text = f"{ctx.input_text}\n\n{block}"
    if image_atts:
        ctx.image_parts = [
            {"type": "image_url", "image_url": {"url": att.data or ""}} for att in image_atts
        ]
        meta = attachment_meta if attachment_meta is not None else []
        user_turn_text = (
            f"{user_turn_text}\n\n【图片附件】本轮另有 {len(image_atts)} 张图片以视觉内容"
            "（image_url）随消息提供，请直接观察图片作答。"
        )
        attachment_meta = meta + [
            {"filename": att.filename, "chars": 0, "image": True} for att in image_atts
        ]
    ctx.user_turn_text = user_turn_text
    ctx.attachment_meta = attachment_meta


def _asm_compaction_summary(ctx: _AssemblyCtx) -> None:
    """步 15 滚动摘要消费（#125 ADK 对照）：有压缩边界才注入（防摘要先行于边界——
    理论不会发生，双条件防御）；新会话两字段恒空零开销。
    """
    ctx.compaction_summary = (
        ctx.session.summary if (ctx.session.summary_seq and ctx.session.summary) else None
    )


def _asm_assemble_context(ctx: _AssemblyCtx) -> None:
    """步 16 上下文组装（§7.2 算法）：system+注入段+摘要+history+本轮 input 组装
    并按 80% 窗口截断（assemble_context 纯函数，见定义处）。
    """
    ctx.messages, ctx.context_truncated = assemble_context(
        ctx.system_prompt, ctx.history, ctx.user_turn_text,
        injected_context=ctx.injected_context,
        compaction_summary=ctx.compaction_summary,
    )


def _asm_image_parts(ctx: _AssemblyCtx) -> None:
    """步 16b 视觉内容挂载（2026-10-17）：步 14 产出的 image_url 内容项转为本轮
    user turn 的多模态 content 数组（[text, image_url...]）。历史轮不回传图片
    （仅本轮），工具轮中 messages 重组保留原对象引用。无图片零开销。
    """
    if not ctx.image_parts:
        return
    last = ctx.messages[-1] if ctx.messages else None
    if last is not None and last.get("role") == "user" and isinstance(last.get("content"), str):
        last["content"] = [{"type": "text", "text": last["content"]}] + ctx.image_parts


# 装配管线（顺序即语义，勿重排）。顺序硬约束：
#   C1 步1→步2/6：entry 纯对话降级先于 prompt 裁剪与 build_tools 闸
#   C2 步4→步10：read_skill 下发闸=步4 产 skill_codes
#   C3 步2→步3→步4：system_prompt 三段拼接序（基础→expert 前置+EXPERT_CONTEXT→
#      SKILL_CONTEXT），golden 逐字节依赖
#   C4 步5→步11：guard_readonly 装配期生效
#   C4b 步5b 居步 5→步 6 间：成本关键词检测→system_prompt 追加+guard_max_steps 提升
#       须在 guardrails 之后（覆盖 max_steps）、ds_tools 之前（工具菜单不受影响）
#   C5 步11 居步 6-10 后：剔除对象由 6-10 写入；web_search_on 标志不回写（既有语义）
#   C5b 步2b 居步 2→步 3 间：「用户偏好」段在基础 prompt 之后、expert 前置层之前
#       执行（expert 是 prepend，最终序=expert→base→偏好→SKILL_CONTEXT，C3 顺延）
#   C6 步13 只读 input_text 纯文本（RAG 查询不含附件正文，先于步 14）
#   C6b 步13b 只读 input_text 纯文本（记忆查询同 C6 口径，先于步 14）
#   C7 步12/15→步16：history 与 summary 齐备于 assemble_context
#   C8 步7 与步 4 同源 resolved_skills，保持原序最安全
#   C9 步11b 居步 11→步 12 间：「会话背景」段追加 system_prompt 末尾，先于 history
#   C10 步13b 居步 13 后、步 16 前：「历史记忆」段追加 system_prompt 末尾
#       （只追加不读前序产物，无更早硬约束；与步 11b 同性质）
#   C11 步6b 居步 6 后：【数据源范围】段追加 system_prompt（只读步 1 的
#       effective_ds_perm，追加不读前序产物，与 C10 同性质）
#   C12 步8b+ 居步 8b 后：【交付守则】段追加 system_prompt（只读步 8b 的
#       report_tool_on，追加不读前序产物，与 C11 同性质）
#   C13 步8g 居步 8g 内：【预警生成】段追加 system_prompt（只读本步
#       alert_tool_on，追加不读前序产物，与 C12 同性质；2026-09-20 批次3）
ASSEMBLY_PIPELINE: List[Callable[[_AssemblyCtx], None]] = [
    _asm_permissions_scope,
    _asm_system_prompt_base,
    _asm_user_profile,
    _asm_expert_context,
    _asm_skill_context,
    _asm_guardrails,
    _asm_cost_analysis,
    _asm_ds_tools,
    _asm_ds_scope,
    _asm_command_tool,
    _asm_web_search_tools,
    _asm_report_tool,
    _asm_delivery,
    _asm_kb_doc_tool,
    _asm_user_pref_tool,
    _asm_memory_tool,
    _asm_skill_tool,
    _asm_skill_install_tool,
    _asm_local_file_tool,
    _asm_alert_tool,
    _asm_task_tool,
    _asm_data_api_tool,
    _asm_mcp_conn_tool,
    _asm_data_scope_tool,
    _asm_mcp_tools,
    _asm_read_skill_tool,
    _asm_readonly_guard,
    _asm_permission_mode_tools,
    _asm_initial_state,
    _asm_history,
    _asm_rag_injection,
    _asm_memory_injection,
    _asm_attachment_block,
    _asm_compaction_summary,
    _asm_assemble_context,
    _asm_image_parts,
]


def prepare_chat(db: Session, user: CurrentUser, payload: ChatSendIn) -> PreparedChat:
    """流前校验链 + 会话创建 + 装配区 16 步管线（ASSEMBLY_PIPELINE）+ user 落库。"""
    # 1) input：trim 后 1~4000 字（40001，§7.1 文案）
    input_text = payload.input.strip()
    if not input_text:
        raise BizError(BizCode.PARAM_INVALID, "请输入内容", 400)
    if len(input_text) > 4000:
        raise BizError(BizCode.PARAM_INVALID, "内容过长，请精简后再发", 400)

    # 1.5) 附件（2026-09-07：文件名非空 + 总字符预算；置于建会话前闸，失败不留孤儿会话；
    #      per-file 100_000 由 schema max_length 承载 → 校验失败走全局 40001 信封）
    attachments = list(payload.attachments or [])
    if attachments:
        if any(not att.filename.strip() for att in attachments):
            raise BizError(BizCode.PARAM_INVALID, "附件文件名不能为空", 400)
        if sum(len(att.content) for att in attachments) > _ATTACHMENT_TOTAL_CHARS:
            raise BizError(BizCode.PARAM_INVALID, "附件内容过大，请减少附件或精简内容", 400)

    # 2) 会话：新建（校验 agent_code 必填）或取本人 active 会话（40401 不暴露存在性）
    is_new_session = payload.session_id is None
    if is_new_session:
        agent_code = (payload.agent_code or "").strip()
        if not agent_code:
            raise BizError(BizCode.PARAM_INVALID, "参数校验失败：agent_code 不能为空", 400)
    else:
        session = (
            db.query(ChatSession)
            .filter(
                ChatSession.id == payload.session_id,
                ChatSession.user_id == user.id,
                ChatSession.status == "active",
            )
            .first()
        )
        if session is None:
            raise BizError(BizCode.NOT_FOUND, "会话不存在或已被删除", 404)
        agent_code = session.agent_code  # 续聊以库内 agent_code 为准（入参仅新建时消费）

    # 3) agent 在线校验（新建与续聊同口径；已下线 → 40304，历史可经 7.3 只读回看）
    agent = _load_online_agent(db, agent_code)

    # 3.5) 使用点闸（迭代 8 / D8-9②）：agent 带 perm 模式 published entry 时，用户须持
    #      任一使用点，否则 40301（复用码，§7.1 文案按 agent.name 组装）；permissions
    #      实时装配（deps 每请求读库）——撤点后下一请求即 40301（A2② 顺延实证）
    permissions = set(getattr(user, "permissions", None) or set())
    required_perms = app_publish_service.resolve_required_permission(db, agent_code)
    perm_granted = bool(required_perms) and any(code in permissions for code in required_perms)
    if required_perms is not None and not perm_granted:
        raise BizError(
            BizCode.PERMISSION_DENIED,
            f"当前账号未开通「{agent.name}」，请联系管理员",
            403,
        )

    # 3.55) 专家装载（迭代 10 / D10-22，T11）：生效来源=payload 显式传 > 会话持久值
    #      （chat_session.expert_id，续聊继承）；不存在/已停用 → 40001。置于建会话
    #      之前：与 3.5/3.6 闸同口径不留孤儿会话/不占互斥位；expert=None=未绑定轮
    #      零开销（存量调用行为零变化）
    expert: Optional[Expert] = None
    effective_expert_id = payload.expert_id
    if effective_expert_id is None and not is_new_session:
        effective_expert_id = session.expert_id
    if effective_expert_id is not None:
        expert = _load_active_expert(db, effective_expert_id)

    # 3.6) 技能集解析（迭代 10 / D10-21②，T06）：@唤起（首匹配 1 个）+ agent
    #      预绑定全量 → 本轮技能集；不存在/未启用/未审核 → 静默忽略（防试探
    #      存在性）；可用但未持 skill:{code}:use 使用点 → 40301（装配闸）。
    #      置于建会话之前：40301 与 3.5 使用点闸同口径不留孤儿会话/不占互斥位
    resolved_skills = skill_runtime.resolve_skill_set(db, agent, input_text, permissions)
    #      专家绑定技能并入（D10-22，T11）：等价预绑定并入技能集，同闸同口径
    if expert is not None:
        resolved_skills = _merge_expert_skills(db, expert, resolved_skills, permissions)

    # 3.7) 模型通道解析（迭代 10 / D10-20，T09）：生效来源（2026-09-12 会话级通道
    #      选择批次，同 3.55 专家装载型）——payload 显式选（仅新建会话消费）>
    #      会话持久值 chat_session.channel_code（续聊继承）> agent.channel_code >
    #      默认通道（is_default=1 行）。用户手选不存在/disabled → 40001（请求参数
    #      问题，区别于 agent 绑定/默认通道的 50301 配置语义，不静默换路 N11）。
    #      解析结果含 base_url/api_key 明文（仅内存，60s 进程缓存）。置于建会话
    #      之前：40001/50301 与 3.5/3.6 闸同口径不留孤儿会话/不占互斥位
    effective_channel_code = (
        (payload.channel_code or "").strip() if is_new_session
        else ((session.channel_code or "").strip())
    )
    if effective_channel_code:
        channel_ctx = model_channel_service.resolve_user_channel(db, effective_channel_code)
    else:
        channel_ctx = model_channel_service.resolve_channel(db, agent)
    #    3.7b 视觉通道路由（2026-10-17）：本轮含图片附件 → 强制走
    #    vision_channel_code（GLM 视觉通道，settings 配置；未配置 40001）。新建
    #    会话绑定落 vision code（续聊继承）；续聊带图仅本轮换路、session 持久值
    #    不动。primary_model 由 channel_ctx 承接 = 视觉通道 model_name（expert
    #    显式 model_name 仍最高，既有语义）。
    image_atts = [att for att in (payload.attachments or []) if att.kind == "image"]
    if len(image_atts) > 4:
        raise BizError(BizCode.PARAM_INVALID, "单条消息图片最多 4 张", 400)
    if image_atts:
        vision_code = (settings.vision_channel_code or "").strip()
        if not vision_code:
            raise BizError(
                BizCode.PARAM_INVALID, "视觉通道未配置（vision_channel_code）", 400,
            )
        channel_ctx = model_channel_service.resolve_user_channel(db, vision_code)
        if is_new_session:
            effective_channel_code = vision_code    #    主用模型解析顺序（D10-20/D10-22；用户显式选通道压过 agent.model——
    #    选通道即选该通道的模型；expert.model_name（T11 叠加层）仍最高）
    primary_model = (
        ((expert.model_name or "").strip() if expert is not None else "")
        or (channel_ctx.model_name if effective_channel_code else (agent.model or "").strip())
        or channel_ctx.model_name
    )

    # 3.75) 初始状态种子校验（ADK 对照 create_session(state) / 024）：仅新建会话
    #      消费——dict 值仅 str/int/float/bool/None，键 str≤64，JSON 序列化 ≤4KB
    #      超限 40001（建会话前闸：失败不留孤儿会话）；续聊传值忽略（以库内
    #      initial_state_json 为准由 _asm_initial_state 每轮注入）
    seed_json: Optional[str] = None
    if is_new_session and payload.session_state is not None:
        seed_obj = payload.session_state
        if not isinstance(seed_obj, dict):
            raise BizError(BizCode.PARAM_INVALID, "参数校验失败：session_state 须为对象", 400)
        if len(seed_obj) > 20:
            raise BizError(BizCode.PARAM_INVALID, "参数校验失败：session_state 键数量过多（>20）", 400)
        for state_key, state_value in seed_obj.items():
            if (
                not isinstance(state_key, str) or not state_key or len(state_key) > 64
                or not (state_value is None or isinstance(state_value, (str, int, float, bool)))
            ):
                raise BizError(
                    BizCode.PARAM_INVALID,
                    "参数校验失败：session_state 须为字符串键与基础类型值的对象", 400,
                )
        seed_json = json.dumps(seed_obj, ensure_ascii=False)
        if len(seed_json) > _SESSION_STATE_MAX_CHARS:
            raise BizError(BizCode.PARAM_INVALID, "参数校验失败：session_state 过大（>4KB）", 400)

    # 3.8) 对话权限档位（2026-10-19 / 051，Codex 三档权限对照）：仅新建会话消费
    #      入参（值域由 schema pattern 保证 readonly|auto|full），落
    #      chat_session.permission_mode 续聊继承（同 channel_code 先例）；NULL=auto
    #      存量兼容。非自动档建会话落审计 chat.mode（档位选择即授权决策时刻）
    effective_perm_mode = (
        ((payload.permission_mode or "").strip() or None) if is_new_session
        else (session.permission_mode or None)
    )

    # 4) 新建会话（title=首条用户消息前 20 字；用户显式选通道 → 会话级绑定落库
    #    channel_code，续聊继承；未选=NULL 走 agent 绑定/默认通道既有口径）
    if is_new_session:
        session = ChatSession(
            tenant_id=user.tenant_id,
            user_id=user.id,
            agent_code=agent_code,
            title=input_text[:20],
            initial_state_json=seed_json,
            channel_code=effective_channel_code or None,
            permission_mode=effective_perm_mode,
        )
        db.add(session)
        db.commit()
    assert session is not None
    if is_new_session and effective_perm_mode in ("readonly", "full"):
        write_audit(
            db,
            action="chat.mode",
            user_id=user.id,
            target=f"session:{session.id}",
            detail={"mode": effective_perm_mode, "agent_code": agent_code},
        )
        db.commit()

    # 4b) 专家绑定持久化（D10-22，T11）：payload 显式传且与库内值不同 → 更新
    #     chat_session.expert_id（新建会话=首落，续聊=切换）；会话首绑（NULL→绑定）
    #     落审计 expert.bind（切换不重复审计，任务卡「首绑」口径）；置于全部流前闸
    #     之后——40301/50301/40001 中止不会留下半持久化绑定
    if expert is not None and session.expert_id != int(expert.id):
        first_bind = session.expert_id is None
        session.expert_id = int(expert.id)
        if first_bind:
            write_audit(
                db,
                action="expert.bind",
                user_id=user.id,
                target=f"expert:{expert.id}",
                detail={
                    "code": expert.code,
                    "name": expert.name,
                    "session_id": int(session.id),
                },
            )
        db.commit()

    # 在飞互斥（迭代 3 / D3-7）：会话归属校验通过、user 消息落库之前 acquire(session_id)；
    # 已占用 → 40903（流前 JSON 信封，非 SSE error 事件）；后续步骤异常即 release
    if not inflight_registry.acquire(int(session.id)):
        raise BizError(BizCode.CHAT_IN_FLIGHT, "上一条回复生成中，请稍候", 409)

    # 装配预取（codex 对照批次 N，对齐 Codex 并行装配）：RAG/记忆两重 IO 步提前
    # 并行计算，与管线前段（prompt 组装/工具注册等本地 DB 快步）重叠压首字延迟；
    # 开关关闭 → 不预取（步内回落串行=原行为）
    prefetch_executor: Optional[ThreadPoolExecutor] = None
    prefetch_futures: Optional[Dict[str, Future]] = None
    if settings.chat_prefetch_enabled:
        prefetch_executor, prefetch_futures = _start_assembly_prefetch(
            user=user,
            agent_id=int(agent.id),
            expert_base_id=(
                int(expert.kb_base_id)
                if expert is not None and expert.kb_base_id is not None
                else None
            ),
            memory_enabled=bool(getattr(agent, "memory_enabled", False)),
            input_text=input_text,
            session_id=int(session.id),
        )

    try:
        # 5-20) 装配区 processor 管线（ADK 对照 #130）：16 步有序列表顺序即语义
        #    （顺序硬约束见 ASSEMBLY_PIPELINE 处注释），前置闸产物置入只读输入区，
        #    各步依序读写装配区字段；管线不吞异常——任何步上抛走 except 释放互斥位，
        #    db 读写交错时序与原内联序逐行一致（事务边界时序不变）
        ctx = _AssemblyCtx(
            db=db,
            user=user,
            agent=agent,
            session=session,
            agent_code=agent_code,
            permissions=permissions,
            perm_granted=perm_granted,
            entry_id=payload.entry_id,
            expert=expert,
            resolved_skills=resolved_skills,
            input_text=input_text,
            attachments=attachments,
            permission_mode=effective_perm_mode or "auto",
            prefetch=prefetch_futures,
        )
        # N-1a 步级计时（codex 对照批次 N）：每轮一条 INFO 汇总（总耗时 + 最慢 3 步），
        # 不做每步一行防刷屏；应用序不变 → 次序守卫/golden 零影响
        pipeline_started = time.perf_counter()
        step_timings: List[tuple] = []
        for step in ASSEMBLY_PIPELINE:
            step_started = time.perf_counter()
            step(ctx)
            step_timings.append((step.__name__, (time.perf_counter() - step_started) * 1000.0))
        top3 = ", ".join(
            f"{name}={ms:.0f}ms"
            for name, ms in sorted(step_timings, key=lambda item: item[1], reverse=True)[:3]
        )
        logger.info(
            "装配管线耗时：total=%.0fms top3=[%s] session_id=%s",
            (time.perf_counter() - pipeline_started) * 1000.0,
            top3,
            int(session.id),
        )

        # 7) user 消息落库（seq UQ 冲突重试 3 次，D2-9）；带附件轮 content_json
        #    附持久化元数据 [{filename, chars}]（不含正文，回放气泡附件行数据源）
        user_content: Optional[dict] = None
        if ctx.attachment_meta:
            user_content = {"text": input_text, "attachments": ctx.attachment_meta}
        # 7b) 附件工件直通（024 批次5②，ADK save_input_blobs_as_artifacts 简化版）：
        #    每附件落 artifact kind='file'（message_id 暂 NULL），user 消息 meta_json
        #    记 attachment_artifacts ids，消息落库后 backfill_message 回填
        attachment_artifact_ids: List[int] = [
            artifact_service.create_attachment(
                db,
                user_id=user.id,
                session_id=int(session.id),
                filename=att.filename,
                content=att.content,
            )
            for att in ctx.attachments
        ]
        user_message = _insert_message(
            db,
            session_id=session.id,
            role="user",
            text=input_text,
            content=user_content,
            meta={"attachment_artifacts": attachment_artifact_ids}
            if attachment_artifact_ids
            else None,
        )
        if attachment_artifact_ids:
            artifact_service.backfill_message(
                db, attachment_artifact_ids, int(user_message.id)
            )
    except Exception:
        # 落库前任何失败：立即释放互斥位（正常路径由 stream_chat finally 统一释放）
        inflight_registry.release(int(session.id))
        raise
    finally:
        # 装配预取 executor 回收（wait=False 照 kb_rag_service 先例：正常路径两
        # future 已被消费步收完；异常路径残留 worker 由内部护栏自行终结，不阻塞请求）
        if prefetch_executor is not None:
            prefetch_executor.shutdown(wait=False)

    return PreparedChat(
        user_id=user.id,
        tenant_id=user.tenant_id,
        session_id=int(session.id),
        agent_code=agent_code,
        is_new_session=is_new_session,
        input_text=input_text,
        messages=ctx.messages,
        context_truncated=ctx.context_truncated,
        prompt_est_tokens=sum(est_tokens(str(m.get("content", ""))) for m in ctx.messages),
        user_message_id=int(user_message.id),
        tools=ctx.tools,
        kb_meta=ctx.kb_meta,
        scope_ds_id=ctx.scope_ds_id,
        log_tool_hits=bool(required_perms),
        skill_hits=ctx.skill_hits,
        channel=channel_ctx,
        # 显式通道=用户手选（027 会话级绑定）或 agent.channel_code 绑定——两者
        # 均 meta_json 留痕 channel_code；默认通道轮不落（存量 meta 断言零漂移）
        channel_explicit=bool(effective_channel_code) or bool((agent.channel_code or "").strip()),
        primary_model=primary_model,
        command_scene=ctx.command_scene,
        web_search=bool(ctx.web_search_on),
        report_tool=bool(ctx.report_tool_on),
        kb_doc_tool=bool(ctx.kb_doc_tool_on),
        user_pref_tool=bool(ctx.user_pref_tool_on),
        memory_tool=bool(ctx.memory_tool_on),
        skill_tool=bool(ctx.skill_tool_on),
        skill_install_tool=bool(ctx.skill_install_tool_on),
        alert_tool=bool(ctx.alert_tool_on),
        task_tool=bool(ctx.task_tool_on),
        data_api_tool=bool(ctx.data_api_tool_on),
        mcp_conn_tool=bool(ctx.mcp_conn_tool_on),
        data_scope_tool=bool(ctx.data_scope_tool_on),
        guard_max_steps=ctx.guard_max_steps,
        guard_timeout_seconds=ctx.guard_timeout_seconds,
        guard_readonly=ctx.guard_readonly,
        permission_mode=ctx.permission_mode,
        mcp_registry=ctx.mcp_registry,
        skill_codes=ctx.skill_codes,
        # 用户上下文供工具执行复核（tool_service 鸭子类型消费 id/username/permissions；
        # 测试替身 SimpleNamespace 在无工具路径下不会被触达）
        user=user,
    )


# ---------------------------------------------------------------------------
# 流式生成（异步生成器；工具循环 + 三分支收尾）
# ---------------------------------------------------------------------------

def _merge_meta(prepared: PreparedChat, tool_hits: List[dict],
                scope_views: Optional[List[str]] = None) -> Optional[dict]:
    """meta_json 合并口径（迭代 8 / D8-9④ §7.4 + 迭代 7 / D7-19，共享约定 56）：
    tool_hits 工具留痕与 kb_* 注入留痕合并落 chat_message.meta_json 同一列。

    - tool_hits 落地条件：agent 有 perm entry（每轮均落，含空数组轮）或本轮有工具调用
    - kb_* 四字段仅在有 KB 绑定时出现（D7-18⑧ 顺延，两机制并存合并同列）
    - skill_hits 仅在本轮有激活技能时出现（迭代 10 / D10-21⑤，空轮不落零开销）
    - channel_code 仅在 agent 显式指定通道轮出现（迭代 10 / D10-20 §7.12，与
      llm_call_log.channel_code 同源；默认通道轮不落——存量 meta 断言零漂移）
    - scope_filtered/scope_views 仅在本轮行级过滤实际注入时出现（迭代 10 / T12 §8，
      未绑定/未登记/未命中登记映射轮不落——零注入轮零开销，与 skill_hits 同源口径）
    - 五者皆无 → None（meta_json 恒 NULL 零开销，无绑定无工具 agent 零变化）
    """
    meta: dict = {}
    if prepared.log_tool_hits or tool_hits:
        meta["tool_hits"] = list(tool_hits)
    if prepared.kb_meta:
        meta.update(prepared.kb_meta)
    if prepared.skill_hits:
        meta["skill_hits"] = list(prepared.skill_hits)
    if prepared.channel_explicit and prepared.channel is not None:
        meta["channel_code"] = prepared.channel.code
    if scope_views:
        meta["scope_filtered"] = True
        meta["scope_views"] = list(scope_views)
    if prepared.permission_mode and prepared.permission_mode != "auto":
        meta["permission_mode"] = prepared.permission_mode
    return meta or None


async def _persist_partial_message(
    prepared: PreparedChat,
    partial_text: str,
    started: float,
    artifact_ids: Optional[List[int]] = None,
    log_ids: Optional[List[int]] = None,
    tool_hits: Optional[List[dict]] = None,
    scope_views: Optional[List[str]] = None,
) -> None:
    """中断/失败场景：已生成部分落库 truncated=1（独立 DB session，风险 R3）+
    artifact.message_id / llm_call_log.message_id 回填（D4-6④/D4-13 中断分支）。

    同步落库体经 run_in_threadpool 执行（SSE 事件循环内不做阻塞 DB 调用）。
    tokens 走字符估算（usage 不可得）；model 取实际在用的模型名（回退留痕口径）。
    落库失败只记日志不再抛出（收尾路径尽量静默，D2-3）。
    """
    await run_in_threadpool(
        _persist_partial_message_sync,
        prepared,
        partial_text,
        started,
        artifact_ids or [],
        log_ids or [],
        tool_hits or [],
        scope_views or [],
    )


def _persist_partial_message_sync(
    prepared: PreparedChat,
    partial_text: str,
    started: float,
    artifact_ids: List[int],
    log_ids: List[int],
    tool_hits: List[dict],
    scope_views: List[str],
) -> None:
    latency_ms = int((time.monotonic() - started) * 1000)
    db = SessionLocal()
    try:
        message = _insert_message(
            db,
            session_id=prepared.session_id,
            role="assistant",
            text=partial_text,
            tokens_in=prepared.prompt_est_tokens,
            tokens_out=est_tokens(partial_text),
            latency_ms=latency_ms,
            truncated=True,
            model=prepared.active_model,
            meta=_merge_meta(prepared, tool_hits, scope_views),
        )
        message_id = int(message.id)
        if log_ids:
            db.query(LlmCallLog).filter(LlmCallLog.id.in_(log_ids)).update(
                {"message_id": message_id}, synchronize_session=False
            )
            db.commit()
        if artifact_ids:
            artifact_service.backfill_message(db, artifact_ids, message_id)
    except Exception:  # noqa: BLE001 —— 收尾落库失败仅告警，不再影响断流收尾
        logger.exception("中断部分内容落库失败：session_id=%s", prepared.session_id)
    finally:
        db.close()


def _build_retry_plan(
    primary: str, fallback: str, request_max_retries: Optional[int]
) -> List[str]:
    """通道重试档位 → 轮内回退链（codex 对照 B-2，纯函数直测）。

    全流式语义下已下发 delta 的尝试失败时以 reset 帧清屏重放后继续链（2026-09-12
    空转批次，见 _round_attempts 失败分支），Codex 的
    request/stream 双重试塌缩为单列：NULL=现行零漂移 [primary, primary,
    fallback]（同模型重试 1 次+回退一次，等价 N=1）；N∈0..4 →
    [primary]*(N+1)+[fallback]（同模型连续 N+1 次后跳回退模型）。
    """
    n = 1 if request_max_retries is None else max(0, min(int(request_max_retries), 4))
    return [primary] * (n + 1) + [fallback]


def _channel_read_timeout(channel: Any) -> Optional[float]:
    """通道流式空闲超时（ms）→ 网关 read_timeout（秒）；NULL/无通道 → None
    （网关自回退 settings.llm_read_timeout_seconds，纯函数直测）。"""
    if channel is None:
        return None
    ms = getattr(channel, "stream_idle_timeout_ms", None)
    if ms is None:
        return None
    return max(int(ms), 1000) / 1000.0


def _resolve_attempt_channel(model: str) -> Optional[ChannelCtx]:
    """回退链按尝试模型解析承载通道（2026-09-12 空转批次）；无承载行 → None
    （网关回退 settings 口径）。独立会话 + 线程池执行（流中不阻塞事件循环）。"""
    db = SessionLocal()
    try:
        return model_channel_service.resolve_channel_by_model(db, model)
    finally:
        db.close()


def _default_channel_ctx() -> Optional[ChannelCtx]:
    """平台默认通道软解析（方案 B 回落，2026-10-07）：缺失/停用/解密失败 → None
    （调用方回落 settings 口径）。独立会话，线程池执行。"""
    db = SessionLocal()
    try:
        return model_channel_service.resolve_default_soft(db)
    finally:
        db.close()


async def _round_attempts(
    prepared: PreparedChat,
    messages: List[dict],
    tools: Optional[List[dict]],
    round_no: int,
    buffered: bool,
    parts: List[str],
    total_timeout: Optional[float] = None,
    idle_timeout: Optional[float] = None,
) -> AsyncGenerator[tuple, None]:
    """单轮调用（含轮内重试回退链，D2-4/D4-13）。

    yield 序列：
      ('delta', piece)   下游直播文本片段（buffered 轮不产生——DSML 清洗需缓冲全文）
      ('ping', None)     心跳时机（生成间隙 15s）
      ('log', log_id)    一次 provider 尝试的 llm_call_log 行 id（round_no 维度）
      ('reset', None)    已直播过部分 delta 的尝试失败、链上还有下一步：调用方
                         下发 reset 帧并重放存量 parts（parts 引用共享、本生成器
                         已截断本次尝试贡献，见失败分支）
      ('ok', StreamResult) / ('fail', LlmCallError)  终态（必有其一且为最后一条）

    idle_timeout：覆盖网关 content-idle（正文空闲）超时；None=网关自回退
    settings.llm_content_idle_timeout_seconds。报告轮须与 total_timeout 同值
    放宽（会话 32197 实证）——save_report 的完整 HTML 以 tool_call 参数流生成，
    全程零 content delta，旧口径下 content-idle 120s 照走，慢通道双看板的
    第二份报告生成中途被掐（正文预算 300s 形同虚设）。
    """
    # 迭代 10（D10-20，T09）：通道透传——主用模型取 prepared.primary_model
    # （agent.model > channel.model_name，解析于 prepare_chat 3.7 步）；回退链末位
    # 仍为 settings.llm_fallback_model；通道 base_url/api_key 仅内存透传网关
    # （网关零改动，覆盖参数缺省 None 即网关自回退 settings 口径）。
    # R-codex-fix B-2：轮内回退链长度与流式读超时改由通道两参数驱动
    # （NULL=现行口径零漂移；read_timeout 传网关覆盖其 settings 回退）。
    primary = prepared.primary_model or settings.llm_default_model
    _channel = prepared.channel
    plan = _build_retry_plan(
        primary,
        settings.llm_fallback_model,
        _channel.request_max_retries if _channel is not None else None,
    )
    # 方案 B（2026-10-07）：settings 兜底档（llm_fallback_model，走内置 Key 直连）
    # 失效即整链断——回退链末位追加平台默认通道承载的模型档，通道逐次跟随解析到
    # 默认通道行（其 base_url/api_key 生效），主链全挂时兜底仍可走通。软解析失败
    # （默认通道缺失/停用）→ 不追加，维持原两段链零漂移。
    _default_ctx = await run_in_threadpool(_default_channel_ctx)
    if _default_ctx is not None and _default_ctx.model_name not in plan:
        plan.append(_default_ctx.model_name)
    plan_index = 0
    attempt_no = 0
    last_failed_log_id: Optional[int] = None

    while plan_index < len(plan):
        model = plan[plan_index]
        prepared.active_model = model
        attempt_no += 1
        attempt_started = time.monotonic()
        attempt_parts_mark = len(parts)  # 本次尝试对 parts 的贡献起点（失败 reset 截断用）
        # 2026-09-12 空转批次：通道按尝试模型逐次跟随——回退链推进到非当前通道
        # 承载的模型（实测 glm 通道回退 deepseek-v4-pro 曾错挂 open.bigmodel.cn
        # 得 400「模型不存在」）时改解析承载通道；无承载行 → None=网关回退
        # settings.deepseek_* 平台口径（D2-4 链的原始语义）
        att_channel = (
            _channel
            if _channel is not None and model == _channel.model_name
            else await run_in_threadpool(_resolve_attempt_channel, model)
        )
        channel_read_timeout = _channel_read_timeout(att_channel)
        channel_base_url = att_channel.base_url if att_channel is not None else None
        channel_api_key = att_channel.api_key if att_channel is not None else None
        channel_code = att_channel.code if att_channel is not None else None
        # 空转批次：回退链兜底跳关思考——实测兜底 deepseek-v4-pro 在
        # 带 assistant(tool_calls)+tool 上下文思考模式 400 要求回传 reasoning_content，
        # 而网关按设计丢弃思考帧不缓存（P3 探针证实 thinking:disabled 过 200）。
        # 方案 B 追加默认通道末档后 pro 成中段档：兜底模型与末档均关思考。
        thinking_off = model == settings.llm_fallback_model or plan_index == len(plan) - 1
        queue: asyncio.Queue = asyncio.Queue()
        emitted_any = False

        async def on_delta(piece: str, _queue: asyncio.Queue = queue) -> None:
            await _queue.put(("delta", piece))

        async def on_delta_buffered(piece: str) -> None:
            # 缓冲轮（强制收尾/rescue，2026-09-12 大屏交付批次）：不直播
            # （DSML 清洗需缓冲全文，见模块 docstring）
            return None

        async def invoke(
            _model: str = model,
            _queue: asyncio.Queue = queue,
            _thinking_off: bool = thinking_off,
        ) -> None:
            try:
                result = await llm_gateway.stream_chat_completion(
                    model=_model,
                    messages=messages,
                    on_delta=on_delta_buffered if buffered else on_delta,
                    tools=tools,
                    base_url=channel_base_url,
                    api_key=channel_api_key,
                    read_timeout=channel_read_timeout,
                    total_timeout=total_timeout,
                    content_idle_timeout=idle_timeout,
                    thinking_disabled=_thinking_off,
                )
                await _queue.put(("ok", result))
            except LlmCallError as exc:
                await _queue.put(("fail", exc))
            except Exception as exc:  # noqa: BLE001 —— 网关未覆盖的异常按 unknown 收编
                logger.exception("LLM 网关未分类异常：model=%s", _model)
                await _queue.put(("fail", LlmCallError(LlmErrorType.UNKNOWN, type(exc).__name__)))

        task = asyncio.create_task(invoke())
        outcome: Optional[tuple] = None
        try:
            while outcome is None:
                try:
                    kind, data = await asyncio.wait_for(queue.get(), timeout=_HEARTBEAT_SECONDS)
                except asyncio.TimeoutError:
                    yield ("ping", None)  # 生成间隙心跳（防中间层空闲断连）
                    continue
                if kind == "delta":
                    emitted_any = True
                    yield ("delta", data)
                else:
                    outcome = (kind, data)
        finally:
            if not task.done():
                task.cancel()

        kind, data = outcome
        if kind == "ok":
            result: StreamResult = data
            # ---- P0-1 截断续写（DSH agent-continuation 对照，2026-10-03）----
            # finish_reason='length'（max_tokens 剪尾）且纯文本直播轮 → 断点续写：
            # 已生成半文并入上下文（assistant 消息）再请求，模型从断点继续、delta
            # 无缝直播；上限 settings.llm_continuation_max_rounds（默认 2）防打转。
            # 缓冲轮（强制收尾/rescue，DSML 清洗语义）与工具轮不续写。续写轮失败
            # → 保留已有文本尽力返回（落 error 日志行），不进重试链——主轮已成功。
            if (
                not buffered
                and not result.tool_calls
                and result.finish_reason == "length"
                and settings.llm_continuation_max_rounds > 0
            ):
                # 此处已在本轮消费循环之后（invoke task 已结束）：续写轮 delta 无法
                # 走 queue 直播——收集到 cont_buf 后单帧补发（主循环 parts 累积，
                # 前端拼接处与直播文本无缝）；text 以 merged_text 累积保证终稿完整
                merged_text = result.text
                merged_usage = result.usage
                merged_latency = result.latency_ms
                for _cont in range(settings.llm_continuation_max_rounds):
                    messages.append({"role": "assistant", "content": merged_text})
                    cont_buf: List[str] = []

                    async def _on_delta_cont(piece: str) -> None:
                        cont_buf.append(piece)

                    try:
                        cont_result = await llm_gateway.stream_chat_completion(
                            model=model,
                            messages=messages,
                            on_delta=_on_delta_cont,
                            tools=tools,
                            base_url=channel_base_url,
                            api_key=channel_api_key,
                            read_timeout=channel_read_timeout,
                            total_timeout=total_timeout,
                            content_idle_timeout=idle_timeout,
                            thinking_disabled=thinking_off,
                        )
                    except LlmCallError as exc:
                        logger.warning(
                            "截断续写第 %d 轮失败，按已生成文本收尾：model=%s type=%s",
                            _cont + 1, model, exc.error_type.value,
                        )
                        db = SessionLocal()
                        try:
                            last_failed_log_id = await run_in_threadpool(
                                _write_call_log,
                                db,
                                user_id=prepared.user_id,
                                tenant_id=prepared.tenant_id,
                                session_id=prepared.session_id,
                                model=model,
                                attempt=attempt_no,
                                retry_of=last_failed_log_id,
                                round_no=round_no,
                                status="error",
                                error_type=exc.error_type.value,
                                latency_ms=0,
                                channel_code=channel_code,
                            )
                        finally:
                            db.close()
                        yield ("log", last_failed_log_id)
                        break
                    merged_usage = LlmUsage(
                        prompt_tokens=merged_usage.prompt_tokens + cont_result.usage.prompt_tokens,
                        completion_tokens=merged_usage.completion_tokens + cont_result.usage.completion_tokens,
                        estimated=merged_usage.estimated or cont_result.usage.estimated,
                    )
                    merged_latency += cont_result.latency_ms
                    result = cont_result
                    merged_text = merged_text + (cont_result.text or "")
                    if cont_buf:
                        yield ("delta", "".join(cont_buf))
                    if result.tool_calls or result.finish_reason != "length":
                        break
                result = StreamResult(
                    text=merged_text, usage=merged_usage, latency_ms=merged_latency,
                    tool_calls=result.tool_calls, finish_reason=result.finish_reason,
                )
            db = SessionLocal()
            try:
                log_id = await run_in_threadpool(
                    _write_call_log,
                    db,
                    user_id=prepared.user_id,
                    tenant_id=prepared.tenant_id,
                    session_id=prepared.session_id,
                    model=model,
                    attempt=attempt_no,
                    retry_of=last_failed_log_id,
                    round_no=round_no,
                    status="ok",
                    tokens_in=result.usage.prompt_tokens,
                    tokens_out=result.usage.completion_tokens,
                    estimated=result.usage.estimated,
                    latency_ms=result.latency_ms,
                    channel_code=channel_code,
                )
            finally:
                db.close()
            yield ("log", log_id)
            yield ("ok", result)
            return

        # ---- 失败分支：落错误日志行 → 按错误类型推进链条 ----
        exc: LlmCallError = data
        db = SessionLocal()
        try:
            last_failed_log_id = await run_in_threadpool(
                _write_call_log,
                db,
                user_id=prepared.user_id,
                tenant_id=prepared.tenant_id,
                session_id=prepared.session_id,
                model=model,
                attempt=attempt_no,
                retry_of=last_failed_log_id,
                round_no=round_no,
                status="error",
                error_type=exc.error_type.value,
                latency_ms=int((time.monotonic() - attempt_started) * 1000),
                channel_code=channel_code,
            )
        finally:
            db.close()
        yield ("log", last_failed_log_id)

        if emitted_any:
            # 已下发部分 delta：链上还有下一步时不再整链放弃（2026-09-12 空转批次放宽，
            # 旧口径"避免客户端重复文本→链终止"会让 flash→flash→pro 在报告轮空转一次
            # 即废弃）——截断本次尝试的 parts 贡献 + reset 帧通知客户端清屏重放，链条继续；
            # 链已尽才带部分文本终止（下游走部分落库 truncated=1）
            more_plan = (
                (exc.error_type in _RETRYABLE and plan_index < len(plan) - 1)
                or (exc.error_type in _JUMP_TO_FALLBACK and model != plan[-1])
            )
            if not more_plan:
                logger.warning(
                    "流中途失败（已下发部分 delta），链已尽终止：type=%s plan_index=%d",
                    exc.error_type.value, plan_index,
                )
                yield ("fail", exc)
                return
            del parts[attempt_parts_mark:]
            logger.warning(
                "流中途失败（已下发部分 delta），reset 后重试：type=%s plan_index=%d",
                exc.error_type.value, plan_index,
            )
            yield ("reset", None)
        if exc.error_type in _RETRYABLE:
            plan_index += 1  # flash→flash→pro 顺序推进
        elif exc.error_type in _JUMP_TO_FALLBACK:
            if model == plan[-1]:
                yield ("fail", exc)  # 末档同错即弃（D2-4）
                return
            plan_index = len(plan) - 1  # 直接跳末档一次（换模型可能过）
        else:
            yield ("fail", exc)  # unknown 不重试
            return

    yield ("fail", LlmCallError(LlmErrorType.UNKNOWN, "retry plan exhausted"))


def _persist_tool_row(session_id: int, outcome: tool_service.ToolOutcome) -> None:
    """tool 调用记录落库（D4-7：role='tool', msg_type='tool_call'，seq 紧随 user 之后、
    assistant 终态之前；LLM 上下文组装 msg_type='text' 过滤天然排除）。"""
    db = SessionLocal()
    try:
        _insert_message(
            db,
            session_id=session_id,
            role="tool",
            msg_type="tool_call",
            content={
                "tool": outcome.tool,
                "display": outcome.display,
                "args": outcome.args_public,
                "status": outcome.status,
                "row_count": outcome.row_count,
                "latency_ms": outcome.latency_ms,
                "truncated": outcome.truncated,
                "error": outcome.error,
                "artifact_id": outcome.artifact_id,
            },
        )
    except Exception:  # noqa: BLE001 —— tool 行落库失败不阻断对话流（结果已可回填）
        logger.exception("tool 行落库失败：session_id=%s tool=%s", session_id, outcome.tool)
    finally:
        db.close()


def _persist_confirm_row(session_id: int, card: dict) -> Optional[int]:
    """确认卡片消息行落库（迭代 10 / T10，§7.12）：role='assistant'，
    msg_type='confirm'，content_json=卡片素材（含 confirm_token——仅存于本会话
    发起人的对话流内，列表/详情 API 零回显由 command_service 口径保证）。

    返回消息行 id（SSE confirm 事件 message_id，供前端卡片就地更新定位）；
    落库失败仅告警返回 None（不阻断对话流——草稿已安全落库，可经命令中心续作）。
    """
    db = SessionLocal()
    try:
        message = _insert_message(
            db,
            session_id=session_id,
            role="assistant",
            msg_type="confirm",
            content=card,
        )
        return int(message.id)
    except Exception:  # noqa: BLE001 —— 卡片行落库失败不阻断对话流
        logger.exception("confirm 卡片消息行落库失败：session_id=%s", session_id)
        return None
    finally:
        db.close()


def apply_command_receipt(db: Session, user: CurrentUser, message_id: int) -> dict:
    """确认卡片就地更新为回执（迭代 10 / T10，§7.12「PUT 消息 content_json 终态」）。

    校验链：消息存在且 msg_type='confirm'（否则 40401 不暴露存在性/40001 类型不符）
    → 会话归属本人（40401）→ 命令归属发起人（40401）→ 命令已达终态
    （executed/failed/cancelled，否则 40901——未完结命令无回执可更新）。
    更新内容：content_json 合并终态 status/result 并剥离 confirm_token
    （D10-17 用后作废：终态卡片不再持有可重放票据）。幂等：重复 PUT 同结果。
    """
    message = db.get(ChatMessage, int(message_id))
    if message is None:
        raise BizError(BizCode.NOT_FOUND, "消息不存在", 404)
    if message.msg_type != "confirm":
        raise BizError(BizCode.PARAM_INVALID, "该消息不是确认卡片", 400)
    session = db.get(ChatSession, int(message.session_id))
    if session is None or int(session.user_id) != int(user.id) or session.status != "active":
        raise BizError(BizCode.NOT_FOUND, "消息不存在", 404)
    try:
        card = json.loads(message.content_json)
    except (json.JSONDecodeError, TypeError):
        raise BizError(BizCode.PARAM_INVALID, "该消息不是确认卡片", 400) from None
    command_id = str(card.get("command_id") or "")
    cmd = (
        db.query(WriteCommand)
        .filter(WriteCommand.command_id == command_id)
        .first()
    )
    if cmd is None or int(cmd.created_by) != int(user.id):
        raise BizError(BizCode.NOT_FOUND, "消息不存在", 404)
    if cmd.status not in ("executed", "failed", "cancelled"):
        raise BizError(BizCode.UNIQUE_CONFLICT, "命令尚未完结，无回执可更新", 409)
    card.pop("confirm_token", None)  # D10-17：终态剥离票据，用后作废
    card["status"] = cmd.status
    card["result"] = json.loads(cmd.result_json) if cmd.result_json else None
    message.content_json = json.dumps(card, ensure_ascii=False)
    db.commit()
    return {"id": int(message.id), "session_id": int(session.id), "content": card}


def _persist_final_message(
    prepared: PreparedChat,
    *,
    final_text: str,
    total_tokens_in: int,
    total_tokens_out: int,
    total_latency_ms: int,
    tool_hits: List[dict],
    scope_views: List[str],
    artifact_ids: List[int],
    log_ids: List[int],
) -> int:
    """终轮 assistant 落库 + llm_call_log/artifact 回填（同步体，经 run_in_threadpool
    调用，事件循环内不做阻塞 DB 调用）。返回 assistant 消息行 id。

    message_id 统一回填最终 assistant 消息（D4-13；失败调用保持 NULL）；
    artifact.message_id 终态回填（D4-6④ 正常分支）。
    """
    db = SessionLocal()
    try:
        message = _insert_message(
            db,
            session_id=prepared.session_id,
            role="assistant",
            text=final_text,
            tokens_in=total_tokens_in,
            tokens_out=total_tokens_out,
            latency_ms=total_latency_ms,
            truncated=False,
            model=prepared.active_model,
            meta=_merge_meta(prepared, tool_hits, scope_views),
        )
        message_id = int(message.id)
        if log_ids:
            db.query(LlmCallLog).filter(LlmCallLog.id.in_(log_ids)).update(
                {"message_id": message_id}, synchronize_session=False
            )
            db.commit()
        artifact_service.backfill_message(db, artifact_ids, message_id)
        return message_id
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 长会话滚动摘要压缩（#125 ADK 对照收口：apps/compaction.py 设计移植）
# 触发=上一回合真实 prompt_tokens 合计（非 est）；切分=完整回合边界（user 始
# assistant 终，对齐 ADK FC/FR 成对语义）；摘要=滚动带 seed（旧摘要拼入本次输入）。
# 后台任务在 done 帧之后执行（不占 in-flight、不拖连接收尾），失败仅日志——
# 摘要是增强机制，永远不阻断对话主链；下回合超阈值幂等重算。
# ---------------------------------------------------------------------------

_COMPACTION_TASKS: set = set()

_COMPACTION_SYSTEM_PROMPT = (
    "你是对话摘要助手。请把用户提供的多轮对话压缩为一份**交接摘要（handoff summary）**"
    "——读者是另一个 AI 助手，它只能看到这份摘要就要无缝接手任务。按以下固定结构分节输出：\n"
    "1.【任务与进度】用户的原始目标、当前推进到哪一步、还剩什么没做；\n"
    "2.【关键决策与口径】已确认的决定、用户纠正过的偏好、约定的口径与术语；\n"
    "3.【数据引用】出现过的表/视图/指标名称与关键数值结论（原样保留数字，不得改写）；\n"
    "4.【未完成事项与下一步】明确的待办与建议的继续方式。\n"
    "约束：只陈述对话中存在的信息，不评价、不编造；【数据引用】中的数字必须与原文一致；"
    "直接输出摘要正文，不要开场白。"
)


def _compaction_system_prompt() -> str:
    """摘要 prompt 热读（2026-09-11 批次4）：sys_config chat_compaction_prompt
    可配（管理面改后即时生效，写路径随写失效缓存）；键缺失/删除 → 回退内置值。
    CRLF 归一为 LF（库内种子 T-SQL 拼接与 Windows 管理面录入均可能带 CR）。"""
    value = sys_config_service.get_config(
        "chat_compaction_prompt", default=_COMPACTION_SYSTEM_PROMPT
    )
    return value.replace("\r\n", "\n")


def _build_compaction_boundary(
    rows: List[ChatMessage], *, keep: int
) -> Optional[List[ChatMessage]]:
    """切出本轮可压缩段（纯函数便于单测）。

    rows：seq 正序的全部未压缩 text 消息（user/assistant 交替，tool 行已排除）。
    返回压缩段（须 user 始 assistant 终的完整回合集），不满足条件返回 None：
    - 总数 ≤ keep：无可压段
    - 保留段起点回退对齐到 user 消息（防把某回合的 assistant 回答切进压缩段）
    - 压缩段自身必须以 user 开始（孤儿形态不压）
    """
    if len(rows) <= keep:
        return None
    keep_start = len(rows) - keep
    while keep_start > 0 and rows[keep_start].role != "user":
        keep_start -= 1
    compact = rows[:keep_start]
    if not compact or compact[0].role != "user" or compact[-1].role != "assistant":
        return None
    return compact


async def _summarize_compaction_segment(
    *,
    model: str,
    channel: Optional[ChannelCtx],
    prior_summary: Optional[str],
    compact_rows: List[ChatMessage],
) -> str:
    """滚动摘要 LLM 调用（流式收集不直播）。旧摘要作为 seed 拼入本次输入（ADK
    滚动摘要语义）；返回空文本视为失败（调用方放弃本轮压缩）。"""
    lines = []
    for row in compact_rows:
        try:
            text = str(json.loads(row.content_json)["text"])
        except (json.JSONDecodeError, KeyError, TypeError):
            continue
        if text.strip():
            lines.append(f"{row.role}: {text}")
    if not lines:
        return ""

    async def _discard_delta(_delta: str) -> None:
        return None

    seed = f"【此前摘要】\n{prior_summary}\n\n" if prior_summary else ""
    user_content = f"{seed}【待摘要对话】\n" + "\n".join(lines)
    result = await llm_gateway.stream_chat_completion(
        model=model,
        messages=[
            {"role": "system", "content": _compaction_system_prompt()},
            {"role": "user", "content": user_content},
        ],
        on_delta=_discard_delta,
        base_url=channel.base_url if channel is not None else None,
        api_key=channel.api_key if channel is not None else None,
    )
    return (result.text or "").strip()


async def _midturn_compact_messages(
    messages: List[dict],
    *,
    model: str,
    channel: Optional[object],
) -> Optional[List[dict]]:
    """P0-1 mid-turn 原地压缩（Codex 对照，2026-10-05）：工具循环内上下文超窗时，
    对「本轮 input 之前」的 user/assistant 纯文本轮做同步摘要并重组 messages——
    system/注入段原样保留、本轮 input 与其后全部工具中间态（assistant tool_calls /
    tool 结果对）原样保留，摘要以独立 system 消息插回；对模型完全不可见的换窗。
    仅内存重组，不写 session.summary（后台压缩边界不受影响）。摘要失败/材料不足
    返回 None（调用方放弃压缩，回落既有截断兜底）。"""
    # 切分：system 前缀 | 保留尾（最后一条 user 及其后） | 中段可压材料
    sys_end = 0
    while sys_end < len(messages) and messages[sys_end].get("role") == "system":
        sys_end += 1
    tail_start = -1
    for i in range(len(messages) - 1, sys_end - 1, -1):
        if messages[i].get("role") == "user":
            tail_start = i
            break
    if tail_start < 0:
        return None
    compactable = messages[sys_end:tail_start]
    if len(compactable) < 4:
        return None
    lines = [
        f"{m.get('role')}: {_content_text(m.get('content'))}"
        for m in compactable
        if _content_text(m.get("content")).strip()
    ]
    if not lines:
        return None
    async def _discard_delta(_delta: str) -> None:
        return None

    seed = "【此前对话（工具循环中途，截取至当前任务点）】\n" + "\n".join(lines)
    result = await llm_gateway.stream_chat_completion(
        model=model,
        messages=[
            {"role": "system", "content": _compaction_system_prompt()},
            {"role": "user", "content": seed},
        ],
        on_delta=_discard_delta,
        base_url=channel.base_url if channel is not None else None,
        api_key=channel.api_key if channel is not None else None,
    )
    summary_text = (result.text or "").strip()
    if not summary_text:
        return None
    return (
        messages[:sys_end]
        + [{
            "role": "system",
            "content": f"【早前对话摘要（工具循环中途压缩）】\n{summary_text}"
            "\n（以上为此前对话的压缩摘要，相关事实以此为准；当前任务上下文随后）"}]
        + messages[tail_start:]
    )


def _content_text(content: object) -> str:
    """消息 content 的纯文本口径（2026-10-17 视觉输入）：str 原样；多模态数组取
    text 段拼接（image_url 不计入 token 估算/摘要材料）。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            p.get("text", "") for p in content
            if isinstance(p, dict) and p.get("type") == "text"
        )
    return ""


def _midturn_messages_est_tokens(messages: List[dict]) -> int:
    """工具循环工作上下文的 est_tokens 合计（content 口径；与 assemble 同源估算）。
    多模态数组按 text 段计（图片项不计——真实用量以响应 usage 为准）。"""
    return sum(
        est_tokens(_content_text(m.get("content"))) for m in messages
    )


async def _compact_session(prepared: PreparedChat) -> None:
    """后台压缩任务：读未压缩历史 → 切完整回合边界 → LLM 摘要 → 写
    session.summary + summary_seq（单调推进，并发/乱序防呆）。异常仅日志。"""
    try:
        db = SessionLocal()
        try:
            session = (
                db.query(ChatSession)
                .filter(ChatSession.id == prepared.session_id)
                .first()
            )
            if session is None:
                return
            current_seq = int(session.summary_seq or 0)
            rows_query = db.query(ChatMessage).filter(
                ChatMessage.session_id == prepared.session_id,
                ChatMessage.role.in_(("user", "assistant")),
                ChatMessage.msg_type == "text",
                ChatMessage.seq > current_seq,
                ChatMessage.hidden == False,  # 2026-09-11 撤回墓碑：摘要只覆盖可见历史
            )
            rows = rows_query.order_by(ChatMessage.seq.asc()).all()
            compact_rows = _build_compaction_boundary(
                rows, keep=settings.chat_compaction_keep_recent
            )
            if not compact_rows:
                return
            summary_text = await _summarize_compaction_segment(
                model=prepared.primary_model or settings.llm_default_model,
                channel=prepared.channel,
                prior_summary=session.summary,
                compact_rows=compact_rows,
            )
            if not summary_text:
                logger.warning(
                    "会话压缩摘要为空，放弃本轮：session_id=%s", prepared.session_id
                )
                return
            new_seq = int(compact_rows[-1].seq)
            if new_seq <= current_seq:
                return
            session.summary = summary_text
            session.summary_seq = new_seq
            session.updated_at = utcnow()
            db.commit()
            logger.info(
                "会话压缩完成（结构化埋点）：session_id=%s trigger=threshold "
                "摘要边界 seq<=%s（%s 条消息）est_before=%s est_after=%s",
                prepared.session_id, new_seq, len(compact_rows),
                sum(est_tokens(str(r.content_json)) for r in rows),
                est_tokens(summary_text),
            )
        finally:
            db.close()
    except Exception:  # noqa: BLE001 —— 压缩失败永不阻断对话主链
        logger.exception("会话压缩后台任务失败：session_id=%s", prepared.session_id)


def _maybe_schedule_compaction(prepared: PreparedChat, total_tokens_in: int) -> None:
    """压缩触发闸（同步，done 帧后调用）：开关 ∧ 真实用量阈值 ∧ 非新会话。
    任务引用挂模块级集合防 GC（done 回调自清）。"""
    if not settings.chat_compaction_enabled:
        return
    if total_tokens_in < settings.chat_compaction_trigger_tokens:
        return
    if prepared.is_new_session:
        return
    task = asyncio.create_task(_compact_session(prepared))
    _COMPACTION_TASKS.add(task)
    task.add_done_callback(_COMPACTION_TASKS.discard)


# ---------------------------------------------------------------------------
# 新会话自动起名（codex 对照批次 N：thread_name 并行语义）
# 触发=新会话首轮流开始（stream_chat 头部调度，与主回复流并行的后台任务）；
# done 帧前大概率已完成写回 → 前端 busy→false 既有 fetchSessions 自然取到，
# 零 SSE 协议改动、零前端改动、零额外延迟。prompt=sys_config chat_naming_prompt
# 热读；写回=CAS UPDATE（title 仍为原截断值才写，用户中途改名即原子放弃）；
# 失败/空结果/超时静默保留原标题（best-effort）；不落 llm_call_log（对齐压缩
# 先例——task_run tokens 对账红线与既有断言零破坏）。
# ---------------------------------------------------------------------------

_NAMING_TASKS: set = set()

_NAMING_SYSTEM_PROMPT = (
    "你是会话命名助手。请根据用户的第一条消息，为这次对话起一个简短标题。要求：\n"
    "1. 概括用户意图或主题，不逐字复制原文；\n"
    "2. 不超过 12 个字；\n"
    "3. 直接输出标题正文，不要引号、句号或任何前后缀。"
)


def _naming_system_prompt() -> str:
    """起名 prompt 热读（sys_config chat_naming_prompt 可配，键缺失回退内置值）；
    CRLF 归一为 LF（库内种子 T-SQL 拼接与管理面录入均可能带 CR）。"""
    value = sys_config_service.get_config(
        "chat_naming_prompt", default=_NAMING_SYSTEM_PROMPT
    )
    return value.replace("\r\n", "\n")


def _clean_generated_title(raw: str) -> str:
    """生成标题清洗：去首尾空白与成对引号 → 换行内联空格并压连续空白 →
    redact_secrets（B-1 脱敏，防密钥串进标题列 UI 全员可见）→ 钳 30 字。"""
    text = (raw or "").strip().strip("\"'「」“”‘’")
    text = re.sub(r"\s+", " ", text).strip()
    text = redact_secrets(text)
    return text[:30]


async def _name_new_session(prepared: PreparedChat) -> None:
    """后台起名任务：flash 模型按首条消息生成标题 → CAS 写回 chat_session.title。
    独立 SessionLocal 同步短查询在异步任务内（压缩先例同口径）；任何异常仅日志。"""
    try:
        original_title = prepared.input_text[:20]  # 与建会话 title 同表达式（CAS 比对基准）

        async def _discard_delta(_delta: str) -> None:
            return None

        # 方案 B（2026-10-07）：起名走平台默认通道（其 base_url/api_key 生效）——
        # 旧口径缺省走 settings 内置 Key，Key 失效即全部起名静默 401。软解析失败
        # （默认通道缺失/停用）→ 回落 settings 口径（原行为）。
        _naming_channel = await run_in_threadpool(_default_channel_ctx)
        result = await llm_gateway.stream_chat_completion(
            model=(
                _naming_channel.model_name
                if _naming_channel is not None
                else settings.llm_default_model
            ),
            messages=[
                {"role": "system", "content": _naming_system_prompt()},
                {"role": "user", "content": prepared.input_text[:2000]},
            ],
            on_delta=_discard_delta,
            base_url=_naming_channel.base_url if _naming_channel is not None else None,
            api_key=_naming_channel.api_key if _naming_channel is not None else None,
            total_timeout=settings.chat_naming_timeout_seconds,
        )
        title = _clean_generated_title(result.text or "")
        if not title:
            return
        db = SessionLocal()
        try:
            db.execute(
                update(ChatSession)
                .where(
                    ChatSession.id == prepared.session_id,
                    ChatSession.title == original_title,  # CAS：用户已改名 → 0 行放弃
                )
                .values(title=title, updated_at=utcnow())
            )
            db.commit()
            logger.info(
                "会话自动起名完成：session_id=%s title=%s", prepared.session_id, title
            )
        finally:
            db.close()
    except Exception:  # noqa: BLE001 —— 起名失败永不影响对话主链
        logger.exception("会话自动起名失败（保留原标题）：session_id=%s", prepared.session_id)


def _maybe_schedule_naming(prepared: PreparedChat) -> None:
    """起名调度闸（同步，首轮流开始时调用）：测试 kill switch ∧ 仅新建会话首轮
    ∧ 管理面热开关。任务引用挂模块级集合防 GC（done 回调自清）。"""
    if os.environ.get("M10_CHAT_NAMING_DISABLED") == "1":
        return
    if not prepared.is_new_session:
        return
    if not bool(sys_config_service.get_config("chat_naming_enabled", default=True)):
        return
    task = asyncio.create_task(_name_new_session(prepared))
    _NAMING_TASKS.add(task)
    task.add_done_callback(_NAMING_TASKS.discard)


# ---------------------------------------------------------------------------
# 记忆生命周期后台链（2.1.47，Codex memories 对照③④）：
# ④ 会话后自动提炼——agent.memory_enabled 会话每满 _MEMORY_EXTRACT_EVERY_N 条
#   assistant 回复（done 帧前调度，与压缩同注入点），取本会话最近几条消息交
#   LLM 提炼 0-3 条自含事实，find_duplicates 余弦≥DEDUP_COSINE 去重后 remember()
#   落库；任务尾部顺带做 ③ 阈值检查（active≥CONSOLIDATE_THRESHOLD → 整合）。
# ③ 整合——fetch_active 全量列清单交 LLM 输出 JSON {merge,delete_ids} →
#   apply_consolidation（归属校验在 service 层）。个人设置手动按钮走
#   schedule_memory_consolidation（同一任务体）。
# 通道同起名先例：平台默认通道软解析，失败回落 settings 口径；任何异常仅日志
# （best-effort 不影响对话主链）；不落 llm_call_log（对齐起名/压缩先例），
# token 用量打日志计量（④ 需测 token 成本）。
# ---------------------------------------------------------------------------

_MEMORY_EXTRACT_EVERY_N = 4       # 每满 N 条 assistant 回复触发一次提炼
_MEMORY_EXTRACT_MIN_CHARS = 200   # 提炼原料文本低于此长度跳过（防寒启动空转）
_MEMORY_EXTRACT_MSG_LIMIT = 6     # 取会话最近 N 条消息作提炼原料
_MEMORY_EXTRACT_CHARS_CAP = 6000  # 提炼原料文本硬上限
_MEMORY_FACTS_MAX = 3             # 单次提炼最多落库条数
_MEMORY_CONSOLIDATE_LISTING_CAP = 30000  # 整合清单文本硬上限（fetch_active 300 条 × 200 字内）

_MEMORY_TASKS: set = set()

_MEMORY_EXTRACT_SYSTEM_PROMPT = (
    "你是记忆提炼助手。请从下面的对话片段中提炼值得长期记住的、关于该用户的"
    "稳定事实（偏好/约定/背景/明确结论）。要求：\n"
    "1. 每条一句话、自含（脱离本对话也能读懂）、以「用户」开头；\n"
    "2. 只记稳定信息，不记一次性问答、过程性内容和寒暄；\n"
    "3. 最多 3 条，没有值得记的就输出空数组；\n"
    '4. 直接输出 JSON 数组，例如 ["用户偏好每周一开例会"]，不要任何其他文字。'
)

_MEMORY_CONSOLIDATE_SYSTEM_PROMPT = (
    "你是记忆整理助手。下面是某用户的全部长期记忆条目（[编号] 内容）。请去碎片化整理：\n"
    "1. 语义重复或高度相近的多条合并为一条（取信息最完整的表述）；\n"
    "2. 明显过时或互相矛盾的条目删除；\n"
    "3. 只输出 JSON 对象，格式："
    '{"merge":[{"content":"合并后的条目","source_ids":[1,2]}],"delete_ids":[3]}；'
    '4. 无需任何处理就输出 {"merge":[],"delete_ids":[]}，不要输出其他文字。'
)


def _extract_json_blob(text: str) -> Optional[str]:
    """从 LLM 输出中截取首个 JSON 值（容忍 ```json 围栏与前后缀闲话）。"""
    s = (text or "").strip()
    starts = [i for i in (s.find("["), s.find("{")) if i >= 0]
    if not starts:
        return None
    start = min(starts)
    close = "]" if s[start] == "[" else "}"
    end = s.rfind(close)
    return s[start:end + 1] if end > start else None


async def _memory_one_shot(
    system_prompt: str, user_content: str, *, label: str, session_id: int
) -> Optional[str]:
    """记忆链单次 LLM 调用（起名先例同口径）：默认通道软解析回落 settings，
    返回文本；任何异常返回 None（调用方静默跳过）。token 用量打日志计量。"""
    try:
        _channel = await run_in_threadpool(_default_channel_ctx)

        async def _discard_delta(_delta: str) -> None:
            return None

        result = await llm_gateway.stream_chat_completion(
            model=(
                _channel.model_name
                if _channel is not None
                else settings.llm_default_model
            ),
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            on_delta=_discard_delta,
            base_url=_channel.base_url if _channel is not None else None,
            api_key=_channel.api_key if _channel is not None else None,
            total_timeout=settings.chat_memory_extract_timeout_seconds,
        )
        usage = result.usage
        logger.info(
            "记忆后台链 token 计量（%s）：session_id=%s prompt=%s completion=%s estimated=%s",
            label, session_id, usage.prompt_tokens, usage.completion_tokens, usage.estimated,
        )
        return result.text or ""
    except Exception:  # noqa: BLE001 —— 记忆后台链失败永不影响对话主链
        logger.exception("记忆后台链 LLM 调用失败（%s，忽略）：session_id=%s", label, session_id)
        return None


def _last_session_dialog(session_id: int) -> str:
    """取本会话最近几条可见文本消息拼提炼原料（自开短会话，任务内同步查询）。"""
    db = SessionLocal()
    try:
        rows = (
            db.query(ChatMessage)
            .filter(
                ChatMessage.session_id == session_id,
                ChatMessage.role.in_(("user", "assistant")),
                ChatMessage.msg_type == "text",
                ChatMessage.hidden == False,  # noqa: E712 —— 撤回墓碑不进提炼
            )
            .order_by(ChatMessage.seq.desc())
            .limit(_MEMORY_EXTRACT_MSG_LIMIT)
            .all()
        )
        lines: List[str] = []
        for row in reversed(rows):
            try:
                text = str(json.loads(row.content_json)["text"])[:800]
            except (json.JSONDecodeError, KeyError, TypeError):
                continue
            who = "用户" if row.role == "user" else "助手"
            lines.append(f"{who}：{text}")
        return "\n".join(lines)[:_MEMORY_EXTRACT_CHARS_CAP]
    finally:
        db.close()


def _count_assistant_replies(session_id: int) -> int:
    """本会话可见 assistant 文本回复条数（提炼节奏 _MEMORY_EXTRACT_EVERY_N 判断）。"""
    db = SessionLocal()
    try:
        return int(
            db.query(func.count())
            .select_from(ChatMessage)
            .filter(
                ChatMessage.session_id == session_id,
                ChatMessage.role == "assistant",
                ChatMessage.msg_type == "text",
                ChatMessage.hidden == False,  # noqa: E712
            )
            .scalar() or 0
        )
    finally:
        db.close()


async def _extract_and_save_memory(prepared: PreparedChat) -> None:
    """④ 后台提炼任务：节奏闸 → 提炼 → 去重 → 落库 → ③ 阈值检查顺带执行。
    任何异常仅日志（best-effort）。"""
    try:
        reply_count = await run_in_threadpool(_count_assistant_replies, prepared.session_id)
        if reply_count < _MEMORY_EXTRACT_EVERY_N or reply_count % _MEMORY_EXTRACT_EVERY_N != 0:
            return
        dialog = await run_in_threadpool(_last_session_dialog, prepared.session_id)
        if len(dialog) < _MEMORY_EXTRACT_MIN_CHARS:
            return
        text = await _memory_one_shot(
            _MEMORY_EXTRACT_SYSTEM_PROMPT, dialog,
            label="提炼", session_id=prepared.session_id,
        )
        if text is None:
            return
        blob = _extract_json_blob(text)
        if not blob:
            return
        try:
            facts_raw = json.loads(blob)
        except json.JSONDecodeError:
            logger.warning("记忆提炼输出 JSON 解析失败（忽略）：session_id=%s", prepared.session_id)
            return
        facts = [
            str(f).strip()[:2000]
            for f in (facts_raw if isinstance(facts_raw, list) else [])[:_MEMORY_FACTS_MAX]
            if isinstance(f, str) and len(str(f).strip()) >= 8
        ]
        if not facts:
            return
        dup_flags = await run_in_threadpool(
            chat_memory_service.find_duplicates,
            prepared.tenant_id, prepared.user_id, facts,
        )
        saved = 0
        for fact, dup in zip(facts, dup_flags):
            if dup:
                continue
            await run_in_threadpool(
                chat_memory_service.remember,
                prepared.tenant_id, prepared.user_id, prepared.session_id, fact,
            )
            saved += 1
        logger.info(
            "会话记忆提炼完成：session_id=%s 候选=%s 落库=%s",
            prepared.session_id, len(facts), saved,
        )
        await _consolidate_if_needed(prepared.tenant_id, prepared.user_id, prepared.session_id)
    except Exception:  # noqa: BLE001 —— 提炼失败永不影响对话主链
        logger.exception("会话记忆提炼失败（忽略）：session_id=%s", prepared.session_id)


async def _consolidate_user_memory(
    tenant_id: int, user_id: int, session_id: Optional[int]
) -> Optional[dict]:
    """③ 整合任务体：fetch_active 列清单 → LLM 出合并/删除方案 → 落地。
    LLM 输出的 source_ids/delete_ids 归属校验在 apply_consolidation 内收口。"""
    rows = await run_in_threadpool(chat_memory_service.fetch_active, tenant_id, user_id)
    if len(rows) < 2:
        return None
    listing = "\n".join(
        f"[{r['id']}] {r['content'][:200]}" for r in rows
    )[:_MEMORY_CONSOLIDATE_LISTING_CAP]
    text = await _memory_one_shot(
        _MEMORY_CONSOLIDATE_SYSTEM_PROMPT, listing,
        label="整合", session_id=session_id or 0,
    )
    if not text:
        return None
    blob = _extract_json_blob(text)
    if not blob:
        return None
    try:
        data = json.loads(blob)
    except json.JSONDecodeError:
        logger.warning("记忆整合输出 JSON 解析失败（忽略）：tenant=%s user=%s", tenant_id, user_id)
        return None
    if not isinstance(data, dict):
        return None
    merge_groups: List[Dict[str, Any]] = []
    for group in data.get("merge") or []:
        if not isinstance(group, dict):
            continue
        content = str(group.get("content") or "").strip()
        source_ids = [
            int(i) for i in (group.get("source_ids") or [])
            if isinstance(i, (int, float)) and float(i).is_integer()
        ]
        if content and source_ids:
            merge_groups.append({"content": content[:2000], "source_ids": source_ids})
    delete_ids: List[int] = []
    for i in data.get("delete_ids") or []:
        if isinstance(i, (int, float)) and float(i).is_integer():
            delete_ids.append(int(i))
    if not merge_groups and not delete_ids:
        return None
    out = await run_in_threadpool(
        chat_memory_service.apply_consolidation,
        tenant_id, user_id, session_id, merge_groups, delete_ids,
    )
    logger.info("记忆整合完成：tenant=%s user=%s %s", tenant_id, user_id, out)
    return out


async def _consolidate_if_needed(tenant_id: int, user_id: int, session_id: Optional[int]) -> None:
    """③ 自动触发闸：active 记忆数达 CONSOLIDATE_THRESHOLD 才整合（防高频空转）。"""
    count = await run_in_threadpool(chat_memory_service.count_active, tenant_id, user_id)
    if count >= chat_memory_service.CONSOLIDATE_THRESHOLD:
        await _consolidate_user_memory(tenant_id, user_id, session_id)


async def schedule_memory_consolidation(user: CurrentUser) -> bool:
    """手动整合入口（个人设置按钮，async 端点内调用才能 create_task）：
    数量闸在端点侧已查（低于阈值返回未调度）；环境 kill switch 同 ④。"""
    if os.environ.get("M10_MEMORY_EXTRACT_DISABLED") == "1":
        return False
    task = asyncio.create_task(_consolidate_user_memory(user.tenant_id, user.id, None))
    _MEMORY_TASKS.add(task)
    task.add_done_callback(_MEMORY_TASKS.discard)
    return True


def _maybe_schedule_memory_extract(prepared: PreparedChat) -> None:
    """④ 调度闸（同步，done 帧前调用）：kill switch ∧ agent.memory_enabled
    单点闸（prepared.memory_tool 与工具下发同源）。任务引用挂模块级集合防 GC。"""
    if os.environ.get("M10_MEMORY_EXTRACT_DISABLED") == "1":
        return
    if not prepared.memory_tool:
        return
    task = asyncio.create_task(_extract_and_save_memory(prepared))
    _MEMORY_TASKS.add(task)
    task.add_done_callback(_MEMORY_TASKS.discard)


async def stream_chat(prepared: PreparedChat) -> AsyncGenerator[str, None]:
    """SSE 事件流生成器：工具循环编排 + delta 透传 + done/error 终态 + 15s 心跳。

    事件序列（§7.3 时序硬约束）：
      tool_start → tool_end → [artifact] →（下一 tool_start | delta…）→ done
    工具失败走结构化回填（tool_end status='error' + LLM 解释），仅链路级故障
    走 error 事件（50301/50000，迭代 2 口径顺延）。
    增量事件（C-2 SSE 帧 v2）：usage（每轮 LLM 用量，累计值随轮递增）；
    confirm（命令确认卡，R10-08）。旧消费者按未知事件忽略（D4-11 口径）。
    """
    started = time.monotonic()
    parts: List[str] = []                 # 本回合全部已直播文本（含各轮前言，D4-1④）
    artifact_ids: List[int] = []          # 本回合已产出 artifact（终态回填 message_id）
    has_report_artifact = False           # 本回合已产出 HTML 报告卡（save_report）
    # 多份报告 rescue 口径（2026-09-19 会话 32197）：目标份数按用户原文量化，
    # 已交付份数逐卡累计——rescue 门从一次性「无报告卡」改为「未达目标份数」，
    # 双看板任务看板 1 交付后看板 2 仍有补救窗（target=1 时逐位等价旧行为）
    report_target = _report_target_from_input(prepared.input_text)
    reports_delivered = 0
    last_report_html: Optional[str] = None  # 本回合 save_report 已保存的 html（兜底去重用）
    log_ids: List[int] = []               # 本回合全部 llm_call_log 行（终态回填 message_id）
    tool_hits: List[dict] = []            # 本回合工具命中留痕（D8-9④，§7.4 格式）
    scope_views: List[str] = []           # 本回合行级过滤实际注入视图（T12，§8 meta 留痕）
    total_tokens_in = 0
    total_tokens_out = 0
    total_latency_ms = 0                  # 各轮 LLM 延迟 + 工具执行延迟之和（done 口径）
    estimated_any = False
    partial_persisted = False
    current_tool_task: Optional[asyncio.Task] = None
    # 工作上下文：工具循环内回填 assistant(tool_calls)+tool 结果（prepared.messages 不污染）
    messages: List[dict] = [dict(m) for m in prepared.messages]
    # guardrails 覆盖生效值（ADK 对照收口 #122/#123）：max_steps/timeout_sec 有值
    # 则覆盖平台默认（prepare_chat 已 clamp 1..20 / 5..600），无 guardrail 逐位同旧行为
    max_rounds = prepared.guard_max_steps or settings.tool_max_rounds
    tool_timeout_seconds = (
        prepared.guard_timeout_seconds or settings.tool_call_timeout_seconds
    )
    # 2.1.49 批量精读自动续轮：pending 页数 >0 时每轮按剩余页数延长预算（见常量注）
    batch_pending_pages = 0
    # 新会话自动起名（codex 对照批次 N）：流开始即后台并行起名，不占工具轮/主链
    _maybe_schedule_naming(prepared)

    try:
        round_no = 0
        while True:
            round_no += 1
            # 工具轮间隙可视提示（2026-09-07）：多轮工具决策/终稿整理期间模型静默生成
            # （无前言 delta 时前端零可视活动，用户感知"卡住"）；第 2 轮起每轮开始下发
            # round 轻事件，前端显示分析提示、delta 恢复即隐藏。首轮 loading 三点已覆盖不发。
            if round_no >= 2:
                yield sse_frame("round", {"round": round_no})
            # P0-1 mid-turn 原地压缩（Codex 对照，2026-10-05）：上一轮工具结果并入
            # 后 est 超窗口×warn_ratio → 同步摘要重组 messages（工具中间态原样保留）
            # → 继续本 turn（对模型不可见的换窗）；失败/关闭静默回落截断兜底
            if (
                round_no >= 2
                and settings.llm_midturn_compaction_enabled
                and _midturn_messages_est_tokens(messages)
                > int(settings.llm_context_window_tokens * settings.llm_context_warn_ratio)
            ):
                _est_before = _midturn_messages_est_tokens(messages)
                try:
                    _compacted = await _midturn_compact_messages(
                        messages,
                        model=prepared.primary_model or settings.llm_default_model,
                        channel=prepared.channel,
                    )
                except Exception:  # noqa: BLE001 —— 压缩失败永不阻断对话主链
                    logger.exception("mid-turn 压缩失败：session_id=%s", prepared.session_id)
                    _compacted = None
                if _compacted is not None:
                    messages[:] = _compacted
                    logger.info(
                        "mid-turn 压缩完成（结构化埋点）：session_id=%s trigger=midturn "
                        "est_tokens_before=%s est_tokens_after=%s round=%s",
                        prepared.session_id, _est_before,
                        _midturn_messages_est_tokens(messages), round_no,
                    )
            # D4-2：round > max_rounds 时收尾调用 tools=[] 强制收尾（guardrails
            # max_steps 可按 agent 覆盖上限，#122）
            # 2.1.49 批量精读自动续轮：有 pending 游标先按剩余页数延长预算，轮完
            # 自动下一轮直到读完；读完后 pending=0 预算回落，round_no 超限即照旧
            # 强制收尾（rescue 补交窗不变）——「自动下一轮，直到结束」
            if batch_pending_pages > 0:
                max_rounds = min(
                    max(max_rounds, round_no + batch_pending_pages + 2),
                    _BATCH_AUTOCONT_MAX_ROUNDS,
                )
            force_final = prepared.tools is not None and round_no > max_rounds
            # 报告/知识库补交轮（2026-09-08 宁波华翔实证；2026-09-10 对称扩 save_kb_doc；
            # 2026-09-11 曾对称扩 save_memory；2026-09-12 大屏交付批次放宽触发条件；
            # 同日会话 24880 回退：菜单剥 save_memory）：收尾轮若交付型工具在场且全程无
            # HTML 报告产物，不直接 tools=[] 纯文本收尾，而是保留 save_report / save_kb_doc
            # 交付型工具菜单给模型补交机会（上限 2 轮防打转，产出产物或写文本即终止）；普通
            # 会话（全无）行为不变。原条件"零 artifact"改为"无 report 产物"——会话 22958/
            # 22007 实证：数据查询已产出 data_table 卡后轮数耗尽，纯文本收尾使 HTML
            # 监控大屏永远没有交付机会；强制收尾轮本就要调一次模型，放宽不增加延迟。
            # save_memory 出局理由：rescue 窗口是产出大屏的最后机会，弱模型（glm-flash
            # 会话 24880）在菜单含三工具时把 7 次调用全花在成本最低的 save_memory，
            # report 零产出。save_memory 仍留在正常轮次菜单与末工具轮收口菜单。
            # 2026-09-19 会话 32197：rescue 门再放宽——「无报告卡」是一次性条件，
            # 双看板任务看板 1 已交付后看板 2 无任何补救窗（模型第 9 轮两次尝试
            # 均在生成看板 2 的超大 HTML 参数时被掐断，正文只剩「现在交付报告二」
            # 空话）。改为已交付份数 < 目标份数即补救；目标份数=1 时与旧门逐位
            # 等价（reports_delivered==0 ⟺ not has_report_artifact）。
            rescue_report = (
                force_final
                and reports_delivered < report_target
                and round_no <= max_rounds + 2
                and any(
                    t.get("function", {}).get("name")
                    in (tool_service.REPORT_TOOL_NAME, tool_service.KB_DOC_TOOL_NAME)
                    for t in (prepared.tools or [])
                )
            )
            if rescue_report:
                force_final = False
                if reports_delivered > 0:
                    # 缺口的只是后续报告（看板 1 已在手）→ 第二份收口指令
                    messages.append({"role": "system", "content": _SECOND_REPORT_NUDGE})
                elif artifact_ids:
                    # 已有 data_table 卡但无报告 → 数据会话收口指令（区分分析类任务
                    # 与简单查询，简单查询允许直接文字终止）
                    messages.append({"role": "system", "content": _DATA_CLOSING_NUDGE})
            call_tools: Optional[List[dict]] = (
                [] if force_final
                else ([t for t in prepared.tools
                       if t.get("function", {}).get("name")
                       in (tool_service.REPORT_TOOL_NAME, tool_service.KB_DOC_TOOL_NAME)]
                      if rescue_report else prepared.tools)
            )
            # 末工具轮收口（2026-09-08 实证，同日宁波华翔二轮加固；2026-09-10 对称扩
            # save_kb_doc；2026-09-11 对称扩 save_memory）：多步联网技能会把全部轮次
            # 耗在检索上，轮数耗尽后交付型工具已不可用，产物永远产不出——且强制收尾轮
            # 模型以文本伪调工具会被 DSML 清洗剥空（用户只见叙述无结论）。末工具轮
            # 工具菜单收口为仅 save_report / save_kb_doc / save_memory 并注入收口指令，
            # 引导模型立即产出报告卡、知识库文档或落记忆。
            if (
                not force_final
                and not rescue_report
                and prepared.tools is not None
                and round_no == max_rounds
                and call_tools
                and any(
                    t.get("function", {}).get("name") == tool_service.WEB_SEARCH_TOOL_NAME
                    for t in call_tools
                )
            ):
                call_tools = [
                    t for t in call_tools
                    if t.get("function", {}).get("name")
                    in (tool_service.REPORT_TOOL_NAME, tool_service.KB_DOC_TOOL_NAME,
                        tool_service.MEMORY_TOOL_NAME)
                ]
                messages.append({"role": "system", "content": _CLOSING_NUDGE})
            # 报告轮放宽总预算：完整 HTML 报告以 save_report 参数内联生成，单次生成
            # 时长远超普通轮（120s 全局预算会被掐断，2026-09-08 实证 timeout），仅在本轮
            # 工具含 save_report 时启用 300s 专项预算（其余轮次/会话零影响）。
            report_round = any(
                t.get("function", {}).get("name") == tool_service.REPORT_TOOL_NAME
                for t in (call_tools or [])
            )
            # 报告轮 content-idle 同步放宽到报告预算（2026-09-19 会话 32197 实证）：
            # 工具参数流零 content delta，120s 空闲检查在报告预算内先行掐断慢通道
            # 的报告生成；报告轮正文空闲实际不可能发生（有 tool_call 增量即活），
            # 放宽后兜底闸为 total 预算本身
            report_budget = settings.llm_report_timeout_seconds if report_round else None
            # 2026-09-12 大屏交付批次：rescue 轮与强制收尾轮同口径缓冲全文——
            # rescue 轮模型以纯文本收尾时同样会带 DSML 伪调用（22958 同款协议外
            # 行为），直播轮无法回收已发 delta，缓冲后清洗再单帧下发
            buffered_round = force_final or rescue_report

            result: Optional[StreamResult] = None
            failed = False
            async for kind, payload in _round_attempts(
                prepared, messages, call_tools, round_no, buffered_round, parts,
                total_timeout=report_budget, idle_timeout=report_budget,
            ):
                if kind == "delta":
                    parts.append(payload)
                    yield sse_frame("delta", {"content": payload})
                elif kind == "reset":
                    # 重试链 reset（空转批次）：客户端清空本轮流式文本缓冲，
                    # 存量 parts 单帧重放对齐两端（buffered/前轮贡献不丢）
                    yield sse_frame("reset", {})
                    if parts:
                        yield sse_frame("delta", {"content": "".join(parts)})
                elif kind == "ping":
                    yield SSE_PING
                elif kind == "log":
                    log_ids.append(int(payload))
                elif kind == "fail":
                    failed = True
                elif kind == "ok":
                    result = payload

            if failed or result is None:
                # ---- 链耗尽 / 流中途失败：error 事件 50301 + 部分落库 truncated=1 ----
                if parts or artifact_ids:
                    await asyncio.shield(
                        _persist_partial_message(
                            prepared, "".join(parts), started, artifact_ids, log_ids, tool_hits
                        )
                    )
                    partial_persisted = True
                yield sse_frame("error", {
                    "code": BizCode.LLM_UNAVAILABLE, "message": _LLM_UNAVAILABLE_MESSAGE
                })
                return

            total_tokens_in += result.usage.prompt_tokens
            total_tokens_out += result.usage.completion_tokens
            total_latency_ms += result.latency_ms
            estimated_any = estimated_any or result.usage.estimated
            # C-2 SSE 帧 v2：每轮真实用量独立事件（codex 对照 docs C-2）——done 帧只有
            # 合计，多轮工具链每轮用量不可观测；纯增量帧，旧消费者按未知事件忽略
            yield sse_frame("usage", {
                "round": round_no,
                "tokens_in": result.usage.prompt_tokens,
                "tokens_out": result.usage.completion_tokens,
                "tokens_in_total": total_tokens_in,
                "tokens_out_total": total_tokens_out,
                "estimated": result.usage.estimated,
            })

            if buffered_round:
                # DSML 清洗（spike 协议外发现，见模块 docstring）：缓冲全文 → 剥离
                # DSML 伪调用 → 单帧 delta 下发；防御：tools=[] 仍返回结构化
                # tool_calls（附录 D-4 协议外行为）→ 忽略并按已有结果收尾
                # （rescue 轮 tool_calls 为合法菜单调用，下方照常执行）
                cleaned = _strip_dsml(result.text)
                if cleaned:
                    # 报告兜底（强制收尾路径，2026-09-08 宁波华翔实证；2026-09-12 大屏
                    # 交付批次闸口对称放宽；2026-09-14 双看板批次二次放开）：终稿内嵌
                    # 完整 HTML 文档 → 提取为报告卡再下发净文本。闸口从「尚无报告卡」
                    # 放开为「有文档就提取」——双看板任务第一块经 save_report 交付后，
                    # 弱模型把第二块以无围栏文本吐进终稿（会话 27559 实证），旧闸使
                    # 第二块裸露为源码墙；skip_html 挡住终稿复述已存报告的重卡。
                    # 2026-09-19 多文档扫描：逐份提取落库，复述去重不再中断后续文档。
                    reports, cleaned = await _extract_embedded_reports(
                        prepared, cleaned, skip_html=last_report_html
                    )
                    for rid, rtitle in reports:
                        has_report_artifact = True
                        reports_delivered += 1
                        artifact_ids.append(rid)
                        yield sse_frame("artifact", {
                            "artifact_id": rid,
                            "kind": "report",
                            "title": rtitle,
                            "row_count": 0,
                            "truncated": False,
                        })
                    parts.append(cleaned)
                    yield sse_frame("delta", {"content": cleaned})

            if not force_final and result.tool_calls:
                # ---- 工具轮：assistant(tool_calls) 回填 → 逐条串行执行 → 续轮 ----
                messages.append({
                    "role": "assistant",
                    "content": result.text or None,
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {"name": tc.name, "arguments": tc.arguments_raw or "{}"},
                        }
                        for tc in result.tool_calls
                    ],
                })
                for tc in result.tool_calls:
                    db = SessionLocal()
                    try:
                        preview = await run_in_threadpool(
                            tool_service.describe_call, db, tc, prepared.mcp_registry
                        )
                    finally:
                        db.close()
                    # 时序①：tool_start 执行前即发（display 服务端生成，args 脱敏摘要）
                    yield sse_frame("tool_start", {
                        "tool_call_id": tc.id,
                        "tool": preview.name,
                        "display": preview.display,
                        "args": preview.args_public,
                    })

                    if (
                        preview.name == tool_service.WEB_SEARCH_TOOL_NAME
                        and round_no >= max_rounds
                    ):
                        # 末轮后 web_search 幻觉调用熔断（2026-09-08 宁波华翔实证）：
                        # 收口菜单剥离 web_search 后模型仍可能对历史工具名发起结构化
                        # 调用（网关照发、执行侧照跑），报告轮被继续烧在检索上 →
                        # 结构化错误回填，引导模型改调 save_report
                        outcome = tool_service.ToolOutcome(
                            tool=preview.name,
                            status="error",
                            content_for_llm=json.dumps({
                                "status": "error",
                                "note": "联网检索已结束（对话轮数达到上限）。请改用 "
                                        "save_report 工具提交 HTML 报告；证据不足的栏目"
                                        "标注「待核实」。",
                            }, ensure_ascii=False),
                            display=preview.display,
                            args_public=preview.args_public,
                            error={"code": BizCode.PARAM_INVALID,
                                   "message": "联网检索已结束，请改用 save_report 提交报告"},
                            latency_ms=0,
                        )
                    else:
                        async def _run_tool(_preview=preview):
                            db = SessionLocal()
                            try:
                                return await tool_service.execute(
                                    db, prepared.user, prepared.session_id, _preview,
                                    scope_ds_id=prepared.scope_ds_id,
                                    agent_code=prepared.agent_code,
                                    command_scene=prepared.command_scene,
                                    web_search_enabled=prepared.web_search,
                                    report_tool_enabled=prepared.report_tool,
                                    kb_doc_tool_enabled=prepared.kb_doc_tool,
                                    user_pref_tool_enabled=prepared.user_pref_tool,
                                    memory_tool_enabled=prepared.memory_tool,
                                    skill_tool_enabled=prepared.skill_tool,
                                    skill_install_tool_enabled=prepared.skill_install_tool,
                                    alert_tool_enabled=prepared.alert_tool,
                                    task_tool_enabled=prepared.task_tool,
                                    data_api_tool_enabled=prepared.data_api_tool,
                                    mcp_conn_tool_enabled=prepared.mcp_conn_tool,
                                    data_scope_tool_enabled=prepared.data_scope_tool,
                                    skill_codes=prepared.skill_codes,
                                    permission_mode=prepared.permission_mode,
                                )
                            finally:
                                db.close()

                        # 工具硬超时 + 受限重试（ADK 对照收口 #123）：单次执行超过
                        # tool_timeout_seconds（guardrails.timeout_sec 可覆盖）→ 结构化
                        # 50401 回填（tool_hits 既有映射归 outcome='timeout'）；在途
                        # 线程不可杀、结果丢弃，任务引用保留供断开路径 cancel（D4-2
                        # abort 同款已接受语义）。重试仅 4 数据工具且 outcome 标记
                        # retryable=True（指数退避），写副作用工具（命令起草/报告落库/
                        # 联网搜索）永不重试；execute 只捕 BizError，非预期异常在此
                        # 结构化 50000 回填不炸流。
                        attempts = (
                            settings.tool_retry_attempts
                            if preview.name in tool_service.TOOL_NAMES
                            else 0
                        )
                        outcome: Optional[tool_service.ToolOutcome] = None
                        # save_kb_doc 大文档入库需分块+向量化，120s 全局默认不够
                        # （会话 3165 实证超时 50401 后重试才成功），按工具抬高地板。
                        eff_timeout = tool_timeout_seconds
                        if preview.name == tool_service.KB_DOC_TOOL_NAME:
                            eff_timeout = max(tool_timeout_seconds, 300)
                        for _attempt in range(attempts + 1):
                            current_tool_task = asyncio.create_task(_run_tool())
                            loop = asyncio.get_running_loop()
                            deadline = loop.time() + eff_timeout
                            timed_out = False
                            # 工具执行期 15s 心跳（R5），同窗内叠 deadline 判定
                            while True:
                                remaining = deadline - loop.time()
                                if remaining <= 0:
                                    timed_out = True
                                    break
                                done_set, _pending = await asyncio.wait(
                                    {current_tool_task},
                                    timeout=min(_HEARTBEAT_SECONDS, remaining),
                                )
                                if done_set:
                                    break
                                yield SSE_PING
                            if timed_out:
                                outcome = _tool_timeout_outcome(preview, eff_timeout)
                            else:
                                try:
                                    outcome = current_tool_task.result()
                                except Exception:  # noqa: BLE001 —— 非预期异常结构化回填，对话不中断
                                    logger.exception("工具执行非预期异常：tool=%s", preview.name)
                                    outcome = _tool_internal_error_outcome(preview)
                            if (
                                outcome.status == "ok"
                                or not (outcome.error and outcome.error.get("retryable"))
                                or _attempt >= attempts
                            ):
                                break
                            await asyncio.sleep(
                                min(_TOOL_RETRY_BACKOFF_SECONDS * (2 ** _attempt), 5)
                            )

                    total_latency_ms += outcome.latency_ms
                    # D8-9④：本轮工具命中留痕汇总（§7.4 五字段；50401 超时熔断映射
                    # outcome='timeout'，其余 error 原样，ok/error/timeout 三值枚举）
                    hit_outcome = outcome.status
                    if (
                        outcome.status == "error"
                        and outcome.error
                        and outcome.error.get("code") == BizCode.PREVIEW_TIMEOUT
                    ):
                        hit_outcome = "timeout"
                    tool_hits.append({
                        "tool": outcome.tool,
                        "ds_code": outcome.ds_code,
                        "tpl_code": outcome.tpl_code,
                        "row_count": outcome.row_count,
                        "outcome": hit_outcome,
                    })
                    # T12（§8）：行级过滤实际注入轮留痕汇总（仅 run_template 注入轮
                    # outcome.scope_views 非空；多视图去重保序，未注入轮零变化）
                    if outcome.scope_views:
                        for _scoped_view in outcome.scope_views:
                            if _scoped_view not in scope_views:
                                scope_views.append(_scoped_view)
                    # 时序②：tool_end（按 tool_call_id 配对；失败 status='error' + error）
                    yield sse_frame("tool_end", {
                        "tool_call_id": tc.id,
                        "tool": outcome.tool,
                        "status": outcome.status,
                        "row_count": outcome.row_count,
                        "latency_ms": outcome.latency_ms,
                        "truncated": outcome.truncated,
                        "error": outcome.error,
                    })
                    # 时序③：artifact 紧跟其 tool_end（仅成功且产生数据产物时；0 行也发；
                    # kind 按产出工具分派——save_report='report'，其余='data_table'）
                    if outcome.artifact_id is not None:
                        artifact_ids.append(outcome.artifact_id)
                        if outcome.tool == tool_service.REPORT_TOOL_NAME:
                            has_report_artifact = True
                            reports_delivered += 1
                            last_report_html = (preview.args or {}).get("html")
                        yield sse_frame("artifact", {
                            "artifact_id": outcome.artifact_id,
                            "kind": "report" if outcome.tool == tool_service.REPORT_TOOL_NAME else "data_table",
                            "title": outcome.artifact_title or outcome.display,
                            "row_count": outcome.row_count,
                            "truncated": outcome.truncated,
                        })
                    # 时序④（迭代 10 / T10，§7.12）：confirm 确认卡片事件紧跟其 tool_end
                    # ——submit_write_command 起草成功时下发；卡片素材含 confirm_token
                    # （仅经本 SSE 路径下发会话发起人，D10-17）与 expire_at；同步落
                    # msg_type='confirm' assistant 消息行（回放/就地更新数据源）
                    if outcome.confirm_card is not None:
                        card_message_id = await run_in_threadpool(
                            _persist_confirm_row, prepared.session_id, outcome.confirm_card
                        )
                        yield sse_frame("confirm", {
                            "tool_call_id": tc.id,
                            "message_id": card_message_id,
                            **outcome.confirm_card,
                        })
                    # tool 行落库（D4-7）+ 结构化结果回填工作上下文
                    await run_in_threadpool(_persist_tool_row, prepared.session_id, outcome)
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": outcome.content_for_llm,
                    })
                    # 2.1.49 批量精读自动续轮检测（read_local_file 专用，纯函数
                    # _lf_autocont_pending）：batch 读完（pending_pages=0）即回落
                    # 预算；单文件分页取 max 合并（多工具调用同轮时不互相踩）。
                    if (
                        outcome.tool == tool_service.LOCAL_FILE_TOOL_NAME
                        and outcome.status == "ok"
                        and outcome.content_for_llm
                    ):
                        try:
                            _lfp = json.loads(outcome.content_for_llm)
                        except ValueError:
                            _lfp = None
                        _pending = _lf_autocont_pending(_lfp)
                        if _pending is not None:
                            if isinstance(_lfp, dict) and _lfp.get("mode") == "batch":
                                batch_pending_pages = _pending
                            else:
                                batch_pending_pages = max(batch_pending_pages, _pending)
                continue

            # ---- 终轮：assistant 落库 + log/artifact 回填 + done（tokens=各轮合计）----
            final_text = "".join(parts)
            # 报告兜底（普通终轮路径，2026-09-08 宁波华翔实证；2026-09-12 大屏交付批次
            # 闸口对称放宽；2026-09-14 双看板批次二次放开）：终稿内嵌完整 HTML 文档
            # → 提取为报告卡（此路径文本已直播，落库文本以引导语替换文档，回放不出现
            # HTML 源码墙）。闸口同缓冲路径放开——已有报告卡后仍提取第二块（双看板
            # 会话 27559 实证），skip_html 挡复述重卡；多文档扫描逐份落库
            reports, final_text = await _extract_embedded_reports(
                prepared, final_text, skip_html=last_report_html
            )
            for rid, rtitle in reports:
                has_report_artifact = True
                reports_delivered += 1
                artifact_ids.append(rid)
                yield sse_frame("artifact", {
                    "artifact_id": rid,
                    "kind": "report",
                    "title": rtitle,
                    "row_count": 0,
                    "truncated": False,
                })
            # P1 空响应显式处理（ADK MODEL_RETURNED_NO_CONTENT 对照，2026-10-05）：
            # 模型 STOP 且零内容——旧口径落空 assistant 行（前端空气泡 + 空 assistant
            # 行污染历史）。改为不落空消息，结构化 error 收尾（前端渲染既有错误卡，
            # 用户重发即可）；已直播前言/已产出产物非空时走部分落库（truncated=1）
            # 保留现场。不自动重试：模型二次空响应概率高且重试会引入 tool_calls
            # 交叉分支——前端 resend 既有语义已覆盖重试动作。
            if not final_text.strip() and not artifact_ids:
                logger.warning(
                    "模型空响应（结构化埋点）：session_id=%s round=%s model=%s finish=%s",
                    prepared.session_id, round_no, prepared.active_model,
                    getattr(result, "finish_reason", None),
                )
                if parts or artifact_ids:
                    await asyncio.shield(
                        _persist_partial_message(
                            prepared, "".join(parts), started, artifact_ids, log_ids,
                            tool_hits, scope_views,
                        )
                    )
                    partial_persisted = True
                yield sse_frame("error", {
                    "code": BizCode.PARAM_INVALID,
                    "message": "模型未返回内容，请重试或换个问法",
                })
                return
            message_id = await run_in_threadpool(
                _persist_final_message,
                prepared,
                final_text=final_text,
                total_tokens_in=total_tokens_in,
                total_tokens_out=total_tokens_out,
                total_latency_ms=total_latency_ms,
                tool_hits=tool_hits,
                scope_views=scope_views,
                artifact_ids=artifact_ids,
                log_ids=log_ids,
            )
            # 长会话滚动摘要压缩（#125 ADK 对照）：后台任务触发闸在 done 帧
            # 之前执行（create_task 非阻塞；放 yield 之后会被消费者断开/
            # break 提前关闭生成器跳过——GeneratorExit 注入点即 yield 处）
            _maybe_schedule_compaction(prepared, total_tokens_in)
            # ④ 会话后自动提炼（2.1.47）：与压缩同注入点（yield 之前，GeneratorExit
            # 注入点即 yield 处）；任务内自带节奏闸（每满 N 条 assistant 回复）
            _maybe_schedule_memory_extract(prepared)
            yield sse_frame("done", {
                "session_id": prepared.session_id,
                "message_id": message_id,
                "tokens_in": total_tokens_in,
                "tokens_out": total_tokens_out,
                "latency_ms": total_latency_ms,
                "model": prepared.active_model,
                "context_truncated": prepared.context_truncated,
                "estimated": estimated_any,
            })
            return

    except (asyncio.CancelledError, GeneratorExit):
        # 客户端断开（用户停止=前端 abort，D2-3/D4-2）：已生成部分 + 已产出 artifact
        # 保留（部分落库 truncated=1 + message_id 回填）后静默收尾；在途工具线程
        # 不可取消（pyodbc，最长 15s 熔断兜底），结果丢弃
        if current_tool_task is not None and not current_tool_task.done():
            current_tool_task.cancel()
        if (parts or artifact_ids) and not partial_persisted:
            await asyncio.shield(
                _persist_partial_message(prepared, "".join(parts), started, artifact_ids, log_ids, tool_hits, scope_views)
            )
            partial_persisted = True
        raise
    except Exception:  # noqa: BLE001 —— 未捕获异常：50000 同文案脱敏，堆栈只进日志
        logger.exception("对话流未捕获异常：session_id=%s", prepared.session_id)
        if current_tool_task is not None and not current_tool_task.done():
            current_tool_task.cancel()
        if (parts or artifact_ids) and not partial_persisted:
            await asyncio.shield(
                _persist_partial_message(prepared, "".join(parts), started, artifact_ids, log_ids, tool_hits, scope_views)
            )
            partial_persisted = True
        yield sse_frame("error", {"code": BizCode.INTERNAL_ERROR, "message": _LLM_UNAVAILABLE_MESSAGE})
    finally:
        # 在飞互斥统一释放（D3-7：done/error/客户端断开/未捕获异常全分支）
        inflight_registry.release(prepared.session_id)
