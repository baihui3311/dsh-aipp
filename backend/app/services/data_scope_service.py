"""用户数据范围服务（迭代 10 / T15，R10-22，契约 §7.3，D10-4/D10-14/D10-15）。

口径：
- 绑定即过滤（D10-4：sys_config data_scope.enforce 本期落库预留不消费）；
  解绑即恢复不过滤；未绑定用户零改写（向后兼容）；r_admin 不豁免（D10-11）
- 值集校验（登记期 fail-closed 第一道顺延到绑定期）：
  stock=该数据源已登记范围列的视图内 DISTINCT 范围列值成员（经 erp 只读查询）；
  dept=sys_dept id 存在；空数组=解绑等价 DELETE
- resolve_scope：dept 类型子树展开（sys_dept 递归 CTE，2016 RTM 支持）；
  请求级缓存（调用方传入 dict[(user_id, ds_id)]，单次请求内一次计算；
  超时/跨请求不缓存——绑定即生效 N 秒延迟不可接受，A1② 解绑即恢复）
"""
from __future__ import annotations

import json
import logging
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text as sa_text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.errors import BizCode, BizError
from app.models.datasource import Datasource, DatasourceView
from app.models.org import SysDept
from app.models.scope import UserDataScope
from app.schemas.common import iso_z
from app.services.audit_service import write_audit
from app.services.datasource_engine import engine_registry

logger = logging.getLogger(__name__)

SCOPE_TYPES = ("stock", "dept")
_OPTIONS_LIMIT = 500  # 范围候选值集截断（契约 §7.3：行数 ≤500）


def _parse_scope_values(scope_json: Optional[str]) -> List[Any]:
    """scope_json 解析（ISJSON 约束兜底防御：解析失败按空数组）。"""
    if not scope_json:
        return []
    try:
        parsed = json.loads(scope_json)
    except ValueError:
        return []
    return parsed if isinstance(parsed, list) else []


def _parse_scope_columns(scope_column_json: Optional[str]) -> Dict[str, str]:
    """datasource_view.scope_column_json 解析（{"stock":"仓库"}；失败按未登记）。"""
    if not scope_column_json:
        return {}
    try:
        parsed = json.loads(scope_column_json)
    except ValueError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {str(k): str(v) for k, v in parsed.items() if k in SCOPE_TYPES and v}


def registered_scope_mappings(db: Session, ds_id: int) -> Dict[str, Dict[str, str]]:
    """该数据源 active 视图的范围列登记映射 {规范化视图名: {"stock":列, "dept":列}}。

    执行期注入唯一数据源（template_executor 一次查询消费）；未登记视图不在映射内
    （未登记零改写，D10-15）。
    """
    views = (
        db.query(DatasourceView)
        .filter(
            DatasourceView.datasource_id == ds_id,
            DatasourceView.status == "active",
            DatasourceView.scope_column_json.isnot(None),
        )
        .all()
    )
    mappings: Dict[str, Dict[str, str]] = {}
    for view in views:
        mapping = _parse_scope_columns(view.scope_column_json)
        if mapping:
            mappings[str(view.view_name).lower()] = mapping
    return mappings


def _get_ds_or_404(db: Session, ds_id: int) -> Datasource:
    ds = db.get(Datasource, ds_id)
    if ds is None or ds.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "数据源不存在", 404)
    return ds


class _FixedUser:
    """单用户固定 admin 上下文（sys_user 表已退场）。"""

    id = 1
    tenant_id = 1
    username = "admin"
    name = "admin"
    dept_id = None
    company_id = None
    group_id = None
    status = "active"


def _get_user_or_404(db: Session, user_id: int) -> "_FixedUser":
    # 单用户口径：恒为 admin(1)；传入其他 id 一律按 admin 处理
    return _FixedUser()


# ---------------------------------------------------------------------------
# 范围候选（契约 §7.3 scope-options）
# ---------------------------------------------------------------------------


