"""智能体管理服务（迭代 6 / T02，契约 §7.2）。

口径要点：
- code 创建后锁定（PUT 传异值 → 40001；重复 → 40901）；规则 `^[a-z0-9][a-z0-9-]{1,63}$`
  由 schema 层保证
- system_prompt 不含标记段时自动注入 DS_TOOLS/NO_DS_PERM 模板段（R6-02，与 004 种子
  同文模板；create/update 同一闸口）
- 版本快照（共享约定 46）：内容字段任何实际变更 → version+1 写 agent_version 全量快照
  （definition_json=内容字段全量序列化，**不含 status**；快照与变更同一事务）；
  publish/offline 状态流转不产新快照
- general-agent 内置保护：offline → 40303（内容编辑放行，同 §7.2）
- 技能预绑定（agent_skill_binding，D10-21②）：skill_ids 全量替换式维护（update 缺省
  =不调整、[] =清空）；运行期能力配置（同 channel_code）不升版本不产快照；对话侧
  须持 skill:{code}:use 使用点（装配闸，规则 66）——绑定技能未对对话用户授权会 40301
- 网页小程序绑定（agent_webapp_binding，012 DDL）：webapp_ids 同 skill_ids 语义
  （全量替换/缺省不调整）；发布网页自动绑定来源智能体（webapp_service）；
  管理面展示配置，变更不升版本不产快照，审计 changes.webapp_ids 留痕
- 写操作全部落审计 agent.*（action/target/detail/ip，共享约定 3）；不做 DELETE（红线：仅下线）
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.errors import BizCode, BizError
from app.models.agent import Agent, AgentVersion
from app.models.catalog import AppEntry
from app.models.channel import ModelChannel
from app.models.skill import AgentSkillBinding, Skill
from app.models.webapp import AgentWebAppBinding, WebApp
from app.schemas.agent import AgentCreateIn, AgentUpdateIn
from app.schemas.common import iso_z
from app.services.audit_service import write_audit

logger = logging.getLogger(__name__)

__all__ = [
    "BUILTIN_AGENT_CODE",
    "DS_TOOLS_SEGMENT",
    "NO_DS_PERM_SEGMENT",
    "inject_marker_segments",
    "list_agents",
    "create_agent",
    "update_agent",
    "publish_agent",
    "offline_agent",
    "list_versions",
]

# 内置智能体（40303 保护顺延，§7.2）
BUILTIN_AGENT_CODE = "general-agent"

# ---------------------------------------------------------------------------
# 标记段模板（R6-02：与 004 种子同文；tool_service 裁剪正则对 \n / \r\n 均兼容）
# ---------------------------------------------------------------------------

DS_TOOLS_SEGMENT = (
    "<!--DS_TOOLS:BEGIN-->\n"
    "【数据查询能力】你可以调用数据查询工具回答数据类问题：先用 list_views 发现可用视图，"
    "必要时用 get_view_schema 查看列结构，再用 query_view 查询；用户问题与某个 SQL 模板用途匹配时，"
    "优先用 run_template 并按要求传参；无视图覆盖时用 list_tables 发现表后 query_table 直查。"
    "查询结果会以表格卡片形式完整呈现给用户，你只需基于返回的摘要进行解读和回答。\n"
    "【数据自愈守则】查询结果不全面时（工具报错、返回 0 行、truncated=true 表示还有更多数据），"
    "你必须自我处理并继续查询，而不是直接放弃：返回 0 行时先用 get_view_schema 核对列结构与口径，"
    "换相近视图、改用模板或直查表重试；truncated=true 且分析需要更多数据时，"
    "把响应中的 next_offset 作为 offset 继续查询补齐；工具报错时按返回的提示换工具或改参数重试"
    "（限流时按提示等待后重试）；多角度尝试后仍无法获得数据时，如实向用户说明已尝试的路径与数据现状。"
    "【失败说明守则】重试后仍失败的查询，必须把工具返回的具体原因原样讲清（错误信息 error.message、"
    "失败对象 error.target、失败语句 error.statement 三项能给则给），"
    "严禁只说「查询未完成/查询失败了/数据不可用」这类没有原因和对象的话；"
    "也不得把凭据、连接串或堆栈转述给用户。\n"
    "任何情况下严禁编造、估算或凑数。\n"
    "<!--DS_TOOLS:END-->"
)
NO_DS_PERM_SEGMENT = (
    "<!--NO_DS_PERM:BEGIN-->\n"
    "【数据查询权限说明】当前账号未开通数据查询权限。当用户提出查数、取数、统计、报表等数据类请求时，"
    "明确告知「当前账号未开通数据查询权限，请联系管理员开通」，"
    "并可说明管理员在角色管理中勾选 datasource:read 即可授权。"
    "严禁编造、估算或推测任何业务数据；除此之外的其他类型问题正常回答。\n"
    "<!--NO_DS_PERM:END-->"
)
KNOWLEDGE_WORKFLOW_SEGMENT = (
    "<!--KNOWLEDGE_WORKFLOW:BEGIN-->\n"
    "【知识工作流】新建对话首轮提问，若知识库检索结果（见 KB_CONTEXT 段）为空或不足以回答问题：\n"
    "1. 先调 web_search 联网搜索补充；\n"
    "2. 将提炼后的结构化知识调 save_kb_doc 写回绑定知识库（沉淀为组织资产）；\n"
    "3. 再基于知识库与联网结果综合回答。\n"
    "后续轮次若知识库仍不足可重复此流程。严禁编造数据，证据不足标注「待核实」。\n"
    "<!--KNOWLEDGE_WORKFLOW:END-->"
)
_MARKER_BLOCK = "\n\n" + DS_TOOLS_SEGMENT + "\n" + NO_DS_PERM_SEGMENT + "\n" + KNOWLEDGE_WORKFLOW_SEGMENT

# 内容字段（快照口径，共享约定 46；status/version/审计字段不入 definition_json）
_CONTENT_FIELDS = (
    "name",
    "category_code",
    "model",
    "system_prompt",
    "welcome_prompt",
    "guardrails_json",
)


def inject_marker_segments(prompt: str) -> str:
    """system_prompt 不含标记段时追加 DS_TOOLS/NO_DS_PERM/KNOWLEDGE_WORKFLOW 模板段（004 同文，R6-02）。

    任一标记已存在 → 原样透传（幂等守卫，不重复追加）。旧智能体升级需走专用脚本。
    """
    if "<!--DS_TOOLS:BEGIN-->" in prompt or "<!--NO_DS_PERM:BEGIN-->" in prompt:
        return prompt
    return prompt + _MARKER_BLOCK


def _validate_guardrails(guardrails_json: Optional[str]) -> None:
    """guardrails_json ISJSON 等价校验（应用层先行，非法 → 40001）。"""
    if guardrails_json is None:
        return
    try:
        json.loads(guardrails_json)
    except (json.JSONDecodeError, TypeError):
        raise BizError(BizCode.PARAM_INVALID, "guardrails_json 不是合法 JSON", 400) from None


def _definition_json(agent: Agent) -> str:
    """内容字段全量序列化（不含 status，共享约定 46；与 006 种子 v1 快照同构）。

    guardrails 键存解析后的 JSON 对象（源列非法时原样存字符串，防御）。
    """
    guardrails: Any = None
    if agent.guardrails_json is not None:
        try:
            guardrails = json.loads(agent.guardrails_json)
        except (json.JSONDecodeError, TypeError):
            guardrails = agent.guardrails_json
    return json.dumps(
        {
            "code": agent.code,
            "name": agent.name,
            "category_code": agent.category_code,
            "model": agent.model,
            "system_prompt": agent.system_prompt,
            "welcome_prompt": agent.welcome_prompt,
            "guardrails": guardrails,
            "datasource_id": agent.datasource_id,
            "version": agent.version,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _snapshot(db: Session, agent: Agent, change_note: Optional[str], operator_id: int) -> None:
    """写当前 version 的全量快照（仅 add，与内容变更同一事务提交）。"""
    db.add(
        AgentVersion(
            agent_id=agent.id,
            version=agent.version,
            definition_json=_definition_json(agent),
            change_note=change_note,
            created_by=operator_id,
        )
    )


def _agent_out(
    agent: Agent,
    entry_count: int = 0,
    skills: Optional[List[Dict[str, Any]]] = None,
    webapps: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """智能体输出元素（契约 §7.2 items 结构 + 迭代 10 / §7.11 channel_code + 绑定技能 + 网页小程序）。"""
    return {
        "id": int(agent.id),
        "code": agent.code,
        "name": agent.name,
        "category_code": agent.category_code,
        "model": agent.model,
        "channel_code": agent.channel_code,
        "report_enabled": bool(getattr(agent, "report_enabled", True)),
        "kb_write_enabled": bool(getattr(agent, "kb_write_enabled", False)),
        "user_pref_enabled": bool(getattr(agent, "user_pref_enabled", False)),
        "memory_enabled": bool(getattr(agent, "memory_enabled", False)),
        "skill_write_enabled": bool(getattr(agent, "skill_write_enabled", False)),
        "alert_write_enabled": bool(getattr(agent, "alert_write_enabled", False)),
        "task_write_enabled": bool(getattr(agent, "task_write_enabled", False)),
        "api_write_enabled": bool(getattr(agent, "api_write_enabled", False)),
        "mcp_write_enabled": bool(getattr(agent, "mcp_write_enabled", False)),
        "skill_install_enabled": bool(getattr(agent, "skill_install_enabled", False)),
        "status": agent.status,
        "version": agent.version,
        "description": _prompt_summary(agent),
        "guardrails": _guardrails_of(agent),
        "updated_at": iso_z(agent.updated_at),
        "entry_count": entry_count,
        "skills": skills or [],
        "webapps": webapps or [],
    }


def _guardrails_of(agent: Agent) -> Optional[Dict[str, Any]]:
    """护栏声明（max_steps/timeout_sec/readonly 等）解析后透出，供目录卡片标签与只读详情读。

    与 description 同批补：列表此前不给任何可读文本，前端为了填卡片描述槽只能对每行
    懒拉 GET /agents/{id}/versions（一页最多 48 次请求，会打爆按路由分桶的限流）。
    解析失败按 None 返回——护栏是展示增强，不该让整行列表挂掉。
    """
    if not agent.guardrails_json:
        return None
    try:
        parsed = json.loads(agent.guardrails_json)
    except (ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _prompt_summary(agent: Agent) -> Optional[str]:
    """目录卡片描述槽：欢迎语优先，回落系统提示词首行（2026-10-16 能力目录改版）。

    只给一行摘要、不给全文——列表接口此前不带任何可读文本，前端为了填描述槽
    只能对每行懒拉 GET /agents/{id}/versions（一页最多 48 次请求，会打爆限流桶）。
    全文归详情，由前端按需单条取。
    """
    text = (agent.welcome_prompt or "").strip() or (agent.system_prompt or "").strip()
    if not text:
        return None
    for line in text.splitlines():
        stripped = line.strip().lstrip("#").strip()
        if stripped:
            return stripped[:160]
    return None


def _skill_refs(rows: List[Any]) -> List[Dict[str, Any]]:
    """绑定技能输出行（skill 行 → {id, code, name}，按 code 排序与运行期技能集口径一致）。"""
    return [
        {"id": int(row.id), "code": row.code, "name": row.name}
        for row in sorted(rows, key=lambda r: r.code)
    ]


def _agent_skills(db: Session, agent_id: int) -> List[Dict[str, Any]]:
    """单智能体已绑定技能（join skill 取 code/name）。"""
    rows = db.execute(
        select(Skill)
        .join(AgentSkillBinding, AgentSkillBinding.skill_id == Skill.id)
        .where(AgentSkillBinding.tenant_id == 1, AgentSkillBinding.agent_id == agent_id)
    ).scalars().all()
    return _skill_refs(list(rows))


def _skills_map(db: Session, agent_ids: List[int]) -> Dict[int, List[Dict[str, Any]]]:
    """批量已绑定技能映射（列表页一次组查，同 entry_count 模式）。"""
    if not agent_ids:
        return {}
    rows = db.execute(
        select(AgentSkillBinding.agent_id, Skill)
        .join(Skill, Skill.id == AgentSkillBinding.skill_id)
        .where(AgentSkillBinding.tenant_id == 1, AgentSkillBinding.agent_id.in_(agent_ids))
    ).all()
    grouped: Dict[int, List[Any]] = {}
    for agent_id, skill_row in rows:
        grouped.setdefault(int(agent_id), []).append(skill_row)
    return {aid: _skill_refs(rows_) for aid, rows_ in grouped.items()}


def _validate_skill_ids(db: Session, raw: List[int]) -> List[int]:
    """skill_ids 去重（保序）+ 存在性校验（不存在 → 40001）。"""
    ids: List[int] = []
    for sid in raw:
        sid = int(sid)
        if sid not in ids:
            ids.append(sid)
    if not ids:
        return []
    found = set(
        db.scalars(select(Skill.id).where(Skill.tenant_id == 1, Skill.id.in_(ids))).all()
    )
    missing = [sid for sid in ids if sid not in found]
    if missing:
        raise BizError(BizCode.PARAM_INVALID, f"技能不存在：{missing[0]}", 400)
    return ids


def _bound_skill_ids(db: Session, agent_id: int) -> List[int]:
    """当前绑定 skill_id 列表（升序，供 diff 与审计 before）。"""
    rows = db.execute(
        select(AgentSkillBinding.skill_id).where(
            AgentSkillBinding.tenant_id == 1, AgentSkillBinding.agent_id == agent_id
        )
    ).all()
    return sorted(int(r[0]) for r in rows)


def _replace_bindings(
    db: Session, agent: Agent, skill_ids: List[int], operator_id: int
) -> None:
    """全量替换绑定（调用方保证与现值有差异；新增行记 created_by）。"""
    current = _bound_skill_ids(db, agent.id)
    keep = set(skill_ids)
    if keep:
        db.query(AgentSkillBinding).filter(
            AgentSkillBinding.tenant_id == 1,
            AgentSkillBinding.agent_id == agent.id,
            AgentSkillBinding.skill_id.notin_(keep),
        ).delete(synchronize_session=False)
    else:
        db.query(AgentSkillBinding).filter(
            AgentSkillBinding.tenant_id == 1, AgentSkillBinding.agent_id == agent.id
        ).delete(synchronize_session=False)
    for sid in skill_ids:
        if sid not in current:
            db.add(
                AgentSkillBinding(
                    tenant_id=1, agent_id=agent.id, skill_id=sid, created_by=operator_id
                )
            )


def _validate_webapp_ids(db: Session, raw: List[int]) -> List[int]:
    """webapp_ids 去重（保序）+ 存在性校验（不存在 → 40001；对称 _validate_skill_ids）。"""
    ids: List[int] = []
    for wid in raw:
        wid = int(wid)
        if wid not in ids:
            ids.append(wid)
    if not ids:
        return []
    found = set(
        db.scalars(select(WebApp.id).where(WebApp.tenant_id == 1, WebApp.id.in_(ids))).all()
    )
    missing = [wid for wid in ids if wid not in found]
    if missing:
        raise BizError(BizCode.PARAM_INVALID, f"网页小程序不存在：{missing[0]}", 400)
    return ids


def _bound_webapp_ids(db: Session, agent_id: int) -> List[int]:
    """当前绑定 webapp_id 列表（升序，供 diff 与审计 before）。"""
    rows = db.execute(
        select(AgentWebAppBinding.webapp_id).where(
            AgentWebAppBinding.tenant_id == 1, AgentWebAppBinding.agent_id == agent_id
        )
    ).all()
    return sorted(int(r[0]) for r in rows)


def _replace_webapp_bindings(
    db: Session, agent: Agent, webapp_ids: List[int], operator_id: int
) -> None:
    """全量替换网页绑定（调用方保证与现值有差异；新增行记 created_by）。"""
    current = _bound_webapp_ids(db, agent.id)
    keep = set(webapp_ids)
    if keep:
        db.query(AgentWebAppBinding).filter(
            AgentWebAppBinding.tenant_id == 1,
            AgentWebAppBinding.agent_id == agent.id,
            AgentWebAppBinding.webapp_id.notin_(keep),
        ).delete(synchronize_session=False)
    else:
        db.query(AgentWebAppBinding).filter(
            AgentWebAppBinding.tenant_id == 1, AgentWebAppBinding.agent_id == agent.id
        ).delete(synchronize_session=False)
    for wid in webapp_ids:
        if wid not in current:
            db.add(
                AgentWebAppBinding(
                    tenant_id=1, agent_id=agent.id, webapp_id=wid, created_by=operator_id
                )
            )


def _agent_webapps(db: Session, agent_id: int) -> List[Dict[str, Any]]:
    """单智能体已绑定网页小程序（join webapp 取 title，按 id 升序稳定输出）。"""
    rows = db.execute(
        select(WebApp)
        .join(AgentWebAppBinding, AgentWebAppBinding.webapp_id == WebApp.id)
        .where(AgentWebAppBinding.tenant_id == 1, AgentWebAppBinding.agent_id == agent_id)
    ).scalars().all()
    return [{"id": int(w.id), "title": w.title} for w in sorted(rows, key=lambda r: r.id)]


def _webapps_map(db: Session, agent_ids: List[int]) -> Dict[int, List[Dict[str, Any]]]:
    """批量已绑定网页映射（列表页一次组查，同 _skills_map 模式）。"""
    if not agent_ids:
        return {}
    rows = db.execute(
        select(AgentWebAppBinding.agent_id, WebApp)
        .join(WebApp, WebApp.id == AgentWebAppBinding.webapp_id)
        .where(AgentWebAppBinding.tenant_id == 1, AgentWebAppBinding.agent_id.in_(agent_ids))
    ).all()
    grouped: Dict[int, List[Any]] = {}
    for agent_id, webapp_row in rows:
        grouped.setdefault(int(agent_id), []).append(webapp_row)
    return {
        aid: [{"id": int(w.id), "title": w.title} for w in sorted(rows_, key=lambda r: r.id)]
        for aid, rows_ in grouped.items()
    }


def _validate_channel_code(db: Session, channel_code: Optional[str]) -> None:
    """channel_code 存在性校验（迭代 10 / §7.11：不存在的 code → 40001；None=平台默认放行）。"""
    if channel_code is None:
        return
    exists = db.scalar(
        select(ModelChannel).where(
            ModelChannel.tenant_id == 1, ModelChannel.code == channel_code
        )
    )
    if exists is None:
        raise BizError(BizCode.PARAM_INVALID, f"模型通道不存在：{channel_code}", 400)


def _load_agent(db: Session, agent_id: int) -> Agent:
    """按 id 加载（tenant 恒 1）；不存在 → 40401（不暴露存在性细节）。"""
    agent = db.get(Agent, agent_id)
    if agent is None or agent.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "资源不存在或已被删除", 404)
    return agent


# ---------------------------------------------------------------------------
# 查询
# ---------------------------------------------------------------------------

def list_agents(
    db: Session,
    keyword: Optional[str],
    status: Optional[str],
    page: int,
    size: int,
) -> Dict[str, Any]:
    """分页查询（keyword 命中 code/name 模糊；entry_count=关联 app_entry 数）。"""
    stmt = select(Agent).where(Agent.tenant_id == 1)
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(or_(Agent.code.like(like), Agent.name.like(like)))
    if status:
        stmt = stmt.where(Agent.status == status)

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = db.scalars(
        stmt.order_by(Agent.updated_at.desc(), Agent.id).offset((page - 1) * size).limit(size)
    ).all()

    count_stmt = (
        select(AppEntry.agent_code, func.count(AppEntry.id))
        .where(AppEntry.tenant_id == 1)
        .group_by(AppEntry.agent_code)
    )
    entry_counts = {code: int(cnt) for code, cnt in db.execute(count_stmt).all()}
    skills = _skills_map(db, [int(agent.id) for agent in rows])
    webapps = _webapps_map(db, [int(agent.id) for agent in rows])
    return {
        "items": [
            _agent_out(
                agent,
                entry_counts.get(agent.code, 0),
                skills.get(int(agent.id)),
                webapps.get(int(agent.id)),
            )
            for agent in rows
        ],
        "total": total,
        "page": page,
        "size": size,
    }


def list_options(db: Session) -> List[Dict[str, Any]]:
    """对话智能体选择器（仅 published；输入区「选择智能体」浮层候选源，
    同 /experts/options 口径：不做管理可见性、仅按 agent:chat 收口）。"""
    rows = db.scalars(
        select(Agent).where(Agent.tenant_id == 1, Agent.status == "published").order_by(Agent.id)
    ).all()
    return [{"id": int(row.id), "code": row.code, "name": row.name} for row in rows]


def list_versions(db: Session, agent_id: int) -> Dict[str, Any]:
    """版本历史（倒序；agent 不存在 → 40401）。"""
    _load_agent(db, agent_id)
    rows = db.scalars(
        select(AgentVersion)
        .where(AgentVersion.agent_id == agent_id)
        .order_by(AgentVersion.version.desc(), AgentVersion.id.desc())
    ).all()
    return {
        "items": [
            {
                "version": row.version,
                "change_note": row.change_note,
                "created_by": row.created_by,
                "created_at": iso_z(row.created_at),
                "definition_json": row.definition_json,
            }
            for row in rows
        ]
    }


# ---------------------------------------------------------------------------
# 写操作（同事务：业务行 + 快照 + 审计一并 commit）
# ---------------------------------------------------------------------------

def create_agent(db: Session, payload: AgentCreateIn, operator_id: int, ip: str) -> Dict[str, Any]:
    """新建智能体：code 唯一（40901）→ 标记段注入 → status='draft'、version=1 + v1 快照。

    skill_ids 非空 → 同事务写预绑定（先存在性校验 40001，后 flush 取 id 落绑定行）；
    webapp_ids 同语义（对称，012 DDL）。
    """
    exists = db.scalar(
        select(Agent).where(Agent.tenant_id == 1, Agent.code == payload.code)
    )
    if exists is not None:
        raise BizError(BizCode.UNIQUE_CONFLICT, "该标识已被占用，请更换", 409)
    _validate_guardrails(payload.guardrails_json)
    skill_ids = _validate_skill_ids(db, payload.skill_ids or [])
    webapp_ids = _validate_webapp_ids(db, payload.webapp_ids or [])

    agent = Agent(
        code=payload.code,
        name=payload.name,
        category_code=payload.category_code,
        model=payload.model,
        # 契约 §7.11：create 不带 channel_code，恒 NULL=平台默认通道，经 PUT 绑定（D10-32）
        channel_code=None,
        system_prompt=inject_marker_segments(payload.system_prompt),
        welcome_prompt=payload.welcome_prompt,
        guardrails_json=payload.guardrails_json,
        # 2.1.68：能力授权创建态可配（None=模型默认：report 开、其余关）
        report_enabled=(True if payload.report_enabled is None else bool(payload.report_enabled)),
        kb_write_enabled=(False if payload.kb_write_enabled is None else bool(payload.kb_write_enabled)),
        user_pref_enabled=(False if payload.user_pref_enabled is None else bool(payload.user_pref_enabled)),
        memory_enabled=(False if payload.memory_enabled is None else bool(payload.memory_enabled)),
        skill_write_enabled=(False if payload.skill_write_enabled is None else bool(payload.skill_write_enabled)),
        skill_install_enabled=(False if payload.skill_install_enabled is None else bool(payload.skill_install_enabled)),
        alert_write_enabled=(False if payload.alert_write_enabled is None else bool(payload.alert_write_enabled)),
        task_write_enabled=(False if payload.task_write_enabled is None else bool(payload.task_write_enabled)),
        api_write_enabled=(False if payload.api_write_enabled is None else bool(payload.api_write_enabled)),
        mcp_write_enabled=(False if payload.mcp_write_enabled is None else bool(payload.mcp_write_enabled)),
        status="draft",
        version=1,
        created_by=operator_id,
    )
    db.add(agent)
    db.flush()  # 取 agent.id 供快照外键（快照与变更同事务，共享约定 46）
    for sid in skill_ids:
        db.add(
            AgentSkillBinding(
                tenant_id=1, agent_id=agent.id, skill_id=sid, created_by=operator_id
            )
        )
    for wid in webapp_ids:
        db.add(
            AgentWebAppBinding(
                tenant_id=1, agent_id=agent.id, webapp_id=wid, created_by=operator_id
            )
        )
    _snapshot(db, agent, payload.change_note, operator_id)
    write_audit(
        db,
        action="agent.create",
        user_id=operator_id,
        target=f"agent:{agent.id}",
        detail={"code": agent.code, "name": agent.name, "skill_ids": skill_ids,
                "webapp_ids": webapp_ids},
        ip=ip,
    )
    db.commit()
    db.refresh(agent)
    return _agent_out(
        agent,
        skills=_agent_skills(db, agent.id),
        webapps=_agent_webapps(db, agent.id),
    )


def update_agent(
    db: Session, agent_id: int, payload: AgentUpdateIn, operator_id: int, ip: str
) -> Dict[str, Any]:
    """修改智能体：code 传异值 → 40001；内容字段实际变更 → version+1 + 新快照（同事务）。

    变更集为空（仅 change_note 或同值重提）→ 不升版本不产快照，审计照记（changes={}）。
    skill_ids 传列表=全量替换绑定（[] =清空）；缺省=不调整。绑定=运行期能力配置
    （同 channel_code），变更不升版本不产快照，审计 changes.skill_ids 留痕。
    webapp_ids 同语义（对称，绑定网页小程序）。
    """
    agent = _load_agent(db, agent_id)
    if payload.code is not None and payload.code != agent.code:
        raise BizError(BizCode.PARAM_INVALID, "code 创建后不可修改", 400)
    _validate_guardrails(payload.guardrails_json)

    provided = payload.model_dump(exclude_unset=True)
    changes: Dict[str, Dict[str, Any]] = {}
    content_changed = False
    # 迭代 10 / §7.11（T09）：channel_code 非内容字段——变更不升版本不产快照
    # （通道绑定=运行期路由配置，非提示词资产；审计 detail 照常留痕）；
    # 显式 null=回退平台默认，不存在的 code → 40001
    if "channel_code" in provided:
        new_channel = provided["channel_code"]
        _validate_channel_code(db, new_channel)
        if new_channel != agent.channel_code:
            changes["channel_code"] = {"before": agent.channel_code, "after": new_channel}
            agent.channel_code = new_channel
    # 迭代 12：save_report 授权开关（智能体维度，运行期能力配置同 channel_code
    # 口径——变更不升版本不产快照，审计 changes 留痕）
    if "report_enabled" in provided and provided["report_enabled"] is not None:
        new_report = bool(provided["report_enabled"])
        if new_report != bool(getattr(agent, "report_enabled", True)):
            changes["report_enabled"] = {
                "before": bool(getattr(agent, "report_enabled", True)),
                "after": new_report,
            }
            agent.report_enabled = new_report
    # 2026-09-10：save_kb_doc 授权开关（同 report_enabled 口径：运行期能力配置
    # 不升版本不产快照，审计 changes 留痕）
    if "kb_write_enabled" in provided and provided["kb_write_enabled"] is not None:
        new_kb_write = bool(provided["kb_write_enabled"])
        if new_kb_write != bool(getattr(agent, "kb_write_enabled", False)):
            changes["kb_write_enabled"] = {
                "before": bool(getattr(agent, "kb_write_enabled", False)),
                "after": new_kb_write,
            }
            agent.kb_write_enabled = new_kb_write
    # 2026-09-11（024）：save_user_pref / save_memory 授权开关（同 kb_write_enabled
    # 口径：运行期能力配置不升版本不产快照，审计 changes 留痕）
    if "user_pref_enabled" in provided and provided["user_pref_enabled"] is not None:
        new_user_pref = bool(provided["user_pref_enabled"])
        if new_user_pref != bool(getattr(agent, "user_pref_enabled", False)):
            changes["user_pref_enabled"] = {
                "before": bool(getattr(agent, "user_pref_enabled", False)),
                "after": new_user_pref,
            }
            agent.user_pref_enabled = new_user_pref
    if "memory_enabled" in provided and provided["memory_enabled"] is not None:
        new_memory = bool(provided["memory_enabled"])
        if new_memory != bool(getattr(agent, "memory_enabled", False)):
            changes["memory_enabled"] = {
                "before": bool(getattr(agent, "memory_enabled", False)),
                "after": new_memory,
            }
            agent.memory_enabled = new_memory
    # 2026-09-18（031）：save_skill 技能生成授权开关（同 kb_write_enabled 口径：
    # 运行期能力配置不升版本不产快照，审计 changes 留痕）
    if "skill_write_enabled" in provided and provided["skill_write_enabled"] is not None:
        new_skill_write = bool(provided["skill_write_enabled"])
        if new_skill_write != bool(getattr(agent, "skill_write_enabled", False)):
            changes["skill_write_enabled"] = {
                "before": bool(getattr(agent, "skill_write_enabled", False)),
                "after": new_skill_write,
            }
            agent.skill_write_enabled = new_skill_write
    # 2026-09-20（036）：save_alert 业务预警生成授权开关（同 skill_write_enabled 口径）
    if "alert_write_enabled" in provided and provided["alert_write_enabled"] is not None:
        new_alert_write = bool(provided["alert_write_enabled"])
        if new_alert_write != bool(getattr(agent, "alert_write_enabled", False)):
            changes["alert_write_enabled"] = {
                "before": bool(getattr(agent, "alert_write_enabled", False)),
                "after": new_alert_write,
            }
            agent.alert_write_enabled = new_alert_write
    # 2026-10-02（043）：save_data_api / save_mcp_connection 生成授权开关（同口径）
    # 2026-10-17（048）：install_skill 对话安装技能包授权开关（同口径，第二闸=skill:manage）
    for _flag in ("api_write_enabled", "mcp_write_enabled", "skill_install_enabled", "task_write_enabled"):
        if _flag in provided and provided[_flag] is not None:
            new_val = bool(provided[_flag])
            if new_val != bool(getattr(agent, _flag, False)):
                changes[_flag] = {"before": bool(getattr(agent, _flag, False)), "after": new_val}
                setattr(agent, _flag, new_val)
    # 技能预绑定：同 channel_code 口径（运行期能力配置，不升版本），全量替换
    if "skill_ids" in provided:
        new_skill_ids = _validate_skill_ids(db, provided["skill_ids"] or [])
        old_skill_ids = _bound_skill_ids(db, agent.id)
        if new_skill_ids != old_skill_ids:
            changes["skill_ids"] = {"before": old_skill_ids, "after": new_skill_ids}
            _replace_bindings(db, agent, new_skill_ids, operator_id)
    # 网页小程序绑定：同 skill_ids 口径（不升版本），全量替换
    if "webapp_ids" in provided:
        new_webapp_ids = _validate_webapp_ids(db, provided["webapp_ids"] or [])
        old_webapp_ids = _bound_webapp_ids(db, agent.id)
        if new_webapp_ids != old_webapp_ids:
            changes["webapp_ids"] = {"before": old_webapp_ids, "after": new_webapp_ids}
            _replace_webapp_bindings(db, agent, new_webapp_ids, operator_id)
    for field_name in _CONTENT_FIELDS:
        if field_name not in provided:
            continue
        new_value = provided[field_name]
        if field_name == "system_prompt" and new_value is not None:
            new_value = inject_marker_segments(new_value)  # R6-02：update 同一闸口
        old_value = getattr(agent, field_name)
        if new_value != old_value:
            changes[field_name] = {"before": old_value, "after": new_value}
            setattr(agent, field_name, new_value)
            content_changed = True

    if content_changed:
        agent.version += 1
        _snapshot(db, agent, payload.change_note, operator_id)
    if changes:
        agent.updated_at = utcnow()
    write_audit(
        db,
        action="agent.update",
        user_id=operator_id,
        target=f"agent:{agent.id}",
        detail={"changes": changes, "change_note": payload.change_note},
        ip=ip,
    )
    db.commit()
    db.refresh(agent)
    entry_count = int(
        db.scalar(
            select(func.count(AppEntry.id)).where(
                AppEntry.tenant_id == 1, AppEntry.agent_code == agent.code
            )
        )
        or 0
    )
    return _agent_out(
        agent,
        entry_count,
        _agent_skills(db, agent.id),
        _agent_webapps(db, agent.id),
    )


def publish_agent(db: Session, agent_id: int, operator_id: int, ip: str) -> Dict[str, Any]:
    """上架：status='published'（幂等；状态流转不产快照，共享约定 46）。"""
    agent = _load_agent(db, agent_id)
    agent.status = "published"
    agent.updated_at = utcnow()
    write_audit(
        db,
        action="agent.publish",
        user_id=operator_id,
        target=f"agent:{agent.id}",
        detail={"code": agent.code},
        ip=ip,
    )
    db.commit()
    db.refresh(agent)
    return _agent_out(agent)


def offline_agent(db: Session, agent_id: int, operator_id: int, ip: str) -> Dict[str, Any]:
    """下线：status='offline'；general-agent → 40303（内置保护）；app_entry.publish_status
    不动（在线校验双表口径，R2-11 顺延）。"""
    agent = _load_agent(db, agent_id)
    if agent.code == BUILTIN_AGENT_CODE:
        raise BizError(BizCode.BUILTIN_PROTECTED, "内置条目受保护，不可执行此操作", 403)
    agent.status = "offline"
    agent.updated_at = utcnow()
    write_audit(
        db,
        action="agent.offline",
        user_id=operator_id,
        target=f"agent:{agent.id}",
        detail={"code": agent.code},
        ip=ip,
    )
    db.commit()
    db.refresh(agent)
    return _agent_out(agent)
