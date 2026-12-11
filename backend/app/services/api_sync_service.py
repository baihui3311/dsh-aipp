"""API 连接与数据落库服务（2026-12-05）。

三层职责：
- 连接（connection）＝ datasource(type='api') 的落库视角：Base URL + none/bearer/basic
  + DPAPI 凭证全部复用 datasource_service，本模块只在 conn JSON 里合并连接级附加项
  （默认请求头 / TLS 校验 / 表前缀 / 默认写入模式 / 空结果保护）；
- 作业（api_sync_job）＝ 一个端点一条：路径、查询参数、分页、行集路径、目标表、
  列映射、写入模式、主键、水位、间隔；
- 落库（warehouse）＝ landing_schema 层负责类型推断、DDL 对齐与四种写入模式，
  多连接共写 settings.warehouse_db_file 一个库文件，表名 api_<conn_code>_<job_code>。

失败语义（数据可信度底线）：拉取/解析/映射任一环节失败 → 只写 api_sync_run 错误行
与 job.last_status/last_error，绝不清空目标表、绝不推进水位；定时失败照常推进
last_run_at（防每 30s 打同一坏接口）。

红线：凭据只存在于 conn_json_encrypted 密文内部；url_redacted 与审计 detail
永不含 token/密码原文。
"""
from __future__ import annotations

import json
import logging
import re
import threading
import urllib.parse
from datetime import timedelta
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import utcnow
from app.core.dpapi import DpapiError, protect
from app.core.errors import BizCode, BizError
from app.models.api_sync import ApiSyncJob, ApiSyncRun
from app.models.datasource import Datasource
from app.schemas.common import iso_z
from app.services import landing_schema as land
from app.services.datasource_engine import decrypt_conn_json
from app.services.datasource_service import _api_probe_headers

logger = logging.getLogger(__name__)

WRITE_MODES = ("replace", "append", "upsert", "incremental")
PAGE_MODES = ("none", "offset", "page", "cursor")
HTTP_METHODS = ("GET", "POST")
CODE_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
PLACEHOLDER_RE = re.compile(r"\{\{([a-zA-Z_][a-zA-Z0-9_]*)\}\}")

DDL_JOB = """
CREATE TABLE IF NOT EXISTS api_sync_job (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    description TEXT NULL,
    datasource_id INTEGER NOT NULL,
    path TEXT NOT NULL,
    method TEXT NOT NULL DEFAULT 'GET',
    body_json TEXT NULL,
    query_json TEXT NULL,
    rows_path TEXT NULL,
    page_mode TEXT NOT NULL DEFAULT 'none',
    page_param_json TEXT NULL,
    target_table TEXT NOT NULL,
    columns_json TEXT NULL,
    write_mode TEXT NOT NULL DEFAULT 'replace',
    pk_columns TEXT NULL,
    watermark_column TEXT NULL,
    watermark_value TEXT NULL,
    empty_protect INTEGER NOT NULL DEFAULT 1,
    max_rows INTEGER NOT NULL DEFAULT 50000,
    interval_minutes INTEGER NOT NULL DEFAULT 60,
    enabled INTEGER NOT NULL DEFAULT 1,
    last_run_at DATETIME NULL,
    last_status TEXT NULL,
    last_error TEXT NULL,
    last_rows INTEGER NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT UQ_api_sync_job_code UNIQUE (tenant_id, code)
)
"""
DDL_RUN = """
CREATE TABLE IF NOT EXISTS api_sync_run (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    job_id INTEGER NOT NULL,
    job_code TEXT NOT NULL,
    conn_name TEXT NOT NULL,
    trigger TEXT NOT NULL DEFAULT 'manual',
    started_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at DATETIME NULL,
    duration_ms INTEGER NULL,
    http_status INTEGER NULL,
    pages_fetched INTEGER NULL,
    rows_fetched INTEGER NULL,
    rows_written INTEGER NULL,
    truncated INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'ok',
    error TEXT NULL,
    url_redacted TEXT NULL,
    target_table TEXT NULL,
    schema_drift TEXT NULL
)
"""

_INFLIGHT: set = set()
_INFLIGHT_LOCK = threading.Lock()


_CHECK_DONE = False


def _widen_ds_type_check() -> bool:
    """存量 SQLite 库的 CK_ds_type 枚举不含 'sqlite' 时，重建 datasource 表放开该约束。

    先例：scripts/ddl/040_datasource_multitype_ddl.sql（CK_ds_auth 扩 none/bearer/basic）。
    口径：
    - 仅 SQLite 生效；DDL 文本里没有 CK_ds_type 或已含 'sqlite' 直接跳过（幂等）；
    - 独立 sqlite3 连接 + autocommit（PRAGMA foreign_keys 在事务内是 no-op）；
    - 保留列定义/表约束 + 重建全部索引与触发器；foreign_key_check 有违规即中止（原表不动）；
    - 迁移失败不抛出——warehouse 注册退化为「不可用」，其余功能照常（数据浏览器/API 工具）。
    """
    global _CHECK_DONE
    if _CHECK_DONE or not settings.is_sqlite:
        return False
    import sqlite3
    from contextlib import closing

    db_path = str(settings.app_db_file)
    try:
        with closing(sqlite3.connect(db_path)) as c:
            c.isolation_level = None
            row = c.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='datasource'").fetchone()
            ddl = (row or [""])[0] or ""
            if "CK_ds_type" not in ddl or "'sqlite'" in ddl:
                _CHECK_DONE = True
                return False
            new_ddl = re.sub(
                r",\s*CONSTRAINT\s+CK_ds_type\s+CHECK\s*\((?:[^()]|\([^()]*\))*\)", "", ddl, count=1, flags=re.I
            )
            new_ddl = re.sub(r"^CREATE TABLE\s+(\")?datasource\1", 'CREATE TABLE "datasource__new"',
                             new_ddl.strip(), count=1, flags=re.I)
            aux = [r[0] for r in c.execute(
                "SELECT sql FROM sqlite_master WHERE tbl_name='datasource' AND type IN ('index','trigger')"
                " AND sql IS NOT NULL").fetchall()]
            cols = [r[1] for r in c.execute("PRAGMA table_info(datasource)").fetchall()]
            collist = ", ".join(f'"{x}"' for x in cols)
            c.execute("PRAGMA foreign_keys=OFF")
            c.execute(new_ddl)
            c.execute(f'INSERT INTO "datasource__new" ({collist}) SELECT {collist} FROM "datasource"')
            c.execute('DROP TABLE "datasource"')
            c.execute('ALTER TABLE "datasource__new" RENAME TO "datasource"')
            for stmt in aux:
                c.execute(re.sub(r'(?i)\bON\s+"?datasource"?\b', 'ON "datasource"', stmt))
            bad = c.execute('PRAGMA foreign_key_check("datasource")').fetchall()
            c.execute("PRAGMA foreign_keys=ON")
            if bad:
                logger.error("datasource 约束放宽后外键校验异常（%d 行），请人工核查", len(bad))
                return False
            _CHECK_DONE = True
            logger.info("datasource CK_ds_type 已扩枚举（新增 sqlite 类型支持）")
            return True
    except Exception as exc:  # noqa: BLE001 迁移失败不阻断功能面
        logger.warning("datasource 类型约束放宽迁移失败（warehouse 注册将退化）：%s", exc)
        return False


def ensure_ddl(db: Session) -> None:
    db.execute(text(DDL_JOB))
    db.execute(text(DDL_RUN))
    db.commit()
    _add_job_columns(db)   # 老库补列（2026-12-05 增 method/body_json：ERP 取数接口多为 POST）
    if _widen_ds_type_check():
        db.expire_all()   # 表重建后让会话重新读取元数据


def _add_job_columns(db: Session) -> None:
    """幂等补列：已存在的 api_sync_job 不会因 CREATE TABLE IF NOT EXISTS 拿到新列。"""
    if not settings.is_sqlite:
        return
    have = {str(r[1]) for r in db.execute(text("PRAGMA table_info(api_sync_job)")).fetchall()}
    if not have:
        return
    if "method" not in have:
        db.execute(text("ALTER TABLE api_sync_job ADD COLUMN method TEXT NOT NULL DEFAULT 'GET'"))
    if "body_json" not in have:
        db.execute(text("ALTER TABLE api_sync_job ADD COLUMN body_json TEXT NULL"))
    db.commit()


