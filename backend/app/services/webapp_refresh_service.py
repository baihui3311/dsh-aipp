"""产物页定时采集服务（自动化任务，2026-12-04）。

018 采集任务执行器随域删除后的轻量回归：webapp_refresh_task 表绑定
（数据源 + SELECT-only SQL + 间隔分钟数），后台线程（main.py lifespan）
到点执行 → render_data_file → upsert_webapp_file("data") → touch 水位 →
在线产物页经 /latest 感知自动刷新。

表结构幂等直灌 SQLite（CREATE TABLE IF NOT EXISTS，kb_folder 同款）。
"""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.errors import BizCode, BizError
from app.models.datasource import Datasource
from app.models.webapp import WebAppRefreshTask
from app.schemas.common import iso_z

logger = logging.getLogger(__name__)

SELECT_LIMIT_ROWS = 500
DDL = """
CREATE TABLE IF NOT EXISTS webapp_refresh_task (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    webapp_id INTEGER NOT NULL,
    datasource_id INTEGER NOT NULL,
    sql TEXT NOT NULL,
    interval_minutes INTEGER NOT NULL DEFAULT 60,
    enabled INTEGER NOT NULL DEFAULT 1,
    row_limit INTEGER NOT NULL DEFAULT 500,
    last_run_at DATETIME NULL,
    last_status NVARCHAR(20) NULL,
    last_error TEXT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""


def ensure_ddl(db: Session) -> None:
    db.execute(text(DDL))
    db.commit()


def _load(db: Session, task_id: int) -> WebAppRefreshTask:
    t = db.get(WebAppRefreshTask, int(task_id))
    if t is None or t.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "采集任务不存在", 404)
    return t


def list_tasks(db: Session, webapp_id: int) -> List[Dict[str, Any]]:
    ensure_ddl(db)
    rows = db.scalars(select(WebAppRefreshTask).where(
        WebAppRefreshTask.tenant_id == 1,
        WebAppRefreshTask.webapp_id == int(webapp_id),
    ).order_by(WebAppRefreshTask.id)).all()
    out = []
    for t in rows:
        out.append({
            "id": int(t.id), "webapp_id": int(t.webapp_id),
            "datasource_id": int(t.datasource_id), "sql": t.sql,
            "interval_minutes": int(t.interval_minutes), "enabled": bool(t.enabled),
            "row_limit": int(t.row_limit), "last_run_at": iso_z(t.last_run_at) if t.last_run_at else None,
            "last_status": t.last_status, "last_error": t.last_error,
        })
    return out


def create_task(db: Session, *, webapp_id: int, datasource_id: int, sql: str,
                interval_minutes: int = 60, row_limit: int = 500) -> Dict[str, Any]:
    ensure_ddl(db)
    if db.get(Datasource, int(datasource_id)) is None:
        raise BizError(BizCode.PARAM_INVALID, "数据源不存在", 400)
    low = (sql or "").strip().lstrip().lower()
    if not (low.startswith("select") or low.startswith("with")):
        raise BizError(BizCode.PARAM_INVALID, "采集 SQL 仅允许 SELECT/WITH 开头（只读）", 400)
    t = WebAppRefreshTask(
        tenant_id=1, webapp_id=int(webapp_id), datasource_id=int(datasource_id),
        sql=(sql or "").strip(), interval_minutes=max(1, int(interval_minutes)),
        row_limit=max(1, min(int(row_limit), SELECT_LIMIT_ROWS)), enabled=True,
    )
    db.add(t)
    db.commit()
    return {"id": int(t.id)}


def update_task(db: Session, task_id: int, *, interval_minutes: Optional[int] = None,
                enabled: Optional[bool] = None, sql: Optional[str] = None,
                datasource_id: Optional[int] = None) -> Dict[str, Any]:
    t = _load(db, task_id)
    if interval_minutes is not None:
        t.interval_minutes = max(1, int(interval_minutes))
    if enabled is not None:
        t.enabled = bool(enabled)
    if sql is not None:
        low = sql.strip().lstrip().lower()
        if not (low.startswith("select") or low.startswith("with")):
            raise BizError(BizCode.PARAM_INVALID, "采集 SQL 仅允许 SELECT/WITH 开头（只读）", 400)
        t.sql = sql.strip()
    if datasource_id is not None:
        if db.get(Datasource, int(datasource_id)) is None:
            raise BizError(BizCode.PARAM_INVALID, "数据源不存在", 400)
        t.datasource_id = int(datasource_id)
    db.commit()
    return {"id": int(t.id)}


def delete_task(db: Session, task_id: int) -> Dict[str, Any]:
    t = _load(db, task_id)
    db.delete(t)
    db.commit()
    return {"id": int(t.id), "deleted": True}


def _run_select(ds, sql: str, row_limit: int):
    from sqlalchemy import text as sa_text

    from app.services.datasource_engine import engine_registry

    eng = engine_registry.get_engine(ds)
    with eng.connect() as conn:
        result = conn.execute(sa_text(sql))
        cols = [str(c) for c in result.keys()]
        rows = [[None if v is None else (str(v) if not isinstance(v, (int, float, str, bool)) else v)
                 for v in r] for r in result.fetchmany(row_limit)]
    return cols, rows


def run_task(db: Session, task: WebAppRefreshTask) -> Dict[str, Any]:
    """执行一次采集：SELECT → render_data_file → upsert webapp_file[data] + 水位。"""
    from app.services import webapp_service

    now = utcnow()
    try:
        ds = db.get(Datasource, int(task.datasource_id))
        if ds is None:
            raise RuntimeError("数据源不存在")
        cols, rows = _run_select(ds, task.sql, int(task.row_limit))
        content = webapp_service.render_adhoc_data_file(
            {"columns": cols, "rows": rows, "row_count": len(rows)},
            updated_at=iso_z(now), view_name=(task.sql or "")[:120],
            provenance="erp",  # P1-7：采集任务 = ERP 数据源真实拉取
        )
        webapp_service.upsert_webapp_file(db, int(task.webapp_id), "data", content,
                                          provenance="erp")
        task.last_run_at = now
        task.last_status = "ok"
        task.last_error = None
        db.commit()
        return {"ok": True, "rows": len(rows), "columns": cols, "updated_at": iso_z(now)}
    except Exception as exc:  # noqa: BLE001  采集失败不中断调度，状态落库
        task.last_run_at = now
        task.last_status = "error"
        task.last_error = str(exc)[:480]
        db.commit()
        return {"ok": False, "error": str(exc)[:200]}


def run_due(db: Session, *, now: Optional[Any] = None) -> List[Dict[str, Any]]:
    """执行所有到点任务（后台线程每 30s 调用一次）。"""
    ensure_ddl(db)
    now = now or utcnow()
    due: List[Dict[str, Any]] = []
    tasks = db.scalars(select(WebAppRefreshTask).where(
        WebAppRefreshTask.tenant_id == 1, WebAppRefreshTask.enabled == True)).all()  # noqa: E712
    for t in tasks:
        if t.last_run_at is None or now - t.last_run_at >= timedelta(minutes=int(t.interval_minutes)):
            due.append(t)
    outcomes = []
    for t in due:
        outcomes.append({"task_id": int(t.id), "webapp_id": int(t.webapp_id), **run_task(db, t)})
    return outcomes
