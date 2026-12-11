"""数据源服务（迭代 3 / 契约 §7.2）：CRUD + 连接测试 + 懒心跳回写 + 审计。

要点：
- 序列化白名单（共享约定 16）：datasource_out 显式列举字段，永不含
  password / conn_json_encrypted（A1④）；
- 凭据：conn JSON 整体 DPAPI 加密（D3-2）；编辑时 password 缺省/空串=保持、
  非空=整体重置（D5）；任何连接配置变更 → status 复位 untested + 懒心跳列清空
  + engine invalidate（D3-3/D3-11）；
- 删除=物理删除 + 其下 datasource_view 行同事务物理删除（D3-8），
  审计 detail 含被删视图清单；
- 连接测试（D3-4）：一次性 pyodbc 连接（login timeout=5s + SELECT 1 探活，
  conn.timeout=5），三分类 reason_code=unreachable/auth_failed/db_denied；
  成功/失败均回写 status/last_test_at/last_test_reason（懒心跳，R3-12）；
  原始异常仅进服务端日志，响应体仅 {success, latency_ms, reason_code}；
- 审计 action：datasource.create/update/delete/test（detail 不含凭据，共享约定 20）。
"""
from __future__ import annotations

import base64
import json
import logging
import re
import time
from typing import Any, Dict, List, Optional, Set

import pyodbc
from sqlalchemy import create_engine, delete, func, select, text as sa_text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.core.database import utcnow
from app.core.dpapi import DpapiError, protect, unprotect
from app.core.errors import BizCode, BizError
from app.models.datasource import Datasource, DatasourceGrant, DatasourceTableReg, DatasourceView
from app.models.template import SqlTemplate
from app.schemas.common import iso_z
from app.schemas.datasource import DatasourceIn, DatasourceUpdateIn
from app.services.audit_service import write_audit
from app.services.datasource_engine import (
    build_pyodbc_connect_str,
    build_sqlalchemy_url,
    engine_registry,
)
from app.services.preview_executor import _validate_table_name

logger = logging.getLogger(__name__)

# 连接测试 reason_code 三分类（D3-4）
REASON_UNREACHABLE = "unreachable"
REASON_AUTH_FAILED = "auth_failed"
REASON_DB_DENIED = "db_denied"

# 触发 status 复位 + engine invalidate 的连接配置字段（remark 不属于配置变更）
_CONN_FIELDS = ("host", "port", "database", "auth_type", "username")


# ---------------------------------------------------------------------------
# 序列化（白名单）
# ---------------------------------------------------------------------------


def datasource_out(ds: Datasource, view_count: int = 0, grant_count: int = 0) -> Dict[str, Any]:
    """数据源对象输出（契约 §7.2 列表项口径；显式白名单，永不含凭据字段）。"""
    return {
        "id": ds.id,
        "name": ds.name,
        "code": ds.code,
        "type": ds.type,
        "host": ds.host,
        "port": ds.port,
        "database": ds.database_name,
        "auth_type": ds.auth_type,
        "username": ds.username,
        "readonly": bool(ds.readonly),
        "status": ds.status,
        "last_test_at": iso_z(ds.last_test_at),
        "last_test_reason": ds.last_test_reason,
        "remark": ds.remark,
        "view_count": view_count,
        "grant_count": int(grant_count),
        "created_at": iso_z(ds.created_at),
        "updated_at": iso_z(ds.updated_at),
    }


def _get_ds_or_404(db: Session, ds_id: int) -> Datasource:
    ds = db.get(Datasource, ds_id)
    if ds is None or ds.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "数据源或视图不存在", 404)
    return ds


# ---------------------------------------------------------------------------
# 查询
# ---------------------------------------------------------------------------


def list_datasources(db: Session) -> Dict[str, Any]:
    """数据源列表（D3-11：纯读缓存列，不触发测试；view_count=active 视图数；grant_count=授权数）。"""
    items = list(
        db.scalars(select(Datasource).where(Datasource.tenant_id == 1).order_by(Datasource.id)).all()
    )
    counts = dict(
        db.execute(
            select(DatasourceView.datasource_id, func.count())
            .where(DatasourceView.status == "active")
            .group_by(DatasourceView.datasource_id)
        ).all()
    )
    grant_counts = dict(
        db.execute(
            select(DatasourceGrant.datasource_id, func.count())
            .group_by(DatasourceGrant.datasource_id)
        ).all()
    )
    return {
        "items": [
            datasource_out(ds, int(counts.get(ds.id, 0)), int(grant_counts.get(ds.id, 0)))
            for ds in items
        ]
    }