# ---------------------------------------------------------------------------
# 连接（datasource type='api' 的落库视角）
# ---------------------------------------------------------------------------

CONN_DEFAULTS: Dict[str, Any] = {
    "headers": {},
    "insecure": False,
    "table_prefix": "",
    "write_mode": "replace",
    "empty_protect": True,
}


def _merge_conn_extras(ds: Datasource, extras: Dict[str, Any]) -> None:
    """把连接级附加项合并进 conn JSON 并重新加密（凭据键原样保留）。"""
    conn = decrypt_conn_json(ds)
    for key, value in extras.items():
        if value is None:
            conn.pop(key, None)
        else:
            conn[key] = value
    ds.conn_json_encrypted = protect(json.dumps(conn, ensure_ascii=False).encode("utf-8"))
    conn.clear()


def _conn_extras(ds: Datasource) -> Dict[str, Any]:
    try:
        conn = decrypt_conn_json(ds)
    except DpapiError:
        return dict(CONN_DEFAULTS)
    out = dict(CONN_DEFAULTS)
    for key in out:
        if key in conn:
            out[key] = conn[key]
    conn.clear()
    return out


def _api_ds_or_404(db: Session, ds_id: int) -> Datasource:
    ds = db.get(Datasource, int(ds_id))
    if ds is None or ds.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "API 连接不存在", 404)
    if ds.type != "api":
        raise BizError(BizCode.PARAM_INVALID, f"数据源 {ds.code} 不是 API 类型", 400)
    return ds


def _ident(code: str) -> str:
    """连接 code → 表名安全片段（datasource code 允许连字符，表名不允许）。"""
    ident = re.sub(r"[^a-z0-9_]", "_", (code or "").lower())
    if not ident or not ident[0].isalpha():
        ident = f"c_{ident}"
    return ident[:56]


def _conn_out(db: Session, ds: Datasource, *, with_jobs: bool = True) -> Dict[str, Any]:
    extras = _conn_extras(ds)
    item = {
        "id": int(ds.id),
        "name": ds.name,
        "code": ds.code,
        "base_url": ds.host,
        "auth_type": ds.auth_type,
        "username": ds.username,
        "status": ds.status,
        "last_test_at": iso_z(ds.last_test_at) if ds.last_test_at else None,
        "last_test_reason": ds.last_test_reason,
        "remark": ds.remark,
        "headers": extras["headers"],
        "insecure": bool(extras["insecure"]),
        "table_prefix": extras["table_prefix"] or f"api_{_ident(ds.code)}_",
        "write_mode": extras["write_mode"],
        "empty_protect": bool(extras["empty_protect"]),
        "created_at": iso_z(ds.created_at),
        "updated_at": iso_z(ds.updated_at),
    }
    if with_jobs:
        jobs = db.scalars(select(ApiSyncJob).where(
            ApiSyncJob.tenant_id == 1, ApiSyncJob.datasource_id == int(ds.id)
        ).order_by(ApiSyncJob.id)).all()
        item["jobs"] = [_job_out(j) for j in jobs]
        item["job_count"] = len(jobs)
        item["row_total"] = sum(int(j.last_rows or 0) for j in jobs)
    return item


def list_connections(db: Session, keyword: str = "") -> Dict[str, Any]:
    ensure_ddl(db)
    stmt = select(Datasource).where(Datasource.tenant_id == 1, Datasource.type == "api")
    if keyword:
        like = f"%{keyword.strip()}%"
        stmt = stmt.where(Datasource.name.like(like) | Datasource.code.like(like) | Datasource.host.like(like))
    rows = db.scalars(stmt.order_by(Datasource.id.desc())).all()
    items = [_conn_out(db, ds) for ds in rows]
    return {
        "items": items,
        "total": len(items),
        "job_total": sum(i["job_count"] for i in items),
        "row_total": sum(i["row_total"] for i in items),
        "warehouse_bytes": warehouse_bytes(),
    }


def get_connection(db: Session, ds_id: int) -> Dict[str, Any]:
    ensure_ddl(db)
    return _conn_out(db, _api_ds_or_404(db, ds_id))


def _validate_url(base: str) -> str:
    url = (base or "").strip().rstrip("/")
    if not re.match(r"^https?://[^\s/]+", url):
        raise BizError(BizCode.PARAM_INVALID, "接口地址必须以 http:// 或 https:// 开头的 Base URL", 400)
    # P0-4（现场报告 2026-12-11）：把接口端点当 Base URL 填入（…/api/sales-orders/progress）
    # 会与作业 path 双拼成 404（当日 12:21 实测三连）。Base URL 只收 origin，路径必须放作业。
    parts = urllib.parse.urlsplit(url)
    if parts.path:
        raise BizError(BizCode.PARAM_INVALID,
                       f"Base URL 只能是协议+主机+端口，当前带了路径 {parts.path}；"
                       "接口路径请填到同步作业的 path 字段", 400)
    host = parts.hostname or ""
    allow = settings.api_allow_host_list
    if allow and host.lower() not in allow:
        raise BizError(BizCode.PARAM_INVALID, f"主机 {host} 不在 API 白名单内（可用主机：{', '.join(allow)}）", 400)
    if host.lower() in {"169.254.169.254", "metadata.google.internal"}:
        raise BizError(BizCode.PARAM_INVALID, "拒绝访问元数据地址", 400)
    return url


def create_connection(db: Session, *, name: str, code: str, base_url: str,
                      auth_type: str = "none", username: Optional[str] = None,
                      password: Optional[str] = None, remark: Optional[str] = None,
                      headers: Optional[Dict[str, str]] = None, insecure: bool = False,
                      table_prefix: Optional[str] = None, write_mode: str = "replace",
                      empty_protect: bool = True,
                      operator_id: int = 1, operator: str = "admin", ip: str = "") -> Dict[str, Any]:
    """新建 API 连接：内部即 datasource(type='api')（凭据 DPAPI 加密与探活全部复用）。"""
    from app.schemas.datasource import DatasourceIn
    from app.services import datasource_service

    url = _validate_url(base_url)
    if write_mode not in WRITE_MODES:
        raise BizError(BizCode.PARAM_INVALID, "默认写入模式不合法", 400)
    if table_prefix:
        try:
            land.check_table(table_prefix.rstrip("_"))
        except ValueError as exc:
            raise BizError(BizCode.PARAM_INVALID, str(exc), 400) from exc
    payload = DatasourceIn(
        name=name, code=code, type="api", host=url, port=0, database=None,
        auth_type=auth_type, username=username, password=password, remark=remark,
    )
    out = datasource_service.create_datasource(db, payload, operator_id, operator, ip)
    ds = _api_ds_or_404(db, out["id"])
    _merge_conn_extras(ds, {
        "headers": headers or {}, "insecure": bool(insecure),
        "table_prefix": table_prefix or "", "write_mode": write_mode,
        "empty_protect": bool(empty_protect),
    })
    ds.status = "untested"
    db.commit()
    return _conn_out(db, ds)


def update_connection(db: Session, ds_id: int, *, name: Optional[str] = None,
                      base_url: Optional[str] = None, auth_type: Optional[str] = None,
                      username: Optional[str] = None, password: Optional[str] = None,
                      remark: Optional[str] = None, headers: Optional[Dict[str, str]] = None,
                      insecure: Optional[bool] = None, table_prefix: Optional[str] = None,
                      write_mode: Optional[str] = None, empty_protect: Optional[bool] = None,
                      operator_id: int = 1, operator: str = "admin", ip: str = "") -> Dict[str, Any]:
    """编辑连接：datasource 侧走既有更新（password 空=保持），附加项合并重加密。"""
    from app.schemas.datasource import DatasourceUpdateIn
    from app.services import datasource_service

    ds = _api_ds_or_404(db, ds_id)
    url = _validate_url(base_url) if base_url is not None else None
    if write_mode is not None and write_mode not in WRITE_MODES:
        raise BizError(BizCode.PARAM_INVALID, "默认写入模式不合法", 400)
    if table_prefix:
        try:
            land.check_table(table_prefix.rstrip("_"))
        except ValueError as exc:
            raise BizError(BizCode.PARAM_INVALID, str(exc), 400) from exc
    # P0-3（现场报告 2026-12-11）：此前把未传字段显式赋 None——Pydantic v2 中显式 None
    # 也算 set，exclude_unset 拦不住，下游 setattr(name=None) 炸 NOT NULL（500）、
    # _validate_type_and_auth(type, None) 炸 400。改为只收集调用方真正传入的字段。
    fields: Dict[str, Any] = {}
    if name is not None:
        fields["name"] = name
    if url is not None:
        fields["host"] = url
        fields["port"] = 0
    if auth_type is not None:
        fields["auth_type"] = auth_type
    if username is not None:
        fields["username"] = username
    if password:
        fields["password"] = password  # 空串=保持原值（D5 语义）
    if remark is not None:
        fields["remark"] = remark
    payload = DatasourceUpdateIn(**fields)
    datasource_service.update_datasource(db, ds_id, payload, operator_id, operator, ip)
    ds = _api_ds_or_404(db, ds_id)
    extras: Dict[str, Any] = {}
    if headers is not None:
        extras["headers"] = headers
    if insecure is not None:
        extras["insecure"] = bool(insecure)
    if table_prefix is not None:
        extras["table_prefix"] = table_prefix
    if write_mode is not None:
        extras["write_mode"] = write_mode
    if empty_protect is not None:
        extras["empty_protect"] = bool(empty_protect)
    if extras:
        _merge_conn_extras(ds, extras)
        db.commit()
    return _conn_out(db, ds)


