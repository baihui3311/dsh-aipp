"""MCP 连接服务（043，设计稿 20261002 §5）。

口径：
- 身份锚点：owner_user_id——工具可见性与行级范围全按归属用户实时计算，
  连接本身不持有任何权限（撤权即时生效）；
- 生效集 = scope_json ∩ 归属用户实时可见集（effective_scope 单点求交；
  进程内 TTL 缓存 + 变更/撤权路径失效钩子）；
- 交集为空不放全量（fail-closed，D10-14 铁律同源）；
- Key 红线：明文仅签发/轮换那一次返回；库内仅哈希+前缀；scope 收缩到
  datasource:read ∩ 归属用户实时权限（MCP 工具闸不依赖 Key scope，见 mcp_server）。
"""
from __future__ import annotations

import json
import logging
import secrets
import threading
import time
from datetime import timedelta
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import utcnow
from app.core.errors import BizCode, BizError
from app.models.apikey import ApiKey
from app.models.datasource import Datasource, DatasourceView
from app.models.mcp_conn import McpConnection
from app.models.rbac import SysUser
from app.models.template import SqlTemplate
from app.schemas.common import iso_z
from app.services import sys_config_service
from app.services.apikey_service import _hash_key, KEY_PREFIX
from app.services.audit_service import write_audit
from app.services.datasource_service import granted_ds_ids

logger = logging.getLogger(__name__)

DEFAULT_EXPIRE_DAYS = 90


# ---------------------------------------------------------------------------
# 作用域求交（fail-closed 单点）
# ---------------------------------------------------------------------------

_scope_cache: Dict[Tuple[int, int], Tuple[float, Dict[str, Any]]] = {}
_scope_cache_lock = threading.Lock()
_SCOPE_TTL_SECONDS = 30


def invalidate_scope_cache(conn_id: Optional[int] = None, owner_user_id: Optional[int] = None) -> None:
    """变更/撤权路径失效钩子（TTL 兜底 + 主动失效双保险）。"""
    with _scope_cache_lock:
        if conn_id is None and owner_user_id is None:
            _scope_cache.clear()
            return
        for key in [k for k in _scope_cache if (k[0] == conn_id or k[1] == owner_user_id)]:
            _scope_cache.pop(key, None)


def _parse_scope(scope_json: str) -> Dict[str, Any]:
    try:
        parsed = json.loads(scope_json)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _owner_identity(db: Session, owner_id: int):
    """归属用户实时身份（build_current_user 共享装配：实时 JOIN 无缓存，撤点即时）。"""
    from app.services.user_service import build_current_user

    user = db.get(SysUser, int(owner_id))
    if user is None:
        return None
    return build_current_user(db, user, jti="mcpconn")


def _visible_views(db: Session, owner_id: int) -> List[Dict[str, Any]]:
    """归属用户实时可见视图（granted_ds_ids 豁免=全量；否则按授权数据源取 active 视图）。"""
    current = _owner_identity(db, owner_id)
    if current is None:
        return []
    granted = granted_ds_ids(db, current)
    q = (
        db.query(DatasourceView, Datasource)
        .join(Datasource, Datasource.id == DatasourceView.datasource_id)
        .filter(DatasourceView.status == "active", Datasource.tenant_id == 1)
    )
    if granted is not None:
        if not granted:
            return []
        q = q.filter(DatasourceView.datasource_id.in_(granted))
    rows = q.order_by(DatasourceView.id).all()
    return [
        {
            "view_id": int(v.id),
            "view_name": v.view_name,
            "display_name": v.display_name,
            "description": v.description,
            "datasource_id": int(v.datasource_id),
            "datasource_code": d.code,
            "datasource_name": d.name,
        }
        for v, d in rows
    ]


