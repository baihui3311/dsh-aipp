"""动态目录聚合服务（契约 7.3）：GET /app-catalog 的唯一数据源。

组装内容：app_panel（分类+条目）/ dev_panel（分节菜单）/ sys_panel（平铺菜单）/
quick_actions / stats / 用户卡片，全部按当前用户角色实时组装（改库即生效，无需重启）。

过滤规则（7.3 节）：
- 分类：enabled=1 即下发（允许空分类渲染空态，验收 A2 需要）
- 条目：app_entry.publish_status='published' AND agent.status='published'
        AND visibility_json 命中（all 直发 / roles 需角色交集 / all_except 排除命中角色）
- 菜单：enabled=1 AND (permission_code IS NULL OR 用户持有该权限点)
- 快捷操作：enabled=1 即下发（无权限点维度）

BadgeResolver 注册表（6.5 节；迭代 6 / T02 协议升级为 (db, tenant_id, user_id)，P1 R6-14）：
- count:agents 已注册 → 已发布上架条目计数（entry published 且 agent published）；
  条目或智能体任一侧下线即归 0（验收 4）
- count:task_failed_recent 已注册（迭代 6 / P1 R6-14）→ 本人 24h 失败+超时任务
  运行计数，0 → None（前端隐藏角标）
- 未注册 source（如 count:skills，本期无 skill 表）→ None，前端隐藏角标，
  严禁回填假数字

迭代 6（D6-13）EntryOut 覆盖语义：name/welcome_prompt 服务端 COALESCE
（entry 非 NULL 覆盖 agent 定义），icon_svg/preset_prompts/tools_enabled 增量下发；
存量 general-agent 条目扩列全 NULL → 各字段回落 agent 值，渲染零漂移（A1⑥）。
visibility 解析与可见条目查询归口 app_publish_service（共享约定 44），本模块仅做映射。

stats/角标语义（R2-13③，迭代 2 补注，仅注释零行为变更）：
- stats/角标计数为「全局面计数」（publish_status × agent.status 双 published），
  **不含 visibility_json 维度**，即某用户不可见的条目仍计入计数；
  前端不得将角标理解为"我可见的数量"
"""
from __future__ import annotations

import json
import logging
from datetime import timedelta
from typing import Callable, Dict, List, Optional, Set

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.deps import CurrentUser
from app.models.agent import Agent
from app.models.catalog import (
    AppCategory,
    AppEntry,
    AppMenu,
    AppQuickAction,
    AppUserCategory,
)
from app.models.skill import AgentSkillBinding, Skill
from app.models.task import JobTask, TaskRun
from app.models.webapp import AgentWebAppBinding, WebApp
from app.schemas.catalog import (
    CatalogOut,
    CatalogUserOut,
    CategoryOut,
    EntryOut,
    EntrySkillRef,
    EntryWebappRef,
    MenuOut,
    MenuSectionOut,
    QuickActionOut,
    StatsOut,
)
from app.services.app_publish_service import list_visible_entries, parse_preset_prompts

logger = logging.getLogger(__name__)

__all__ = ["get_catalog", "resolve_badge", "BADGE_RESOLVERS"]


# ---------------------------------------------------------------------------
# BadgeResolver 注册表（迭代 6 / T02 协议升级：(db, tenant_id, user_id)，P1 R6-14）
# ---------------------------------------------------------------------------

def _count_agents(db: Session, tenant_id: int, user_id: int) -> Optional[int]:
    """count:agents：已发布上架条目计数（entry published 且 agent published）。

    口径说明：种子态与「agent 表 published 计数」等价；条目或智能体
    任一侧下线（publish_status/status → offline）计数即归 0，满足验收 4 语义。

    R2-13③：本计数为全局面计数（publish_status × agent.status 双 published），
    **不含 visibility_json 维度**——某用户不可见的条目仍计入；前端不得将角标
    理解为"我可见的数量"。user_id 为协议对齐位（本 resolver 不消费）。
    """
    stmt = (
        select(func.count(AppEntry.id))
        .join(
            Agent,
            (Agent.code == AppEntry.agent_code)
            & (Agent.tenant_id == AppEntry.tenant_id),
        )
        .where(AppEntry.tenant_id == tenant_id)
        .where(AppEntry.publish_status == "published")
        .where(Agent.status == "published")
    )
    return int(db.execute(stmt).scalar_one())