def delete_connection(db: Session, ds_id: int, *, force: bool = False,
                      operator_id: int = 1, operator: str = "admin", ip: str = "") -> Dict[str, Any]:
    """删连接：有作业默认阻断（40902 列出作业名）；force 连带删 warehouse 表与作业。"""
    from app.services import datasource_service

    ensure_ddl(db)
    ds = _api_ds_or_404(db, ds_id)
    jobs = db.scalars(select(ApiSyncJob).where(
        ApiSyncJob.tenant_id == 1, ApiSyncJob.datasource_id == int(ds.id)
    )).all()
    if jobs and not force:
        raise BizError(
            BizCode.HAS_RELATIONS, "该连接下仍有 %d 个同步作业：%s" % (
                len(jobs), "、".join(j.name for j in jobs[:5])), 400,
        )
    dropped = []
    for j in jobs:
        try:
            land.drop_table(j.target_table)
            dropped.append(j.target_table)
        except Exception:  # noqa: BLE001 表已不在视为已清理
            logger.warning("warehouse 表删除失败（忽略）：%s", j.target_table)
        db.delete(j)
    db.query(ApiSyncRun).filter(ApiSyncRun.job_id.in_([int(j.id) for j in jobs] or [-1])).delete(
        synchronize_session=False
    )
    db.commit()
    datasource_service.delete_datasource(db, ds_id, operator_id, operator, ip)
    return {"id": ds_id, "dropped_tables": dropped}


def test_connection(db: Session, ds_id: int) -> Dict[str, Any]:
    """探活（恒 200 + reason_code 三分类，口径同 datasource /test）。"""
    from app.services import datasource_service

    ds = _api_ds_or_404(db, ds_id)
    return datasource_service.test_connection(db, ds_id, 1, "admin", "")


# ---------------------------------------------------------------------------
# 作业
# ---------------------------------------------------------------------------


def _job_out(j: ApiSyncJob) -> Dict[str, Any]:
    return {
        "id": int(j.id), "code": j.code, "name": j.name, "description": j.description,
        "datasource_id": int(j.datasource_id), "path": j.path,
        "method": (j.method or "GET").upper(), "body": _safe_json(j.body_json),
        "query": _safe_json(j.query_json), "rows_path": j.rows_path,
        "page_mode": j.page_mode, "page_param": _safe_json(j.page_param_json),
        "target_table": j.target_table, "columns": _safe_json(j.columns_json),
        "write_mode": j.write_mode, "pk_columns": [p for p in (j.pk_columns or "").split(",") if p],
        "watermark_column": j.watermark_column, "watermark_value": j.watermark_value,
        "empty_protect": bool(j.empty_protect), "max_rows": int(j.max_rows),
        "interval_minutes": int(j.interval_minutes), "enabled": bool(j.enabled),
        "last_run_at": iso_z(j.last_run_at) if j.last_run_at else None,
        "last_status": j.last_status, "last_error": j.last_error, "last_rows": j.last_rows,
        "next_run_at": _next_run(j),
        "created_at": iso_z(j.created_at), "updated_at": iso_z(j.updated_at),
    }


def _next_run(j: ApiSyncJob) -> Optional[str]:
    if not j.enabled or int(j.interval_minutes) <= 0:
        return None
    base = j.last_run_at or j.created_at
    if base is None:
        return None
    return iso_z(base + timedelta(minutes=int(j.interval_minutes)))


def _safe_json(raw: Optional[str]) -> Any:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return None


def _load_job(db: Session, job_id: int) -> ApiSyncJob:
    ensure_ddl(db)
    j = db.get(ApiSyncJob, int(job_id))
    if j is None or j.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "同步作业不存在", 404)
    return j


def list_jobs(db: Session, *, datasource_id: Optional[int] = None,
              status: Optional[str] = None) -> Dict[str, Any]:
    ensure_ddl(db)
    stmt = select(ApiSyncJob).where(ApiSyncJob.tenant_id == 1)
    if datasource_id:
        stmt = stmt.where(ApiSyncJob.datasource_id == int(datasource_id))
    rows = db.scalars(stmt.order_by(ApiSyncJob.id.desc())).all()
    if status == "due":
        now = utcnow()
        rows = [j for j in rows if j.enabled and int(j.interval_minutes) > 0 and (
            j.last_run_at is None or now - j.last_run_at >= timedelta(minutes=int(j.interval_minutes)))]
    items = [_job_out(j) for j in rows]
    return {"items": items, "total": len(items)}


def _validate_job_shape(*, code: str, path: str, write_mode: str, page_mode: str,
                        pk_columns: List[str], watermark_column: Optional[str],
                        target_table: str, interval_minutes: int, max_rows: int,
                        columns: Optional[List[Dict[str, Any]]],
                        method: str = "GET", body: Optional[Any] = None) -> None:
    if not CODE_RE.fullmatch(code or ""):
        raise BizError(BizCode.PARAM_INVALID, "作业 code 不合法（小写字母开头的字母数字下划线，2~64 位）", 400)
    if str(method or "GET").upper() not in HTTP_METHODS:
        raise BizError(BizCode.PARAM_INVALID, f"请求方法仅支持 {' / '.join(HTTP_METHODS)}", 400)
    if body is not None:
        if not isinstance(body, dict):
            raise BizError(BizCode.PARAM_INVALID, "请求体须为 JSON 对象（如 {\"pageIndex\":1}）", 400)
        if len(json.dumps(body, ensure_ascii=False)) > 8000:
            raise BizError(BizCode.PARAM_INVALID, "请求体过大（上限 8000 字符）", 400)
    try:
        land.check_table(target_table)
    except ValueError as exc:
        raise BizError(BizCode.PARAM_INVALID, str(exc), 400) from exc
    if write_mode not in WRITE_MODES:
        raise BizError(BizCode.PARAM_INVALID, f"写入模式不合法（{ '/'.join(WRITE_MODES) }）", 400)
    if page_mode not in PAGE_MODES:
        raise BizError(BizCode.PARAM_INVALID, f"分页方式不合法（{ '/'.join(PAGE_MODES) }）", 400)
    if write_mode in ("upsert", "incremental") and not pk_columns:
        raise BizError(BizCode.PARAM_INVALID, "upsert / incremental 模式必须指定主键列", 400)
    if write_mode == "incremental" and not watermark_column:
        raise BizError(BizCode.PARAM_INVALID, "incremental 模式必须指定水位源字段", 400)
    if interval_minutes < 0:
        raise BizError(BizCode.PARAM_INVALID, "间隔分钟数不得为负", 400)
    if max_rows < 1 or max_rows > settings.api_max_rows:
        raise BizError(BizCode.PARAM_INVALID, f"单次最大行数须在 1~{settings.api_max_rows} 之间", 400)
    for p in pk_columns:
        try:
            land.check_column(p)
        except ValueError as exc:
            raise BizError(BizCode.PARAM_INVALID, str(exc), 400) from exc
    if watermark_column:
        try:
            land.check_column(watermark_column)
        except ValueError as exc:
            raise BizError(BizCode.PARAM_INVALID, str(exc), 400) from exc
    if columns is not None:
        try:
            land.normalize_mapping(columns)
        except ValueError as exc:
            raise BizError(BizCode.PARAM_INVALID, str(exc), 400) from exc
    _validate_path(path)


