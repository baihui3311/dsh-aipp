"""多语言服务（042）：sys_i18n 读写 + bundle 缓存 + 菜单/分类种子同步。

- bundle(locale)：{ns: {key: text}} 全量；进程内 TTL 缓存 60s（8100 单节点部署
  等效于 Redis 缓存；写路径显式失效），避免每请求全表扫
- ensure_menu_seed：把 app_menu / app_category 名称同步为 ns='menu' 种子
  （zh-CN 恒同步；en-US 仅静态映射表里的已知 code，未映射 code 不落英文行 →
  前端回落中文）；幂等，bundle 首次取空时自动触发（登录页免鉴权可用）
- 写操作（编辑/导入/种子）全部落审计 i18n.*
- 业务数据（智能体名/看板名等 DB 记录）一期不翻译（设计稿 §4 口径）
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.errors import BizCode, BizError
from app.models.catalog import AppCategory, AppMenu
from app.models.i18n import SysI18n
from app.services.audit_service import write_audit

SUPPORTED_LOCALES = ("zh-CN", "en-US")

# 已知菜单 code → 英文名（en-US 种子静态映射；未收录 code 只落中文行）
_MENU_EN: Dict[str, str] = {
    "menu-app": "Enterprise Apps", "menu-dev": "Developer", "menu-sys": "Administration",
    "dev-datasources": "Datasources", "dev-kb": "Knowledge Base", "dev-agents": "Agents",
    "dev-cron": "Scheduled Tasks",
    "dev-tasks": "Task Run Records", "dev-skills": "Skills", "dev-commands": "Commands",
    "dev-workitems": "Work Items & Admission",
    "dev-mcp": "MCP Servers", "dev-apikeys": "API Keys", "dev-plugins": "Plugins",
    "dev-experts": "Expert Center", "dev-apis": "API Management", "dev-sessions": "Sessions",
    "dev-api-records": "API Data Records", "dev-bizalerts": "Business Alerts",
    "dev-dataapi": "Data APIs", "dev-mcpconn": "MCP Connections",
    "dev-sync-users": "User Sync", "dev-sync-dataperm": "Data Permission Sync",
    "dev-scheme-users": "User Sync Schemes", "dev-scheme-dataperm": "Data Permission Schemes",
    "sys-users": "Users", "sys-roles": "Roles", "sys-orgs": "Organization",
    "sys-security": "Security Policy", "sys-config": "System Settings",
    "sys-stats": "Usage Stats", "sys-audit": "Audit Logs", "sys-status": "System Status",
    "sys-purge": "Data Cleanup", "sys-catalog": "App Categories", "sys-i18n": "Language Management",
    "sys-agentsessions": "Admin Sessions", "sys-monitor": "Monitoring",
}
_CATEGORY_EN: Dict[str, str] = {
    "ai-brain": "AI Brain",
}

# ---------------------------------------------------------------------------
# 静态界面文案预置（042 追加：登录界面/使用界面框架/通用字段——随种子自动落库，
# 均带 zh-CN + en-US 双行，source=seed，多语言管理页可改（改后 source=manual 不被覆盖）
# ---------------------------------------------------------------------------
SEED_TEXTS: Dict[str, Dict[str, tuple[str, str]]] = {
    "login": {
        "title": ("登录", "Sign In"),
        "brand_sub": ("AI智能驱动 AI数字员工", "AI-Powered Digital Workforce"),
        "field_account": ("账号", "Username"),
        "field_password": ("密码", "Password"),
        "placeholder_account": ("请输入账号", "Enter your username"),
        "placeholder_password": ("请输入密码", "Enter your password"),
        "submit": ("登 录", "Sign In"),
        "submitting": ("登录中…", "Signing in…"),
        "toast_success": ("登录成功，欢迎回来", "Welcome back"),
        "err_bad_credentials": ("用户名或密码错误", "Incorrect username or password"),
        "err_bad_credentials_remain": ("剩余尝试次数", "Attempts remaining"),
        "err_bad_credentials_lock_hint": ("次，连续失败将锁定 10 分钟", "attempts left; the account locks for 10 minutes after repeated failures"),
        "err_locked": ("账号已锁定", "Account locked"),
        "err_locked_retry_minutes": ("分钟后再试", "Try again in minutes"),
        "err_locked_retry_seconds": ("剩余秒数", "seconds remaining"),
        "err_locked_retry_later": ("请稍后再试", "Please try again later"),
        "err_rate_limited": ("操作过于频繁", "Too many attempts"),
        "err_rate_limited_detail": ("登录限流：每分钟最多 5 次，请稍后再试", "Rate limited: at most 5 attempts per minute, please retry later"),
        "err_disabled": ("账号已停用", "Account disabled"),
        "err_disabled_detail": ("请联系管理员处理", "Please contact your administrator"),
        "err_pending": ("账号待管理员审核", "Account pending approval"),
        "err_pending_detail": ("注册账号须经管理员审核通过后才能登录", "Your registration must be approved by an administrator before you can sign in"),
        "register_link": ("新用户注册", "Sign Up"),
        "register_title": ("注册新账号", "Create Account"),
        "field_name": ("姓名", "Name"),
        "field_confirm_password": ("确认密码", "Confirm Password"),
        "register_submit": ("注 册", "Sign Up"),
        "register_submitting": ("注册中…", "Submitting…"),
        "register_success": ("注册成功，请等待管理员审核通过后再登录", "Registered. Please wait for administrator approval before signing in"),
        "register_to_login": ("返回登录", "Back to Sign In"),
        "err_pwd_mismatch": ("两次输入的密码不一致", "Passwords do not match"),
        "err_default": ("登录失败，请稍后重试", "Sign-in failed, please retry later"),
        # 第 6 期登录页单卡化（设计稿 P01，仅 ChatGPT 版式取用这四条）
        "headline": ("企业数据智能体工作台", "Enterprise Data Agent Workbench"),
        "tagline": ("登录后可访问企业应用、智能体与知识库", "Sign in to reach enterprise apps, agents and knowledge bases"),
        "register_desc": ("提交后由管理员审核，通过即可登录", "An administrator reviews each request before it can sign in"),
        "register_ask": ("还没有账号？", "No account yet?"),
        "foot_note": ("受控执行 · 全程留痕 · 行级数据权限", "Controlled execution · Full audit trail · Row-level data permissions"),
        # 登录页左文右卡两栏（20261016 方案 B）：左栏标语，两套皮肤共用，登录卡本体不变
        "slogan_left": ("多源数据自动汇聚", "Multi-source data, unified automatically"),
        "slogan_right": ("让企业管理有数、有制、有报表", "Management backed by data, rules and reports."),
    },
    "main": {
        "mode_app": ("企业应用", "Enterprise Apps"),
        "mode_dev": ("开发", "Developer"),
        "mode_app_desc": ("授权可用的业务应用与智能体", "Authorized business apps and agents"),
        "mode_dev_desc": ("构建、资源、观测与同步配置", "Build, resources, observability and sync"),
        "mode_switch": ("切换工作区", "Switch workspace"),
        "mode_switch_hint": ("↑↓ 选择 · Enter 确认 · Esc 关闭", "↑↓ navigate · Enter select · Esc close"),
        "search_hint": ("搜索…", "Search…"),
        # 第 10 期（设计稿 P02）：ChatGPT 版式侧栏三段式的第一段
        "btn_new_chat": ("新的任务", "New task"),
        "welcome_title": ("AI智能驱动 AI数字员工", "AI-Powered Digital Workforce"),
        "welcome_sub": ("让智能体成为你的数字生产力", "Let agents become your digital productivity"),
        "status_connected": ("服务已连接", "Service connected"),
        "status_disconnected": ("服务连接异常", "Service unavailable"),
        "new_chat": ("新建对话", "New Chat"),
        "recent_tasks": ("最近任务", "Recent Tasks"),
    },
    "common": {
        "confirm": ("确认", "Confirm"),
        "cancel": ("取消", "Cancel"),
        "save": ("保存", "Save"),
        "saving": ("保存中…", "Saving…"),
        "search": ("搜索", "Search"),
        "retry": ("重试", "Retry"),
        "loading": ("加载中…", "Loading…"),
        "close": ("关闭", "Close"),
        "edit": ("编辑", "Edit"),
        "delete": ("删除", "Delete"),
        "actions": ("操作", "Actions"),
        "all": ("全部", "All"),
        "enable": ("启用", "Enable"),
        "disable": ("停用", "Disable"),
        "status_active": ("启用", "Active"),
        "status_disabled": ("停用", "Disabled"),
        "status_pending": ("待审核", "Pending"),
    },
    "fields": {
        "username": ("用户名", "Username"),
        "account": ("账号", "Account"),
        "name": ("姓名", "Name"),
        "password": ("密码", "Password"),
        "status": ("状态", "Status"),
        "role": ("角色", "Role"),
        "roles": ("角色", "Roles"),
        "department": ("部门", "Department"),
        "group": ("集团", "Group"),
        "company": ("公司", "Company"),
        "sort": ("排序", "Sort"),
        "created_at": ("创建时间", "Created At"),
        "last_login": ("最后登录", "Last Login"),
        "description": ("描述", "Description"),
        "code": ("编码", "Code"),
        "remark": ("备注", "Remark"),
    },
}

_BUNDLE_TTL = 60.0
_cache: Dict[str, tuple[float, Dict[str, Dict[str, str]]]] = {}


def _invalidate_cache() -> None:
    _cache.clear()


def invalidate_cache() -> None:
    """写路径显式失效（编辑/导入/种子同步后调用）。"""
    _invalidate_cache()


def _norm_locale(locale: str) -> str:
    if locale not in SUPPORTED_LOCALES:
        raise BizError(BizCode.PARAM_INVALID, f"不支持的语言：{locale}（可选 {'/'.join(SUPPORTED_LOCALES)}）", 400)
    return locale


def bundle(db: Session, tenant_id: int, locale: str) -> Dict[str, Dict[str, str]]:
    """全量翻译包 {ns: {key: text}}（进程内 TTL 缓存；ns='menu' 空时自动种子同步）。"""
    locale = _norm_locale(locale)
    hit = _cache.get(f"{tenant_id}:{locale}")
    if hit and time.monotonic() - hit[0] < _BUNDLE_TTL:
        return hit[1]

    # 菜单/分类名称种子同步（幂等；首次访问或新增菜单后自动补齐中文行）
    ensure_menu_seed(db, tenant_id)

    rows = db.execute(
        select(SysI18n.ns, SysI18n.i18n_key, SysI18n.text).where(
            SysI18n.tenant_id == tenant_id, SysI18n.locale == locale
        )
    ).all()
    out: Dict[str, Dict[str, str]] = {}
    for ns, key, text in rows:
        out.setdefault(ns, {})[key] = text
    _cache[f"{tenant_id}:{locale}"] = (time.monotonic(), out)
    return out


def ensure_menu_seed(db: Session, tenant_id: int) -> int:
    """把 app_menu/app_category 名称同步为 ns='menu' 条目（zh-CN 恒 upsert；en-US 按映射）。

    幂等：按 (ns,key,locale) 查缺失才插入；source=seed，人工编辑过（manual）不覆盖。
    返回本次新增行数。
    """
    items: List[tuple[str, str]] = []
    menus = db.scalars(
        select(AppMenu).where(AppMenu.tenant_id == tenant_id, AppMenu.enabled == True)  # noqa: E712
    ).all()
    for m in menus:
        items.append((str(m.code), str(m.name)))
    cats = db.scalars(
        select(AppCategory).where(AppCategory.tenant_id == tenant_id)
    ).all()
    for c in cats:
        items.append((f"cat:{c.code}", str(c.name)))
    items.append(("ai-brain", "AI大脑"))

    existing = {
        (r[0], r[1], r[2])
        for r in db.execute(
            select(SysI18n.ns, SysI18n.i18n_key, SysI18n.locale).where(
                SysI18n.tenant_id == tenant_id, SysI18n.ns == "menu"
            )
        ).all()
    }
    added = 0
    for key, zh in items:
        if ("menu", key, "zh-CN") not in existing:
            db.add(SysI18n(tenant_id=tenant_id, ns="menu", i18n_key=key, locale="zh-CN", text=zh, source="seed"))
            added += 1
        en = _MENU_EN.get(key) or (_CATEGORY_EN.get(key.split(":", 1)[1]) if key.startswith("cat:") else None)
        if en and ("menu", key, "en-US") not in existing:
            db.add(SysI18n(tenant_id=tenant_id, ns="menu", i18n_key=key, locale="en-US", text=en, source="seed"))
            added += 1
    added += _seed_static_texts(db, tenant_id)
    if added:
        try:
            db.commit()
        except Exception:  # noqa: BLE001
            # 并发竞态（页面并发拉 bundle 触发两次种子同步）：另一请求已插入同键，
            # 唯一索引 UQ_i18n_key 拒绝——回滚忽略即可，下方 bundle 查询以库内为准
            db.rollback()
        _invalidate_cache()
    return added


def _seed_static_texts(db: Session, tenant_id: int) -> int:
    """预置界面文案种子（login/main/common/fields 四命名空间，中英双行）。"""
    # 静态命名空间整体只查一次存在性（菜单 ns 走上面的增量口径，这里条目固定量大）
    existing = {
        (r[0], r[1], r[2])
        for r in db.execute(
            select(SysI18n.ns, SysI18n.i18n_key, SysI18n.locale).where(
                SysI18n.tenant_id == tenant_id,
                SysI18n.ns.in_(list(SEED_TEXTS.keys())),
            )
        ).all()
    }
    added = 0
    for ns, entries in SEED_TEXTS.items():
        for key, (zh, en) in entries.items():
            if (ns, key, "zh-CN") not in existing:
                db.add(SysI18n(tenant_id=tenant_id, ns=ns, i18n_key=key, locale="zh-CN", text=zh, source="seed"))
                added += 1
            if (ns, key, "en-US") not in existing:
                db.add(SysI18n(tenant_id=tenant_id, ns=ns, i18n_key=key, locale="en-US", text=en, source="seed"))
                added += 1
    return added


def list_entries(
    db: Session,
    tenant_id: int,
    *,
    ns: Optional[str] = None,
    q: Optional[str] = None,
    missing_locale: Optional[str] = None,
    page: int = 1,
    size: int = 50,
) -> Dict[str, Any]:
    """条目列表（按 ns+key 聚合中/英两列展示；missing_locale 过滤缺译行）。"""
    base = select(SysI18n).where(SysI18n.tenant_id == tenant_id)
    if ns:
        base = base.where(SysI18n.ns == ns)
    if q:
        like = f"%{q}%"
        base = base.where(SysI18n.i18n_key.like(like) | SysI18n.text.like(like))
    rows = db.scalars(base.order_by(SysI18n.ns, SysI18n.i18n_key, SysI18n.locale)).all()

    agg: Dict[tuple[str, str], Dict[str, Any]] = {}
    for r in rows:
        cell = agg.setdefault((r.ns, r.i18n_key), {"ns": r.ns, "key": r.i18n_key, "texts": {}, "source": r.source, "updated_at": None})
        cell["texts"][r.locale] = r.text
        cell["source"] = r.source if r.source == "manual" else cell["source"]
    items = list(agg.values())
    if missing_locale in SUPPORTED_LOCALES:
        items = [it for it in items if missing_locale not in it["texts"]]
    total = len(items)
    items.sort(key=lambda x: (x["ns"], x["key"]))
    start = (max(page, 1) - 1) * size
    return {"items": items[start : start + size], "total": total, "page": page, "size": size}


def upsert_entry(
    db: Session, tenant_id: int, *, ns: str, key: str, locale: str, text: str,
    operator: str, ip: str,
) -> Dict[str, Any]:
    """单条 upsert（source 置 manual）。审计 i18n.update。"""
    locale = _norm_locale(locale)
    ns = (ns or "").strip()
    key = (key or "").strip()
    text = (text or "").strip()
    if not ns or not key or not text:
        raise BizError(BizCode.PARAM_INVALID, "ns/key/text 均不能为空", 400)
    if len(ns) > 50 or len(key) > 200 or len(text) > 500:
        raise BizError(BizCode.PARAM_INVALID, "ns≤50 / key≤200 / text≤500 字", 400)
    row = db.scalar(
        select(SysI18n).where(
            SysI18n.tenant_id == tenant_id, SysI18n.ns == ns,
            SysI18n.i18n_key == key, SysI18n.locale == locale,
        )
    )
    if row is None:
        row = SysI18n(tenant_id=tenant_id, ns=ns, i18n_key=key, locale=locale, text=text, source="manual")
        db.add(row)
    else:
        row.text = text
        row.source = "manual"
    row.updated_at = utcnow()
    write_audit(
        db, action="i18n.update", user_id=None, target=f"i18n:{ns}:{key}:{locale}",
        detail={"text": text, "operator": operator}, ip=ip,
    )
    db.commit()
    _invalidate_cache()
    return {"ns": ns, "key": key, "locale": locale, "text": text, "source": row.source}


def list_namespaces(db: Session, tenant_id: int) -> List[Dict[str, Any]]:
    """命名空间清单（含条目数）。"""
    rows = db.execute(
        select(SysI18n.ns, func.count())
        .where(SysI18n.tenant_id == tenant_id)
        .group_by(SysI18n.ns)
    ).all()
    return [{"ns": ns, "count": int(cnt)} for ns, cnt in rows]