def _count_task_failed_recent(db: Session, tenant_id: int, user_id: int) -> Optional[int]:
    """count:task_failed_recent（迭代 6 / P1 R6-14）：本人 24h 失败+超时任务运行计数。

    归属经 job_task 回查 owner（task_run 无 FK，D6-16 悬挂行天然不计）；
    0 → None（前端隐藏角标，严禁回填假数字）。
    """
    cutoff = utcnow() - timedelta(hours=24)
    stmt = (
        select(func.count(TaskRun.id))
        .join(JobTask, JobTask.id == TaskRun.job_task_id)
        .where(TaskRun.tenant_id == tenant_id)
        .where(JobTask.owner_user_id == user_id)
        .where(TaskRun.status.in_(("error", "timeout")))
        .where(TaskRun.started_at >= cutoff)
    )
    count = int(db.execute(stmt).scalar_one())
    return count if count > 0 else None


def _count_kb_doc_failed_recent(db: Session, tenant_id: int, user_id: int) -> Optional[int]:
    """count:kb_doc_failed_recent（迭代 7 / P1 R7-14）：全部库当前 failed 文档计数。

    无时间窗口（附录 D 复核点①定稿：知识库 failed 文档是持续态，24h 窗口会让未处理的
    失败「自动消失」误导 admin；名称沿用 PRD 不变）；0 → None（前端隐藏角标）。
    user_id 为协议对齐位（本 resolver 不消费，管理面全局口径）。
    """
    from app.models.kb import KbDoc  # 局部导入：迭代 7 新表，避免模块头循环依赖

    stmt = (
        select(func.count(KbDoc.id))
        .where(KbDoc.tenant_id == tenant_id)
        .where(KbDoc.parse_status == "failed")
    )
    count = int(db.execute(stmt).scalar_one())
    return count if count > 0 else None


# badge_source → 解析函数注册表；新增角标统计在此注册（6.5 节扩展点）
BADGE_RESOLVERS: Dict[str, Callable[[Session, int, int], Optional[int]]] = {
    "count:agents": _count_agents,
    "count:task_failed_recent": _count_task_failed_recent,
    "count:kb_doc_failed_recent": _count_kb_doc_failed_recent,
}


def resolve_badge(
    source: Optional[str], db: Session, tenant_id: int, user_id: int
) -> Optional[int]:
    """解析菜单/统计的角标数值。

    - source 为空（菜单本身无角标配置）→ None
    - source 未注册（如 count:skills，本期无 skill 表）→ None（前端隐藏角标）
    - 已注册 → 返回计数值（可能为 0，如全部智能体下线；task_failed_recent 0 → None）
    """
    if not source:
        return None
    resolver = BADGE_RESOLVERS.get(source)
    if resolver is None:
        return None
    return resolver(db, tenant_id, user_id)


# ---------------------------------------------------------------------------
# 目录聚合
# ---------------------------------------------------------------------------

def _load_categories(db: Session, tenant_id: int) -> List[AppCategory]:
    """启用的业务分类，按 sort 升序（空分类也下发，渲染空态）。"""
    stmt = (
        select(AppCategory)
        .where(AppCategory.tenant_id == tenant_id)
        .where(AppCategory.enabled == True)  # noqa: E712  MSSQL BIT 列须用 = 1（IS 1 为非法 T-SQL）
        .order_by(AppCategory.sort, AppCategory.id)
    )
    return list(db.scalars(stmt).all())


def list_category_options(db: Session, tenant_id: int) -> List[dict]:
    """应用分类选项（apps 发布向导「上架分类」下拉；启用分类按 sort 升序，与目录同口径）。"""
    return [
        {"id": category.id, "code": category.code, "name": category.name}
        for category in _load_categories(db, tenant_id)
    ]