def _validate_path(path: str) -> str:
    """端点路径校验：占位符段替换成字母后走 API_PATH_PATTERN，但返回原始路径。"""
    from app.services.preview_executor import _validate_api_path

    probe = PLACEHOLDER_RE.sub("x", path or "")
    probe = re.sub(r"\{\{[^}]*\}\}", "x", probe)
    try:
        _validate_api_path(probe)
    except BizError:
        raise BizError(
            BizCode.PARAM_INVALID,
            f"端点路径格式不合法：{(path or '')[:120]}（仅允许字母开头的路径与 ?=& 查询串，"
            "占位符形如 {{watermark}}）", 400,
        ) from None
    return (path or "").strip()


def create_job(db: Session, *, datasource_id: int, code: str, name: str, path: str,
               description: Optional[str] = None, query: Optional[Dict[str, Any]] = None,
               method: str = "GET", body: Optional[Dict[str, Any]] = None,
               rows_path: Optional[str] = None, page_mode: str = "none",
               page_param: Optional[Dict[str, Any]] = None, target_table: Optional[str] = None,
               columns: Optional[List[Dict[str, Any]]] = None, write_mode: Optional[str] = None,
               pk_columns: Optional[List[str]] = None, watermark_column: Optional[str] = None,
               empty_protect: Optional[bool] = None, max_rows: int = 50000,
               interval_minutes: int = 60, enabled: bool = True,
               operator_id: int = 1, operator: str = "admin", ip: str = "") -> Dict[str, Any]:
    ensure_ddl(db)
    ds = _api_ds_or_404(db, datasource_id)
    extras = _conn_extras(ds)
    table = (target_table or f"api_{_ident(ds.code)}_{code}")[:64]
    mode = write_mode or str(extras.get("write_mode") or "replace")
    pks = [p.strip() for p in (pk_columns or []) if p.strip()]
    _validate_job_shape(
        code=code, path=path, write_mode=mode, page_mode=page_mode, pk_columns=pks,
        watermark_column=watermark_column, target_table=table,
        interval_minutes=int(interval_minutes), max_rows=int(max_rows), columns=columns,
        method=method, body=body,
    )
    dup = db.scalar(select(ApiSyncJob).where(
        ApiSyncJob.tenant_id == 1,
        (ApiSyncJob.code == code) | (ApiSyncJob.target_table == table),
    ))
    if dup is not None:
        what = "作业 code 已存在" if dup.code == code else f"目标表 {table} 已被作业 {dup.name} 占用"
        raise BizError(BizCode.UNIQUE_CONFLICT, what + "，请改用其它 code", 400)
    j = ApiSyncJob(
        tenant_id=1, code=code, name=name, description=description,
        datasource_id=int(ds.id), path=_validate_path(path),
        method=str(method or "GET").upper(),
        body_json=json.dumps(body, ensure_ascii=False) if body else None,
        query_json=json.dumps(query, ensure_ascii=False) if query else None,
        rows_path=(rows_path or None), page_mode=page_mode,
        page_param_json=json.dumps(page_param, ensure_ascii=False) if page_param else None,
        target_table=table,
        columns_json=json.dumps(columns, ensure_ascii=False) if columns else None,
        write_mode=mode, pk_columns=",".join(pks) or None,
        watermark_column=watermark_column,
        empty_protect=1 if (empty_protect if empty_protect is not None else extras.get("empty_protect", True)) else 0,
        max_rows=int(max_rows), interval_minutes=max(0, int(interval_minutes)),
        enabled=1 if enabled else 0,
    )
    db.add(j)
    db.flush()
    _audit(db, "api_job.create", operator_id, f"api_job:{j.code}",
           {"job_id": j.id, "conn": ds.code, "table": table, "mode": mode}, ip)
    db.commit()
    return _job_out(j)


def update_job(db: Session, job_id: int, **fields: Any) -> Dict[str, Any]:
    ensure_ddl(db)
    j = _load_job(db, job_id)
    ds = _api_ds_or_404(db, j.datasource_id)
    extras = _conn_extras(ds)
    editable = ("name", "description", "path", "query", "method", "body", "rows_path", "page_mode",
                "page_param",
                "target_table", "columns", "write_mode", "pk_columns", "watermark_column",
                "empty_protect", "max_rows", "interval_minutes", "enabled", "datasource_id")
    unknown = set(fields) - set(editable) - {"code"}
    if unknown:
        raise BizError(BizCode.PARAM_INVALID, f"不可修改的字段：{', '.join(sorted(unknown))}", 400)
    data = {k: v for k, v in fields.items() if v is not None}

    table = str(data.get("target_table") or j.target_table)[:64]
    mode = str(data.get("write_mode") or j.write_mode)
    page_mode = str(data.get("page_mode") or j.page_mode)
    pks = [p.strip() for p in (data.get("pk_columns") if data.get("pk_columns") is not None
                              else [p for p in (j.pk_columns or "").split(",") if p]) if p.strip()]
    wm = str(data.get("watermark_column") or j.watermark_column or "") or None
    interval = int(data.get("interval_minutes", j.interval_minutes))
    max_rows = int(data.get("max_rows", j.max_rows))
    cols = data.get("columns")
    mth = str(data.get("method") or j.method or "GET").upper()
    bd = data.get("body") if data.get("body") is not None else _safe_json(j.body_json)
    _validate_job_shape(
        code=j.code, path=str(data.get("path") or j.path), write_mode=mode, page_mode=page_mode,
        pk_columns=pks, watermark_column=wm, target_table=table,
        interval_minutes=interval, max_rows=max_rows,
        columns=[c for c in cols] if cols else None,
        method=mth, body=bd,
    )
    if "target_table" in data and table != j.target_table:
        clash = db.scalar(select(ApiSyncJob).where(
            ApiSyncJob.tenant_id == 1, ApiSyncJob.target_table == table, ApiSyncJob.id != int(j.id)))
        if clash is not None:
            raise BizError(BizCode.UNIQUE_CONFLICT, f"目标表 {table} 已被作业 {clash.name} 占用", 400)
        j.watermark_value = None  # 换表即水位失效
    if data.get("path"):
        j.path = _validate_path(str(data["path"]))
    if "query" in data:
        j.query_json = json.dumps(data["query"], ensure_ascii=False)
    if "method" in data:
        j.method = mth
    if "body" in data:
        j.body_json = json.dumps(data["body"], ensure_ascii=False) if data["body"] else None
    if "page_param" in data:
        j.page_param_json = json.dumps(data["page_param"], ensure_ascii=False)
    if "columns" in data:
        j.columns_json = json.dumps(data["columns"], ensure_ascii=False)
    if "rows_path" in data:
        j.rows_path = data["rows_path"] or None
    if "name" in data:
        j.name = str(data["name"])
    if "description" in data:
        j.description = data["description"]
    if "datasource_id" in data:
        j.datasource_id = int(_api_ds_or_404(db, data["datasource_id"]).id)
    j.target_table = table
    j.write_mode = mode
    j.page_mode = page_mode
    j.pk_columns = ",".join(pks) or None
    j.watermark_column = wm
    j.max_rows = max_rows
    j.interval_minutes = max(0, interval)
    if "empty_protect" in data:
        j.empty_protect = 1 if data["empty_protect"] else 0
    if "enabled" in fields and fields["enabled"] is not None:
        j.enabled = 1 if data.get("enabled") else 0
    j.updated_at = utcnow()
    _audit(db, "api_job.update", 1, f"api_job:{j.code}", {"job_id": j.id, "fields": sorted(data)}, "")
    db.commit()
    return _job_out(j)


def toggle_job(db: Session, job_id: int, enabled: bool) -> Dict[str, Any]:
    j = _load_job(db, job_id)
    j.enabled = 1 if enabled else 0
    j.updated_at = utcnow()
    _audit(db, "api_job.toggle", 1, f"api_job:{j.code}", {"enabled": bool(enabled)}, "")
    db.commit()
    return {"id": int(j.id), "enabled": bool(enabled)}


def delete_job(db: Session, job_id: int, *, drop_table: bool = False) -> Dict[str, Any]:
    j = _load_job(db, job_id)
    table = j.target_table
    if drop_table:
        land.drop_table(table)
    db.delete(j)
    _audit(db, "api_job.delete", 1, f"api_job:{j.code}", {"table": table, "drop": bool(drop_table)}, "")
    db.commit()
    return {"id": int(job_id), "dropped_table": bool(drop_table) and table}