def get_datasource(db: Session, ds_id: int) -> Dict[str, Any]:
    """数据源详情（同列表项口径，40401 不存在）。"""
    ds = _get_ds_or_404(db, ds_id)
    view_count = db.scalar(
        select(func.count())
        .select_from(DatasourceView)
        .where(DatasourceView.datasource_id == ds.id, DatasourceView.status == "active")
    )
    grant_count = db.scalar(
        select(func.count()).select_from(DatasourceGrant).where(DatasourceGrant.datasource_id == ds.id)
    )
    return datasource_out(ds, int(view_count or 0), int(grant_count or 0))


def datasource_options(db: Session) -> Dict[str, Any]:
    """数据源+视图候选（018，迭代 12；采集任务绑定面，挂 datasource:read 非管理闸）。

    仅列 active 视图（采集查询面=视图白名单，未启用视图不可绑）；纯读缓存列，
    不触发连接测试（D3-11 同口径）。
    """
    ds_rows = list(
        db.scalars(select(Datasource).where(Datasource.tenant_id == 1).order_by(Datasource.id)).all()
    )
    view_rows = list(
        db.scalars(
            select(DatasourceView).where(DatasourceView.status == "active").order_by(DatasourceView.id)
        ).all()
    )
    views_by_ds: Dict[int, List[Dict[str, Any]]] = {}
    for v in view_rows:
        views_by_ds.setdefault(int(v.datasource_id), []).append(
            {"id": int(v.id), "name": v.view_name}
        )
    return {
        "items": [
            {
                "id": int(ds.id),
                "name": ds.name,
                "views": views_by_ds.get(int(ds.id), []),
            }
            for ds in ds_rows
        ]
    }


# ---------------------------------------------------------------------------
# 凭据组装与加密（D3-2/D3-10 同构）
# ---------------------------------------------------------------------------


def _build_conn_json(
    *, host: str, port: int, database: str, auth_type: str,
    username: Optional[str], password: str,
) -> str:
    return json.dumps(
        {
            "host": host,
            "port": port,
            "database": database,
            "auth_type": auth_type,
            "username": username,
            "password": password,
        },
        ensure_ascii=False,
    )


def _decrypt_password(ds: Datasource) -> str:
    """从既有密文取回密码（编辑保持密码/配置变更重组密文用，仅内存）。"""
    plain = unprotect(ds.conn_json_encrypted)
    try:
        return str(json.loads(plain.decode("utf-8")).get("password", ""))
    finally:
        plain = b""


def _validate_type_and_auth(type_: str, auth_type: str) -> None:
    """类型枚举与认证方式校验（多类型 2026-09-23：契约 §7.2 均为 40001）。

    - SQL 类（mssql/mysql/postgresql）：认证固定 sql 账号密码（windows 仍预留禁选）；
    - api：认证 none/bearer/basic（bearer 用 password 存 token，basic 用 username+password）。
    """
    if type_ not in ("mssql", "mysql", "postgresql", "api", "sqlite"):
        raise BizError(BizCode.PARAM_INVALID, "数据源类型不合法", 400)
    if type_ == "api":
        if auth_type not in ("none", "bearer", "basic"):
            raise BizError(BizCode.PARAM_INVALID, "API 数据源认证方式不合法（none/bearer/basic）", 400)
        return
    if type_ == "sqlite":
        # 本地 SQLite 库文件（2026-12-05 warehouse 落库面）：无凭据、无网络
        if auth_type != "none":
            raise BizError(BizCode.PARAM_INVALID, "SQLite 数据源无需认证方式（auth_type=none）", 400)
        return
    if auth_type == "windows":
        raise BizError(BizCode.PARAM_INVALID, "Windows 集成认证将于后续迭代开通", 400)
    if auth_type != "sql":
        raise BizError(BizCode.PARAM_INVALID, "认证方式不合法", 400)