def _stock_candidates(db: Session, ds: Datasource) -> List[str]:
    """stock 候选值：该数据源已登记范围列的视图内 DISTINCT 范围列值（≤500 截断）。

    经 erp 只读查询（engine_registry 连接，15s timeout/READ UNCOMMITTED 顺延）；
    库不可达 → 连接类异常透传（调用方映射 50402 口径由 view_service 同族处理，
    此处直接抛 BizError 50402 保持管理面体验一致）。
    仅 mssql：范围列登记已限定 mssql（行级改写引擎专属），非 mssql 直接空表。
    """
    if ds.type != "mssql":
        return []
    views = (
        db.query(DatasourceView)
        .filter(
            DatasourceView.datasource_id == ds.id,
            DatasourceView.status == "active",
            DatasourceView.scope_column_json.isnot(None),
        )
        .all()
    )
    targets: List[Tuple[str, str]] = []  # (view_name, stock 列)
    for view in views:
        mapping = _parse_scope_columns(view.scope_column_json)
        if mapping.get("stock"):
            targets.append((str(view.view_name), mapping["stock"]))
    if not targets:
        return []
    engine = engine_registry.get_engine(ds)
    values: List[str] = []
    seen: set = set()
    truncated = False
    try:
        with engine.connect() as conn:
            for view_name, column in targets:
                quoted_view = ".".join(f"[{part}]" for part in view_name.split("."))
                rows = conn.execute(
                    sa_text(
                        f"SELECT DISTINCT [{column}] FROM {quoted_view} "
                        f"WHERE [{column}] IS NOT NULL"
                    )
                ).all()
                for row in rows:
                    text_value = str(row[0])
                    if text_value in seen:
                        continue
                    seen.add(text_value)
                    values.append(text_value)
                    if len(values) >= _OPTIONS_LIMIT:
                        truncated = True
                        break
                if truncated:
                    break
    except BizError:
        raise
    except Exception as exc:
        logger.warning("数据源 %s 范围候选查询失败：%s", ds.code, exc)
        raise BizError(
            BizCode.DS_UNREACHABLE, "数据源连接失败，请先在数据源页测试连通性", 504
        ) from exc
    return values


def scope_options(db: Session, ds_id: int, scope_type: str) -> Dict[str, Any]:
    """GET /datasources/{id}/scope-options?type=stock|dept（契约 §7.3）。"""
    ds = _get_ds_or_404(db, ds_id)
    if scope_type not in SCOPE_TYPES:
        raise BizError(BizCode.PARAM_INVALID, "type 仅支持 stock/dept", 400)
    if scope_type == "stock":
        return {"values": [{"value": v, "label": v} for v in _stock_candidates(db, ds)]}
    depts = (
        db.query(SysDept)
        .filter(SysDept.tenant_id == 1, SysDept.status == "active")
        .order_by(SysDept.sort.asc(), SysDept.id.asc())
        .all()
    )
    return {"values": [{"value": d.id, "label": d.name} for d in depts]}


# ---------------------------------------------------------------------------
# 绑定 CRUD（契约 §7.3，挂 scope:manage）
# ---------------------------------------------------------------------------


def scope_out(row: UserDataScope, ds_code: str) -> Dict[str, Any]:
    return {
        "id": int(row.id),
        "datasource_id": int(row.datasource_id),
        "datasource_code": ds_code,
        "scope_type": row.scope_type,
        "scope_values": _parse_scope_values(row.scope_json),
        "updated_at": iso_z(row.updated_at),
    }


def list_scopes(db: Session, user_id: int) -> List[Dict[str, Any]]:
    """GET /users/{id}/data-scopes（用户编辑页「数据范围」Tab 数据源）。"""
    _get_user_or_404(db, user_id)
    rows = (
        db.query(UserDataScope, Datasource.code)
        .join(Datasource, Datasource.id == UserDataScope.datasource_id)
        .filter(UserDataScope.user_id == user_id, UserDataScope.tenant_id == 1)
        .order_by(UserDataScope.id.asc())
        .all()
    )
    return [scope_out(row, str(ds_code)) for row, ds_code in rows]