def list_runs(db: Session, job_id: int, *, limit: int = 50) -> Dict[str, Any]:
    ensure_ddl(db)
    j = _load_job(db, job_id)
    rows = db.scalars(select(ApiSyncRun).where(
        ApiSyncRun.tenant_id == 1, ApiSyncRun.job_id == int(j.id)
    ).order_by(ApiSyncRun.id.desc()).limit(max(1, min(int(limit), 200)))).all()
    return {"items": [_run_out(r) for r in rows], "total": len(rows)}


def _run_out(r: ApiSyncRun) -> Dict[str, Any]:
    return {
        "id": int(r.id), "job_id": int(r.job_id), "job_code": r.job_code,
        "conn_name": r.conn_name, "trigger": r.trigger,
        "started_at": iso_z(r.started_at), "finished_at": iso_z(r.finished_at) if r.finished_at else None,
        "duration_ms": r.duration_ms, "http_status": r.http_status,
        "pages_fetched": r.pages_fetched, "rows_fetched": r.rows_fetched,
        "rows_written": r.rows_written, "truncated": bool(r.truncated),
        "status": r.status, "error": r.error, "url_redacted": r.url_redacted,
        "target_table": r.target_table, "schema_drift": r.schema_drift,
    }


# ---------------------------------------------------------------------------
# 取数（httpx 出站 + 分页 + 行集定位）
# ---------------------------------------------------------------------------


class FetchError(Exception):
    """拉取失败（reason 分类沿用探活口径：unreachable / auth_failed / db_denied / bad_payload）。"""

    def __init__(self, reason: str, message: str, http_status: Optional[int] = None) -> None:
        super().__init__(message)
        self.reason = reason
        self.http_status = http_status


def _render(text_value: str, values: Dict[str, Any]) -> str:
    """路径占位符替换：值做 URL 编码（路径段里的中文/特殊字符必须转义）。"""
    def repl(m: re.Match) -> str:
        key = m.group(1)
        return urllib.parse.quote(str(values.get(key, "") if values.get(key) is not None else ""), safe="")
    return PLACEHOLDER_RE.sub(repl, text_value)


def _render_raw(text_value: str, values: Dict[str, Any]) -> str:
    """查询参数/请求体占位符替换：不做 URL 编码——httpx 会编码参数，请求体值必须原样
    （水位时间戳里的 ':' 曾被编成 %3A，真实接口直接 400；2026-12-05 增量水位实测）。"""
    def repl(m: re.Match) -> str:
        v = values.get(m.group(1))
        return "" if v is None else str(v)
    return PLACEHOLDER_RE.sub(repl, text_value)


def _top_keys(payload: Any) -> Any:
    """错误提示用：响应体顶层结构（只给键名，绝不回显内容）。"""
    return sorted(payload.keys())[:10] if isinstance(payload, dict) else f"<{type(payload).__name__}>"


def _pick(payload: Any, dotted: Optional[str], status: Optional[int] = None) -> List[Any]:
    """rows_path 定位行集；留空回退既有 _api_extract_rows 自动识别。

    路径取不到值必须报错，不能静默当 0 行——运维会把「接口换了信封」误读成「源没数据」；
    只有路径命中且值确为空数组时才算真正的空结果（走空结果保护）。
    """
    if not dotted:
        from app.services.preview_executor import _api_extract_rows
        rows = _api_extract_rows(payload)
        return rows if isinstance(rows, list) else [rows]
    cur = payload
    parts = dotted.split(".")
    for idx, part in enumerate(parts):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            raise FetchError(
                "bad_rows_path",
                f"行集路径 {dotted} 取不到值（第 {idx + 1} 段「{part}」不存在；顶层结构="
                f"{_top_keys(payload)}；路径相对原始响应体，如 data.items；留空则自动识别）",
                status,
            )
    if isinstance(cur, list):
        return cur
    return [cur]


def _next_cursor(payload: Any, dotted: Optional[str]) -> Optional[str]:
    if not dotted:
        return None
    cur = payload
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return None if cur in (None, "", False) else str(cur)


def _page_values(page_param: Dict[str, Any], page_idx: int, cursor: Optional[str]) -> Dict[str, Any]:
    """占位符取值：page 从 start（默认 1）起递增，offset = start_offset + size×(页序-1)。"""
    size = int(page_param.get("size") or 500)
    start = int(page_param.get("start") if page_param.get("start") is not None else 1)
    start_offset = int(page_param.get("start_offset") or 0)
    return {
        "page": start + page_idx - 1,
        "page_no": start + page_idx - 1,
        "offset": start_offset + size * (page_idx - 1),
        "size": size, "limit": size, "page_size": size,
        "cursor": cursor or "", "page_count": page_idx,
    }


def _render_body(node: Any, values: Dict[str, Any]) -> Any:
    """递归渲染请求体模板（占位符与路径一致，用双大括号 {{x}}）：整段就是一个占位符时保留原类型。"""
    if isinstance(node, dict):
        return {k: _render_body(v, values) for k, v in node.items()}
    if isinstance(node, list):
        return [_render_body(v, values) for v in node]
    if isinstance(node, str):
        one = PLACEHOLDER_RE.fullmatch(node.strip())
        if one and one.group(1) in values:
            return values[one.group(1)]   # "pageIndex": "{{page}}" → 1（ERP 的 .NET 反序列化要数字）
        return _render_raw(node, values)
    return node