def _validate_type_fields(
    *, type_: str, host: str, port: int, database: str,
    auth_type: str, username: Optional[str], password: Optional[str],
) -> Optional[str]:
    """按类型校验字段组合，返回 None 或首条错误文案（create 强校验 / update 合并值校验）。

    - SQL 类：host 非 URL（库名必填）；账号密码必填（mysql/pg 同 mssql 口径，防空账号）；
    - api：host 必须为 http/https Base URL；database 留空；端口不参与连接（0=未用）；
      bearer 必须给 token（存 password）；basic 必须 username+password；none 可全空。
    """
    if type_ == "sqlite":
        low = (host or "").strip().lower()
        if not low.endswith((".db", ".sqlite", ".sqlite3")):
            return "SQLite 数据源须指向库文件路径（以 .db / .sqlite / .sqlite3 结尾）"
        if database:
            return "SQLite 类型数据源无需数据库名（留空即可）"
        return None
    if type_ == "api":
        if not re.match(r"^https?://[^\s/]+", host or ""):
            return "接口地址必须以 http:// 或 https:// 开头的 Base URL"
        if database:
            return "API 类型数据源无需数据库名（留空即可）"
        if auth_type == "bearer" and not (password or "").strip():
            return "Bearer 认证须填写 Token"
        if auth_type == "basic" and (not (username or "").strip() or not (password or "")):
            return "Basic 认证须填写用户名与密码"
        return None
    # SQL 类
    if not (database or "").strip():
        return "请填写数据库名"
    if not (1 <= int(port or 0) <= 65535):
        return "端口须在 1~65535 范围内"
    if not (username or "").strip() or not (password or ""):
        return "请填写登录账号与密码"
    return None


def _api_probe_headers(ds: Datasource) -> Dict[str, str]:
    """api 数据源按 auth_type 生成请求头（凭据从密文解出，仅内存）。"""
    if ds.auth_type == "bearer":
        plain = unprotect(ds.conn_json_encrypted)
        try:
            token = str(json.loads(plain.decode("utf-8")).get("password") or "")
        finally:
            plain = b""
        return {"Authorization": f"Bearer {token}"} if token else {}
    if ds.auth_type == "basic":
        plain = unprotect(ds.conn_json_encrypted)
        try:
            conn_info = json.loads(plain.decode("utf-8"))
            user = str(conn_info.get("username") or "")
            pwd = str(conn_info.get("password") or "")
        finally:
            plain = b""
        cred = base64.b64encode(f"{user}:{pwd}".encode("utf-8")).decode("ascii")
        return {"Authorization": f"Basic {cred}"}
    return {}


def _probe_api(ds: Datasource, timeout_seconds: float) -> tuple:
    """api 连通性探测（同步）：GET {host}（Base URL），返回 (success, reason_code)。

    三分类口径：<500 且非 401/403 → ok；401/403 → auth_failed；≥500 → db_denied；
    网络/超时 → unreachable。
    """
    import httpx

    base = (ds.host or "").rstrip("/")
    try:
        resp = httpx.get(
            base + "/",
            headers=_api_probe_headers(ds),
            timeout=timeout_seconds,
            follow_redirects=True,
        )
    except httpx.TimeoutException:
        return False, "unreachable"
    except (httpx.ConnectError, httpx.NetworkError):
        return False, "unreachable"
    except Exception:  # noqa: BLE001 —— 保守归 unreachable
        return False, "unreachable"
    if resp.status_code in (401, 403):
        return False, "auth_failed"
    if resp.status_code >= 500:
        return False, "db_denied"
    if resp.status_code >= 400:
        # P0-4（现场报告 2026-12-11）：4xx=主机可达但路径不对（Base URL 带了端点或
        # 根路径 404），此前任何 <500 都亮绿灯，把「路径不对」误报成「连通」
        return False, "path_wrong"
    return True, None


def _probe_sqlite(ds: Datasource) -> tuple:
    """本地 SQLite 库探活（2026-12-05 warehouse 落库面）：文件存在 + SELECT 1。

    文件缺失 → db_denied（库不存在）；打开/查询失败 → unreachable。
    """
    from pathlib import Path

    path = Path(ds.host or "")
    if not path.is_file():
        return False, "db_denied"
    try:
        probe = create_engine(
            "sqlite:///" + str(path).replace("\\", "/"),
            poolclass=NullPool,
            connect_args={"timeout": 5},
        )
        try:
            with probe.connect() as conn:
                conn.execute(sa_text("SELECT 1"))
        finally:
            probe.dispose()
    except Exception as exc:  # noqa: BLE001
        logger.warning("SQLite 数据源 %s 探活失败：%s", ds.code, exc)
        return False, "unreachable"
    return True, None