def _visible_templates(db: Session, owner_id: int) -> List[Dict[str, Any]]:
    current = _owner_identity(db, owner_id)
    if current is None:
        return []
    granted = granted_ds_ids(db, current)
    q = (
        db.query(SqlTemplate, Datasource)
        .join(Datasource, Datasource.id == SqlTemplate.datasource_id)
        .filter(SqlTemplate.status == "active", Datasource.tenant_id == 1)
    )
    if granted is not None:
        if not granted:
            return []
        q = q.filter(SqlTemplate.datasource_id.in_(granted))
    rows = q.order_by(SqlTemplate.id).all()
    return [
        {"template_id": int(t.id), "template_code": t.code, "name": t.name,
         "datasource_id": int(t.datasource_id), "datasource_code": d.code}
        for t, d in rows
    ]


def effective_scope(db: Session, conn: McpConnection) -> Dict[str, Any]:
    """scope ∩ 归属用户实时可见集（TTL 缓存；空交集返回空结构，调用方空工具集处理）。"""
    # 权限锚点=连接创建者（created_by，通常为 admin 圈定作用域）：业务用户 owner
    # 无数据源权限（可见集为空），若按 owner 求交则代开的连接恒空工具集——
    # 「业务用户只能经 admin 开的连接读数」的口径下，生效集必须跟随创建者实时权限。
    authority_id = int(conn.created_by) if conn.created_by else int(conn.owner_user_id)
    key = (int(conn.id), authority_id)
    now = time.monotonic()
    with _scope_cache_lock:
        cached = _scope_cache.get(key)
        if cached and now - cached[0] < _SCOPE_TTL_SECONDS:
            return cached[1]
    scope = _parse_scope(conn.scope_json)
    views = _visible_views(db, authority_id)
    templates = _visible_templates(db, authority_id)
    ds_ids = {int(x) for x in (scope.get("datasource_ids") or [])}
    view_ids = {int(x) for x in (scope.get("view_ids") or [])}
    tpl_codes = {str(x) for x in (scope.get("template_codes") or [])}

    # fail-closed 白名单语义：某维度未圈定（空列表）= 该维度一律不授予，
    # 绝不放大到创建者可见集全集（否则 admin 建的连接会把 admin 全部视图/模板
    # 泄给业务用户 owner）。view_ids 优先，缺省按 datasource_ids 圈定。
    if view_ids:
        kept_views = [v for v in views if v["view_id"] in view_ids]
    elif ds_ids:
        kept_views = [v for v in views if v["datasource_id"] in ds_ids]
    else:
        kept_views = []
    kept_templates = [t for t in templates if t["template_code"] in tpl_codes]

    effective = {
        "views": kept_views,
        "templates": kept_templates,
        "allow_table_direct": bool(scope.get("allow_table_direct")) and bool(conn.allow_table_direct),
    }
    with _scope_cache_lock:
        _scope_cache[key] = (now, effective)
    return effective


# ---------------------------------------------------------------------------
# 出参 / 配置片段
# ---------------------------------------------------------------------------


def conn_endpoint(conn: McpConnection) -> str:
    return f"/api/v1/mcp/srv/{conn.code}"


def conn_out(db: Session, conn: McpConnection) -> Dict[str, Any]:
    owner = db.get(SysUser, conn.owner_user_id)
    eff = effective_scope(db, conn)
    return {
        "id": conn.id,
        "code": conn.code,
        "name": conn.name,
        "owner_user_id": conn.owner_user_id,
        "owner_name": owner.name if owner else None,
        "scope": _parse_scope(conn.scope_json),
        "effective_view_count": len(eff["views"]),
        "effective_template_count": len(eff["templates"]),
        "max_rows": conn.max_rows,
        "allow_table_direct": conn.allow_table_direct,
        "status": conn.status,
        "expire_at": iso_z(conn.expire_at),
        "created_source": conn.created_source,
        "call_count": int(conn.call_count),
        "last_used_at": iso_z(conn.last_used_at),
        "note": conn.note,
        "has_key": conn.apikey_id is not None,
        "endpoint": conn_endpoint(conn),
        "updated_at": iso_z(conn.updated_at),
    }