def fetch(db: Session, ds: Datasource, job: Dict[str, Any], *,
          max_rows: Optional[int] = None, max_pages: Optional[int] = None,
          watermark: Optional[str] = None) -> Tuple[List[Any], Dict[str, Any]]:
    """按作业定义拉取 JSON 行集（同步，供后台线程与手动触发共用）。

    返回 (rows, meta)；meta 含 http_status/pages/bytes/truncated/url_redacted。
    """
    import httpx

    base = (ds.host or "").rstrip("/")
    extras = _conn_extras(ds)
    headers = dict(_api_probe_headers(ds))
    for key, value in (extras.get("headers") or {}).items():
        if str(key).lower() in {"authorization", "cookie"}:
            continue  # 附加头不得覆盖认证头
        headers[str(key)] = str(value)

    cap_rows = int(max_rows if max_rows is not None else job.get("max_rows") or 50000)
    cap_rows = max(1, min(cap_rows, settings.api_max_rows))
    cap_pages = int(max_pages if max_pages is not None else settings.api_max_pages)
    cap_bytes = settings.api_max_bytes
    page_param = job.get("page_param") or {}
    query = dict(job.get("query") or {})
    if watermark is not None:
        query = {k: _render_raw(str(v), {"watermark": watermark}) for k, v in query.items()}

    mode = job.get("page_mode") or "none"
    method = str(job.get("method") or "GET").upper()
    body_tpl = job.get("body") if isinstance(job.get("body"), dict) else None
    rows: List[Any] = []
    total_bytes = 0
    http_status: Optional[int] = None
    pages = 0
    truncated = False
    cursor: Optional[str] = None
    last_payload: Any = None

    timeout = float(settings.ds_preview_timeout_seconds)
    verify = not bool(extras.get("insecure"))
    client_kwargs = {"timeout": timeout, "follow_redirects": True, "verify": verify}

    try:
        with httpx.Client(**client_kwargs) as client:
            page_idx = 0
            while True:
                page_idx += 1
                values = _page_values(page_param, page_idx, cursor)
                values["watermark"] = watermark or ""
                path = _render(str(job.get("path") or ""), values)
                params = {k: _render_raw(str(v), values) for k, v in query.items()}
                if mode == "offset":
                    params[str(page_param.get("offset_param") or "offset")] = values["offset"]
                    params[str(page_param.get("size_param") or "limit")] = values["size"]
                elif mode == "page":
                    params[str(page_param.get("page_param") or "pageIndex")] = values["page"]
                    params[str(page_param.get("size_param") or "pageSize")] = values["size"]
                elif mode == "cursor" and cursor:
                    params[str(page_param.get("cursor_param") or "cursor")] = cursor
                send_body = _render_body(body_tpl, values) if body_tpl else None
                if mode == "page" and isinstance(send_body, dict):
                    # 模板没自己写页码占位时，按分页参数名补进 body（POST 分页接口常态）
                    tpl_txt = json.dumps(body_tpl, ensure_ascii=False)
                    if not any(ph in tpl_txt for ph in ("{{page}}", "{{offset}}", "{{cursor}}")):
                        pp = str(page_param.get("page_param") or "pageIndex")
                        sp = str(page_param.get("size_param") or "pageSize")
                        send_body.setdefault(pp, values["page"])
                        send_body.setdefault(sp, values["size"])
                if method == "GET":
                    resp = client.get(f"{base}/{path.lstrip('/')}", headers=headers, params=params)
                else:
                    resp = client.request(method, f"{base}/{path.lstrip('/')}", headers=headers,
                                          params=params, json=send_body)
                pages += 1
                http_status = resp.status_code
                total_bytes += len(resp.content)
                if resp.status_code in (401, 403):
                    raise FetchError("auth_failed", f"认证不通过（HTTP {resp.status_code}）", resp.status_code)
                if resp.status_code >= 500:
                    raise FetchError("db_denied", f"服务端拒绝（HTTP {resp.status_code}）", resp.status_code)
                if resp.status_code >= 400:
                    # 4xx/5xx 带上响应体提示（截断）：真实接口的 400 多是参数/时间格式问题，
                    # 只有状态码根本没法排查
                    try:
                        _hint = json.dumps(resp.json(), ensure_ascii=False)[:150]
                    except ValueError:
                        _hint = resp.text[:150]
                    raise FetchError("db_denied", f"请求失败（HTTP {resp.status_code}）：{_hint}", resp.status_code)
                try:
                    payload = resp.json()
                except ValueError:
                    snippet = resp.text[:200].replace("\n", " ")
                    raise FetchError(
                        "bad_payload",
                        f"响应不是 JSON（疑似登录页或 HTML）：{snippet}", resp.status_code) from None
                last_payload = payload
                batch = _pick(payload, job.get("rows_path"), resp.status_code)
                rows.extend(batch)
                if mode == "cursor":
                    cursor = _next_cursor(payload, page_param.get("cursor_path"))
                    if not cursor:
                        break
                page_size = int(page_param.get("size") or 500)
                if len(rows) >= cap_rows:
                    truncated = True   # 达行上限即视为可能截断（无法确认后续是否还有数据）
                    rows = rows[:cap_rows]
                    break
                if not batch or (mode != "none" and len(batch) < page_size):
                    break
                if total_bytes >= cap_bytes:
                    truncated = True
                    break
                if pages >= cap_pages:
                    truncated = True
                    logger.warning("API 拉取达页数护栏：%s %s", ds.code, job.get("code"))
                    break
                if mode == "none":
                    break
    except FetchError:
        raise
    except httpx.TimeoutException as exc:
        raise FetchError("unreachable", f"请求超时（{timeout:.0f}s）", None) from exc
    except (httpx.ConnectError, httpx.NetworkError, httpx.TooManyRedirects) as exc:
        raise FetchError("unreachable", f"网络不可达：{str(exc)[:120] or type(exc).__name__}", None) from exc
    except Exception as exc:  # noqa: BLE001 保守归 unreachable
        raise FetchError("unreachable", f"请求失败：{type(exc).__name__}", None) from exc

    shown_path = _render(str(job.get("path") or ""), _page_values(page_param, 1, None)).lstrip("/")
    url_redacted = f"{method} {base}/{shown_path}"
    if body_tpl:
        # 请求体无凭据（认证头在连接上），原样留痕便于复现取数条件
        url_redacted += " body=" + json.dumps(_render_body(body_tpl, _page_values(page_param, 1, None)),
                                             ensure_ascii=False)[:220]
    meta = {
        "http_status": http_status, "pages": pages, "bytes": total_bytes,
        "truncated": bool(truncated), "url_redacted": url_redacted[:500],
        "envelope_keys": sorted(last_payload.keys())[:12] if isinstance(last_payload, dict) else [],
    }
    return rows, meta


# ---------------------------------------------------------------------------
# 试运行 / 正式运行
# ---------------------------------------------------------------------------


def dry_run(db: Session, job_id: Optional[int] = None, *, payload: Optional[Dict[str, Any]] = None,
            max_preview: int = 20) -> Dict[str, Any]:
    """只拉不落：返回推断列 + 预览 + 容量预估（建表前唯一一次人工确认）。"""
    ensure_ddl(db)
    job = _job_out(_load_job(db, job_id)) if job_id else dict(payload or {})
    if not job.get("path") or not job.get("datasource_id"):
        raise BizError(BizCode.PARAM_INVALID, "试运行需要端点路径与所属连接", 400)
    ds = _api_ds_or_404(db, int(job["datasource_id"]))
    started = utcnow()
    try:
        rows, meta = fetch(db, ds, job, max_rows=min(int(job.get("max_rows") or 50000), 5000), max_pages=10)
    except FetchError as exc:
        _record_run(db, job, ds, started, status="error", error=f"{exc.reason}: {exc}"[:480],
                    http_status=exc.http_status, trigger="dry_run")
        raise BizError(BizCode.DS_UNREACHABLE if exc.reason == "unreachable" else BizCode.PARAM_INVALID,
                       str(exc), 504 if exc.reason == "unreachable" else 400,
                       data={"reason": exc.reason}) from exc
    cols = land.normalize_mapping(job["columns"]) if job.get("columns") else land.infer_columns(rows)
    est_bytes = sum(len(json.dumps(r, ensure_ascii=False)) for r in rows[:5000])
    drift = ""
    if job.get("target_table"):
        try:
            with land.warehouse().connect() as conn:
                have = land.existing_columns(conn, job["target_table"]) if land.table_exists(conn, job["target_table"]) else []
            plan = land.plan_ddl(job["target_table"], cols, have)
            drift = plan["drift"] or ("将新建表" if not have else "无结构变化")
        except ValueError as exc:
            raise BizError(BizCode.PARAM_INVALID, str(exc), 400) from exc
    run = _record_run(db, job, ds, started, status="ok", http_status=meta["http_status"],
                      pages=meta["pages"], rows_fetched=len(rows), truncated=meta["truncated"],
                      url=meta["url_redacted"], target_table=job.get("target_table"),
                      drift=drift, trigger="dry_run")
    db.commit()
    return {
        "columns": cols, "preview": rows[:max(1, min(int(max_preview), 200))],
        "rows_total": len(rows), "est_bytes": est_bytes, "http_status": meta["http_status"],
        "pages": meta["pages"], "truncated": meta["truncated"], "drift": drift,
        "envelope_keys": meta["envelope_keys"], "url_redacted": meta["url_redacted"],
        "run_id": run,
    }


def _record_run(db: Session, job: Dict[str, Any], ds: Datasource, started, *, status: str,
                error: Optional[str] = None, http_status: Optional[int] = None,
                pages: Optional[int] = None, rows_fetched: Optional[int] = None,
                rows_written: Optional[int] = None, truncated: bool = False,
                url: Optional[str] = None, target_table: Optional[str] = None,
                drift: Optional[str] = None, trigger: str = "manual",
                duration_ms: Optional[int] = None, run_obj: Optional[ApiSyncRun] = None) -> int:
    """写运行留痕（started_at 由调用方给；返回行 id 供 _m10_run_id 使用）。"""
    now = utcnow()
    if run_obj is not None:
        run_obj.status = status
        run_obj.error = error
        run_obj.http_status = http_status
        run_obj.pages_fetched = pages
        run_obj.rows_fetched = rows_fetched
        run_obj.rows_written = rows_written
        run_obj.truncated = 1 if truncated else 0
        run_obj.url_redacted = url
        run_obj.target_table = target_table
        run_obj.schema_drift = drift
        run_obj.finished_at = now
        run_obj.duration_ms = duration_ms if duration_ms is not None else int((now - started).total_seconds() * 1000)
        db.flush()
        return int(run_obj.id)
    r = ApiSyncRun(
        tenant_id=1, job_id=int(job.get("id") or 0), job_code=str(job.get("code") or ""),
        conn_name=ds.name, trigger=trigger, started_at=started, finished_at=now,
        duration_ms=duration_ms if duration_ms is not None else int((now - started).total_seconds() * 1000),
        http_status=http_status, pages_fetched=pages, rows_fetched=rows_fetched,
        rows_written=rows_written, truncated=1 if truncated else 0, status=status,
        error=error, url_redacted=url, target_table=target_table, schema_drift=drift,
    )
    db.add(r)
    db.flush()
    return int(r.id)