def _load_binding_maps(
    db: Session, agent_ids: List[int]
) -> "tuple[Dict[int, List[EntrySkillRef]], Dict[int, EntryWebappRef]]":
    """批量组查智能体绑定的技能（仅 enabled）与网页小程序（绑定序首个）。

    迭代 11：企业应用入口两条绑定呈现——skills 供对话框默认预填「@code+说明」，
    webapp 供欢迎态渲染看板缩略图；无绑定 = 空默认，存量条目零漂移。
    技能过滤 status='enabled'（对话侧 resolve_skill_set 同口径，禁用技能不可用不下发）。
    """
    skills_map: Dict[int, List[EntrySkillRef]] = {}
    webapp_map: Dict[int, EntryWebappRef] = {}
    if not agent_ids:
        return skills_map, webapp_map
    skill_rows = db.execute(
        select(AgentSkillBinding.agent_id, Skill.code, Skill.name, Skill.description)
        .join(Skill, Skill.id == AgentSkillBinding.skill_id)
        .where(AgentSkillBinding.agent_id.in_(agent_ids))
        .where(Skill.status == "enabled")
        .order_by(AgentSkillBinding.agent_id, AgentSkillBinding.skill_id)
    ).all()
    for agent_id, code, name, description in skill_rows:
        skills_map.setdefault(agent_id, []).append(
            EntrySkillRef(code=code, name=name, description=description)
        )
    webapp_rows = db.execute(
        select(AgentWebAppBinding.agent_id, WebApp.id, WebApp.title)
        .join(WebApp, WebApp.id == AgentWebAppBinding.webapp_id)
        .where(AgentWebAppBinding.agent_id.in_(agent_ids))
        .order_by(AgentWebAppBinding.agent_id, AgentWebAppBinding.id)
    ).all()
    for agent_id, webapp_id, title in webapp_rows:
        if agent_id not in webapp_map:
            webapp_map[agent_id] = EntryWebappRef(id=webapp_id, title=title)
    return skills_map, webapp_map


def _load_visible_entries(
    db: Session, tenant_id: int, user_roles: Set[str], user_permissions: Set[str]
) -> Dict[int, List[EntryOut]]:
    """已发布且 visibility 命中的条目，按 category_id 分组（组内按 sort 升序）。

    迭代 6（D6-13）覆盖语义服务端完成：name/welcome_prompt 取 entry 非 NULL 覆盖值
    否则回落 agent 定义；icon_svg 原值下发（NULL=前端回落分类图标）；
    preset_prompts 服务端解析（≤4 条，失败按 []）；tools_enabled 为纯对话应用闸口。
    过滤逻辑归口 app_publish_service.list_visible_entries（零口径分叉）；
    迭代 8（D8-9①）：user_permissions 传入 perm 模式判定（使用点可见性）。
    迭代 11：skills/webapp 绑定批量组查后随条目下发（见 _load_binding_maps）。
    """
    grouped: Dict[int, List[EntryOut]] = {}
    pairs = list(list_visible_entries(db, tenant_id, user_roles, user_permissions))
    skills_map, webapp_map = _load_binding_maps(db, [agent.id for _, agent in pairs])
    for entry, agent in pairs:
        grouped.setdefault(entry.category_id, []).append(
            EntryOut(
                entry_id=entry.id,
                agent_code=entry.agent_code,
                name=entry.display_name or agent.name,
                welcome_prompt=(
                    entry.welcome_prompt
                    if entry.welcome_prompt is not None
                    else agent.welcome_prompt
                ),
                sort=entry.sort,
                icon_svg=entry.icon_svg,
                preset_prompts=parse_preset_prompts(entry.preset_prompts_json),
                tools_enabled=bool(entry.tools_enabled),
                chat_input_enabled=bool(entry.chat_input_enabled),
                skills=skills_map.get(agent.id, []),
                webapp=webapp_map.get(agent.id),
            )
        )
    return grouped


def _menu_out(menu: AppMenu, db: Session, tenant_id: int, user_id: int) -> MenuOut:
    """菜单行 → 输出模型（badge 经 BadgeResolver 解析，未注册 → None）。"""
    return MenuOut(
        code=menu.code,
        name=menu.name,
        icon_svg=menu.icon_svg,
        route=menu.route,
        badge=resolve_badge(menu.badge_source, db, tenant_id, user_id),
    )


def _load_panels(
    db: Session, tenant_id: int, permissions: Set[str], user_id: int
) -> "tuple[List[MenuSectionOut], List[MenuOut]]":
    """菜单按权限过滤后拆分 dev（按 section 分组）/ sys（平铺）两个面板。

    过滤规则：permission_code IS NULL（公共菜单）或用户持有该权限点。
    dev 面板按 section 升序分组、组内按 sort 升序；sys 面板按 sort 升序平铺。
    """
    stmt = (
        select(AppMenu)
        .where(AppMenu.tenant_id == tenant_id)
        .where(AppMenu.enabled == True)  # noqa: E712  MSSQL BIT 列须用 = 1（IS 1 为非法 T-SQL）
        .order_by(AppMenu.sort, AppMenu.id)
    )
    dev_sections: Dict[int, List[MenuOut]] = {}
    sys_menus: List[MenuOut] = []
    for menu in db.scalars(stmt).all():
        if menu.permission_code is not None and menu.permission_code not in permissions:
            continue
        if menu.panel == "dev":
            dev_sections.setdefault(menu.section, []).append(
                _menu_out(menu, db, tenant_id, user_id)
            )
        elif menu.panel == "sys":
            sys_menus.append(_menu_out(menu, db, tenant_id, user_id))
    sections = [
        MenuSectionOut(section=section_no, menus=dev_sections[section_no])
        for section_no in sorted(dev_sections)
    ]
    return sections, sys_menus