def config_snippet(conn: McpConnection, base_url: str, client: str = "qoder") -> Dict[str, Any]:
    """配置片段（不含明文 Key；Key 用 <你的密钥> 占位）。"""
    url = f"{base_url.rstrip('/')}{conn_endpoint(conn)}"
    key_ph = "<你的 API Key（签发时唯一一次可见）>"
    if client == "claude":
        payload: Dict[str, Any] = {
            "mcpServers": {
                f"m10-{conn.code}": {"type": "http", "url": url,
                                     "headers": {"X-API-Key": key_ph}}
            }
        }
    elif client == "cursor":
        payload = {"mcpServers": {f"m10-{conn.code}": {"url": url, "headers": {"X-API-Key": key_ph}}}}
    elif client in ("codebuddy", "codebuddy-cn"):
        payload = {"mcpServers": {f"m10-{conn.code}": {"transport": "http", "url": url,
                                                       "headers": {"X-API-Key": key_ph}}}}
    else:  # qoder / 默认
        payload = {"mcpServers": {f"m10-{conn.code}": {"url": url, "headers": {"X-API-Key": key_ph}}}}
    return {"client": client, "endpoint": url, "config": payload}


# ---------------------------------------------------------------------------
# Key 签发 / 轮换 / 吊销
# ---------------------------------------------------------------------------


def _issue_conn_key(db: Session, conn: McpConnection, owner: SysUser, ip: str) -> str:
    """连接密钥签发（scope 收缩到最小集；明文仅本次返回）。

    scope=[datasource:read]（归属用户持有时）否则 [agent:chat]——MCP 工具闸
    不依赖 Key scope（工具按 owner 实时身份 ∩ 连接作用域计算），Key scope 仅作
    纵深收缩，防止密钥携带用户其余权限点直打平台其它端点。
    """
    current = _owner_identity(db, owner.id)
    perms = current.permissions if current is not None else set()
    scope = sorted(perms & {"datasource:read", "agent:chat"}) or ["agent:chat"]
    plaintext = KEY_PREFIX + secrets.token_urlsafe(32)
    row = ApiKey(
        tenant_id=1,
        # api_key.name 有 (tenant_id, name) 唯一约束：轮换/重签时旧行（revoked）
        # 仍占名，必须带随机后缀（按 mcp-conn:{code} 前缀仍可检索归属）
        name=f"mcp-conn:{conn.code}:{secrets.token_hex(3)}",
        key_prefix=plaintext[:12],
        key_hash=_hash_key(plaintext),
        scope_json=json.dumps(scope, ensure_ascii=False),
        expire_at=conn.expire_at,
        status="active",
        created_by=owner.id,
    )
    db.add(row)
    db.flush()
    conn.apikey_id = int(row.id)
    write_audit(
        db, action="mcpconn.key.issue", user_id=owner.id,
        target=f"mcpconn:{conn.code}",
        detail={"apikey_id": row.id, "key_prefix": row.key_prefix, "scope": scope}, ip=ip,
    )
    return plaintext


def _revoke_conn_key(db: Session, conn: McpConnection, ip: str) -> None:
    if conn.apikey_id is None:
        return
    row = db.get(ApiKey, int(conn.apikey_id))
    if row is not None and row.status != "revoked":
        row.status = "revoked"
        row.revoked_at = utcnow()
        write_audit(db, action="mcpconn.key.revoke", target=f"apikey:{row.id}", ip=ip)


# ---------------------------------------------------------------------------
# CRUD / 代开 / 自助 / 对话生成（同一底层）
# ---------------------------------------------------------------------------