def run_job(db: Session, job_id: int, *, trigger: str = "manual") -> Dict[str, Any]:
    """执行一次同步：拉取 → 推断/映射 → DDL 对齐 → 写入 → 水位与留痕。

    失败绝不清空目标表、绝不推进水位；异常不外抛（返回 ok=False 供调度循环继续）。
    """
    ensure_ddl(db)
    j = _load_job(db, job_id)
    key = int(j.id)
    with _INFLIGHT_LOCK:
        if key in _INFLIGHT:
            return {"ok": False, "inflight": True, "job_id": key,
                    "error": "该作业正在同步中，请稍候"}
        _INFLIGHT.add(key)
    job = _job_out(j)
    started = utcnow()
    try:
        ds = _api_ds_or_404(db, j.datasource_id)
        try:
            rows, meta = fetch(db, ds, job, watermark=job["watermark_value"] if j.write_mode == "incremental" else None)
        except FetchError as exc:
            _record_run(db, job, ds, started, status="error", error=f"{exc.reason}: {exc}"[:480],
                        http_status=exc.http_status, trigger=trigger)
            j.last_run_at = utcnow()
            j.last_status = "error"
            j.last_error = f"{exc.reason}: {exc}"[:480]
            j.updated_at = j.last_run_at
            _maybe_auto_pause(db, j, exc.reason)
            db.commit()
            return {"ok": False, "job_id": key, "error": str(exc), "reason": exc.reason,
                    "rows_kept": _table_rows(j.target_table)}

        if not rows and j.empty_protect:
            _record_run(db, job, ds, started, status="skipped",
                        error="源返回 0 行，已按空结果保护策略跳过写入", http_status=meta["http_status"],
                        pages=meta["pages"], rows_fetched=0, url=meta["url_redacted"],
                        target_table=j.target_table, trigger=trigger)
            j.last_run_at = utcnow()
            j.last_status = "skipped"
            j.last_error = None
            j.updated_at = j.last_run_at
            db.commit()
            return {"ok": True, "skipped": True, "job_id": key, "rows_written": 0,
                    "rows_kept": _table_rows(j.target_table)}

        try:
            cols = land.normalize_mapping(job["columns"]) if job["columns"] else land.infer_columns(rows)
        except ValueError as exc:
            raise BizError(BizCode.PARAM_INVALID, str(exc), 400) from exc

        run_id = _record_run(db, job, ds, started, status="running", http_status=meta["http_status"],
                             pages=meta["pages"], rows_fetched=len(rows), url=meta["url_redacted"],
                             target_table=j.target_table, trigger=trigger)
        db.commit()  # 先落 running 行，拿到 run_id 供数据表 _m10_run_id 引用

        synced_at = iso_z(utcnow())
        pks = job["pk_columns"]
        with land.warehouse().begin() as conn:
            plan = land.align_table(conn, j.target_table, cols)
            if pks:
                land.ensure_pk_index(conn, j.target_table, pks)
            written = land.write_rows(
                conn, j.target_table, cols, rows, mode=j.write_mode, pk=pks,
                synced_at=synced_at, run_id=run_id,
            )
        new_wm = _advance_watermark(rows, job) if j.write_mode == "incremental" else None
        run_row = db.get(ApiSyncRun, run_id)  # 先前落的 running 行，按 id 精确认领更新（不重复插行）
        run_row.status = "ok"
        run_row.rows_written = written
        run_row.truncated = 1 if meta["truncated"] else 0
        run_row.schema_drift = plan["drift"]
        run_row.finished_at = utcnow()
        run_row.duration_ms = int((run_row.finished_at - started).total_seconds() * 1000)
        j.last_run_at = run_row.finished_at
        j.last_status = "ok"
        j.last_error = None
        j.last_rows = written
        j.updated_at = run_row.finished_at
        if new_wm:
            j.watermark_value = new_wm
        _trim_runs(db, key)
        _audit(db, "api_sync.run", 1, f"api_job:{j.code}",
               {"trigger": trigger, "rows": written, "table": j.target_table,
                "pages": meta["pages"], "truncated": bool(meta["truncated"])}, "")
        db.commit()
        return {"ok": True, "job_id": key, "rows_written": written, "rows_fetched": len(rows),
                "duration_ms": run_row.duration_ms, "truncated": bool(meta["truncated"]),
                "target_table": j.target_table, "drift": plan["drift"],
                "http_status": meta["http_status"], "watermark": j.watermark_value,
                "updated_at": iso_z(j.last_run_at)}
    except BizError as exc:
        db.rollback()
        j.last_run_at = utcnow()
        j.last_status = "error"
        j.last_error = exc.message[:480]
        j.updated_at = j.last_run_at
        db.commit()
        return {"ok": False, "job_id": key, "error": exc.message, "code": int(exc.code)}
    except Exception as exc:  # noqa: BLE001  同步失败不中断调度
        logger.exception("API 同步作业异常：%s", job.get("code"))
        db.rollback()
        j.last_run_at = utcnow()
        j.last_status = "error"
        j.last_error = f"{type(exc).__name__}: {str(exc)[:400]}"
        j.updated_at = j.last_run_at
        db.commit()
        return {"ok": False, "job_id": key, "error": str(exc)[:200]}
    finally:
        with _INFLIGHT_LOCK:
            _INFLIGHT.discard(key)


def _table_rows(table: str) -> Optional[int]:
    try:
        with land.warehouse().connect() as conn:
            if not land.table_exists(conn, table):
                return None
            return int(conn.exec_driver_sql(f"SELECT COUNT(*) FROM {land.q(table)}").fetchone()[0])
    except Exception:  # noqa: BLE001
        return None


def _advance_watermark(rows: List[Any], job: Dict[str, Any]) -> Optional[str]:
    """增量水位推进：取本批水位源字段最大值（ISO 串按字典序即时间序）。"""
    src = job.get("watermark_column")
    if not src:
        return None
    vals = []
    for row in rows:
        if isinstance(row, dict) and row.get(src) is not None:
            vals.append(str(row[src]))
    return max(vals) if vals else None


def _maybe_auto_pause(db: Session, j: ApiSyncJob, reason: str) -> None:
    """连续 3 次认证失败自动停用（防打爆对方服务，列表页据此显示「已自动暂停」）。"""
    if reason != "auth_failed":
        return
    recent = db.scalars(select(ApiSyncRun).where(
        ApiSyncRun.tenant_id == 1, ApiSyncRun.job_id == int(j.id),
        ApiSyncRun.status == "error",
    ).order_by(ApiSyncRun.id.desc()).limit(4)).all()
    hits = [r for r in recent if (r.error or "").startswith("auth_failed")]
    if len(hits) >= 3:
        j.enabled = 0
        logger.warning("API 作业连续认证失败，自动停用：%s", j.code)


def _trim_runs(db: Session, job_id: int) -> None:
    keep = int(settings.api_sync_history_keep)
    ids = [int(r[0]) for r in db.execute(text(
        "SELECT id FROM api_sync_run WHERE tenant_id=1 AND job_id=:j ORDER BY id DESC LIMIT -1 OFFSET :k"
    ), {"j": job_id, "k": keep}).fetchall()]
    if ids:
        db.execute(delete(ApiSyncRun).where(ApiSyncRun.id.in_(ids)))


def run_due(db: Session, *, now: Optional[Any] = None) -> List[Dict[str, Any]]:
    """执行所有到点作业（后台线程每 30s 调用；与产物页刷新同线程串行，避免写锁竞争）。"""
    ensure_ddl(db)
    now = now or utcnow()
    jobs = db.scalars(select(ApiSyncJob).where(
        ApiSyncJob.tenant_id == 1, ApiSyncJob.enabled == True,  # noqa: E712
        ApiSyncJob.interval_minutes > 0,
    )).all()
    out = []
    for j in jobs:
        if j.last_run_at is None or now - j.last_run_at >= timedelta(minutes=int(j.interval_minutes)):
            out.append({"job_id": int(j.id), "code": j.code, **run_job(db, int(j.id), trigger="schedule")})
    return out


# ---------------------------------------------------------------------------
# warehouse 概览 / 浏览 / 快照联动
# ---------------------------------------------------------------------------


def warehouse_bytes() -> int:
    p = settings.warehouse_db_file
    return p.stat().st_size if p.is_file() else 0


