"""定时采集任务（自动化任务）测试：DDL/CRUD/run_task/到点判定。"""
from __future__ import annotations

import json
import time

import pytest
from sqlalchemy import text

from app.core.database import SessionLocal
from app.core.errors import BizError
from app.services import webapp_refresh_service, webapp_service
from app.services.publish_service import publish as _pub_impl

_UQ = str(int(time.time()))[-6:]


@pytest.fixture
def db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _pub(db, **kw):
    kw.setdefault("kind", "webapp")
    kw.setdefault("title", "采集任务-" + str(abs(hash(str(kw))) % 10000))
    kw.setdefault("html", "<h1>c</h1>")
    from app.services import publish_service
    return publish_service.publish(db, **kw)


class _FakeResult:
    def __init__(self, cols, rows):
        self._cols, self._rows = cols, rows
    def keys(self):
        return self._cols
    def fetchmany(self, n):
        return self._rows[:n]


class _FakeConn:
    def __init__(self, cols, rows):
        self._r = _FakeResult(cols, rows)
    def execute(self, sql):
        return self._r
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False


class _FakeEng:
    def __init__(self, cols, rows):
        self._c = (cols, rows)
    def connect(self):
        return _FakeConn(*self._c)


def _ensure_ds(db):
    from app.models.datasource import Datasource
    ds = db.get(Datasource, 1)
    if ds is None:
        ds = Datasource(id=1, tenant_id=1, name="测试源", kind="sqlite",
                        database=":memory:", status="connected", created_by=1)
        db.add(ds)
        db.commit()
    return ds


def test_crud_and_select_guard(db):
    out = _pub(db)
    _ensure_ds(db)
    r = webapp_refresh_service.create_task(
        db, webapp_id=out["webapp_id"], datasource_id=1, sql="SELECT 1 AS n", interval_minutes=5)
    assert r["id"] > 0
    tasks = webapp_refresh_service.list_tasks(db, out["webapp_id"])
    assert len(tasks) == 1 and tasks[0]["enabled"] is True and tasks[0]["interval_minutes"] == 5
    with pytest.raises(BizError):
        webapp_refresh_service.create_task(
            db, webapp_id=out["webapp_id"], datasource_id=1, sql="DELETE FROM x")
    webapp_refresh_service.update_task(db, r["id"], enabled=False)
    assert webapp_refresh_service.list_tasks(db, out["webapp_id"])[0]["enabled"] is False
    webapp_refresh_service.delete_task(db, r["id"])
    assert webapp_refresh_service.list_tasks(db, out["webapp_id"]) == []


def test_run_task_writes_snapshot_and_watermark(db, monkeypatch):
    out = _pub(db, title="采集任务-运行" + _UQ)
    wid = out["webapp_id"]
    webapp_refresh_service.create_task(
        db, webapp_id=wid, datasource_id=1, sql="SELECT name, cnt FROM v", interval_minutes=5)
    task = webapp_refresh_service.list_tasks(db, wid)[0]
    row = db.get(__import__("app.models.webapp", fromlist=["WebAppRefreshTask"]).WebAppRefreshTask, task["id"])

    fake = _FakeEng(["name", "cnt"], [["物料A", 5], ["物料B", None]])
    import app.services.datasource_engine as eng_mod
    monkeypatch.setattr(eng_mod.engine_registry, "get_engine", lambda ds: fake)
    outcome = webapp_refresh_service.run_task(db, row)
    assert outcome["ok"] is True and outcome["rows"] == 2

    latest = webapp_service.latest(db, wid)
    assert latest["files"].get("data")
    content = webapp_service.get_webapp_file(db, wid, "data")["content"]
    assert "物料A" in content and "render" in content or "M10_DATA_FILES" in content
    trow = db.get(__import__("app.models.webapp", fromlist=["WebAppRefreshTask"]).WebAppRefreshTask, task["id"])
    assert trow.last_status == "ok" and trow.last_error is None


def test_run_due_skips_not_due(db, monkeypatch):
    out = _pub(db, title="采集任务-到点" + _UQ)
    wid = out["webapp_id"]
    webapp_refresh_service.create_task(
        db, webapp_id=wid, datasource_id=1, sql="SELECT 1 AS n", interval_minutes=60)
    task = webapp_refresh_service.list_tasks(db, wid)[0]
    row = db.get(__import__("app.models.webapp", fromlist=["WebAppRefreshTask"]).WebAppRefreshTask, task["id"])
    fake = _FakeEng(["n"], [[1]])
    import app.services.datasource_engine as eng_mod
    monkeypatch.setattr(eng_mod.engine_registry, "get_engine", lambda ds: fake)
    outcomes1 = webapp_refresh_service.run_due(db)
    assert any(o["task_id"] == task["id"] for o in outcomes1)
    # 刚跑过（60 分钟间隔）→ 第二轮不应重复执行
    outcomes2 = webapp_refresh_service.run_due(db)
    assert not any(o["task_id"] == task["id"] for o in outcomes2)


def test_run_task_error_recorded(db):
    _ensure_ds(db)
    out = _pub(db, title="采集任务-错误" + _UQ)
    from app.models.webapp import WebAppRefreshTask
    row = WebAppRefreshTask(tenant_id=1, webapp_id=out["webapp_id"], datasource_id=999999,
                            sql="SELECT 1", interval_minutes=60)  # 直插：绕过 create 校验以测运行期错误路径
    db.add(row)
    db.commit()
    outcome = webapp_refresh_service.run_task(db, row)
    assert outcome["ok"] is False
    assert row.last_status == "error" and row.last_error