def _clip_scope_to_owner(db: Session, operator_id: int, scope: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """越界项按【操作者】可见集剔除并点名（圈定权在创建/编辑动作的执行人——admin
    代开时按 admin 可见集圈定，而非 owner；owner 只是连接归属与自助管理身份）。"""
    visible_view_ids = {v["view_id"] for v in _visible_views(db, operator_id)}
    visible_ds_ids = {v["datasource_id"] for v in _visible_views(db, operator_id)}
    visible_tpl_codes = {t["template_code"] for t in _visible_templates(db, operator_id)}
    removed: List[str] = []

    ds_ids = [int(x) for x in (scope.get("datasource_ids") or []) if int(x) in visible_ds_ids]
    removed += [str(x) for x in (scope.get("datasource_ids") or []) if int(x) not in visible_ds_ids]
    view_ids = [int(x) for x in (scope.get("view_ids") or []) if int(x) in visible_view_ids]
    removed += [str(x) for x in (scope.get("view_ids") or []) if int(x) not in visible_view_ids]
    tpl_codes = [str(x) for x in (scope.get("template_codes") or []) if x in visible_tpl_codes]
    removed += [str(x) for x in (scope.get("template_codes") or []) if x not in visible_tpl_codes]
    clipped = {
        "datasource_ids": sorted(set(ds_ids)),
        "view_ids": sorted(set(view_ids)),
        "template_codes": sorted(set(tpl_codes)),
        "allow_table_direct": bool(scope.get("allow_table_direct")),
    }
    return clipped, removed


def _get_or_404(db: Session, conn_id: int) -> McpConnection:
    row = db.get(McpConnection, int(conn_id))
    if row is None or row.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, f"MCP 连接 id={conn_id} 不存在", 404)
    return row


def _get_by_code(db: Session, code: str) -> Optional[McpConnection]:
    return db.query(McpConnection).filter(McpConnection.tenant_id == 1, McpConnection.code == code).first()


def _expire_check(conn: McpConnection) -> None:
    if conn.status == "active" and conn.expire_at is not None and conn.expire_at < utcnow():
        conn.status = "expired"


def create_conn(
    db: Session,
    *,
    name: str,
    code: str,
    owner_user_id: int,
    scope: Dict[str, Any],
    operator,
    ip: str,
    max_rows: int = 100,
    allow_table_direct: bool = False,
    expire_days: Optional[int] = None,
    created_source: str = "manual",
    note: Optional[str] = None,
) -> Tuple[Dict[str, Any], Optional[str], List[str]]:
    """创建连接并签发 Key。返回 (out, 明文 Key 一次性, 被剔除的越界作用域项)。"""
    owner = db.get(SysUser, int(owner_user_id))
    if owner is None or owner.status != "active":
        raise BizError(BizCode.PARAM_INVALID, f"归属用户 id={owner_user_id} 不存在或已停用", 400)
    if _get_by_code(db, code) is not None:
        raise BizError(BizCode.UNIQUE_CONFLICT, f"MCP 连接 code={code} 已存在", 409)

    clipped, removed = _clip_scope_to_owner(db, operator.id, scope)
    days = int(expire_days or sys_config_service.get_config("mcpconn.default_expire_days", DEFAULT_EXPIRE_DAYS, db) or DEFAULT_EXPIRE_DAYS)
    row = McpConnection(
        tenant_id=1,
        code=code,
        name=name.strip(),
        owner_user_id=owner.id,
        scope_json=json.dumps(clipped, ensure_ascii=False),
        max_rows=int(max_rows),
        allow_table_direct=bool(allow_table_direct),
        status="active",
        expire_at=utcnow() + timedelta(days=days),
        created_source=created_source,
        note=(note or "").strip() or None,
        created_by=operator.id,
    )
    db.add(row)
    db.flush()
    plaintext = _issue_conn_key(db, row, owner, ip)
    write_audit(
        db, action="mcpconn.create", user_id=operator.id,
        target=f"mcpconn:{row.code}",
        detail={"owner": owner.username, "created_source": created_source,
                "removed_scope": removed[:10]},
        ip=ip,
    )
    db.commit()
    invalidate_scope_cache(conn_id=row.id)
    return conn_out(db, row), plaintext, removed