def _load_quick_actions(db: Session, tenant_id: int) -> List[QuickActionOut]:
    """启用的快捷操作，action_json 解析为对象下发（本期唯一形态 fill_input）。"""
    stmt = (
        select(AppQuickAction)
        .where(AppQuickAction.tenant_id == tenant_id)
        .where(AppQuickAction.enabled == True)  # noqa: E712  MSSQL BIT 列须用 = 1（IS 1 为非法 T-SQL）
        .order_by(AppQuickAction.sort, AppQuickAction.id)
    )
    actions: List[QuickActionOut] = []
    for row in db.scalars(stmt).all():
        try:
            action = json.loads(row.action_json)
            if not isinstance(action, dict):
                raise ValueError("action_json 根节点须为对象")
        except (json.JSONDecodeError, ValueError, TypeError):
            logger.warning("action_json 解析失败，按空动作下发: code=%s", row.code)
            action = {}
        actions.append(
            QuickActionOut(code=row.code, name=row.name, icon_svg=row.icon_svg, action=action)
        )
    return actions


def get_catalog(db: Session, user: CurrentUser) -> CatalogOut:
    """按当前用户角色实时组装动态目录（契约 7.3 响应 data）。"""
    tenant_id = user.tenant_id
    user_roles = set(user.roles)

    # app_panel：分类（含空分类）+ 可见条目
    categories = _load_categories(db, tenant_id)

    # 039 用户分类授权（allow-list 口径）：授权行存在 → 只见名单内分类；
    # 无授权行=见全部分类（存量用户零漂移）；catalog:manage 持有者（admin）豁免不受限。
    granted_codes: Optional[Set[str]] = None
    if "catalog:manage" not in user.permissions:
        granted_codes = set(
            db.scalars(
                select(AppUserCategory.category_code)
                .where(AppUserCategory.tenant_id == tenant_id)
                .where(AppUserCategory.user_id == user.id)
            ).all()
        )
        if granted_codes:
            categories = [c for c in categories if c.code in granted_codes]

    # 042 组织限定：分类.group/company ∈ 用户.group/company（或分类未限定=NULL）；
    # 用户无组织（存量）→ 全通过零漂移；条目随分类自然过滤（空分类仍下发渲染空态）。
    user_group = getattr(user, "group_id", None)
    user_company = getattr(user, "company_id", None)
    if user_group is not None or user_company is not None:
        categories = [
            c for c in categories
            if (
                (c.group_id is None and c.company_id is None)
                or (user_company is not None and c.company_id == user_company)
                or (user_group is not None and c.group_id == user_group and c.company_id is None)
            )
        ]

    entries_by_category = _load_visible_entries(db, tenant_id, user_roles, set(user.permissions))
    category_outs = [
        CategoryOut(
            code=category.code,
            name=category.name,
            icon_svg=category.icon_svg,
            sort=category.sort,
            group_code=category.group_code,
            entries=entries_by_category.get(category.id, []),
        )
        for category in categories
    ]

    # dev / sys 面板（菜单权限过滤 + 分节；badge resolver 带 user_id，P1 R6-14）
    dev_sections, sys_menus = _load_panels(db, tenant_id, user.permissions, user.id)

    # 快捷操作
    quick_actions = _load_quick_actions(db, tenant_id)

    # 角标统计：agents 走已注册 resolver；skills 未注册 → None（6.5 节）
    stats = StatsOut(
        agents=resolve_badge("count:agents", db, tenant_id, user.id),
        skills=resolve_badge("count:skills", db, tenant_id, user.id),
    )

    # 用户卡片：角色徽标取首个角色显示名，头像取姓名首字
    user_out = CatalogUserOut(
        id=user.id,
        name=user.name,
        role_label=user.role_names[0] if user.role_names else "",
        avatar_text=user.name[0] if user.name else "",
        chat_input_enabled=bool(getattr(user, "chat_input_enabled", True)),
    )

    return CatalogOut(
        user=user_out,
        app_panel={"categories": category_outs},
        dev_panel={"sections": dev_sections},
        sys_panel={"menus": sys_menus},
        quick_actions=quick_actions,
        stats=stats,
    )