def _validate_scope_values(
    db: Session, ds: Datasource, scope_type: str, values: List[Any]
) -> List[Any]:
    """值集校验（契约 §7.3）：stock=候选成员；dept=sys_dept id 存在。返回规范化值集。"""
    if scope_type == "stock":
        if not all(isinstance(v, str) and v for v in values):
            raise BizError(BizCode.PARAM_INVALID, "stock 范围值必须为非空字符串", 400)
        candidates = set(_stock_candidates(db, ds))
        if not candidates:
            raise BizError(
                BizCode.PARAM_INVALID, "该数据源未登记任何范围列视图，无法绑定仓库范围", 400
            )
        invalid = [v for v in values if v not in candidates]
        if invalid:
            # 候选值提示（≤50 个）随错误回显——对话工具 save_data_scope 的模型
            # 需据候选值集自愈重试，管理面用户也可直接看到可用值
            sample = "、".join(sorted(candidates)[:50])
            raise BizError(
                BizCode.PARAM_INVALID,
                f"范围值不在该数据源候选值集内：{invalid[0]}"
                + (f"（候选值集：{sample}）" if sample else ""),
                400,
            )
        # 去重保序
        seen: set = set()
        return [v for v in values if not (v in seen or seen.add(v))]
    # dept
    if not all(isinstance(v, int) and not isinstance(v, bool) for v in values):
        raise BizError(BizCode.PARAM_INVALID, "dept 范围值必须为部门 id 整数", 400)
    existing = {
        int(row[0])
        for row in db.query(SysDept.id)
        .filter(SysDept.tenant_id == 1, SysDept.id.in_(values))
        .all()
    }
    invalid = [v for v in values if v not in existing]
    if invalid:
        raise BizError(BizCode.PARAM_INVALID, f"部门不存在：{invalid[0]}", 400)
    seen_int: set = set()
    return [v for v in values if not (v in seen_int or seen_int.add(v))]


def bind_scope(
    db: Session, user_id: int, payload: Any, operator_id: int, operator: str, ip: str
) -> Optional[Dict[str, Any]]:
    """PUT /users/{id}/data-scopes（覆盖式：同 ds+type 唯一；空数组=解绑等价 DELETE）。

    返回绑定行；空数组解绑时返回 {"deleted": true}。审计 scope.bind（新旧值集）。
    """
    _get_user_or_404(db, user_id)
    ds = _get_ds_or_404(db, int(payload.datasource_id))
    scope_type = str(payload.scope_type)
    if scope_type not in SCOPE_TYPES:
        raise BizError(BizCode.PARAM_INVALID, "scope_type 仅支持 stock/dept", 400)
    raw_values = list(payload.scope_values or [])

    existing = (
        db.query(UserDataScope)
        .filter(
            UserDataScope.tenant_id == 1,
            UserDataScope.user_id == user_id,
            UserDataScope.datasource_id == ds.id,
            UserDataScope.scope_type == scope_type,
        )
        .first()
    )

    # 空数组=解绑（契约 §7.3）
    if not raw_values:
        if existing is None:
            raise BizError(BizCode.NOT_FOUND, "数据范围绑定不存在", 404)
        old_values = _parse_scope_values(existing.scope_json)
        db.delete(existing)
        write_audit(
            db,
            action="scope.unbind",
            user_id=operator_id,
            target=f"user:{user_id}",
            detail={"ds_id": ds.id, "scope_type": scope_type,
                    "old_values": old_values, "operator": operator},
            ip=ip,
        )
        db.commit()
        return {"deleted": True}

    values = _validate_scope_values(db, ds, scope_type, raw_values)
    old_values: List[Any] = []
    if existing is None:
        row = UserDataScope(
            user_id=user_id,
            datasource_id=ds.id,
            scope_type=scope_type,
            scope_json=json.dumps(values, ensure_ascii=False),
            created_by=operator_id,
        )
        db.add(row)
    else:
        row = existing
        old_values = _parse_scope_values(row.scope_json)
        row.scope_json = json.dumps(values, ensure_ascii=False)
        row.updated_at = utcnow()
    try:
        db.flush()
    except IntegrityError as exc:
        # 并发撞 UQ_user_scope（低频管理操作不重试）
        db.rollback()
        raise BizError(BizCode.PARAM_INVALID, "该数据范围绑定已存在，请刷新后重试", 400) from exc
    write_audit(
        db,
        action="scope.bind",
        user_id=operator_id,
        target=f"user:{user_id}",
        detail={"ds_id": ds.id, "scope_type": scope_type,
                "old_values": old_values, "new_values": values, "operator": operator},
        ip=ip,
    )
    db.commit()
    return scope_out(row, ds.code)


