"""语义视图服务（迭代 3 / 契约 §7.3）：注册 / 注销 / 列表 / 列实时读 / 从库扫描。

注册制（R3-05/R3-06，D3-5①②）：
- view_name 两段式正则白名单（schema 层已校验，服务层复核防线不松）；
- 同库同名 active 已存在 → 40001「该视图已注册」（并发撞过滤唯一索引同口径，R5）；
- 目标库 OBJECTPROPERTY(OBJECT_ID(?), 'IsView')=1 核验（防同名表冒名）；
- 注册时抓 INFORMATION_SCHEMA.COLUMNS 快照入 columns_json；
- 注销=软删（status='unregistered' + unregistered_at，过滤唯一索引下可重注册，D3-8）；
- 列接口=实时读（不读快照）；视图已被 DBA 删库 → 40401 特定文案；
- 扫描失败不阻塞手工录入：200 + {"view_names":[], "scan_error":true}（R3-15）。

审计 action：datasource.view_register / datasource.view_unregister（不含凭据）。
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

import pyodbc
from sqlalchemy import select
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy import text as sa_text

from app.core.database import utcnow
from app.core.dpapi import DpapiError
from app.core.errors import BizCode, BizError
from app.models.datasource import Datasource, DatasourceView
from app.schemas.common import iso_z
from app.schemas.datasource import ViewIn
from app.services.audit_service import write_audit
from app.services.datasource_engine import engine_registry

logger = logging.getLogger(__name__)

# SQL 类型视图名严格复核（schema 层 pattern 已放宽以容纳 api 端点路径，防线收在服务层）
_SQL_VIEW_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}(\.[A-Za-z_][A-Za-z0-9_]{0,127})?$")


def _dpapi_guard(exc: DpapiError) -> BizError:
    """凭据解密失败（账户上下文失配，R1）→ 50000 运维级文案，堆栈仅落服务端日志。"""
    logger.error("数据源凭据解密失败（须以 NSSM 服务同账户重置凭据）：%s", exc)
    return BizError(BizCode.INTERNAL_ERROR, "数据源凭据解密失败，请联系管理员重置凭据", 500)


def _connect_erp(ds: Datasource) -> Connection:
    """取 engine 并建立到目标库的连接（视图相关路径统一入口，D-QA-01）。

    连接类失败（错密码/错端口/库不可达等，SQLAlchemy DBAPIError 或裸 pyodbc.Error）
    → 50402「数据源连接失败，请先在数据源页测试连通性」；原始错误仅进服务端日志
    （脱敏口径与连接测试一致）；凭据解密失败 → 50000 运维文案（R1）。
    """
    try:
        engine = engine_registry.get_engine(ds)
        return engine.connect()
    except DpapiError as exc:
        raise _dpapi_guard(exc) from exc
    except (DBAPIError, pyodbc.Error) as exc:
        orig = getattr(exc, "orig", exc)
        state = str(orig.args[0]) if getattr(orig, "args", None) else ""
        logger.warning("数据源 %s 目标库连接失败：state=%s %s", ds.code, state, exc)
        raise BizError(
            BizCode.DS_UNREACHABLE, "数据源连接失败，请先在数据源页测试连通性", 504
        ) from exc


# ---------------------------------------------------------------------------
# 序列化（白名单）
# ---------------------------------------------------------------------------


def _parse_columns(columns_json: Optional[str]) -> Optional[List[Dict[str, Any]]]:
    """columns_json 快照解析（契约：解析失败置 null 不报错）。"""
    if not columns_json:
        return None
    try:
        parsed = json.loads(columns_json)
        if not isinstance(parsed, list):
            return None
        return parsed
    except ValueError:
        return None


def _parse_scope_columns(scope_column_json: Optional[str]) -> Optional[Dict[str, str]]:
    """scope_column_json 解析（迭代 10 / D10-15；解析失败置 null 不报错）。"""
    if not scope_column_json:
        return None
    try:
        parsed = json.loads(scope_column_json)
    except ValueError:
        return None
    if not isinstance(parsed, dict):
        return None
    return {str(k): str(v) for k, v in parsed.items()}


def view_out(view: DatasourceView) -> Dict[str, Any]:
    """已注册视图对象输出（契约 §7.3 列表项口径；迭代 10 +scope_column 登记映射）。"""
    return {
        "id": view.id,
        "view_name": view.view_name,
        "display_name": view.display_name,
        "description": view.description,
        "columns": _parse_columns(view.columns_json),
        "scope_column": _parse_scope_columns(view.scope_column_json),
        "status": view.status,
        "registered_at": iso_z(view.registered_at),
        "unregistered_at": iso_z(view.unregistered_at),
    }


def _get_ds_or_404(db: Session, ds_id: int) -> Datasource:
    ds = db.get(Datasource, ds_id)
    if ds is None or ds.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "数据源或视图不存在", 404)
    return ds


def _get_active_view_or_404(db: Session, ds_id: int, vid: int) -> DatasourceView:
    view = db.get(DatasourceView, vid)
    if view is None or view.datasource_id != ds_id or view.status != "active":
        raise BizError(BizCode.NOT_FOUND, "数据源或视图不存在", 404)
    return view


# ---------------------------------------------------------------------------
# 目标库元数据读取（经 engine 注册表，D3-3）
# ---------------------------------------------------------------------------


def _default_schema(ds: Datasource) -> str:
    """SQL 类型默认 schema（mysql=库名；pg=public；mssql 不走此路径）。"""
    if ds.type == "mysql":
        return ds.database_name or "public"
    return "public"


def _resolve_view_in_db(ds: Datasource, view_name: str) -> Optional[Tuple[str, str]]:
    """库内核验视图存在且为 VIEW 对象。返回 (schema, name)；不存在/非 VIEW 返回 None。

    连接经 _connect_erp 统一入口（连接类失败 50402，D-QA-01）。
    mssql 走 sys.objects/OBJECTPROPERTY；mysql/postgresql 走 information_schema.VIEWS
    （单段名落默认 schema：mysql=库名、pg=public）。
    """
    if ds.type != "mssql":
        parts = view_name.split(".") if view_name else []
        if len(parts) == 2:
            schema, name = parts[0], parts[1]
        else:
            schema, name = _default_schema(ds), view_name or ""
        if not name:
            return None
        with _connect_erp(ds) as conn:
            row = conn.execute(
                sa_text(
                    "SELECT TABLE_SCHEMA, TABLE_NAME FROM INFORMATION_SCHEMA.VIEWS "
                    "WHERE TABLE_SCHEMA = :s AND TABLE_NAME = :t"
                ),
                {"s": schema, "t": name},
            ).first()
        if row is None:
            return None
        return str(row[0]), str(row[1])

    with _connect_erp(ds) as conn:
        object_id = conn.execute(
            sa_text("SELECT OBJECT_ID(:vn)"), {"vn": view_name}
        ).scalar()
        if object_id is None:
            return None
        is_view = conn.execute(
            sa_text("SELECT OBJECTPROPERTY(:oid, 'IsView')"), {"oid": object_id}
        ).scalar()
        if is_view != 1:
            return None
        row = conn.execute(
            sa_text(
                "SELECT s.name, o.name FROM sys.objects o "
                "JOIN sys.schemas s ON s.schema_id = o.schema_id WHERE o.object_id = :oid"
            ),
            {"oid": object_id},
        ).first()
        if row is None:
            return None
        return str(row[0]), str(row[1])


def _fetch_columns(ds: Datasource, schema: str, table: str) -> List[Dict[str, Any]]:
    """INFORMATION_SCHEMA.COLUMNS 列元数据（含 schema 过滤，按 ORDINAL_POSITION 排序）。

    连接经 _connect_erp 统一入口（连接类失败 50402，D-QA-01）。
    """
    with _connect_erp(ds) as conn:
        rows = conn.execute(
            sa_text(
                "SELECT COLUMN_NAME, DATA_TYPE, IS_NULLABLE, ORDINAL_POSITION "
                "FROM INFORMATION_SCHEMA.COLUMNS "
                "WHERE TABLE_SCHEMA = :s AND TABLE_NAME = :t "
                "ORDER BY ORDINAL_POSITION"
            ),
            {"s": schema, "t": table},
        ).all()
    return [
        {
            "name": str(row[0]),
            "data_type": str(row[1]),
            "is_nullable": str(row[2]).upper() == "YES",
            "ordinal": int(row[3]),
        }
        for row in rows
    ]


# ---------------------------------------------------------------------------
# 注册 / 注销 / 列表
# ---------------------------------------------------------------------------


def list_views(db: Session, ds_id: int, include_unregistered: bool = False) -> Dict[str, Any]:
    """已注册视图列表（默认仅 active；include_unregistered=1 含历史，供审计对照）。"""
    _get_ds_or_404(db, ds_id)
    stmt = select(DatasourceView).where(DatasourceView.datasource_id == ds_id)
    if not include_unregistered:
        stmt = stmt.where(DatasourceView.status == "active")
    items = list(db.scalars(stmt.order_by(DatasourceView.id)).all())
    return {"items": [view_out(view) for view in items]}


def _validate_scope_columns(
    db: Session, ds_id: int, view_name: str,
    scope_columns: Dict[str, str], columns: List[Dict[str, Any]],
) -> None:
    """范围列登记校验（迭代 10 / D10-15，登记期 fail-closed 第一道）。

    ① 声明列名必须 ∈ columns_json 已登记列名（大小写不敏感）→ 否则 40001；
    ② 存量模板三段式引用检测：模板 sql_text 掩码文本含 `视图名.` 三段式 →
       拒登记 40001 并列出冲突模板（行级过滤改写无法处理三段式列引用形态，
       D10-14 fail-closed① 的登记期前置拦截）。
    """
    import re as _re

    from app.models.template import SqlTemplate
    from app.services.template_executor import _mask_literals

    known = {str(col["name"]).lower() for col in columns}
    for scope_type, column in sorted(scope_columns.items()):
        if str(column).lower() not in known:
            raise BizError(
                BizCode.PARAM_INVALID,
                f"范围列 [{column}] 不在视图已登记列名集合内（{scope_type}）", 400,
            )
    normalized = view_name.lower()
    pattern = _re.compile(_re.escape(normalized) + r"\s*\.", _re.IGNORECASE)
    conflicts: List[str] = []
    templates = (
        db.query(SqlTemplate)
        .filter(SqlTemplate.datasource_id == ds_id)
        .order_by(SqlTemplate.id.asc())
        .all()
    )
    for template in templates:
        if pattern.search(_mask_literals(template.sql_text).lower()):
            conflicts.append(str(template.code))
    if conflicts:
        raise BizError(
            BizCode.PARAM_INVALID,
            f"存在三段式引用该视图的模板，拒绝登记范围列：{', '.join(conflicts)}", 400,
        )


def _probe_api_columns(ds: Datasource, path: str) -> List[Dict[str, Any]]:
    """API 端点注册探针：带鉴权 GET 一次，成功响应的前几行键名 → 列快照。

    失败一律 40001（路径不可用不能入库）：鉴权失败/404/≥400/非 JSON/无数据行
    分别给可执行文案；原始错误仅进服务端日志。
    """
    import httpx

    from app.services.datasource_service import _api_probe_headers
    from app.services.preview_executor import _api_extract_rows

    base = str(ds.host or "").rstrip("/")
    url = f"{base}/{path.lstrip('/')}"
    try:
        headers = _api_probe_headers(ds)
    except DpapiError as exc:
        raise _dpapi_guard(exc) from exc
    try:
        resp = httpx.get(url, headers=headers, timeout=5.0, follow_redirects=True)
    except Exception as exc:  # noqa: BLE001 —— 网络/超时归不可达，原始异常仅进日志
        logger.warning("API 端点注册探针网络失败：%s%s %s", base, path, exc)
        raise BizError(
            BizCode.PARAM_INVALID,
            f"端点 {url} 无法访问（网络不通或超时），请确认 Base URL 与网络连通性",
            400,
        ) from exc
    if resp.status_code in (401, 403):
        raise BizError(
            BizCode.PARAM_INVALID,
            f"端点 {url} 鉴权失败（401/403），请在数据源页核对鉴权方式与令牌/账号",
            400,
        )
    if resp.status_code == 404:
        raise BizError(BizCode.PARAM_INVALID, f"端点 {url} 不存在（404），请核对端点路径", 400)
    if resp.status_code >= 400:
        raise BizError(
            BizCode.PARAM_INVALID,
            f"端点 {url} 返回 HTTP {resp.status_code}，请确认端点可用性",
            400,
        )
    try:
        payload = resp.json()
    except ValueError as exc:
        raise BizError(
            BizCode.PARAM_INVALID, f"端点 {url} 返回的不是 JSON，无法登记为端点", 400
        ) from exc
    rows = _api_extract_rows(payload)
    dict_rows = [r for r in rows if isinstance(r, dict)]
    if not dict_rows:
        raise BizError(
            BizCode.PARAM_INVALID,
            f"端点 {url} 响应中未识别到数据行（支持 data/items/list/rows/records/result"
            " 键下的对象数组、对象或标量），无法生成列快照",
            400,
        )
    seen: List[str] = []
    for row in dict_rows[:50]:
        for key in row.keys():
            key = str(key)
            if key not in seen:
                seen.append(key)
    return [
        {"name": key, "data_type": "unknown", "is_nullable": True, "ordinal": idx}
        for idx, key in enumerate(seen)
    ]


def register_view(
    db: Session, ds_id: int, payload: ViewIn, operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    """注册视图：重名 40001 → 库内 IsView 核验 40001 → 列快照入库 → 审计。

    迭代 10（D10-15）：可选 scope_column_json 范围列登记——声明列名 ∈ columns_json
    校验 + 存量模板三段式冲突检测（冲突拒登记并列模板）。
    多类型（2026-09-23）：api 类型登记端点路径（探针实测可用 → 响应键名生成列快照，
    不支持范围列）；mysql/pg 库内核验走 information_schema；范围列仅 mssql 开放
    （行级改写引擎为 mssql 专属）。
    """
    ds = _get_ds_or_404(db, ds_id)

    if ds.type == "api":
        from app.services.preview_executor import _validate_api_path

        path = _validate_api_path(payload.view_name)
        if payload.scope_column_json and any(
            v for v in (payload.scope_column_json or {}).values()
        ):
            raise BizError(
                BizCode.PARAM_INVALID, "API 接入端点不支持行级范围列登记", 400
            )
        columns = _probe_api_columns(ds, path)
        view = DatasourceView(
            datasource_id=ds_id,
            view_name=path,
            display_name=payload.display_name,
            description=payload.description,
            columns_json=json.dumps(columns, ensure_ascii=False),
            scope_column_json=None,
            status="active",
            registered_by=operator_id,
        )
        db.add(view)
        try:
            db.flush()
        except IntegrityError as exc:
            db.rollback()
            raise BizError(BizCode.PARAM_INVALID, "该视图已注册", 400) from exc
        write_audit(
            db,
            action="datasource.view_register",
            user_id=operator_id,
            target=f"datasource:{ds.code}",
            detail={
                "ds_id": ds_id,
                "view_id": view.id,
                "view_name": view.view_name,
                "display_name": view.display_name,
                "column_count": len(columns),
                "scope_column": None,
                "operator": operator,
            },
            ip=ip,
        )
        db.commit()
        return view_out(view)

    if not _SQL_VIEW_NAME_RE.fullmatch(payload.view_name or ""):
        raise BizError(
            BizCode.PARAM_INVALID,
            "视图名格式不合法（仅允许字母/下划线开头的标识符，至多含一段 schema 前缀）",
            400,
        )

    exists = db.scalar(
        select(DatasourceView).where(
            DatasourceView.datasource_id == ds_id,
            DatasourceView.view_name == payload.view_name,
            DatasourceView.status == "active",
        )
    )
    if exists is not None:
        raise BizError(BizCode.PARAM_INVALID, "该视图已注册", 400)

    resolved = _resolve_view_in_db(ds, payload.view_name)
    if resolved is None:
        raise BizError(BizCode.PARAM_INVALID, "库中未找到该视图", 400)
    schema, table = resolved

    columns = _fetch_columns(ds, schema, table)
    scope_columns: Optional[Dict[str, str]] = None
    if payload.scope_column_json:
        scope_columns = {str(k): str(v) for k, v in payload.scope_column_json.items() if v}
        if scope_columns:
            if ds.type != "mssql":
                # 行级过滤改写引擎（template_executor）为 mssql 专属，非 mssql 不开放范围列
                raise BizError(
                    BizCode.PARAM_INVALID, "行级范围列登记仅支持 SQL Server 类型数据源", 400
                )
            _validate_scope_columns(db, ds_id, payload.view_name, scope_columns, columns)
        else:
            scope_columns = None
    view = DatasourceView(
        datasource_id=ds_id,
        view_name=payload.view_name,
        display_name=payload.display_name,
        description=payload.description,
        columns_json=json.dumps(columns, ensure_ascii=False),
        scope_column_json=(
            json.dumps(scope_columns, ensure_ascii=False) if scope_columns else None
        ),
        status="active",
        registered_by=operator_id,
    )
    db.add(view)
    try:
        db.flush()
    except IntegrityError as exc:
        # 并发注册撞过滤唯一索引 UX_dsv_active（R5：低频操作不重试）
        db.rollback()
        raise BizError(BizCode.PARAM_INVALID, "该视图已注册", 400) from exc
    write_audit(
        db,
        action="datasource.view_register",
        user_id=operator_id,
        target=f"datasource:{ds.code}",
        detail={
            "ds_id": ds_id,
            "view_id": view.id,
            "view_name": view.view_name,
            "display_name": view.display_name,
            "column_count": len(columns),
            "scope_column": scope_columns,
            "operator": operator,
        },
        ip=ip,
    )
    db.commit()
    return view_out(view)


def unregister_view(
    db: Session, ds_id: int, vid: int, operator_id: int, operator: str, ip: str
) -> None:
    """注销视图（软删：status='unregistered' + unregistered_at；此后预览/列接口 40401）。"""
    ds = _get_ds_or_404(db, ds_id)
    view = _get_active_view_or_404(db, ds_id, vid)
    view.status = "unregistered"
    view.unregistered_at = utcnow()
    write_audit(
        db,
        action="datasource.view_unregister",
        user_id=operator_id,
        target=f"datasource:{ds.code}",
        detail={
            "ds_id": ds_id,
            "view_id": view.id,
            "view_name": view.view_name,
            "operator": operator,
        },
        ip=ip,
    )
    db.commit()


# ---------------------------------------------------------------------------
# 列实时读 / 从库扫描
# ---------------------------------------------------------------------------


def get_columns(db: Session, ds_id: int, vid: int) -> Dict[str, Any]:
    """列元数据实时读（R3-06：INFORMATION_SCHEMA.COLUMNS 现查，不读快照）。

    api 类型返回注册探针生成的列快照（端点无库内列元数据可现查）。
    """
    ds = _get_ds_or_404(db, ds_id)
    view = _get_active_view_or_404(db, ds_id, vid)
    if ds.type == "api":
        return {"columns": _parse_columns(view.columns_json) or []}
    resolved = _resolve_view_in_db(ds, view.view_name)
    if resolved is None:
        raise BizError(BizCode.NOT_FOUND, "视图在库中已不存在，请注销后重新注册", 404)
    schema, table = resolved
    return {"columns": _fetch_columns(ds, schema, table)}


def scan_views(db: Session, ds_id: int) -> Dict[str, Any]:
    """从库扫描视图名列表（R3-15：仅名列表不取数据；失败不阻塞手工录入）。

    mssql 走 sys.views；mysql/postgresql 走 information_schema.VIEWS（默认 schema，
    mysql=库名、pg=public）；api 无库可扫，返回已登记端点。
    """
    ds = _get_ds_or_404(db, ds_id)
    if ds.type == "api":
        names = list(
            db.scalars(
                select(DatasourceView.view_name).where(
                    DatasourceView.datasource_id == ds_id,
                    DatasourceView.status == "active",
                )
            ).all()
        )
        return {"view_names": [str(n) for n in names]}
    try:
        engine = engine_registry.get_engine(ds)
        with engine.connect() as conn:
            if ds.type == "mssql":
                names = [
                    str(row[0])
                    for row in conn.execute(
                        sa_text(
                            "SELECT s.name + '.' + v.name FROM sys.views v "
                            "JOIN sys.schemas s ON s.schema_id = v.schema_id ORDER BY 1"
                        )
                    ).all()
                ]
            else:
                if ds.type == "mysql":
                    schema = ds.database_name or "public"
                else:
                    schema = "public"
                names = [
                    str(row[0])
                    for row in conn.execute(
                        sa_text(
                            "SELECT TABLE_NAME FROM INFORMATION_SCHEMA.VIEWS "
                            "WHERE TABLE_SCHEMA = :s ORDER BY 1"
                        ),
                        {"s": schema},
                    ).all()
                ]
        return {"view_names": names}
    except Exception:
        # 扫描失败（库不可达/凭据失效等）：200 + scan_error，原始异常仅进服务端日志
        logger.warning("数据源 %s 从库扫描失败", ds.code, exc_info=True)
        return {"view_names": [], "scan_error": True}