def create_self_conn(db: Session, user, ip: str, name: Optional[str] = None,
                     code: Optional[str] = None, expire_days: Optional[int] = None) -> Tuple[Dict[str, Any], str]:
    """自助建连：owner 强制=self，scope=本人全部可见集（服务端计算，不接受指定）。"""
    if not bool(sys_config_service.get_config("mcpconn.self_service_enabled", True, db)):
        raise BizError(BizCode.PERMISSION_DENIED, "自助开连接已由管理员停用，请联系管理员代开", 403)
    conn_code = code or f"me-{user.username.lower()}-{secrets.token_hex(3)}"
    views = _visible_views(db, user.id)
    templates = _visible_templates(db, user.id)
    scope = {
        "view_ids": [v["view_id"] for v in views],
        "template_codes": [t["template_code"] for t in templates],
        "datasource_ids": sorted({v["datasource_id"] for v in views}),
        "allow_table_direct": False,
    }
    out, plaintext, _removed = create_conn(
        db,
        name=(name or f"{user.name or user.username} 的数据连接")[:64],
        code=conn_code,
        owner_user_id=user.id,
        scope=scope,
        operator=user,
        ip=ip,
        expire_days=expire_days,
        created_source="self",
        note="自助创建（本人可见集全量）",
    )
    return out, plaintext


def create_from_tool(
    db: Session, user, ip: str, *,
    name: str, code: str,
    view_ids: Optional[List[int]] = None,
    template_codes: Optional[List[str]] = None,
    datasource_ids: Optional[List[int]] = None,
    owner_username: Optional[str] = None,
    max_rows: int = 100,
    expire_days: Optional[int] = None,
    note: Optional[str] = None,
) -> Dict[str, Any]:
    """save_mcp_connection 工具执行侧。owner 默认=当前用户；持 mcpconn:manage 可指名代开。"""
    owner = user
    if owner_username and owner_username.strip():
        target = db.query(SysUser).filter(SysUser.username == owner_username.strip()).first()
        if target is None:
            raise BizError(BizCode.PARAM_INVALID, f"归属用户 {owner_username} 不存在", 400)
        if "mcpconn:manage" not in (user.permissions or set()):
            raise BizError(
                BizCode.PERMISSION_DENIED,
                "为他人生成 MCP 连接需要 mcpconn:manage 权限，已回退为为你本人生成",
                403,
            )
        owner = target
    scope = {
        "datasource_ids": [int(x) for x in (datasource_ids or [])],
        "view_ids": [int(x) for x in (view_ids or [])],
        "template_codes": [str(x) for x in (template_codes or [])],
        "allow_table_direct": False,
    }
    out, plaintext, removed = create_conn(
        db, name=name, code=code, owner_user_id=owner.id, scope=scope,
        operator=user, ip=ip, max_rows=max_rows, expire_days=expire_days,
        created_source="chat", note=note,
    )
    eff = effective_scope(db, _get_or_404(db, out["id"]))
    return {
        **out,
        "api_key_once": plaintext,
        "removed_scope": removed,
        "effective_view_count": len(eff["views"]),
        "effective_template_count": len(eff["templates"]),
    }


def update_conn(db: Session, conn_id: int, *, name: Optional[str], scope: Optional[Dict[str, Any]],
                max_rows: Optional[int], expire_days: Optional[int], note: Optional[str],
                user, ip: str) -> Dict[str, Any]:
    row = _get_or_404(db, conn_id)
    if name is not None:
        row.name = name.strip()
    if scope is not None:
        clipped, removed = _clip_scope_to_owner(db, user.id, scope)
        row.scope_json = json.dumps(clipped, ensure_ascii=False)
        if removed:
            logger.info("MCP 连接 %s 作用域更新剔除越界项：%s", row.code, removed[:10])
    if max_rows is not None:
        row.max_rows = int(max_rows)
    if expire_days is not None:
        row.expire_at = utcnow() + timedelta(days=int(expire_days))
        if row.status == "expired":
            row.status = "active"
    if note is not None:
        row.note = note.strip() or None
    row.updated_at = utcnow()
    write_audit(db, action="mcpconn.update", user_id=user.id, target=f"mcpconn:{row.code}", ip=ip)
    db.commit()
    invalidate_scope_cache(conn_id=row.id)
    return conn_out(db, row)


def set_status(db: Session, conn_id: int, active: bool, user, ip: str) -> Dict[str, Any]:
    row = _get_or_404(db, conn_id)
    _expire_check_row(row)
    row.status = "active" if active else "disabled"
    row.updated_at = utcnow()
    write_audit(
        db, action="mcpconn.enable" if active else "mcpconn.disable",
        user_id=user.id, target=f"mcpconn:{row.code}", ip=ip,
    )
    db.commit()
    invalidate_scope_cache(conn_id=row.id)
    return conn_out(db, row)