def tables(db: Session) -> Dict[str, Any]:
    """warehouse 概览：表清单（含归属连接身份）+ 按连接聚合的 groups + 孤儿表计数。

    归属关系只存在于应用库（api_sync_job.datasource_id + target_table）——warehouse 内
    没有任何归属元数据，故此处一次 IN 查询取回连接行（禁 N+1），前端据此分组。
    """
    ensure_ddl(db)
    overview = land.list_tables()
    jobs = {str(j.target_table): j for j in db.scalars(select(ApiSyncJob).where(ApiSyncJob.tenant_id == 1)).all()}
    conn_ids = {int(j.datasource_id) for j in jobs.values()}
    conns = {}
    if conn_ids:
        conns = {int(d.id): d for d in db.scalars(select(Datasource).where(Datasource.id.in_(conn_ids))).all()}
    items = []
    for t in overview["items"]:
        j = jobs.get(t["table"])
        d = conns.get(int(j.datasource_id)) if j else None
        items.append({
            **t,
            "job_id": int(j.id) if j else None,
            "job_name": j.name if j else None,
            "job_code": j.code if j else None,
            "write_mode": j.write_mode if j else None,
            "enabled": bool(j.enabled) if j else False,
            "interval_minutes": int(j.interval_minutes) if j else None,
            "last_status": j.last_status if j else None,
            "last_error": (j.last_error[:180] if j and j.last_error else None),
            "conn_id": int(d.id) if d else None,
            "conn_code": d.code if d else None,
            "conn_name": d.name if d else None,
            "conn_status": d.status if d else None,
            "conn_auth_type": d.auth_type if d else None,
        })
    # 组聚合：一个连接一组；无归属表的表进 conn_id=None 的孤儿组
    buckets: Dict[Optional[int], List[Dict[str, Any]]] = {}
    for it in items:
        buckets.setdefault(it["conn_id"], []).append(it)
    groups: List[Dict[str, Any]] = []
    for cid, rows in buckets.items():
        d = conns.get(cid) if cid else None
        statuses = [str(r["last_status"] or "") for r in rows if r["job_id"]]
        if any(s == "error" for s in statuses):
            worst = "error"
        elif statuses and all(not r["enabled"] for r in rows if r["job_id"]):
            worst = "disabled"
        elif any(s == "ok" for s in statuses):
            worst = "ok"
        else:
            worst = "pending"
        groups.append({
            "conn_id": cid,
            "conn_code": d.code if d else None,
            "conn_name": d.name if d else None,
            "conn_status": d.status if d else None,
            "conn_auth_type": d.auth_type if d else None,
            "table_count": len(rows),
            "row_total": sum(int(r["rows"] or 0) for r in rows),
            "data_bytes": sum(int(r["data_bytes"] or 0) for r in rows),
            "last_synced_at": max((r["last_synced_at"] for r in rows if r["last_synced_at"]), default=None),
            "worst_status": worst,
            "orphan": cid is None,
        })
    # 稳定两趟排序：先按最近同步倒序，再把孤儿组整体挪到末尾
    groups.sort(key=lambda g: g["last_synced_at"] or "", reverse=True)
    groups.sort(key=lambda g: bool(g["orphan"]))
    conn_total = db.scalar(select(func.count(Datasource.id)).where(
        Datasource.tenant_id == 1, Datasource.type == "api")) or 0
    return {"items": items, "groups": groups, "db_bytes": overview["db_bytes"],
            "db_path": overview["db_path"], "row_total": sum(i["rows"] for i in items),
            "table_total": len(items), "orphan_count": sum(1 for i in items if i["conn_id"] is None),
            "conn_total": int(conn_total)}


def table_detail(table: str) -> Dict[str, Any]:
    try:
        return land.table_detail(table)
    except KeyError:
        raise BizError(BizCode.NOT_FOUND, f"表 {table} 不存在", 404) from None


def browse_table(table: str, *, page: int = 1, size: int = 50, keyword: str = "") -> Dict[str, Any]:
    try:
        land.check_table(table)
    except ValueError as exc:
        raise BizError(BizCode.PARAM_INVALID, str(exc), 400) from exc
    try:
        return land.browse(table, page=page, size=size, keyword=keyword)
    except KeyError:
        raise BizError(BizCode.NOT_FOUND, f"表 {table} 不存在", 404) from None


def query_warehouse(sql: str, max_rows: int = 200) -> Dict[str, Any]:
    """warehouse 只读 SELECT（MCP api_query 用；不依赖 datasource 行是否存在）。"""
    stmt = (sql or "").strip().rstrip(";")
    low = stmt.lower()
    if not low.startswith("select"):
        raise BizError(BizCode.PARAM_INVALID, "仅允许 SELECT 查询", 400)
    if any(w in low for w in ("pragma", "attach", "detach", "insert", "update", "delete", "drop", "alter")):
        raise BizError(BizCode.PARAM_INVALID, "warehouse 查询面只读，禁止写与库结构语句", 400)
    limit = max(1, min(int(max_rows or 200), 2000))
    with land.warehouse().connect() as conn:
        result = conn.exec_driver_sql(f"SELECT * FROM ({stmt}) LIMIT {limit}")
        cols = [str(c) for c in result.keys()]
        rows = [land.jsonable(r) for r in result.fetchall()]
    return {"columns": cols, "rows": rows, "row_count": len(rows), "source": "warehouse"}


def make_snapshot(db: Session, job_id: int, *, webapp_id: int, row_limit: int = 500) -> Dict[str, Any]:
    """作业表 → 网页小程序数据快照（推荐项 5：一键联动大屏/小程序）。"""
    from app.services import webapp_service

    j = _load_job(db, job_id)
    detail = table_detail(j.target_table)
    cols = [c["name"] for c in detail["columns"] if not c["name"].startswith("_m10_")]
    sel = ", ".join(land.q(c) for c in cols)
    limit = max(1, min(int(row_limit), 500))
    with land.warehouse().connect() as conn:
        rows = [land._jsonable(r) for r in conn.exec_driver_sql(
            f"SELECT {sel} FROM {land.q(j.target_table)} ORDER BY rowid DESC LIMIT ?", (limit,)).fetchall()]
    payload = {"columns": [{"name": c} for c in cols], "rows": rows, "row_count": len(rows),
               "table": j.target_table, "job": j.code}
    content = webapp_service.render_adhoc_data_file(
        payload, updated_at=iso_z(utcnow()), view_name=f"api:{j.target_table}"[:120],
        provenance="api")  # P1-7：API 落库表 = 真实数据源
    webapp_service.upsert_webapp_file(db, int(webapp_id), "data", content, provenance="api")
    _audit(db, "api_sync.snapshot", 1, f"api_job:{j.code}", {"webapp_id": int(webapp_id), "rows": len(rows)}, "")
    db.commit()
    return {"webapp_id": int(webapp_id), "rows": len(rows), "table": j.target_table}


def ensure_warehouse_datasource(db: Session, *, operator_id: int = 1) -> Dict[str, Any]:
    """把 warehouse 注册成 type='sqlite' 数据源（视图/采集/MCP ds_query 零改动消费）。"""
    from app.services import datasource_service

    exists = db.scalar(select(Datasource).where(Datasource.tenant_id == 1, Datasource.code == "warehouse"))
    if exists is not None:
        return {"id": int(exists.id), "created": False, "code": "warehouse", "type": exists.type}
    try:
        out = datasource_service.create_datasource(db, _warehouse_payload(), operator_id, "system", "")
    except BizError as exc:
        # 存量库 CK_ds_type 枚举未放宽（迁移未成功）时退化：不阻断其余功能面
        db.rollback()
        logger.warning("warehouse 数据源注册失败（类型约束未放宽）：%s", exc.message)
        return {"id": None, "created": False, "code": "warehouse", "reason": exc.message}
    return {"id": int(out["id"]), "created": True, "code": "warehouse", "type": "sqlite"}


def _warehouse_payload():
    from app.schemas.datasource import DatasourceIn

    return DatasourceIn(
        name="本地数据仓库（API 落库）", code="warehouse", type="sqlite",
        host=str(settings.warehouse_db_file), port=0, database=None,
        auth_type="none", username=None, password=None,
        remark="API 同步作业落库的 SQLite 库，供视图/定时采集/大屏与 MCP ds_query 消费",
    )


def _audit(db: Session, action: str, user_id: int, target: str, detail: Dict[str, Any], ip: str) -> None:
    from app.services.audit_service import write_audit

    write_audit(db, action=action, user_id=user_id, target=target, detail=detail, ip=ip or None)
