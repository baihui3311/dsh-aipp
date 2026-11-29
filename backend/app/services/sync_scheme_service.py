"""用户同步方案服务（迭代 15 改版 / 030 DDL）：多系统方案 CRUD + 两步同步（预览→勾选→执行）。

红线（沿用 k3_user_sync）：
- 新建用户随机密码不发放、明文零落地；admin（id=1）永不改写；本地用户不回删；
- 数据源取数复用 preview_executor.execute_table_query（表名白名单 + OBJECT_ID 复核 +
  TOP 强制 + 只读会话 + 语句超时），零自拼 SQL。

两步流契约：
- 第一步 preview_scheme：按方案拉源用户（k3cloud=SEC_User / datasource=表直查+列映射），
  返回归一行并标注 exists（平台已有同名）/ skip（内设账号等）；
- 第二步 run_scheme_sync：仅同步所选账号（only_usernames），source=scheme.code。
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.errors import BizError, BizCode
from app.models.datasource import Datasource
from app.models.rbac import SysUser
from app.models.sync import SyncScheme
from app.services import k3_user_sync, m10_user_sync
from app.services.audit_service import write_audit

logger = logging.getLogger(__name__)

CODE_PATTERN = re.compile(r"^[a-z0-9-]{2,64}$")
_SOURCE_TYPES = ("k3cloud", "datasource")
_COLUMN_MAP_KEYS = ("username", "name", "status", "ext_id")
_VALUE_KEYS = ("active_value", "disabled_value")
_PREVIEW_LIMIT = 200


# ---------------------------------------------------------------------------
# 序列化
# ---------------------------------------------------------------------------


def _scheme_out(db: Session, s: SyncScheme, synced_counts: Optional[Dict[str, int]] = None) -> Dict[str, Any]:
    return {
        "id": s.id,
        "code": s.code,
        "name": s.name,
        "description": s.description,
        "source_type": s.source_type,
        "datasource_id": s.datasource_id,
        "ds_name": s.ds_name,
        "object_name": s.object_name,
        "column_map": json.loads(s.column_map) if s.column_map else None,
        "enabled": s.enabled == True,  # noqa: E712（MSSQL BIT 惯例）
        "built_in": s.built_in == True,  # noqa: E712
        "synced_count": int((synced_counts or {}).get(s.code, 0)),
        "created_at": s.created_at.isoformat() if s.created_at else None,
        "updated_at": s.updated_at.isoformat() if s.updated_at else None,
    }


def _synced_counts(db: Session) -> Dict[str, int]:
    rows = db.execute(
        select(SysUser.source, func.count()).where(SysUser.tenant_id == 1).group_by(SysUser.source)
    ).all()
    return {src: int(n) for src, n in rows if src}


def _get_scheme_or_404(db: Session, scheme_id: int) -> SyncScheme:
    s = db.get(SyncScheme, scheme_id)
    if s is None or s.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "同步方案不存在", 404)
    return s


# ---------------------------------------------------------------------------
# 方案 CRUD
# ---------------------------------------------------------------------------


def list_schemes(db: Session) -> Dict[str, Any]:
    rows = db.scalars(select(SyncScheme).where(SyncScheme.tenant_id == 1).order_by(SyncScheme.id)).all()
    counts = _synced_counts(db)
    return {"items": [_scheme_out(db, s, counts) for s in rows]}


def _validate_column_map(source_type: str, cm: Optional[Dict[str, Any]]) -> Optional[str]:
    """列映射校验：k3cloud 不允许；datasource 必须含 username 列名（fail-closed）。"""
    if source_type == "k3cloud":
        return None
    if not isinstance(cm, dict) or not str(cm.get("username") or "").strip():
        raise BizError(BizCode.PARAM_INVALID, "数据源方案必须指定账号列（column_map.username）")
    out: Dict[str, str] = {"username": str(cm["username"]).strip()}
    for key in _COLUMN_MAP_KEYS[1:]:
        val = str(cm.get(key) or "").strip()
        if val:
            out[key] = val
    for key in _VALUE_KEYS:
        val = cm.get(key)
        if val is not None and str(val).strip():
            out[key] = str(val).strip()
    return json.dumps(out, ensure_ascii=False)


def create_scheme(db: Session, payload, operator_id: int, operator: str, ip: str) -> Dict[str, Any]:
    if not CODE_PATTERN.match(payload.code):
        raise BizError(BizCode.PARAM_INVALID, "编码仅允许小写字母/数字/短横线（2~64 位）")
    if payload.source_type not in _SOURCE_TYPES:
        raise BizError(BizCode.PARAM_INVALID, "source_type 仅允许 k3cloud / datasource")
    if payload.source_type == "datasource":
        if not payload.datasource_id:
            raise BizError(BizCode.PARAM_INVALID, "数据源方案必须选择数据源")
        if not str(payload.object_name or "").strip():
            raise BizError(BizCode.PARAM_INVALID, "数据源方案必须指定用户表/视图名")
    exists = db.scalar(select(SyncScheme).where(SyncScheme.tenant_id == 1, SyncScheme.code == payload.code))
    if exists is not None:
        raise BizError(BizCode.UNIQUE_CONFLICT, "方案编码已存在", 409)

    ds_name = None
    if payload.source_type == "datasource":
        ds = db.get(Datasource, payload.datasource_id)
        if ds is None:
            raise BizError(BizCode.NOT_FOUND, "数据源不存在", 404)
        ds_name = ds.name

    s = SyncScheme(
        tenant_id=1,
        code=payload.code,
        name=payload.name,
        description=payload.description,
        source_type=payload.source_type,
        datasource_id=payload.datasource_id if payload.source_type == "datasource" else None,
        ds_name=ds_name,
        object_name=str(payload.object_name).strip() if payload.object_name else None,
        column_map=_validate_column_map(payload.source_type, payload.column_map),
        enabled=payload.enabled,
        built_in=False,
        created_by=operator_id,
    )
    db.add(s)
    db.flush()
    write_audit(
        db, action="syncscheme.create", user_id=operator_id, target=f"sync_scheme:{s.code}",
        detail={"scheme_id": s.id, "code": s.code, "source_type": s.source_type, "operator": operator},
        ip=ip,
    )
    db.commit()
    return _scheme_out(db, s, _synced_counts(db))


def update_scheme(db: Session, scheme_id: int, payload, operator_id: int, operator: str, ip: str) -> Dict[str, Any]:
    s = _get_scheme_or_404(db, scheme_id)
    data = payload.model_dump(exclude_unset=True)
    changed: List[str] = []
    if "code" in data and data["code"] != s.code:
        raise BizError(BizCode.PARAM_INVALID, "方案编码保存后不可修改")
    for field in ("name", "description", "enabled"):
        if field in data and getattr(s, field) != data[field]:
            setattr(s, field, data[field])
            changed.append(field)
    if "datasource_id" in data and data["datasource_id"] != s.datasource_id:
        if s.source_type != "datasource":
            raise BizError(BizCode.PARAM_INVALID, "内置星空方案不支持改数据源")
        ds = db.get(Datasource, data["datasource_id"]) if data["datasource_id"] else None
        if ds is None:
            raise BizError(BizCode.NOT_FOUND, "数据源不存在", 404)
        s.datasource_id = ds.id
        s.ds_name = ds.name
        changed.append("datasource_id")
    if "object_name" in data and (data["object_name"] or "").strip() != (s.object_name or ""):
        if s.source_type != "datasource":
            raise BizError(BizCode.PARAM_INVALID, "内置星空方案不支持改对象名")
        s.object_name = str(data["object_name"]).strip()
        changed.append("object_name")
    if "column_map" in data and data["column_map"] is not None:
        if s.source_type != "datasource":
            raise BizError(BizCode.PARAM_INVALID, "内置星空方案不支持改列映射")
        new_cm = _validate_column_map(s.source_type, data["column_map"])
        if new_cm != s.column_map:
            s.column_map = new_cm
            changed.append("column_map")
    if changed:
        s.updated_at = utcnow()
        write_audit(
            db, action="syncscheme.update", user_id=operator_id, target=f"sync_scheme:{s.code}",
            detail={"scheme_id": s.id, "changed": changed, "operator": operator}, ip=ip,
        )
        db.commit()
    return _scheme_out(db, s, _synced_counts(db))


def delete_scheme(db: Session, scheme_id: int, operator_id: int, operator: str, ip: str) -> None:
    s = _get_scheme_or_404(db, scheme_id)
    if s.built_in == True:  # noqa: E712
        raise BizError(BizCode.PARAM_INVALID, "内置方案不可删除", 400)
    code, sid = s.code, s.id
    db.delete(s)
    write_audit(
        db, action="syncscheme.delete", user_id=operator_id, target=f"sync_scheme:{code}",
        detail={"scheme_id": sid, "code": code, "operator": operator}, ip=ip,
    )
    db.commit()


# ---------------------------------------------------------------------------
# 两步流：第一步预览取数
# ---------------------------------------------------------------------------


async def _fetch_source_rows(db: Session, s: SyncScheme) -> List[Dict[str, Any]]:
    """按方案拉源侧用户 → 归一行 [{username,name,status,ext_id}]（两步流共用）。"""
    if s.source_type == "k3cloud":
        return k3_user_sync.normalize_k3_rows(
            k3_user_sync.fetch_users_override(db) if k3_user_sync.fetch_users_override is not None
            else k3_user_sync.fetch_k3_users(db)
        )
    # m10cloud（034 内置）：管理中心库 T_SEC_USER 固定白名单取数（FPWD 永不读取）
    if s.source_type == "m10cloud":
        rows = (
            m10_user_sync.fetch_users_override(db)
            if m10_user_sync.fetch_users_override is not None
            else m10_user_sync.fetch_m10_users(db)
        )
        return m10_user_sync.normalize_m10_rows(rows)
    # datasource：表直查（白名单/OBJECT_ID/超时全在 execute_table_query 管线内）
    if not s.datasource_id or not s.object_name:
        raise BizError(BizCode.PARAM_INVALID, "方案缺少数据源或用户表配置，请先编辑方案补全")
    from app.services import preview_executor  # 惰性导入防环

    data = await preview_executor.execute_table_query(db, s.datasource_id, s.object_name, _PREVIEW_LIMIT)
    cm = json.loads(s.column_map or "{}")
    username_col, name_col = cm.get("username"), cm.get("name")
    status_col, ext_id_col = cm.get("status"), cm.get("ext_id")
    disabled_value = cm.get("disabled_value")
    col_names = [c["name"] for c in data.get("columns", [])]
    for required in (username_col,):
        if required not in col_names:
            raise BizError(BizCode.PARAM_INVALID, f"列映射的账号列 {required} 不在表 {s.object_name} 的列中，请检查方案配置")

    def _cell(row: List[Any], col: Optional[str]) -> Any:
        if col is None or col not in col_names:
            return None
        return row[col_names.index(col)]

    out: List[Dict[str, Any]] = []
    for row in data.get("rows", []):
        username = str(_cell(row, username_col) or "").strip()
        status = "active"
        if status_col and disabled_value:
            status = "disabled" if str(_cell(row, status_col)).strip() == disabled_value else "active"
        out.append({
            "username": username,
            "name": str(_cell(row, name_col)).strip() if name_col and _cell(row, name_col) is not None else username,
            "status": status,
            "ext_id": _cell(row, ext_id_col),
        })
    return out


async def preview_scheme(db: Session, scheme_id: int) -> Dict[str, Any]:
    """第一步：拉源用户并标注 exists（平台已有）/ skip（内设账号）。"""
    s = _get_scheme_or_404(db, scheme_id)
    rows = await _fetch_source_rows(db, s)
    existing_names = set(
        db.scalars(select(SysUser.username).where(SysUser.tenant_id == 1)).all()
    )
    skip_builtins = s.built_in == True  # noqa: E712（内置方案统一跳过内设账号：k3cloud 的 Administrator/Guest、m10cloud 的 Administrator）
    items: List[Dict[str, Any]] = []
    seen: set = set()
    for r in rows:
        username = r["username"]
        skip = bool(skip_builtins and username in k3_user_sync._BUILTIN_SKIP)
        if not username:
            skip = True
        if username in seen:
            continue  # 预览去重展示（upsert 侧同口径只落一次）
        seen.add(username)
        items.append({
            "username": username,
            "name": r["name"],
            "status": r["status"],
            "ext_id": r["ext_id"],
            "exists": username in existing_names,
            "skip": skip,
        })
    return {
        "scheme": _scheme_out(db, s, _synced_counts(db)),
        "total": len(items),
        "items": items,
    }


async def run_scheme_sync(
    db: Session, scheme_id: int, usernames: List[str],
    operator_id: int, operator: str, ip: str,
) -> Dict[str, Any]:
    """第二步：仅同步勾选账号（admin 永不写；k3cloud 内设账号跳过）。"""
    s = _get_scheme_or_404(db, scheme_id)
    if not usernames or not [u for u in usernames if u]:
        raise BizError(BizCode.PARAM_INVALID, "请先勾选需要同步的用户")
    rows = await _fetch_source_rows(db, s)
    result = k3_user_sync.upsert_synced_users(
        db, s.code, rows, only_usernames=usernames, skip_builtins=s.built_in == True  # noqa: E712
    )
    write_audit(
        db, action="syncscheme.run", user_id=operator_id, target=f"sync_scheme:{s.code}",
        detail={"scheme_id": s.id, "code": s.code, "selected": len(usernames),
                "created": result["created"], "updated": result["updated"],
                "skipped": result["skipped"], "operator": operator},
        ip=ip,
    )
    db.commit()
    result["scheme_code"] = s.code
    return result


def list_scheme_users(db: Session, scheme_id: int) -> Dict[str, Any]:
    """方案详情侧名单：source=scheme.code 的平台用户。"""
    s = _get_scheme_or_404(db, scheme_id)
    return k3_user_sync.list_synced_users(db, source=s.code)
