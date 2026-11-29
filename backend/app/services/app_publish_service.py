"""应用发布服务（迭代 6 / T02，契约 §7.3）。

口径要点：
- 定义（agent)/分发（app_entry）两层分离（PRD D1）：一智能体允许多条目；创建即 draft
- visibility 两模式：{"mode":"all"} / {"mode":"roles","role_ids":[...]}——role_ids 由
  本服务翻译为 role_codes 存 visibility_json（存在性校验 40001；既有 catalog 解析零改动，
  D6-13）；API 出参回读为 {mode, role_codes}
- 覆盖语义（D6-13）：display_name/icon_svg/welcome_prompt/preset_prompts 留空（NULL）=
  回落 agent 定义，服务端 COALESCE，前端零分支
- publish 前置：agent.status='published'（否则 40001「智能体未发布，请先发布智能体」）；
  publish_status='published' + published_at=now
- 可见性过滤核心函数 list_visible_entries（输入用户角色集 → 可见应用集）：
  双表口径（entry published 且 agent published）+ visibility 命中，catalog 目录下发复用
- 写操作全部落审计 app.*；不做 DELETE（同 agent 红线：仅下线）
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.errors import BizCode, BizError
from app.models.agent import Agent
from app.models.catalog import AppCategory, AppEntry
from app.models.rbac import SysRole
from app.schemas.app import AppCreateIn, AppUpdateIn, VisibilityIn
from app.schemas.common import iso_z
from app.services.audit_service import write_audit

logger = logging.getLogger(__name__)

__all__ = [
    "visibility_hit",
    "parse_preset_prompts",
    "list_visible_entries",
    "resolve_required_permission",
    "list_apps",
    "create_app",
    "update_app",
    "publish_app",
    "offline_app",
]


# ---------------------------------------------------------------------------
# visibility_json 解析（自 catalog_service 迁入，应用分发口径归属本服务，共享约定 44）
# ---------------------------------------------------------------------------

def visibility_hit(
    visibility_json: Optional[str],
    user_roles: Set[str],
    user_permissions: Optional[Set[str]] = None,
) -> bool:
    """判定条目对持有 user_roles / user_permissions 的用户是否可见。

    四模式（7.3；本期 API 仅产出 all/roles，all_except 为既有直改库形态保留兼容；
    迭代 8 / D8-9① 增补 perm 模式，业务智能体使用点可见性）：
    - {"mode":"all"}                                   直发
    - {"mode":"roles","role_codes":[...]}              需角色交集
    - {"mode":"all_except","exclude_role_codes":[...]} 排除命中角色
    - {"mode":"perm","permission_code":"biz:*:use"}    需持有使用点
      （user_permissions=None 时 perm 模式按不可见——调用方未装配权限集的安全口径）

    解析失败 / 未知 mode → 按不命中的安全口径处理（宁可少发不可错发）。
    """
    try:
        rule = json.loads(visibility_json) if visibility_json else {"mode": "all"}
        if not isinstance(rule, dict):
            raise ValueError("visibility_json 根节点须为对象")
    except (json.JSONDecodeError, ValueError, TypeError):
        logger.warning("visibility_json 解析失败，按不可见处理: %r", visibility_json)
        return False

    mode = rule.get("mode", "all")
    if mode == "all":
        return True
    if mode == "roles":
        role_codes = rule.get("role_codes") or []
        return bool(user_roles & set(role_codes))
    if mode == "all_except":
        exclude_codes = rule.get("exclude_role_codes") or []
        return not (user_roles & set(exclude_codes))
    if mode == "perm":
        permission_code = rule.get("permission_code")
        return bool(permission_code) and bool(user_permissions) and permission_code in user_permissions
    logger.warning("未知 visibility mode，按不可见处理: %r", mode)
    return False


def parse_preset_prompts(preset_prompts_json: Optional[str]) -> List[str]:
    """preset_prompts_json → 字符串数组（≤4 条；解析失败/形态非法按 []，D6-13）。"""
    if not preset_prompts_json:
        return []
    try:
        value = json.loads(preset_prompts_json)
    except (json.JSONDecodeError, TypeError):
        logger.warning("preset_prompts_json 解析失败，按 [] 下发: %r", preset_prompts_json)
        return []
    if not isinstance(value, list):
        return []
    return [str(item) for item in value[:4] if isinstance(item, str) and item]


# ---------------------------------------------------------------------------
# 可见性过滤核心函数（输入用户角色集 → 可见应用集；catalog 目录下发复用）
# ---------------------------------------------------------------------------

def list_visible_entries(
    db: Session,
    tenant_id: int,
    user_roles: Set[str],
    user_permissions: Optional[Set[str]] = None,
) -> List[Tuple[AppEntry, Agent]]:
    """当前用户可见的已上架应用条目（含归属 agent 行），按 sort 升序。

    双表口径（R2-11 顺延）：app_entry.publish_status='published' 且 agent.status='published'；
    visibility_json 命中（all 直发 / roles 需角色交集 / all_except 排除命中角色 /
    perm 需持使用点，D8-9①；user_permissions=None 时 perm 模式按不可见）。
    """
    stmt = (
        select(AppEntry, Agent)
        .join(
            Agent,
            (Agent.code == AppEntry.agent_code)
            & (Agent.tenant_id == AppEntry.tenant_id),
        )
        .where(AppEntry.tenant_id == tenant_id)
        .where(AppEntry.publish_status == "published")
        .where(Agent.status == "published")
        .order_by(AppEntry.sort, AppEntry.id)
    )
    return [
        (entry, agent)
        for entry, agent in db.execute(stmt).all()
        if visibility_hit(entry.visibility_json, user_roles, user_permissions)
    ]


def resolve_required_permission(db: Session, agent_code: str) -> Optional[List[str]]:
    """该 agent 的使用点闸（迭代 8 / D8-9②）：published entries 的 perm 模式
    visibility 使用点清单（按 entry 顺序去重）。

    - 无 perm 模式 entry → None（无闸，存量智能体行为零变化）
    - 有 → 使用点列表；多 entry 多点时任持一点即放行（调用方按 any 判定）

    返回类型说明：D8-9 决策原文标注 Optional[str]（单使用点场景），为承载
    「多 entry 多点任持一点即放行」语义返回 List[str]——单点场景等价于
    单元素列表，偏差异动已书面记录（迭代 8 验收报告）。
    """
    rows = (
        db.query(AppEntry.visibility_json)
        .filter(
            AppEntry.tenant_id == 1,
            AppEntry.agent_code == agent_code,
            AppEntry.publish_status == "published",
        )
        .order_by(AppEntry.sort, AppEntry.id)
        .all()
    )
    codes: List[str] = []
    for (visibility_json,) in rows:
        try:
            rule = json.loads(visibility_json) if visibility_json else {}
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(rule, dict) and rule.get("mode") == "perm":
            code = rule.get("permission_code")
            if isinstance(code, str) and code and code not in codes:
                codes.append(code)
    return codes or None


# ---------------------------------------------------------------------------
# 内部辅助
# ---------------------------------------------------------------------------

def _load_entry(db: Session, entry_id: int) -> AppEntry:
    """按 id 加载（tenant 恒 1）；不存在 → 40401（不暴露存在性细节）。"""
    entry = db.get(AppEntry, entry_id)
    if entry is None or entry.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "资源不存在或已被删除", 404)
    return entry


def _load_agent_or_404(db: Session, agent_code: str) -> Agent:
    """agent 存在性校验（契约 §7.3：不存在 → 40401）。"""
    agent = db.scalar(
        select(Agent).where(Agent.tenant_id == 1, Agent.code == agent_code)
    )
    if agent is None:
        raise BizError(BizCode.NOT_FOUND, "资源不存在或已被删除", 404)
    return agent


def _check_category(db: Session, category_id: int) -> None:
    """分类存在性校验（契约 §7.3：不存在 → 40001）。"""
    exists = db.scalar(
        select(func.count(AppCategory.id)).where(
            AppCategory.tenant_id == 1, AppCategory.id == category_id
        )
    )
    if not exists:
        raise BizError(BizCode.PARAM_INVALID, "分类不存在", 400)


def _translate_visibility(db: Session, visibility: VisibilityIn) -> str:
    """visibility 入参 → 存储 JSON：roles 模式 role_ids 翻译为 role_codes（D6-13）。

    任一 role_id 不存在 → 40001；roles 模式空列表 → 40001。
    """
    if visibility.mode == "all":
        return json.dumps({"mode": "all"}, ensure_ascii=False, separators=(",", ":"))
    role_ids = sorted(set(visibility.role_ids or []))
    if not role_ids:
        raise BizError(BizCode.PARAM_INVALID, "roles 模式须指定至少一个角色", 400)
    roles = db.scalars(
        select(SysRole).where(SysRole.tenant_id == 1, SysRole.id.in_(role_ids))
    ).all()
    code_by_id = {int(role.id): role.code for role in roles}
    missing = [role_id for role_id in role_ids if role_id not in code_by_id]
    if missing:
        raise BizError(BizCode.PARAM_INVALID, "存在无效的角色", 400)
    return json.dumps(
        {"mode": "roles", "role_codes": [code_by_id[role_id] for role_id in role_ids]},
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _visibility_out(visibility_json: Optional[str]) -> Dict[str, Any]:
    """存储 JSON → API 出参 {mode, role_codes}（解析失败按 all 回落，防御）。"""
    try:
        rule = json.loads(visibility_json) if visibility_json else {"mode": "all"}
        if not isinstance(rule, dict):
            raise ValueError("visibility_json 根节点须为对象")
    except (json.JSONDecodeError, ValueError, TypeError):
        logger.warning("visibility_json 解析失败，按 all 出参: %r", visibility_json)
        return {"mode": "all", "role_codes": None}
    return {
        "mode": rule.get("mode", "all"),
        "role_codes": rule.get("role_codes"),
    }


def _app_out(
    entry: AppEntry,
    agent_name: Optional[str] = None,
    category_name: Optional[str] = None,
) -> Dict[str, Any]:
    """应用条目输出元素（契约 §7.3 items 结构；preset_prompts 为解析后数组）。"""
    return {
        "id": int(entry.id),
        "agent_code": entry.agent_code,
        "agent_name": agent_name,
        "category_id": entry.category_id,
        "category_name": category_name,
        "display_name": entry.display_name,
        "icon_svg": entry.icon_svg,
        "welcome_prompt": entry.welcome_prompt,
        "preset_prompts": parse_preset_prompts(entry.preset_prompts_json),
        "tools_enabled": bool(entry.tools_enabled),
        "chat_input_enabled": bool(entry.chat_input_enabled),
        "visibility": _visibility_out(entry.visibility_json),
        "publish_status": entry.publish_status,
        "published_at": iso_z(entry.published_at),
        "sort": entry.sort,
        "updated_at": iso_z(entry.updated_at),
    }


def _apply_payload(entry: AppEntry, payload: "AppCreateIn | AppUpdateIn", visibility_json: str) -> None:
    """表单字段全量替换到条目行（create/update 共用；状态字段不在此触碰）。"""
    entry.agent_code = payload.agent_code
    entry.category_id = payload.category_id
    entry.display_name = payload.display_name
    entry.icon_svg = payload.icon_svg
    entry.welcome_prompt = payload.welcome_prompt
    entry.preset_prompts_json = (
        json.dumps(payload.preset_prompts, ensure_ascii=False, separators=(",", ":"))
        if payload.preset_prompts is not None
        else None
    )
    entry.tools_enabled = bool(payload.tools_enabled)
    entry.chat_input_enabled = bool(payload.chat_input_enabled)
    entry.visibility_json = visibility_json
    entry.sort = payload.sort
    entry.updated_at = utcnow()


# ---------------------------------------------------------------------------
# 查询
# ---------------------------------------------------------------------------

def list_apps(
    db: Session,
    agent_code: Optional[str],
    publish_status: Optional[str],
    page: int,
    size: int,
) -> Dict[str, Any]:
    """分页查询应用条目（agent_code/publish_status 过滤；agent_name/category_name 实时 join）。"""
    stmt = select(AppEntry).where(AppEntry.tenant_id == 1)
    if agent_code:
        stmt = stmt.where(AppEntry.agent_code == agent_code)
    if publish_status:
        stmt = stmt.where(AppEntry.publish_status == publish_status)

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = db.scalars(
        stmt.order_by(AppEntry.updated_at.desc(), AppEntry.id).offset((page - 1) * size).limit(size)
    ).all()

    agent_names: Dict[str, str] = {}
    category_names: Dict[int, str] = {}
    if rows:
        agent_rows = db.execute(
            select(Agent.code, Agent.name).where(
                Agent.tenant_id == 1, Agent.code.in_({row.agent_code for row in rows})
            )
        ).all()
        agent_names = {code: name for code, name in agent_rows}
        category_rows = db.execute(
            select(AppCategory.id, AppCategory.name).where(
                AppCategory.tenant_id == 1,
                AppCategory.id.in_({row.category_id for row in rows}),
            )
        ).all()
        category_names = {int(cid): name for cid, name in category_rows}
    return {
        "items": [
            _app_out(
                row,
                agent_name=agent_names.get(row.agent_code),
                category_name=category_names.get(row.category_id),
            )
            for row in rows
        ],
        "total": total,
        "page": page,
        "size": size,
    }


# ---------------------------------------------------------------------------
# 写操作（同事务：业务行 + 审计一并 commit）
# ---------------------------------------------------------------------------

def create_app(db: Session, payload: AppCreateIn, operator_id: int, ip: str) -> Dict[str, Any]:
    """发布为应用：agent 存在（40401）+ 分类存在（40001）+ visibility 翻译 → draft 条目。

    UQ_app_entry(tenant_id, category_id, agent_code) 同键已存在（如上次发布中断
    留下的草稿/已下线条目重发）→ 复用该行做全量替换（publish_status 不变），
    避免盲 INSERT 撞唯一键落 50000；重试发布因此幂等。
    """
    _load_agent_or_404(db, payload.agent_code)
    _check_category(db, payload.category_id)
    visibility_json = _translate_visibility(db, payload.visibility)

    entry = db.scalar(
        select(AppEntry).where(
            AppEntry.tenant_id == 1,
            AppEntry.category_id == payload.category_id,
            AppEntry.agent_code == payload.agent_code,
        )
    )
    if entry is not None:
        _apply_payload(entry, payload, visibility_json)
        action = "app.update"
    else:
        entry = AppEntry(publish_status="draft")
        _apply_payload(entry, payload, visibility_json)
        db.add(entry)
        action = "app.create"
    db.flush()  # 取 entry.id 供审计 target
    write_audit(
        db,
        action=action,
        user_id=operator_id,
        target=f"app:{entry.id}",
        detail={"agent_code": entry.agent_code, "category_id": entry.category_id},
        ip=ip,
    )
    db.commit()
    db.refresh(entry)
    return _app_out(entry)


def update_app(
    db: Session, entry_id: int, payload: AppUpdateIn, operator_id: int, ip: str
) -> Dict[str, Any]:
    """全量替换条目（draft/published 均可编辑，publish_status 不变）；审计 app.update。"""
    entry = _load_entry(db, entry_id)
    _load_agent_or_404(db, payload.agent_code)
    _check_category(db, payload.category_id)
    visibility_json = _translate_visibility(db, payload.visibility)

    before = {
        "agent_code": entry.agent_code,
        "category_id": entry.category_id,
        "display_name": entry.display_name,
        "welcome_prompt": entry.welcome_prompt,
        "preset_prompts": parse_preset_prompts(entry.preset_prompts_json),
        "tools_enabled": bool(entry.tools_enabled),
        "chat_input_enabled": bool(entry.chat_input_enabled),
        "visibility": _visibility_out(entry.visibility_json),
        "sort": entry.sort,
    }
    _apply_payload(entry, payload, visibility_json)
    after = {
        "agent_code": entry.agent_code,
        "category_id": entry.category_id,
        "display_name": entry.display_name,
        "welcome_prompt": entry.welcome_prompt,
        "preset_prompts": parse_preset_prompts(entry.preset_prompts_json),
        "tools_enabled": bool(entry.tools_enabled),
        "chat_input_enabled": bool(entry.chat_input_enabled),
        "visibility": _visibility_out(entry.visibility_json),
        "sort": entry.sort,
    }
    changes = {
        key: {"before": before[key], "after": after[key]}
        for key in before
        if before[key] != after[key]
    }
    write_audit(
        db,
        action="app.update",
        user_id=operator_id,
        target=f"app:{entry.id}",
        detail={"changes": changes},
        ip=ip,
    )
    db.commit()
    db.refresh(entry)
    return _app_out(entry)


def publish_app(db: Session, entry_id: int, operator_id: int, ip: str) -> Dict[str, Any]:
    """上架条目：前置 agent.status='published'（否则 40001）；published + published_at=now。"""
    entry = _load_entry(db, entry_id)
    agent = db.scalar(
        select(Agent).where(Agent.tenant_id == 1, Agent.code == entry.agent_code)
    )
    if agent is None or agent.status != "published":
        raise BizError(BizCode.PARAM_INVALID, "智能体未发布，请先发布智能体", 400)
    entry.publish_status = "published"
    entry.published_at = utcnow()
    entry.updated_at = utcnow()
    write_audit(
        db,
        action="app.publish",
        user_id=operator_id,
        target=f"app:{entry.id}",
        detail={"agent_code": entry.agent_code},
        ip=ip,
    )
    db.commit()
    db.refresh(entry)
    return _app_out(entry)


def offline_app(db: Session, entry_id: int, operator_id: int, ip: str) -> Dict[str, Any]:
    """下线条目：publish_status='offline'（目录即消失；新会话走双表校验 40304，R2-11 顺延）。"""
    entry = _load_entry(db, entry_id)
    entry.publish_status = "offline"
    entry.updated_at = utcnow()
    write_audit(
        db,
        action="app.offline",
        user_id=operator_id,
        target=f"app:{entry.id}",
        detail={"agent_code": entry.agent_code},
        ip=ip,
    )
    db.commit()
    db.refresh(entry)
    return _app_out(entry)