def classify_sql_error(exc: Exception, ds_type: str) -> str:
    """mysql/postgresql 驱动异常 → reason_code 三分类（与 classify_pyodbc_error 同口径）。

    mysql：1045/access denied → auth_failed；1049/unknown database → db_denied；
    pg：28P01/password authentication failed → auth_failed；3D000/42P01/does not exist
    → db_denied；连接类（refused/timeout/Couldn't connect）→ unreachable；默认保守 unreachable。
    """
    text = str(getattr(exc, "orig", None) or exc)
    text = " ".join(text.split()).lower()
    if ds_type == "mysql":
        if "access denied" in text or " 1045" in f" {text} ":
            return REASON_AUTH_FAILED
        if "unknown database" in text or " 1049" in f" {text} ":
            return REASON_DB_DENIED
        return REASON_UNREACHABLE
    if ds_type == "postgresql":
        if "password authentication failed" in text or "28p01" in text:
            return REASON_AUTH_FAILED
        if "does not exist" in text or "3d000" in text or "42p01" in text:
            return REASON_DB_DENIED
        return REASON_UNREACHABLE
    return REASON_UNREACHABLE


def classify_pyodbc_error(exc: pyodbc.Error) -> str:
    """pyodbc 异常 → reason_code 三分类（D3-4）。

    08***（08001/08S01/HYT00 等）→ unreachable；28000 或原生 18456 → auth_failed；
    原生 4060/911（cannot open database）或 42000 系 → db_denied；未匹配默认 unreachable（保守）。

    优先级实测修正：ODBC Driver 18 对「库不存在」返回 28000 帧且同时携带原生 4060
    与 18456（登录先失败后回退默认库再失败），4060/911 比 18456 更具体，须先判
    db_denied 再判 auth_failed，否则错库名被误归为认证失败。
    """
    state = str(exc.args[0]) if exc.args else ""
    text = " ".join(str(arg) for arg in exc.args)
    if state.startswith("08") or state.startswith("HYT0"):
        return REASON_UNREACHABLE
    if "4060" in text or " 911 " in f" {text} " or state.startswith("42"):
        return REASON_DB_DENIED
    if state == "28000" or "18456" in text:
        return REASON_AUTH_FAILED
    return REASON_UNREACHABLE


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------