def unbind_scope(
    db: Session, user_id: int, scope_id: int, operator_id: int, operator: str, ip: str
) -> None:
    """DELETE /users/{id}/data-scopes/{scope_id}（解绑即恢复不过滤，D10-4）。"""
    _get_user_or_404(db, user_id)
    row = db.get(UserDataScope, scope_id)
    if row is None or row.user_id != user_id or row.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "数据范围绑定不存在", 404)
    old_values = _parse_scope_values(row.scope_json)
    db.delete(row)
    write_audit(
        db,
        action="scope.unbind",
        user_id=operator_id,
        target=f"user:{user_id}",
        detail={"ds_id": int(row.datasource_id), "scope_type": row.scope_type,
                "old_values": old_values, "operator": operator},
        ip=ip,
    )
    db.commit()


def bind_scope_from_tool(db: Session, operator: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    """save_data_scope 对话工具执行侧（2026-10-03）。

    授权=操作者持 scope:manage（与管理面 PUT /users/{id}/data-scopes 同一权限点，
    非持权者装配期不下发 schema，此处执行层第二道复核）；按用户名解析目标用户，
    覆盖式绑定复用 bind_scope 既有校验链（stock 候选值集 live 校验 / dept id
    存在性 / 审计 scope.bind 新旧值集）。
    """
    if "scope:manage" not in (getattr(operator, "permissions", None) or set()):
        raise BizError(BizCode.PERMISSION_DENIED, "登记数据权限需要 scope:manage 权限", 403)
    user_name = str(args.get("user_name") or "").strip()
    if not user_name:
        raise BizError(BizCode.PARAM_INVALID, "user_name 必填", 400)
    target = None  # 单用户：用户名定位退场（admin 即唯一主体）
    if target is None:
        raise BizError(BizCode.NOT_FOUND, f"用户不存在：{user_name}", 404)
    payload = SimpleNamespace(
        datasource_id=int(args["datasource_id"]),
        scope_type=str(args.get("scope_type") or ""),
        scope_values=args.get("scope_values") or [],
    )
    result = bind_scope(
        db, int(target.id), payload, int(operator.id), str(operator.username), "chat-tool"
    )
    return {"target_user": user_name, "target_user_id": int(target.id), **result}


# ---------------------------------------------------------------------------
# 执行期解析（注入唯一数据面；dept 子树展开 + 请求级缓存）
# ---------------------------------------------------------------------------


def _expand_dept_subtree(db: Session, dept_ids: List[int]) -> List[int]:
    """dept 值集子树展开（sys_dept 递归 CTE，2016 RTM 支持；含自身）。"""
    if not dept_ids:
        return []
    anchors = ",".join(str(int(v)) for v in dept_ids)  # 纯 int 白名单，无注入面
    rows = db.execute(
        sa_text(
            "WITH sub AS ("
            f"SELECT id FROM dbo.sys_dept WHERE tenant_id = 1 AND id IN ({anchors}) "
            "UNION ALL "
            "SELECT d.id FROM dbo.sys_dept d JOIN sub s ON d.parent_id = s.id"
            ") SELECT DISTINCT id FROM sub"
        )
    ).all()
    return [int(row[0]) for row in rows]


def resolve_scope(
    db: Session,
    user_id: int,
    ds_id: int,
    cache: Optional[Dict[Tuple[int, int], Optional[Dict[str, List[Any]]]]] = None,
) -> Optional[Dict[str, List[Any]]]:
    """解析用户在该数据源的生效范围。返回 {"stock":[...],"dept":[...]}（仅含已绑定类型）。

    无任何绑定 → None（调用方按「未绑定零改写」处理，向后兼容）。
    绑定行存在但值集为空 → 对应类型为空列表（执行期 1=0 零行 fail-closed，D10-14③）。
    请求级缓存：调用方传入 cache=dict() 时按 (user_id, ds_id) 单次请求内一次计算；
    跨请求不缓存（绑定即生效，解绑即恢复）。
    """
    key = (int(user_id), int(ds_id))
    if cache is not None and key in cache:
        return cache[key]
    rows = (
        db.query(UserDataScope)
        .filter(
            UserDataScope.tenant_id == 1,
            UserDataScope.user_id == user_id,
            UserDataScope.datasource_id == ds_id,
        )
        .all()
    )
    result: Optional[Dict[str, List[Any]]] = None
    for row in rows:
        values = _parse_scope_values(row.scope_json)
        if result is None:
            result = {}
        if row.scope_type == "dept":
            result["dept"] = _expand_dept_subtree(db, values)
        elif row.scope_type == "stock":
            result["stock"] = [str(v) for v in values]
    if cache is not None:
        cache[key] = result
    return result
