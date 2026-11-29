"""数据 API 服务（043，设计稿 20261002 §4）。

口径：
- 只读铁律：只有 view / template 两条白名单源，结构性无写路径；
- 越权防线：创建侧 datasource_id 一律与 granted_ds_ids ∩ active 求交（借对话不获得新权限）；
- 身份即范围：view 源——视图登记了范围列且调用者在该数据源有 user_data_scope 绑定
  → 走 _run_scoped_view_query（WHERE 范围列 IN 值集，mirroring preview_executor 防线）；
  template 源——resolve_scope → execute_template(scope_ctx=...)（row_filter 全平台
  唯一注入点自动生效）。未绑定/未登记范围列 = 不过滤（与平台内对话同口径）；
- 审核闸：created_source 任意 → 一律 pending，approve 才 active（D2 拍板）；
- 留痕复用 api_data_log（source_kind='data_api'）+ 审计 api.invoke。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import pyodbc
import sqlalchemy.exc as sa_exc
from sqlalchemy import text as sa_text
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.errors import BizCode, BizError
from app.core.config import settings
from app.models.api_mgmt import ApiDataLog
from app.models.datasource import Datasource, DatasourceView
from app.models.data_api import DataApi, DataApiGrant
from app.models.template import SqlTemplate
from app.schemas.common import iso_z
from app.schemas.data_api import DataApiIn, DataApiUpdateIn
from app.services import sys_config_service
from app.services.audit_service import write_audit
from app.services.datasource_service import granted_ds_ids
from app.services.preview_executor import (
    _cell,
    _db_reason,
    _quoted_ident,
    _PreviewTimeoutError,
    preview_gate,
)
from app.services.datasource_engine import engine_registry
from app.services.view_service import _parse_columns

logger = logging.getLogger(__name__)

DATA_API_TOOL_NAME = "save_data_api"
_PARAM_TYPES = ("string", "int", "float", "bool", "date")
_IDENT_RE = re.compile(r"^[\w][\w]{0,127}$", re.UNICODE)  # K3 视图范围列可为中文（仓库等），括号引用防注入
_CODE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")


# ---------------------------------------------------------------------------
# 出参装配
# ---------------------------------------------------------------------------


def _parse_params(params_json: Optional[str]) -> List[Dict[str, Any]]:
    if not params_json:
        return []
    try:
        parsed = json.loads(params_json)
    except ValueError:
        return []
    return parsed if isinstance(parsed, list) else []


def api_out(db: Session, row: DataApi) -> Dict[str, Any]:
    ds = db.get(Datasource, row.datasource_id)
    view_name = None
    template_code = None
    if row.view_id is not None:
        v = db.get(DatasourceView, int(row.view_id))
        view_name = v.view_name if v else None
    if row.template_id is not None:
        t = db.get(SqlTemplate, int(row.template_id))
        template_code = t.code if t else None
    grant_count = (
        db.query(DataApiGrant).filter(DataApiGrant.data_api_id == row.id).count()
    )
    return {
        "id": row.id,
        "code": row.code,
        "name": row.name,
        "description": row.description,
        "source_type": row.source_type,
        "datasource_id": row.datasource_id,
        "datasource_name": ds.name if ds else None,
        "view_id": row.view_id,
        "view_name": view_name,
        "template_id": row.template_id,
        "template_code": template_code,
        "params": _parse_params(row.params_json),
        "method": row.method,
        "max_rows": row.max_rows,
        "status": row.status,
        "review_note": row.review_note,
        "created_source": row.created_source,
        "expire_at": iso_z(row.expire_at),
        "invoke_count": int(row.invoke_count),
        "last_invoked_at": iso_z(row.last_invoked_at),
        "grant_count": grant_count,
        "endpoint": f"/api/v1/open/data/{row.code}",
        "created_by": row.created_by,
        "updated_at": iso_z(row.updated_at),
    }


def _get_or_404(db: Session, api_id: int) -> DataApi:
    row = db.get(DataApi, int(api_id))
    if row is None or row.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, f"数据 API id={api_id} 不存在", 404)
    return row


def _assert_visible_ds(db: Session, user, ds_id: int) -> None:
    """创建侧越权防线：granted_ds_ids 为集合时必须命中（read/manage 豁免=全量）。"""
    granted = granted_ds_ids(db, user)
    if granted is not None and int(ds_id) not in granted:
        raise BizError(
            BizCode.PERMISSION_DENIED,
            "该数据源不在你的可见范围，无法据此生成数据 API",
            403,
        )


def _validate_view_params(view: DatasourceView, params: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """view 源参数必须绑定注册列（from_column ∈ columns_json 快照）。"""
    if not params:
        return []
    columns = {c.get("name") for c in (_parse_columns(view.columns_json) or [])}
    unknown = [p["name"] for p in params if p.get("from_column") and p["from_column"] not in columns]
    if unknown:
        raise BizError(
            BizCode.PARAM_INVALID,
            f"参数绑定列不存在于视图注册快照：{', '.join(unknown)}",
            400,
        )
    return params


def _validate_template_params(template: SqlTemplate, params: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """template 源参数名 ⊆ 模板声明（模板 params_json 的 name 集合）。"""
    if not params:
        return []
    try:
        declared = json.loads(template.params_json or "[]")
    except ValueError:
        declared = []
    decl_names = {
        d.get("name") for d in declared if isinstance(d, dict) and d.get("name")
    }
    unknown = [p["name"] for p in params if p["name"] not in decl_names]
    if unknown:
        raise BizError(
            BizCode.PARAM_INVALID,
            f"参数不在模板声明中：{', '.join(unknown)}",
            400,
        )
    return params


def _resolve_view(db: Session, ds_id: int, view_id: int) -> DatasourceView:
    view = db.get(DatasourceView, int(view_id))
    if view is None or view.datasource_id != int(ds_id) or view.status != "active":
        raise BizError(
            BizCode.PARAM_INVALID, f"视图 id={view_id} 不存在或未在该数据源注册/已注销", 400
        )
    return view


def _resolve_template(db: Session, ds_id: int, template_id: Optional[int], code: Optional[str]) -> SqlTemplate:
    if template_id is not None:
        t = db.get(SqlTemplate, int(template_id))
    elif code:
        t = (
            db.query(SqlTemplate)
            .filter(SqlTemplate.datasource_id == int(ds_id), SqlTemplate.code == code)
            .first()
        )
    else:
        t = None
    if t is None or t.datasource_id != int(ds_id) or t.status != "active":
        raise BizError(
            BizCode.PARAM_INVALID, "SQL 模板不存在或未在该数据源注册/已停用", 400
        )
    return t


# ---------------------------------------------------------------------------
# 创建 / 编辑 / 审核 / 授权（管理面与 save_data_api 工具同一入口）
# ---------------------------------------------------------------------------


def create_api(
    db: Session,
    *,
    name: str,
    code: str,
    source_type: str,
    datasource_id: int,
    user,
    ip: str,
    description: Optional[str] = None,
    view_id: Optional[int] = None,
    template_id: Optional[int] = None,
    template_code: Optional[str] = None,
    params: Optional[List[Dict[str, Any]]] = None,
    method: str = "GET",
    max_rows: int = 100,
    expire_at: Optional[datetime] = None,
    created_source: str = "manual",
) -> Dict[str, Any]:
    if not _CODE_RE.match(code or ""):
        raise BizError(BizCode.PARAM_INVALID, "code 仅允许小写字母/数字/中划线/下划线，2~64 位", 400)
    if source_type == "view" and view_id is None:
        raise BizError(BizCode.PARAM_INVALID, "view 源必须提供 view_id", 400)
    if source_type == "template" and template_id is None and not template_code:
        raise BizError(BizCode.PARAM_INVALID, "template 源必须提供 template_id 或 template_code", 400)

    ds = db.get(Datasource, int(datasource_id))
    if ds is None or ds.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, f"数据源 id={datasource_id} 不存在", 404)
    _assert_visible_ds(db, user, datasource_id)

    view: Optional[DatasourceView] = None
    template: Optional[SqlTemplate] = None
    clean_params: List[Dict[str, Any]] = [
        {
            "name": p["name"],
            "type": p.get("type") or "string",
            "required": bool(p.get("required")),
            "desc": p.get("desc"),
            "from_column": p.get("from_column"),
        }
        for p in (params or [])
        if p.get("name")
    ]
    for p in clean_params:
        if p["type"] not in _PARAM_TYPES:
            raise BizError(BizCode.PARAM_INVALID, f"参数 {p['name']} 类型仅允许 {'/'.join(_PARAM_TYPES)}", 400)

    if source_type == "view":
        view = _resolve_view(db, datasource_id, int(view_id))  # type: ignore[arg-type]
        clean_params = _validate_view_params(view, clean_params)
    else:
        template = _resolve_template(db, datasource_id, template_id, template_code)
        clean_params = _validate_template_params(template, clean_params)

    if (
        db.query(DataApi)
        .filter(DataApi.tenant_id == 1, DataApi.code == code)
        .first()
    ):
        raise BizError(BizCode.UNIQUE_CONFLICT, f"数据 API code={code} 已存在", 409)

    expire = expire_at
    if expire is not None and expire.tzinfo is not None:
        expire = expire.astimezone(timezone.utc).replace(tzinfo=None)

    row = DataApi(
        tenant_id=1,
        code=code,
        name=name.strip(),
        description=(description or "").strip() or None,
        source_type=source_type,
        datasource_id=int(datasource_id),
        view_id=int(view.id) if view is not None else None,
        template_id=int(template.id) if template is not None else None,
        params_json=json.dumps(clean_params, ensure_ascii=False),
        method=method,
        max_rows=int(max_rows),
        status="pending",
        created_source=created_source,
        expire_at=expire,
        created_by=user.id,
    )
    db.add(row)
    try:
        db.flush()
    except sa_exc.IntegrityError:
        db.rollback()
        raise BizError(BizCode.UNIQUE_CONFLICT, f"数据 API code={code} 已存在", 409)
    write_audit(
        db,
        action="dataapi.create",
        user_id=user.id,
        target=f"dataapi:{row.code}",
        detail={"id": row.id, "source_type": source_type, "created_source": created_source},
        ip=ip,
    )
    db.commit()
    return api_out(db, row)


def update_api(db: Session, api_id: int, payload: DataApiUpdateIn, user, ip: str) -> Dict[str, Any]:
    row = _get_or_404(db, api_id)
    params_changed = False
    if payload.params is not None:
        clean = [
            {"name": p.name, "type": p.type, "required": p.required,
             "desc": p.desc, "from_column": p.from_column}
            for p in payload.params
        ]
        if row.source_type == "view":
            view = db.get(DatasourceView, int(row.view_id)) if row.view_id else None
            if view is None:
                raise BizError(BizCode.NOT_FOUND, "绑定视图已不存在", 404)
            clean = _validate_view_params(view, clean)
        else:
            template = db.get(SqlTemplate, int(row.template_id)) if row.template_id else None
            if template is None:
                raise BizError(BizCode.NOT_FOUND, "绑定模板已不存在", 404)
            clean = _validate_template_params(template, clean)
        if json.dumps(clean, ensure_ascii=False, sort_keys=True) != json.dumps(
            _parse_params(row.params_json), ensure_ascii=False, sort_keys=True
        ):
            params_changed = True
        row.params_json = json.dumps(clean, ensure_ascii=False)
    if payload.name is not None:
        row.name = payload.name.strip()
    if payload.description is not None:
        row.description = payload.description.strip() or None
    if payload.method is not None:
        row.method = payload.method
    if payload.max_rows is not None:
        row.max_rows = int(payload.max_rows)
    if payload.expire_at is not None:
        expire = payload.expire_at
        row.expire_at = expire.astimezone(timezone.utc).replace(tzinfo=None) if expire.tzinfo else expire
    if params_changed and row.status == "active":
        row.status = "pending"  # 参数契约变更 → 重新审核（D2）
        row.review_note = None
    row.updated_at = utcnow()
    write_audit(
        db, action="dataapi.update", user_id=user.id,
        target=f"dataapi:{row.code}", detail={"params_changed": params_changed}, ip=ip,
    )
    db.commit()
    return api_out(db, row)


def review_api(db: Session, api_id: int, action: str, note: Optional[str], user, ip: str) -> Dict[str, Any]:
    row = _get_or_404(db, api_id)
    if action == "approve":
        if row.source_type == "view":
            view = db.get(DatasourceView, int(row.view_id)) if row.view_id else None
            if view is None or view.status != "active":
                raise BizError(BizCode.PARAM_INVALID, "绑定视图已注销，无法通过审核", 400)
        else:
            template = db.get(SqlTemplate, int(row.template_id)) if row.template_id else None
            if template is None or template.status != "active":
                raise BizError(BizCode.PARAM_INVALID, "绑定模板已停用，无法通过审核", 400)
        row.status = "active"
    else:
        row.status = "rejected"
    row.review_note = (note or "").strip() or None
    row.reviewed_by = user.id
    row.reviewed_at = utcnow()
    row.updated_at = utcnow()
    write_audit(
        db, action=f"dataapi.{action}", user_id=user.id,
        target=f"dataapi:{row.code}", detail={"note": row.review_note}, ip=ip,
    )
    db.commit()
    return api_out(db, row)


def set_status(db: Session, api_id: int, enabled: bool, user, ip: str) -> Dict[str, Any]:
    row = _get_or_404(db, api_id)
    row.status = "active" if enabled else "disabled"
    row.updated_at = utcnow()
    write_audit(
        db, action="dataapi.enable" if enabled else "dataapi.disable",
        user_id=user.id, target=f"dataapi:{row.code}", ip=ip,
    )
    db.commit()
    return api_out(db, row)


def set_grants(db: Session, api_id: int, user_ids: List[int], user, ip: str) -> Dict[str, Any]:
    row = _get_or_404(db, api_id)
    db.query(DataApiGrant).filter(DataApiGrant.data_api_id == row.id).delete()
    for uid in dict.fromkeys(int(u) for u in user_ids):
        db.add(DataApiGrant(tenant_id=1, user_id=uid, data_api_id=row.id, created_by=user.id))
    write_audit(
        db, action="dataapi.grants", user_id=user.id,
        target=f"dataapi:{row.code}", detail={"count": len(set(user_ids))}, ip=ip,
    )
    db.commit()
    return {"granted": len(set(user_ids))}


def list_apis(
    db: Session, status: Optional[str] = None, keyword: Optional[str] = None
) -> Dict[str, Any]:
    q = db.query(DataApi).filter(DataApi.tenant_id == 1)
    if status:
        q = q.filter(DataApi.status == status)
    if keyword:
        kw = f"%{keyword.strip()}%"
        q = q.filter((DataApi.name.like(kw)) | (DataApi.code.like(kw)))
    rows = q.order_by(DataApi.id.desc()).all()
    return {"items": [api_out(db, r) for r in rows]}


def list_grants(db: Session, api_id: int) -> List[Dict[str, Any]]:
    _get_or_404(db, api_id)
    from app.models.rbac import SysUser

    rows = (
        db.query(DataApiGrant, SysUser)
        .join(SysUser, SysUser.id == DataApiGrant.user_id)
        .filter(DataApiGrant.data_api_id == int(api_id))
        .order_by(DataApiGrant.id)
        .all()
    )
    return [{"id": g.id, "user_id": g.user_id, "username": u.username, "name": u.name} for g, u in rows]


# ---------------------------------------------------------------------------
# 对外数据面（open 端点核心）
# ---------------------------------------------------------------------------


def _check_invoke_gates(db: Session, row: DataApi, user) -> bool:
    """四道闸：总开关 → 状态/有效期 → 权限点 → 接口级授权行。返回 scope 是否预期生效。"""
    if not bool(sys_config_service.get_config("dataapi.enabled", True, db)):
        raise BizError(BizCode.PARAM_INVALID, "数据 API 能力已由管理员停用", 400)
    if row.status == "pending":
        raise BizError(BizCode.PARAM_INVALID, "数据 API 未审核通过，不得调用", 400)
    if row.status != "active":
        raise BizError(BizCode.NOT_FOUND, f"数据 API {row.code} 已停用或已驳回", 404)
    if row.expire_at is not None and row.expire_at < utcnow():
        row.status = "disabled"
        row.updated_at = utcnow()
        db.commit()
        raise BizError(BizCode.PARAM_INVALID, "数据 API 已过有效期并被停用", 400)
    perms = user.permissions or set()
    if "dataapi:manage" not in perms:
        if "dataapi:invoke" not in perms:
            raise BizError(BizCode.PERMISSION_DENIED, "缺少数据 API 调用权限（dataapi:invoke）", 403)
        granted = (
            db.query(DataApiGrant)
            .filter(DataApiGrant.data_api_id == row.id, DataApiGrant.user_id == user.id)
            .first()
        )
        if granted is None:
            raise BizError(BizCode.PERMISSION_DENIED, "未获该接口的调用授权", 403)
    return True


def _coerce_param(value: Any, ptype: str, name: str) -> Any:
    try:
        if ptype == "int":
            return int(value)
        if ptype == "float":
            return float(value)
        if ptype == "bool":
            if isinstance(value, bool):
                return value
            v = str(value).strip().lower()
            if v in ("true", "1", "on", "yes"):
                return True
            if v in ("false", "0", "off", "no"):
                return False
            raise ValueError
        if ptype == "date":
            return str(value)
        return str(value)
    except (TypeError, ValueError):
        raise BizError(BizCode.PARAM_INVALID, f"参数 {name} 类型应为 {ptype}", 400) from None


def _build_filters(
    db: Session, row: DataApi, supplied: Dict[str, Any]
) -> Tuple[List[str], List[Any], bool]:
    """ supplied 参数 → (谓词片段, 绑定值, 是否缺必填)。view 源走 from_column 等值过滤。"""
    params = _parse_params(row.params_json)
    predicates: List[str] = []
    values: List[Any] = []
    missing = [p["name"] for p in params if p.get("required") and p["name"] not in supplied]
    if missing:
        raise BizError(BizCode.PARAM_INVALID, f"缺少必填参数：{', '.join(missing)}", 400)
    for p in params:
        if p["name"] not in supplied:
            continue
        values.append(_coerce_param(supplied[p["name"]], p.get("type") or "string", p["name"]))
    return predicates, values, False


def _view_scope_predicates(
    db: Session, row: DataApi, user, ds_type: str
) -> Tuple[List[str], List[Any], bool]:
    """DataApi 行适配 → _scope_predicates_for。"""
    view = db.get(DatasourceView, int(row.view_id)) if row.view_id else None
    return _scope_predicates_for(db, view, user.id, row.datasource_id, ds_type)


def _scope_predicates_for(
    db: Session, view: Optional[DatasourceView], user_id: int, ds_id: int, ds_type: str
) -> Tuple[List[str], List[Any], bool]:
    """行级范围谓词：视图登记范围列 + 绑定用户 → WHERE 范围列 IN 值集。

    返回 (谓词, 绑定值 dict 列表, scope_applied)。
    绑定类型在登记映射中无对应列（事后状态）→ 40001（铁律②）；
    绑定值集为空 → WHERE 1=0 零行（不放全量，铁律③）。
    """
    from app.services.data_scope_service import resolve_scope

    if view is None:
        raise BizError(BizCode.NOT_FOUND, "绑定视图已不存在", 404)
    try:
        cols = json.loads(view.scope_column_json or "{}")
    except ValueError:
        cols = {}
    if not cols:
        return [], [], False
    scope = resolve_scope(db, user_id, ds_id)
    if not scope:
        return [], [], False
    preds: List[str] = []
    binds: List[Dict[str, Any]] = []
    for scope_type, values in scope.items():
        column = cols.get(scope_type)
        if not column:
            raise BizError(
                BizCode.PARAM_INVALID, "该接口绑定的视图未登记此类型的范围列，拒绝执行", 400
            )
        if not _IDENT_RE.match(str(column)):
            raise BizError(BizCode.PARAM_INVALID, "范围列名不合法", 400)
        if not values:
            preds.append("1 = 0")
            continue
        tag = f"__rls_{scope_type}"
        marks = ", ".join(f":{tag}_{i}" for i in range(len(values)))
        preds.append(f"{_quoted_ident(str(column), ds_type)} IN ({marks})")
        binds.append({f"{tag}_{i}": v for i, v in enumerate(values)})
    return preds, binds, True


def _run_scoped_view_query(
    ds: Datasource, view: DatasourceView, top_n: int, offset: int,
    extra_predicates: List[str], extra_binds: List[Any],
) -> Dict[str, Any]:
    """scoped 视图取数（同步，线程内；mirroring preview_executor._run_preview 防线）。"""
    quoted = _quoted_ident(view.view_name, ds.type)
    where = ""
    binds: Dict[str, Any] = {}
    preds = list(extra_predicates)
    for b in extra_binds:
        if isinstance(b, dict):
            binds.update(b)
    if preds:
        where = " WHERE " + " AND ".join(preds)
    fetch_n = top_n + 1
    if ds.type in ("mysql", "postgresql"):
        stmt = f"SELECT * FROM {quoted}{where} LIMIT :n OFFSET :off"
    elif offset > 0:
        stmt = (
            f"SELECT * FROM {quoted}{where} ORDER BY (SELECT NULL) "
            "OFFSET :off ROWS FETCH NEXT :n ROWS ONLY"
        )
    else:
        stmt = f"SELECT TOP (:n) * FROM {quoted}{where}"
    binds["n"] = fetch_n
    binds["off"] = max(0, int(offset))
    target = f"{ds.code} · {view.view_name}"
    started = time.monotonic()
    try:
        engine = engine_registry.get_engine(ds)
    except BizError:
        raise
    except Exception as exc:  # 凭据解密等非 BizError 异常 → 50000 运维文案（同 preview 口径）
        logger.error("数据源 %s 引擎构建失败：%s", ds.code, exc)
        raise BizError(
            BizCode.INTERNAL_ERROR,
            f"数据源 {ds.code} 凭据解密失败，请联系管理员重置凭据",
            500,
        ) from exc
    started = time.monotonic()
    try:
        with engine.connect() as conn:
            result = conn.execute(sa_text(stmt), binds)
            column_names = [str(name) for name in result.keys()]
            raw_rows = result.fetchall()
    except sa_exc.DBAPIError as exc:
        orig = getattr(exc, "orig", None)
        state = str(orig.args[0]) if orig is not None and getattr(orig, "args", None) else ""
        if state.startswith("HYT0"):
            raise _PreviewTimeoutError() from exc
        logger.warning("数据 API 视图查询失败：ds=%s view=%s %s", ds.code, view.view_name, exc)
        raise BizError(
            BizCode.INTERNAL_ERROR,
            f"视图 {target} 查询失败：{_db_reason(exc)}",
            500,
            data={"target": target},
        ) from exc
    except pyodbc.Error as exc:
        state = str(exc.args[0]) if exc.args else ""
        if state.startswith("HYT0"):
            raise _PreviewTimeoutError() from exc
        raise BizError(
            BizCode.INTERNAL_ERROR,
            f"视图 {target} 查询失败：{_db_reason(exc)}",
            500,
            data={"target": target},
        ) from exc
    latency_ms = int((time.monotonic() - started) * 1000)
    overflow = len(raw_rows) > top_n
    if overflow:
        raw_rows = raw_rows[:top_n]
    snapshot = {
        c.get("name"): c.get("data_type", "unknown")
        for c in (_parse_columns(view.columns_json) or [])
    }
    columns = [{"name": n, "data_type": str(snapshot.get(n) or "unknown")} for n in column_names]
    rows = [[_cell(v) for v in tuple(r)] for r in raw_rows]
    return {
        "columns": columns,
        "rows": rows,
        "row_count": len(rows),
        "latency_ms": latency_ms,
        "overflow": overflow,
    }


async def query_view_scoped(
    db: Session, ds_id: int, view_id: int, user_id: int,
    limit: int, offset: int,
) -> Tuple[Dict[str, Any], bool]:
    """视图查询公共入口（MCP query_view 等非对话消费方）：按 user_id 的
    user_data_scope 绑定做行级过滤（有绑定且视图登记范围列 → scoped 查询；
    否则复用 execute_view_query 原口径）。返回 (data, scope_applied)。"""
    ds = db.get(Datasource, int(ds_id))
    if ds is None or ds.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "数据源不存在", 404)
    view = db.get(DatasourceView, int(view_id))
    if view is None or view.datasource_id != int(ds_id) or view.status != "active":
        raise BizError(BizCode.NOT_FOUND, "视图不存在或已注销", 404)

    extra_preds, extra_binds, scope_applied = _scope_predicates_for(db, view, user_id, ds_id, ds.type)
    if not scope_applied:
        from app.services.preview_executor import execute_view_query

        data = await execute_view_query(
            db, int(ds_id), int(view_id), limit=limit, for_tool=True, offset=int(offset))
        return data, False

    effective_limit = min(int(limit), settings.ds_preview_max_rows)
    try:
        if not preview_gate.try_acquire():
            raise BizError(BizCode.RATE_LIMITED, "查询太频繁了，休息一下再试", 429)
        try:
            data = await asyncio.to_thread(
                _run_scoped_view_query, ds, view, effective_limit, max(0, int(offset)),
                extra_preds, extra_binds)
        except _PreviewTimeoutError:
            raise BizError(
                BizCode.PREVIEW_TIMEOUT,
                f"视图 {ds.code} · {view.view_name} 查询超时已中止，请减小 limit 或用 offset 分页",
                504) from None
        finally:
            preview_gate.release()
    except BizError:
        raise
    overflow = bool(data.pop("overflow", False))
    data["truncated"] = overflow
    return data, True


async def invoke_data_api(
    db: Session,
    code: str,
    user,
    supplied: Dict[str, Any],
    limit: Optional[int],
    offset: int,
    ip: str,
) -> Dict[str, Any]:
    """open 数据面唯一入口。返回 open 出参 data 部分；留痕/审计由本函数落。"""
    row = db.query(DataApi).filter(DataApi.tenant_id == 1, DataApi.code == code).first()
    if row is None:
        raise BizError(BizCode.NOT_FOUND, f"数据 API {code} 不存在", 404)
    _check_invoke_gates(db, row, user)

    effective_limit = min(int(limit or row.max_rows), row.max_rows, settings.ds_preview_max_rows)
    effective_offset = max(0, int(offset))
    ds = db.get(Datasource, row.datasource_id)
    if ds is None:
        raise BizError(BizCode.NOT_FOUND, "绑定数据源已不存在", 404)

    if row.source_type == "view":
        view = db.get(DatasourceView, int(row.view_id)) if row.view_id else None
        if view is None or view.status != "active":
            row.status = "disabled"
            row.updated_at = utcnow()
            db.commit()
            raise BizError(BizCode.NOT_FOUND, "绑定视图已注销，接口自动停用（fail-closed）", 404)
        extra_preds, extra_binds, scope_applied = _view_scope_predicates(db, row, user, ds.type)
        _, _, _ = _build_filters(db, row, supplied)  # 必填校验
        # from_column 等值过滤谓词
        params_decl = {p["name"]: p for p in _parse_params(row.params_json)}
        for name, value in supplied.items():
            decl = params_decl.get(name)
            if not decl or not decl.get("from_column"):
                continue
            column = decl["from_column"]
            if not _IDENT_RE.match(column):
                raise BizError(BizCode.PARAM_INVALID, "过滤列名不合法", 400)
            extra_preds.append(f"{_quoted_ident(column, ds.type)} = :__f_{name}")
            extra_binds.append({f"__f_{name}": _coerce_param(value, decl.get("type") or "string", name)})
        try:
            if not preview_gate.try_acquire():
                raise BizError(BizCode.RATE_LIMITED, "查询太频繁了，休息一下再试", 429)
            try:
                data = await asyncio.to_thread(
                    _run_scoped_view_query, ds, view, effective_limit, effective_offset,
                    extra_preds, extra_binds,
                )
            except _PreviewTimeoutError:
                raise BizError(
                    BizCode.PREVIEW_TIMEOUT,
                    f"视图 {ds.code} · {view.view_name} 查询超时已中止，请减小 limit 或用 offset 分页",
                    504,
                ) from None
            finally:
                preview_gate.release()
        except BizError:
            raise
        overflow = bool(data.pop("overflow", False))
    else:
        from app.services.data_scope_service import resolve_scope
        from app.services.template_executor import execute_template

        template = db.get(SqlTemplate, int(row.template_id)) if row.template_id else None
        if template is None or template.status != "active":
            row.status = "disabled"
            row.updated_at = utcnow()
            db.commit()
            raise BizError(BizCode.NOT_FOUND, "绑定模板已停用，接口自动停用（fail-closed）", 404)
        scope_ctx = resolve_scope(db, user.id, row.datasource_id)
        data = await execute_template(
            db, row.datasource_id, int(template.id), dict(supplied or {}),
            scope_ctx=scope_ctx,
        )
        scope_applied = scope_ctx is not None
        overflow = bool(data.get("truncated"))
        effective_limit = min(effective_limit, settings.ds_preview_max_rows)

    row.invoke_count = int(row.invoke_count or 0) + 1
    row.last_invoked_at = utcnow()
    db.add(
        ApiDataLog(
            tenant_id=1,
            endpoint_id=row.id,
            endpoint_name=row.name,
            connector_id=None,
            connector_name="data-api",
            user_id=user.id,
            username=getattr(user, "username", "") or str(user.id),
            parameters=json.dumps(supplied or {}, ensure_ascii=False)[:2000],
            status="ok",
            http_status=200,
            latency_ms=data.get("latency_ms"),
            response_excerpt=None,
        )
    )
    write_audit(
        db, action="api.invoke", user_id=user.id,
        target=f"dataapi:{row.code}",
        detail={"row_count": data.get("row_count"), "scope_applied": scope_applied},
        ip=ip,
    )
    db.commit()

    next_offset = effective_offset + int(data.get("row_count") or 0) if overflow else None
    return {
        "api": {"code": row.code, "name": row.name, "max_rows": row.max_rows},
        **data,
        "truncated": overflow,
        "next_offset": next_offset,
        "scope_applied": scope_applied,
        "caller": getattr(user, "username", "") or str(user.id),
    }