def create_datasource(
    db: Session, payload: DatasourceIn, operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    """新建数据源：code 唯一（40001「编码已存在」）；凭据 DPAPI 加密入库；status=untested。"""
    _validate_type_and_auth(payload.type, payload.auth_type)
    field_err = _validate_type_fields(
        type_=payload.type, host=payload.host, port=payload.port, database=payload.database or "",
        auth_type=payload.auth_type, username=payload.username, password=payload.password,
    )
    if field_err:
        raise BizError(BizCode.PARAM_INVALID, field_err, 400)
    exists = db.scalar(
        select(Datasource).where(Datasource.tenant_id == 1, Datasource.code == payload.code)
    )
    if exists is not None:
        raise BizError(BizCode.PARAM_INVALID, "编码已存在", 400)

    conn_json = _build_conn_json(
        host=payload.host,
        port=payload.port,
        database=payload.database or "",
        auth_type=payload.auth_type,
        username=payload.username,
        password=payload.password or "",
    )
    try:
        encrypted = protect(conn_json.encode("utf-8"))
    except DpapiError as exc:
        logger.error("DPAPI 加密失败（不含密钥材料）：%s", exc)
        raise BizError(BizCode.INTERNAL_ERROR, "凭据加密失败，请联系管理员", 500) from exc
    finally:
        conn_json = ""

    ds = Datasource(
        name=payload.name,
        code=payload.code,
        type=payload.type,
        host=payload.host,
        port=payload.port,
        database_name=payload.database or "",  # 列 NOT NULL；api 类型留空串（服务层已强校验）
        auth_type=payload.auth_type,
        username=payload.username,
        conn_json_encrypted=encrypted,
        status="untested",
        remark=payload.remark,
        created_by=operator_id,
    )
    db.add(ds)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise BizError(BizCode.PARAM_INVALID, "编码已存在", 400) from exc
    write_audit(
        db,
        action="datasource.create",
        user_id=operator_id,
        target=f"datasource:{ds.code}",
        detail={
            "ds_id": ds.id,
            "code": ds.code,
            "name": ds.name,
            "type": ds.type,
            "host": ds.host,
            "port": ds.port,
            "database": ds.database_name,
            "operator": operator,
        },
        ip=ip,
    )
    db.commit()
    return datasource_out(ds, 0, 0)


def update_datasource(
    db: Session, ds_id: int, payload: DatasourceUpdateIn, operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    """编辑数据源：code 不可改；password 缺省/空串=保持、非空=整体重置；
    连接配置变更 → status 复位 untested + 懒心跳列清空 + engine invalidate。"""
    ds = _get_ds_or_404(db, ds_id)
    data = payload.model_dump(exclude_unset=True)

    new_type = data.get("type", ds.type)
    new_auth = data.get("auth_type", ds.auth_type)
    _validate_type_and_auth(new_type, new_auth)

    new_password = data.pop("password", None)
    password_reset = bool(new_password)  # 空串/缺省=保持不变（D5）

    changed_fields: List[str] = []
    for field_name in ("name", "type", "host", "port", "database", "auth_type", "username", "remark"):
        if field_name not in data:
            continue
        column = "database_name" if field_name == "database" else field_name
        new_value = data[field_name]
        if getattr(ds, column) != new_value:
            setattr(ds, column, new_value)
            changed_fields.append(field_name)

    # 合并值按类型复检（多类型 2026-09-23；password 保持场景视为已设置）
    field_err = _validate_type_fields(
        type_=new_type, host=ds.host, port=int(ds.port or 0), database=ds.database_name or "",
        auth_type=new_auth, username=ds.username,
        password=(str(new_password) if password_reset else "（保持）"),
    )
    if field_err:
        db.rollback()
        raise BizError(BizCode.PARAM_INVALID, field_err, 400)

    # 连接配置字段或类型变化（type 已在上方循环中落列，以 changed_fields 判定）
    config_changed = any(field in _CONN_FIELDS or field == "type" for field in changed_fields)
    if password_reset or config_changed:
        # 重组 conn JSON 并重新加密：重置用新密码，保持用旧密码（解密仅内存）
        password = str(new_password) if password_reset else _decrypt_password(ds)
        conn_json = _build_conn_json(
            host=ds.host,
            port=ds.port,
            database=ds.database_name,
            auth_type=ds.auth_type,
            username=ds.username,
            password=password,
        )
        try:
            ds.conn_json_encrypted = protect(conn_json.encode("utf-8"))
        except DpapiError as exc:
            logger.error("DPAPI 加密失败（不含密钥材料）：%s", exc)
            raise BizError(BizCode.INTERNAL_ERROR, "凭据加密失败，请联系管理员", 500) from exc
        finally:
            conn_json = ""
            password = ""
        # 任何配置变更 → status 复位 + 懒心跳列清空 + engine 失效（D3-3/D3-11）
        ds.status = "untested"
        ds.last_test_at = None
        ds.last_test_reason = None
        engine_registry.invalidate(ds.id)

    ds.updated_at = utcnow()
    write_audit(
        db,
        action="datasource.update",
        user_id=operator_id,
        target=f"datasource:{ds.code}",
        detail={
            "ds_id": ds.id,
            "changed_fields": changed_fields,
            "password_reset": password_reset,
            "operator": operator,
        },
        ip=ip,
    )
    db.commit()
    return get_datasource(db, ds.id)


def delete_datasource(db: Session, ds_id: int, operator_id: int, operator: str, ip: str) -> None:
    """删除数据源（D3-8）：同事务物理删除其下全部 datasource_view 行 + engine invalidate。

    迭代 4 顺延：同事务物理删除其下全部 sql_template 行（FK_tpl_ds NO ACTION，
    不删则 FK 冲突；模板随数据源消亡，与视图同口径）。
    """
    ds = _get_ds_or_404(db, ds_id)
    deleted_views = list(
        db.scalars(
            select(DatasourceView.view_name).where(DatasourceView.datasource_id == ds.id)
        ).all()
    )
    deleted_templates = list(
        db.scalars(
            select(SqlTemplate.code).where(SqlTemplate.datasource_id == ds.id)
        ).all()
    )
    grant_count = int(
        db.scalar(
            select(func.count()).select_from(DatasourceGrant).where(DatasourceGrant.datasource_id == ds.id)
        )
        or 0
    )
    code = ds.code
    db.execute(delete(DatasourceGrant).where(DatasourceGrant.datasource_id == ds.id))
    db.execute(delete(DatasourceTableReg).where(DatasourceTableReg.datasource_id == ds.id))
    db.execute(delete(SqlTemplate).where(SqlTemplate.datasource_id == ds.id))
    db.execute(delete(DatasourceView).where(DatasourceView.datasource_id == ds.id))
    db.delete(ds)
    engine_registry.invalidate(ds.id)
    write_audit(
        db,
        action="datasource.delete",
        user_id=operator_id,
        target=f"datasource:{code}",
        detail={"ds_id": ds_id, "code": code, "deleted_views": deleted_views,
                "deleted_templates": deleted_templates, "deleted_grants": grant_count,
                "operator": operator},
        ip=ip,
    )
    db.commit()


# ---------------------------------------------------------------------------
# 连接测试（D3-4：5s 三分类 + 懒心跳回写）
# ---------------------------------------------------------------------------


def classify_pyodbc_error(exc: pyodbc.Error) -> str:
    """pyodbc 异常 → reason_code 三分类（D3-4）。

    08***（08001/08S01/HYT00 等）→ unreachable；28000 或原生 18456 → auth_failed；
    原生 4060/911（cannot open database）或 42000 系 → db_denied；未匹配默认 unreachable（保守）。

    优先级实测修正：ODBC Driver 18 对「库不存在」返回 28000 帧且同时携带原生 4060
    与 18456（登录先失败后回退默认库再失败），4060/911 比 18456 更具体，须先判
    db_denied 再判 auth_failed，否则错库名被误归为认证失败。
    """
    state = str(exc.args[0]) if exc.args else ""
    text = " ".join(str(arg) for arg in exc.args)
    if state.startswith("08") or state.startswith("HYT0"):
        return REASON_UNREACHABLE
    if "4060" in text or " 911 " in f" {text} " or state.startswith("42"):
        return REASON_DB_DENIED
    if state == "28000" or "18456" in text:
        return REASON_AUTH_FAILED
    return REASON_UNREACHABLE


def test_connection(
    db: Session, ds_id: int, operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    """连接测试（多类型 2026-09-23）：5s 预算 + 懒心跳回写。

    - mssql：一次性 pyodbc 连接（login timeout=5s + SELECT 1 探活，conn.timeout=5）；
    - mysql/postgresql：一次性 SQLAlchemy NullPool 连接（connect_args 5s + SELECT 1）；
    - api：httpx GET {host}/（Base URL 探活；401/403=auth_failed，≥500=db_denied，
      网络/超时=unreachable）；
    成功/失败均回写 status（connected/error）+ last_test_at + last_test_reason（懒心跳）；
    失败原始异常仅进服务端日志；响应体仅 {success, latency_ms, reason_code}。
    """
    ds = _get_ds_or_404(db, ds_id)
    started = time.monotonic()
    success = False
    reason_code: Optional[str] = None

    if ds.type == "api":
        success, reason_code = _probe_api(ds, 5.0)
    elif ds.type == "sqlite":
        success, reason_code = _probe_sqlite(ds)
    else:
        try:
            plain = unprotect(ds.conn_json_encrypted)
            try:
                conn_info = json.loads(plain.decode("utf-8"))
            finally:
                plain = b""
            if ds.type == "mssql":
                connect_str = build_pyodbc_connect_str(conn_info)
                conn_info.clear()
                # 一次性连接不走池（D3-3）：login timeout=5s 测真实连通
                probe = pyodbc.connect(connect_str, timeout=5)
                try:
                    probe.timeout = 5  # 探活语句超时（连接+SELECT 1 合计 ≤5s 预算）
                    cursor = probe.cursor()
                    cursor.execute("SELECT 1")
                    cursor.fetchone()
                finally:
                    probe.close()
            else:  # mysql / postgresql
                url = build_sqlalchemy_url(ds.type, conn_info)
                conn_info.clear()
                t = 5
                if ds.type == "mysql":
                    ca: dict = {"connect_timeout": t, "read_timeout": t, "write_timeout": t}
                else:
                    ca = {"connect_timeout": t, "options": f"-c statement_timeout={t * 1000}"}
                probe_engine = create_engine(url, poolclass=NullPool, connect_args=ca)
                try:
                    with probe_engine.connect() as conn:
                        conn.execute(sa_text("SELECT 1"))
                finally:
                    probe_engine.dispose()
            success = True
        except DpapiError as exc:
            # R1 缓释：解密失败（账户上下文失配）按 auth_failed 兜底不显性崩溃，运维级日志不含密文
            logger.error("数据源 %s 凭据解密失败（须以 NSSM 服务同账户重置凭据）：%s", ds.code, exc)
            reason_code = REASON_AUTH_FAILED
        except pyodbc.Error as exc:
            # 原始异常仅进服务端日志（可能含服务器信息，不透出客户端）
            logger.warning("数据源 %s 连接测试失败：%s", ds.code, exc)
            reason_code = classify_pyodbc_error(exc)
        except Exception as exc:  # noqa: BLE001 —— sqlalchemy 驱动异常按方言三分类
            logger.warning("数据源 %s 连接测试失败：%s", ds.code, exc)
            reason_code = (
                classify_sql_error(exc, ds.type)
                if ds.type in ("mysql", "postgresql")
                else REASON_UNREACHABLE
            )

    latency_ms = int((time.monotonic() - started) * 1000)
    ds.status = "connected" if success else "error"
    ds.last_test_at = utcnow()
    ds.last_test_reason = "ok" if success else reason_code
    write_audit(
        db,
        action="datasource.test",
        user_id=operator_id,
        target=f"datasource:{ds.code}",
        detail={
            "ds_id": ds.id,
            "success": success,
            "latency_ms": latency_ms,
            "reason_code": reason_code,
            "operator": operator,
        },
        ip=ip,
    )
    db.commit()
    return {"success": success, "latency_ms": latency_ms, "reason_code": reason_code}


# ---------------------------------------------------------------------------
# 用户-数据源授权（迭代 13 / 021 DDL）：管理面 + 使用闸
# ---------------------------------------------------------------------------


def list_grants(db: Session, ds_id: int) -> List[Dict[str, Any]]:
    """某数据源的授权清单（用户维度，管理面）。"""
    _get_ds_or_404(db, ds_id)
    rows = db.execute(
        select(DatasourceGrant, Datasource.name)
        .join(Datasource, Datasource.id == DatasourceGrant.datasource_id)
        .where(DatasourceGrant.datasource_id == ds_id)
        .order_by(DatasourceGrant.id)
    ).all()
    return [
        {
            "id": g.id,
            "user_id": g.user_id,
            "username": f"admin:{g.user_id}",
            "datasource_id": g.datasource_id,
            "datasource_name": ds_name,
            "created_at": iso_z(g.created_at),
        }
        for g, ds_name in rows
    ]


def bind_grant(
    db: Session, ds_id: int, user_id: int, operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    """授权用户使用数据源（重复绑定 40901；审计 datasource_grant.bind）。"""
    ds = _get_ds_or_404(db, ds_id)
    user_id = 1  # 单用户口径：授权主体恒为 admin(1)
    exists = db.scalar(
        select(DatasourceGrant).where(
            DatasourceGrant.user_id == user_id,
            DatasourceGrant.datasource_id == ds_id,
        )
    )
    if exists is not None:
        raise BizError(BizCode.UNIQUE_CONFLICT, "该用户已授权此数据源", 409)
    g = DatasourceGrant(user_id=user_id, datasource_id=ds_id, created_by=operator_id)
    db.add(g)
    db.flush()
    write_audit(
        db,
        action="datasource_grant.bind",
        user_id=operator_id,
        target=f"datasource:{ds.code}",
        detail={"grant_id": g.id, "user_id": user_id, "username": user.username,
                "datasource_id": ds_id, "operator": operator},
        ip=ip,
    )
    db.commit()
    return {
        "id": g.id,
        "user_id": g.user_id,
        "username": user.username,
        "datasource_id": ds_id,
        "datasource_name": ds.name,
        "created_at": iso_z(g.created_at),
    }


def unbind_grant(
    db: Session, ds_id: int, grant_id: int, operator_id: int, operator: str, ip: str
) -> None:
    """解除用户-数据源授权（40401 不存在；审计 datasource_grant.unbind）。"""
    _get_ds_or_404(db, ds_id)
    g = db.get(DatasourceGrant, grant_id)
    if g is None or g.datasource_id != ds_id:
        raise BizError(BizCode.NOT_FOUND, "授权记录不存在", 404)
    user_id = g.user_id
    db.delete(g)
    write_audit(
        db,
        action="datasource_grant.unbind",
        user_id=operator_id,
        target=f"datasource:{_get_ds_or_404(db, ds_id).code}",
        detail={"grant_id": grant_id, "user_id": user_id, "datasource_id": ds_id, "operator": operator},
        ip=ip,
    )
    db.commit()


def list_grant_users(db: Session) -> List[Dict[str, Any]]:
    """授权候选用户清单（单用户口径：恒为 admin 单条）。"""
    return [{"id": 1, "username": "admin", "display_name": "admin"}]


def list_table_regs(db: Session, ds_id: int) -> List[Dict[str, Any]]:
    """数据表局部注册清单（数据表页签「局部」模式可见表，注册序）。"""
    _get_ds_or_404(db, ds_id)
    rows = db.scalars(
        select(DatasourceTableReg)
        .where(DatasourceTableReg.datasource_id == ds_id)
        .order_by(DatasourceTableReg.id)
    ).all()
    return [
        {
            "id": r.id,
            "table_name": r.table_name,
            "created_at": iso_z(r.created_at),
        }
        for r in rows
    ]


def save_table_regs(
    db: Session, ds_id: int, table_names: List[str], operator_id: int, operator: str, ip: str
) -> List[Dict[str, Any]]:
    """局部注册保存（PUT 全量替换）：表名白名单校验+大小写去重 → 同事务清空重插。

    SQL Server 标识符默认不区分大小写，UNIQUE(tenant,ds,table) 亦按库排序规则比较，
    故按 lower 去重防 UNIQUE 冲突。
    """
    ds = _get_ds_or_404(db, ds_id)
    seen: Set[str] = set()
    names: List[str] = []
    for raw in table_names:
        name = _validate_table_name(raw)
        key = name.lower()
        if key not in seen:
            seen.add(key)
            names.append(name)
    db.execute(delete(DatasourceTableReg).where(DatasourceTableReg.datasource_id == ds_id))
    for name in names:
        db.add(DatasourceTableReg(datasource_id=ds_id, table_name=name, created_by=operator_id))
    write_audit(
        db,
        action="datasource.table_reg",
        user_id=operator_id,
        target=f"datasource:{ds.code}",
        detail={"datasource_id": ds_id, "table_count": len(names),
                "tables": names[:50], "operator": operator},
        ip=ip,
    )
    db.commit()
    return list_table_regs(db, ds_id)


def granted_ds_ids(db: Session, user) -> Optional[Set[int]]:
    """使用闸判定素材：持 datasource:manage **或 datasource:read** 豁免 → None（不限）；
    否则返回该用户已授权数据源 id 集合（可能为空集=一个都不可用）。

    2026-09-10 权限放宽：有数据源权限（read）即查所有数据源——read 用户此前
    需逐源授权行才能用，与「直查表+跨源查询」需求冲突，现 read 与 manage 同豁免；
    授权行（021）保留为管理面记录，不再闸查询路径。"""
    if "datasource:manage" in (user.permissions or []) or "datasource:read" in (user.permissions or []):
        return None
    rows = db.scalars(
        select(DatasourceGrant.datasource_id).where(DatasourceGrant.user_id == user.id)
    ).all()
    return {int(r) for r in rows}


def is_ds_use_allowed(db: Session, user, ds_id: int) -> bool:
    """第二道闸单点：manage 豁免；否则必须有 user×datasource 授权行。"""
    granted = granted_ds_ids(db, user)
    return granted is None or int(ds_id) in granted