def _expire_check_row(row: McpConnection) -> None:
    if row.status == "active" and row.expire_at is not None and row.expire_at < utcnow():
        row.status = "expired"


def delete_conn(db: Session, conn_id: int, user, ip: str) -> Dict[str, Any]:
    row = _get_or_404(db, conn_id)
    _revoke_conn_key(db, row, ip)
    code = row.code
    db.delete(row)
    write_audit(db, action="mcpconn.delete", user_id=user.id, target=f"mcpconn:{code}", ip=ip)
    db.commit()
    invalidate_scope_cache(conn_id=row.id)
    return {"deleted": True, "code": code}


def rotate_key(db: Session, conn_id: int, user, ip: str) -> Dict[str, Any]:
    """轮换：作废旧 Key + 签发新 Key，明文仅本次返回。"""
    row = _get_or_404(db, conn_id)
    _revoke_conn_key(db, row, ip)
    owner = db.get(SysUser, row.owner_user_id)
    if owner is None:
        raise BizError(BizCode.NOT_FOUND, "归属用户已不存在", 404)
    plaintext = _issue_conn_key(db, row, owner, ip)
    db.commit()
    return {"id": row.id, "code": row.code, "api_key_once": plaintext}


def list_conns(db: Session, owner_user_id: Optional[int] = None,
               status: Optional[str] = None) -> Dict[str, Any]:
    q = db.query(McpConnection).filter(McpConnection.tenant_id == 1)
    if owner_user_id:
        q = q.filter(McpConnection.owner_user_id == int(owner_user_id))
    if status:
        q = q.filter(McpConnection.status == status)
    rows = q.order_by(McpConnection.id.desc()).all()
    for r in rows:
        _expire_check_row(r)
    db.commit()
    return {"items": [conn_out(db, r) for r in rows]}


def list_my_conns(db: Session, user) -> Dict[str, Any]:
    rows = (
        db.query(McpConnection)
        .filter(McpConnection.tenant_id == 1, McpConnection.owner_user_id == user.id)
        .order_by(McpConnection.id.desc())
        .all()
    )
    for r in rows:
        _expire_check_row(r)
    db.commit()
    return {"items": [conn_out(db, r) for r in rows]}


def revoke_my_conn(db: Session, conn_id: int, user, ip: str) -> Dict[str, Any]:
    """自助吊销（owner 强制=self）。"""
    row = _get_or_404(db, conn_id)
    if row.owner_user_id != user.id:
        raise BizError(BizCode.PERMISSION_DENIED, "只能吊销本人的连接", 403)
    _revoke_conn_key(db, row, ip)
    row.status = "disabled"
    row.updated_at = utcnow()
    write_audit(db, action="mcpconn.revoke_self", user_id=user.id, target=f"mcpconn:{row.code}", ip=ip)
    db.commit()
    invalidate_scope_cache(conn_id=row.id)
    return conn_out(db, row)


# ---------------------------------------------------------------------------
# MCP 数据面（mcp_server.py 消费）
# ---------------------------------------------------------------------------


def resolve_for_data_plane(db: Session, code: str) -> Tuple[McpConnection, Dict[str, Any]]:
    """数据面解析：存在 + active（过期自动回写）→ 返回 (连接, 生效作用域)。"""
    conn = _get_by_code(db, code)
    if conn is None:
        raise BizError(BizCode.NOT_FOUND, f"MCP 连接 {code} 不存在", 404)
    _expire_check_row(conn)
    if conn.status != "active":
        raise BizError(BizCode.PERMISSION_DENIED, f"MCP 连接 {code} 已停用或已过期", 403)
    db.commit()
    eff = effective_scope(db, conn)
    return conn, eff


def touch_usage(db: Session, conn: McpConnection) -> None:
    conn.call_count = int(conn.call_count or 0) + 1
    conn.last_used_at = utcnow()
    db.commit()
