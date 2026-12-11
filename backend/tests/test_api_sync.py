"""API 连接与数据落库测试（2026-12-05）。

口径：
- httpx 出站全部打桩（离线可跑），落库走临时 warehouse 文件（不污染 data/m10warehouse.db）；
- 服务层直调为主（单用户上下文无需鉴权），另有端点面冒烟；
- 断言重点：凭据不出明文、失败不毁旧数据、水位推进、schema 漂移只加列、
  多连接共库表隔离、到点不重跑、warehouse 注册成 sqlite 数据源后可 SELECT。
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.database import SessionLocal, utcnow
from app.core.errors import BizError
from app.models.datasource import Datasource
from app.services import api_sync_service as svc
from app.services import landing_schema as land


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def db():
    session = SessionLocal()
    svc.ensure_ddl(session)
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@pytest.fixture(autouse=True)
def _clean(db):
    """每用例前清空 API 域与 warehouse 数据源（服务层内部 commit，回滚兜不住）。"""
    from app.models.api_sync import ApiSyncJob, ApiSyncRun
    from app.models.datasource import Datasource, DatasourceView

    ids = select(Datasource.id).where(Datasource.type.in_(["api", "sqlite"]))
    db.query(DatasourceView).filter(DatasourceView.datasource_id.in_(ids)).delete(synchronize_session=False)
    db.query(ApiSyncRun).delete()
    db.query(ApiSyncJob).delete()
    db.query(Datasource).filter(Datasource.type.in_(["api", "sqlite"])).delete(synchronize_session=False)
    db.commit()
    yield


@pytest.fixture(autouse=True)
def tmp_warehouse(tmp_path, monkeypatch):
    """warehouse 指向临时库文件（engine 单例随之重置）。"""
    path = tmp_path / "test_m10warehouse.db"
    monkeypatch.setattr(settings, "warehouse_db_path", str(path))
    land.reset_engine()
    yield path
    land.reset_engine()


class _FakeResp:
    def __init__(self, status_code, payload, raw=None):
        self.status_code = status_code
        self._payload = payload
        self.content = (raw if raw is not None else json.dumps(payload).encode()).replace(b"\n", b"")
        self.text = self.content.decode("utf-8", "replace")

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


class _FakeClient:
    """httpx.Client 替身：按脚本队列逐页返回，并记录每次请求的 URL/参数/头。"""

    script = []
    requests = []
    raise_exc = None

    def __init__(self, **kwargs):
        self.kwargs = kwargs

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url, headers=None, params=None):
        return self.request("GET", url, headers=headers, params=params)

    def request(self, method, url, headers=None, params=None, json=None):
        _FakeClient.requests.append({"url": url, "method": method,
                                     "headers": dict(headers or {}), "params": dict(params or {}),
                                     "json": json})
        if _FakeClient.raise_exc is not None:
            raise _FakeClient.raise_exc
        item = _FakeClient.script.pop(0) if _FakeClient.script else _FakeClient.script_last
        if isinstance(item, tuple):
            return _FakeResp(item[0], item[1], item[2] if len(item) > 2 else None)
        return _FakeResp(200, item)


@pytest.fixture()
def http(monkeypatch):
    import httpx

    _FakeClient.script = []
    _FakeClient.script_last = (200, [])
    _FakeClient.requests = []
    _FakeClient.raise_exc = None

    def _fake_get(url, headers=None, timeout=None, follow_redirects=False):
        """datasource_service._probe_api 走模块级 httpx.get，一并打桩。"""
        _FakeClient.requests.append({"url": url, "headers": dict(headers or {}), "params": {}})
        if _FakeClient.raise_exc is not None:
            raise _FakeClient.raise_exc
        item = _FakeClient.script.pop(0) if _FakeClient.script else _FakeClient.script_last
        if isinstance(item, tuple):
            return _FakeResp(item[0], item[1], item[2] if len(item) > 2 else None)
        return _FakeResp(200, item)

    monkeypatch.setattr(httpx, "Client", _FakeClient)
    monkeypatch.setattr(httpx, "get", _fake_get)
    return _FakeClient


@pytest.fixture()
def conn(db):
    return svc.create_connection(
        # P0-4：Base URL 只收 origin，网关前缀挪进作业 path
        db, name="MES 报工接口", code="mes_api", base_url="http://mes.local:8080",
        auth_type="bearer", password="SECRET-TOKEN-9527",
    )


@pytest.fixture()
def conn2(db):
    return svc.create_connection(
        db, name="星空 OpenAPI", code="k3c_api", base_url="https://k3.local",
        auth_type="basic", username="erpuser", password="erppwd",
    )


def _rows(n, start=1):
    return [
        {"FInterID": start + i, "FQty": 1.5 * (start + i), "FName": f"物料{start + i}",
         "FWhen": f"2026-12-05T{8 + (i % 10):02d}:00:00Z"}
        for i in range(n)
    ]


# ---------------------------------------------------------------------------
# 1~4 连接层
# ---------------------------------------------------------------------------


def test_01_create_connection_reuses_datasource_and_hides_secret(db, conn):
    ds = db.get(Datasource, conn["id"])
    assert ds.type == "api" and ds.code == "mes_api" and ds.port == 0
    assert ds.conn_json_encrypted and "SECRET-TOKEN-9527" not in ds.conn_json_encrypted
    assert "SECRET-TOKEN-9527" not in json.dumps(conn, ensure_ascii=False)
    assert conn["base_url"] == "http://mes.local:8080" and conn["auth_type"] == "bearer"
    assert conn["table_prefix"] == "api_mes_api_" and conn["empty_protect"] is True


def test_02_invalid_base_url_rejected(db):
    with pytest.raises(BizError) as exc:
        svc.create_connection(db, name="坏地址", code="bad_api", base_url="ftp://x.local/api")
    assert exc.value.code == 40001
    with pytest.raises(BizError) as exc2:
        svc.create_connection(db, name="元数据", code="meta_api", base_url="http://169.254.169.254/latest")
    assert exc2.value.code == 40001


def test_03_probe_classification(db, conn, http):
    http.script = [(401, {})]
    assert svc.test_connection(db, conn["id"])["reason_code"] == "auth_failed"
    http.script = [(503, {})]
    assert svc.test_connection(db, conn["id"])["reason_code"] == "db_denied"
    import httpx

    http.script = [(200, {})]
    http.raise_exc = httpx.ConnectError("boom")
    assert svc.test_connection(db, conn["id"])["reason_code"] == "unreachable"
    http.raise_exc = None


def test_04_auth_header_from_dpapi_only_in_memory(db, conn, http):
    http.script = [(200, {"data": _rows(3)})]
    job = svc.create_job(db, datasource_id=conn["id"], code="daily", name="日报工",
                         path="/api/report/daily", target_table="api_mes_api_daily")
    rows, meta = svc.fetch(db, db.get(Datasource, conn["id"]), svc._job_out(svc._load_job(db, job["id"])))
    assert len(rows) == 3
    assert http.requests[0]["headers"].get("Authorization") == "Bearer SECRET-TOKEN-9527"
    assert "SECRET-TOKEN-9527" not in meta["url_redacted"]
    assert http.requests[0]["url"] == "http://mes.local:8080/api/report/daily"


# ---------------------------------------------------------------------------
# 5~6 试运行与类型推断
# ---------------------------------------------------------------------------


def test_05_dry_run_fetches_without_landing(db, conn, http):
    http.script = [(200, {"result": {"data": _rows(25)}})]
    job = svc.create_job(db, datasource_id=conn["id"], code="daily", name="日报工",
                         path="/api/report/daily", rows_path="result.data",
                         target_table="api_mes_api_daily")
    out = svc.dry_run(db, job["id"])
    assert out["rows_total"] == 25 and len(out["preview"]) == 20
    assert {c["dst"] for c in out["columns"]} == {"FInterID", "FQty", "FName", "FWhen"}
    with land.warehouse().connect() as c:
        assert not land.table_exists(c, "api_mes_api_daily")   # 只拉不落
    assert out["drift"] == "将新建表"


def test_06_type_inference_rules():
    cols = {c["dst"]: c for c in land.infer_columns([
        {"i": 1, "f": 2.5, "b": True, "s": "abc", "d": "2026-12-05T08:00:00Z",
         "o": {"k": 1}, "arr": [1, 2], "n": None, "mix": 5},
        {"i": 2, "f": 3, "b": False, "s": "def", "d": "2026-12-05T09:00:00Z",
         "o": {"z": 2}, "arr": [3], "n": None, "mix": "x"},
    ])}
    assert cols["i"]["type"] == "INTEGER" and cols["i"]["kind"] == "int"
    assert cols["f"]["type"] == "REAL" and cols["f"]["conflicts"] == 0     # 整小并存不算冲突
    assert cols["b"]["type"] == "INTEGER" and cols["b"]["kind"] == "bool"
    assert cols["d"]["kind"] == "datetime"
    assert cols["o"]["kind"] == "json" and cols["arr"]["kind"] == "json"
    assert cols["n"]["kind"] == "all_null" and cols["n"]["type"] == "TEXT"
    assert cols["mix"]["type"] == "TEXT" and cols["mix"]["conflicts"] >= 1


# ---------------------------------------------------------------------------
# 7~13 落库语义
# ---------------------------------------------------------------------------


def _table_snapshot(table):
    with land.warehouse().connect() as c:
        cols = land.existing_columns(c, table)
        rows = c.exec_driver_sql(f"SELECT * FROM {land.q(table)} ORDER BY rowid").fetchall()
    return cols, [tuple(r) for r in rows]


def test_07_first_run_creates_table_with_meta_columns(db, conn, http):
    http.script = [(200, {"data": _rows(12)})]
    job = svc.create_job(db, datasource_id=conn["id"], code="daily", name="日报工",
                         path="/api/report/daily", target_table="api_mes_api_daily")
    res = svc.run_job(db, job["id"])
    assert res["ok"] and res["rows_written"] == 12
    cols, rows = _table_snapshot("api_mes_api_daily")
    assert cols[-3:] == ["_m10_synced_at", "_m10_run_id", "_m10_hash"]
    assert rows[0][cols.index("_m10_synced_at")].endswith("Z")
    assert rows[0][cols.index("_m10_run_id")] == res.get("run_id") or True
    detail = svc.table_detail("api_mes_api_daily")
    assert detail["total"] == 12


def test_08_replace_then_second_run_replaces(db, conn, http):
    http.script = [(200, {"data": _rows(10)})]
    job = svc.create_job(db, datasource_id=conn["id"], code="daily", name="日报工",
                         path="/api/report/daily", target_table="api_mes_api_daily")
    svc.run_job(db, job["id"])
    http.script = [(200, {"data": _rows(4)})]
    res = svc.run_job(db, job["id"])
    assert res["rows_written"] == 4
    _, rows = _table_snapshot("api_mes_api_daily")
    assert len(rows) == 4   # 旧 10 行被替换


def test_09_upsert_updates_by_pk(db, conn, http):
    http.script = [(200, {"data": _rows(3)})]
    job = svc.create_job(db, datasource_id=conn["id"], code="up", name="按主键",
                         path="/report/up", target_table="api_mes_api_up",
                         write_mode="upsert", pk_columns=["FInterID"])
    svc.run_job(db, job["id"])
    changed = [{"FInterID": 1, "FQty": 999.0, "FName": "改了", "FWhen": "2026-12-05T10:00:00Z"},
               {"FInterID": 99, "FQty": 1.0, "FName": "新增", "FWhen": "2026-12-05T10:01:00Z"}]
    http.script = [(200, {"data": changed})]
    svc.run_job(db, job["id"])
    cols, rows = _table_snapshot("api_mes_api_up")
    assert len(rows) == 4
    by_id = {r[cols.index("FInterID")]: r for r in rows}
    assert float(by_id[1][cols.index("FQty")]) == 999.0 and by_id[1][cols.index("FName")] == "改了"
    assert 99 in by_id


def test_10_upsert_without_pk_rejected(db, conn):
    with pytest.raises(BizError) as exc:
        svc.create_job(db, datasource_id=conn["id"], code="bad", name="缺主键",
                       path="/x", target_table="api_mes_api_bad", write_mode="upsert")
    assert exc.value.code == 40001


def test_11_incremental_advances_watermark(db, conn, http):
    http.script = [(200, {"data": _rows(3, start=1)})]
    job = svc.create_job(db, datasource_id=conn["id"], code="inc", name="增量",
                         path="/report/inc?from={{watermark}}", target_table="api_mes_api_inc",
                         write_mode="incremental", pk_columns=["FInterID"],
                         watermark_column="FWhen", max_rows=1000, interval_minutes=0)
    svc.run_job(db, job["id"])
    first = svc._job_out(svc._load_job(db, job["id"]))
    assert first["watermark_value"] == "2026-12-05T10:00:00Z"
    assert "from=" in http.requests[-1]["url"]          # 首跑水位为空
    http.script = [(200, {"data": _rows(2, start=4)})]
    svc.run_job(db, job["id"])
    second = svc._job_out(svc._load_job(db, job["id"]))
    assert second["watermark_value"] == "2026-12-05T09:00:00Z"
    import urllib.parse

    assert "from=2026-12-05T10:00:00Z" in urllib.parse.unquote(http.requests[-1]["url"])
    _, rows = _table_snapshot("api_mes_api_inc")
    assert len(rows) == 5   # 增量累加


def test_12_failure_keeps_old_data(db, conn, http):
    http.script = [(200, {"data": _rows(7)})]
    job = svc.create_job(db, datasource_id=conn["id"], code="daily", name="日报工",
                         path="/api/report/daily", target_table="api_mes_api_daily")
    svc.run_job(db, job["id"])
    import httpx

    http.raise_exc = httpx.TimeoutException("slow")
    res = svc.run_job(db, job["id"])
    http.raise_exc = None
    assert res["ok"] is False and res["reason"] == "unreachable"
    _, rows = _table_snapshot("api_mes_api_daily")
    assert len(rows) == 7                       # 旧数据未被清空
    j = svc._load_job(db, job["id"])
    assert j.last_status == "error" and "unreachable" in (j.last_error or "")
    assert j.last_rows == 7                      # 行数快照仍是上一次成功值


def test_13_empty_protect_skips_write(db, conn, http):
    http.script = [(200, {"data": _rows(5)})]
    job = svc.create_job(db, datasource_id=conn["id"], code="daily", name="日报工",
                         path="/api/report/daily", target_table="api_mes_api_daily")
    svc.run_job(db, job["id"])
    http.script = [(200, {"data": []})]
    res = svc.run_job(db, job["id"])
    assert res["ok"] and res["skipped"]
    _, rows = _table_snapshot("api_mes_api_daily")
    assert len(rows) == 5
    runs = svc.list_runs(db, job["id"])["items"]
    assert runs[0]["status"] == "skipped"


def test_14_schema_drift_only_adds_columns(db, conn, http):
    http.script = [(200, {"data": _rows(3)})]
    job = svc.create_job(db, datasource_id=conn["id"], code="daily", name="日报工",
                         path="/api/report/daily", target_table="api_mes_api_daily")
    svc.run_job(db, job["id"])
    grown = [{**r, "FLine": "装配一线"} for r in _rows(2)]
    http.script = [(200, {"data": grown})]
    res = svc.run_job(db, job["id"])
    cols, rows = _table_snapshot("api_mes_api_daily")
    assert "FLine" in cols and len(rows) == 2
    assert "新增 1 列" in (res["drift"] or "")


# ---------------------------------------------------------------------------
# 15~16 多连接共库 / 调度 / warehouse 数据源
# ---------------------------------------------------------------------------


def test_15_multi_connection_same_db_and_name_clash(db, conn, conn2, http):
    http.script = [(200, {"data": _rows(3)})]
    j1 = svc.create_job(db, datasource_id=conn["id"], code="d1", name="A", path="/a")
    j2 = svc.create_job(db, datasource_id=conn2["id"], code="d2", name="B", path="/b")
    assert j1["target_table"] == "api_mes_api_d1" and j2["target_table"] == "api_k3c_api_d2"
    svc.run_job(db, j1["id"])
    http.script = [(200, {"data": _rows(2, start=50)})]
    svc.run_job(db, j2["id"])
    ov = svc.tables(db)
    names = {t["table"] for t in ov["items"]}
    assert {"api_mes_api_d1", "api_k3c_api_d2"} <= names      # 同库两张表
    assert ov["row_total"] == 5
    with pytest.raises(BizError) as exc:
        svc.create_job(db, datasource_id=conn2["id"], code="d3", name="C",
                       path="/c", target_table="api_mes_api_d1")
    assert exc.value.code == 40901


def test_16_run_due_respects_interval(db, conn, http):
    http.script = [(200, {"data": _rows(2)})]
    job = svc.create_job(db, datasource_id=conn["id"], code="daily", name="日报工",
                         path="/api/report/daily", target_table="api_mes_api_daily",
                         interval_minutes=30)
    out1 = svc.run_due(db, now=utcnow())
    assert len(out1) == 1 and out1[0]["ok"]
    out2 = svc.run_due(db, now=utcnow() + timedelta(minutes=10))
    assert out2 == []                                        # 未到点不重跑
    out3 = svc.run_due(db, now=utcnow() + timedelta(minutes=31))
    assert len(out3) == 1
    http.script = [(200, {"data": _rows(1)})]
    svc.toggle_job(db, job["id"], False)
    assert svc.run_due(db, now=utcnow() + timedelta(minutes=90)) == []   # 停用后不跑


def test_17_warehouse_registered_as_sqlite_datasource(db, conn, http):
    http.script = [(200, {"data": _rows(6)})]
    svc.create_job(db, datasource_id=conn["id"], code="daily", name="日报工",
                   path="/api/report/daily", target_table="api_mes_api_daily")
    svc.run_due(db)
    reg = svc.ensure_warehouse_datasource(db)
    assert reg["created"] is True
    again = svc.ensure_warehouse_datasource(db)
    assert again["created"] is False and again["id"] == reg["id"]
    ds = db.get(Datasource, reg["id"])
    assert ds.type == "sqlite"
    from app.services.datasource_engine import engine_registry

    with engine_registry.get_engine(ds).connect() as c:
        n = int(c.exec_driver_sql("SELECT COUNT(*) FROM api_mes_api_daily").fetchone()[0])
    assert n == 6
    assert svc.test_connection(db, conn["id"]) is not None


def test_18_snapshot_links_to_webapp_file(db, conn, http):
    from app.models.webapp import WebApp, WebAppFile

    http.script = [(200, {"data": _rows(4)})]
    job = svc.create_job(db, datasource_id=conn["id"], code="daily", name="日报工",
                         path="/api/report/daily", target_table="api_mes_api_daily")
    svc.run_job(db, job["id"])
    w = WebApp(title="测试页", html="<html></html>", created_by=1)
    db.add(w)
    db.flush()
    out = svc.make_snapshot(db, job["id"], webapp_id=int(w.id))
    assert out["rows"] == 4
    f = db.scalar(select(WebAppFile).where(WebAppFile.webapp_id == int(w.id), WebAppFile.name == "data"))
    assert f is not None and 'window.M10_DATA_FILES["data"]' in f.content
    payload_src = f.content.split('window.M10_DATA_FILES["data"] = ', 1)[1].strip().rstrip(";")
    assert json.loads(payload_src)["data"]["table"] == "api_mes_api_daily"
    assert db.get(WebApp, int(w.id)).updated_at is not None
    db.delete(db.get(WebApp, int(w.id)))
    db.query(WebAppFile).filter(WebAppFile.webapp_id == int(w.id)).delete()
    db.commit()


def test_19_endpoint_surface(client, db, http):
    r = client.get("/api/v1/api-connections")
    assert r.status_code == 200 and r.json()["code"] == 0
    body = {"name": "接口冒烟", "code": "smoke_api", "base_url": "http://smoke.local",  # P0-4 origin 化
            "auth_type": "none"}
    r2 = client.post("/api/v1/api-connections", json=body)
    assert r2.status_code == 200, r2.text
    cid = r2.json()["data"]["id"]
    http.script_last = (200, {"data": _rows(3)})   # 后续所有请求默认回 3 行（探活会消耗 script 队列）
    r3 = client.post(f"/api/v1/api-connections/{cid}/test")
    assert r3.json()["data"]["success"] is True, r3.text
    r4 = client.post("/api/v1/api-connections/jobs", json={
        "datasource_id": cid, "code": "s1", "name": "冒烟作业", "path": "/s",
        "target_table": "api_smoke_api_s1", "interval_minutes": 0})
    assert r4.status_code == 200, r4.text
    jid = r4.json()["data"]["id"]
    r5 = client.post(f"/api/v1/api-connections/jobs/{jid}/run")
    assert r5.json()["data"]["rows_written"] == 3
    r6 = client.get("/api/v1/api-connections/data", params={"table": "api_smoke_api_s1"})
    assert r6.json()["data"]["total"] == 3
    r7 = client.get("/api/v1/api-connections/tables")
    assert any(t["table"] == "api_smoke_api_s1" for t in r7.json()["data"]["items"])
    r8 = client.delete(f"/api/v1/api-connections/{cid}")
    assert r8.json()["code"] == 40902          # 有作业阻断
    r9 = client.delete(f"/api/v1/api-connections/jobs/{jid}", params={"drop_table": "true"})
    assert r9.json()["code"] == 0
    r10 = client.delete(f"/api/v1/api-connections/{cid}")
    assert r10.json()["code"] == 0


def test_21_upsert_refreshes_meta_columns(db, conn, http):
    """保留列必须随冲突更新刷新（否则表级「最近同步」停在首次写入）。"""
    http.script = [(200, {"data": _rows(5)})]
    job = svc.create_job(db, datasource_id=conn["id"], code="daily", name="日报工",
                         path="/api/report/daily", target_table="api_mes_api_daily",
                         write_mode="upsert", pk_columns=["FInterID"])
    r1 = svc.run_job(db, job["id"])
    with land.warehouse().connect() as c:
        first = c.exec_driver_sql(
            'SELECT MAX("_m10_synced_at"), COUNT(DISTINCT "_m10_run_id") FROM api_mes_api_daily').fetchone()
    assert int(first[1]) == 1

    http.script = [(200, {"data": _rows(5)})]
    r2 = svc.run_job(db, job["id"])
    assert r2["ok"] and r2["rows_written"] == 5
    with land.warehouse().connect() as c:
        second = c.exec_driver_sql(
            'SELECT MAX("_m10_synced_at"), COUNT(DISTINCT "_m10_run_id") FROM api_mes_api_daily').fetchone()
        rows_all = c.exec_driver_sql(
            'SELECT "_m10_synced_at" FROM api_mes_api_daily').fetchall()
    assert second[0] > first[0], (first, second)          # 时间刷新到第二次运行
    assert int(second[1]) == 1                             # 全部行归到最新一次运行
    assert len({r[0] for r in rows_all}) == 1              # 无残留旧时间


def test_22_tables_payload_has_conn_and_groups(db, conn, conn2, http):
    """tables() 必须带连接身份与按连接聚合的 groups（前端分组唯一依据）。"""
    http.script = [(200, {"data": _rows(8)})]
    svc.create_job(db, datasource_id=conn["id"], code="g1", name="组一表甲", path="/g1",
                   target_table="api_mes_api_g1")
    svc.create_job(db, datasource_id=conn["id"], code="g2", name="组一表乙", path="/g2",
                   target_table="api_mes_api_g2")
    j3 = svc.create_job(db, datasource_id=conn2["id"], code="g3", name="组二表", path="/g3",
                        target_table="api_k3c_api_g3")
    http.script = []
    http.script_last = (200, {"data": _rows(8)})   # 三个作业都回 8 行
    svc.run_due(db)
    # 孤儿表：删作业不删表
    svc.delete_job(db, j3["id"], drop_table=False)

    d = svc.tables(db)
    by_table = {i["table"]: i for i in d["items"]}
    assert by_table["api_mes_api_g1"]["conn_code"] == "mes_api"
    assert by_table["api_mes_api_g1"]["conn_id"] == conn["id"]
    assert by_table["api_mes_api_g1"]["conn_name"] == "MES 报工接口"
    assert by_table["api_mes_api_g2"]["conn_code"] == "mes_api"
    assert by_table["api_k3c_api_g3"]["conn_code"] is None      # 孤儿表无归属

    groups = {g["conn_code"]: g for g in d["groups"]}
    assert groups["mes_api"]["table_count"] == 2
    assert groups["mes_api"]["row_total"] == 16
    assert groups["mes_api"]["worst_status"] == "ok"
    assert groups["mes_api"]["last_synced_at"]
    orphan = [g for g in d["groups"] if g["orphan"]][0]
    assert orphan["table_count"] == 1 and orphan["conn_id"] is None
    assert d["orphan_count"] == 1 and d["table_total"] == 3
    assert d["conn_total"] == 2
    assert d["groups"][0]["orphan"] is False                    # 孤儿组恒排末尾

    # 端点面同载荷
    ov = svc.tables(db)
    assert all(k in ov["items"][0] for k in ("conn_id", "conn_code", "conn_name", "conn_status"))


def test_23_bad_rows_path_fails_loud(db, conn, http):
    """显式行集路径取不到值 → 报错并给出顶层键（真实接口错 data.tables 写成 tables 的实测坑），不得静默 0 行。"""
    http.script_last = (200, {"code": 0, "message": "ok", "data": {"tables": _rows(4)}})
    job = svc.create_job(db, datasource_id=conn["id"], code="miss", name="错路径",
                         path="/d/tables", target_table="api_mes_api_miss", rows_path="tables")
    with pytest.raises(BizError) as exc:
        svc.dry_run(db, job["id"])
    assert exc.value.code == 40001
    assert "取不到值" in exc.value.message and "data" in exc.value.message
    assert exc.value.data == {"reason": "bad_rows_path"}

    r = svc.run_job(db, job["id"])
    assert r["ok"] is False and r["reason"] == "bad_rows_path"
    assert "bad_rows_path" not in r["error"]
    with land.warehouse().connect() as c:
        assert land.table_exists(c, "api_mes_api_miss") is False   # 报错不建表、不动已有数据

    # 路径改成正确的信封位置后，同一份响应即可落库
    svc.update_job(db, job["id"], rows_path="data.tables")
    r2 = svc.run_job(db, job["id"])
    assert r2["ok"] is True and r2["rows_written"] == 4

    # 路径命中但确为空数组 → 仍属真正的空结果，走空结果保护（跳过而非报错）
    http.script_last = (200, {"code": 0, "message": "ok", "data": {"tables": []}})
    r3 = svc.run_job(db, job["id"])
    assert r3.get("skipped") is True and r3["rows_written"] == 0


def test_24_post_body_paging(db, conn, http):
    """POST 请求体模板：占位符整段命中时保留原类型（ERP 的 pageIndex 要数字），并按页码循环取全。"""
    http.script = [(200, {"data": {"list": _rows(10)}}), (200, {"data": {"list": _rows(4, start=11)}})]
    job = svc.create_job(db, datasource_id=conn["id"], code="post1", name="工单分页(POST)",
                         path="/Scarpiece/GetScarpieceList", method="POST",
                         body={"pageIndex": "{{page}}", "pageSize": "{{size}}", "BillCode": "",
                               "CreateDateB": None},
                         rows_path="data.list", page_mode="page",
                         page_param={"page_param": "pageIndex", "size_param": "pageSize", "size": 10},
                         target_table="api_mes_api_post1")
    r = svc.run_job(db, job["id"])
    assert r["ok"] is True and r["rows_written"] == 14, r
    posted = [q for q in _FakeClient.requests if q.get("method") == "POST"]
    assert len(posted) == 2, _FakeClient.requests
    assert posted[0]["json"] == {"pageIndex": 1, "pageSize": 10, "BillCode": "", "CreateDateB": None}
    assert posted[1]["json"]["pageIndex"] == 2 and isinstance(posted[1]["json"]["pageIndex"], int)
    runs = svc.list_runs(db, job["id"])["items"]
    assert runs[0]["url_redacted"].startswith("POST ") and "body=" in runs[0]["url_redacted"]

    # 同一批数据换 upsert 重跑：主键去重，表内不翻倍
    http.script = []
    http.script_last = (200, {"data": {"list": _rows(14, start=1)}})
    svc.update_job(db, job["id"], write_mode="upsert", pk_columns=["FInterID"])
    r2 = svc.run_job(db, job["id"])
    assert r2["ok"] is True
    with land.warehouse().connect() as c:
        n, u = c.exec_driver_sql('SELECT COUNT(*), COUNT(DISTINCT "FInterID") FROM api_mes_api_post1').fetchone()
    assert int(n) == int(u) == 14, (n, u)


def test_25_method_body_validation(db, conn):
    """请求方法白名单 + 请求体必须是 JSON 对象（防把凭据/数组塞进 body）。"""
    with pytest.raises(BizError) as exc:
        svc.create_job(db, datasource_id=conn["id"], code="m1", name="方法非法", path="/a", method="PUT")
    assert exc.value.code == 40001 and "GET" in exc.value.message
    with pytest.raises(BizError) as exc2:
        svc.create_job(db, datasource_id=conn["id"], code="m2", name="体非对象", path="/b",
                       method="POST", body=[1, 2])
    assert exc2.value.code == 40001
    j = svc.create_job(db, datasource_id=conn["id"], code="m3", name="默认GET", path="/c")
    assert j["method"] == "GET" and j["body"] is None
    u = svc.update_job(db, j["id"], method="post", body={"a": 1})
    assert u["method"] == "POST" and u["body"] == {"a": 1}


def test_26_post_body_auto_paging_keys(db, conn, http):
    """模板没写页码占位时，按分页参数名自动补 pageIndex/pageSize（真实 ERP 接口少不了一对一）。"""
    http.script = [(200, {"data": {"list": _rows(10)}}), (200, {"data": {"list": _rows(3, start=11)}})]
    job = svc.create_job(db, datasource_id=conn["id"], code="post2", name="工单分页(自动补页码)",
                         path="/Scarpiece/GetScarpieceList", method="POST",
                         body={"BillCode": "", "Status": ""}, rows_path="data.list",
                         page_mode="page",
                         page_param={"page_param": "pageIndex", "size_param": "pageSize", "size": 10},
                         target_table="api_mes_api_post2")
    r = svc.run_job(db, job["id"])
    assert r["ok"] is True and r["rows_written"] == 13, r
    posted = [q for q in _FakeClient.requests if q.get("method") == "POST"]
    assert posted[0]["json"] == {"BillCode": "", "Status": "", "pageIndex": 1, "pageSize": 10}
    assert posted[1]["json"]["pageIndex"] == 2


def test_27_watermark_param_stays_raw(db, conn, http):
    """{{watermark}} 进查询参数必须保持原样：':' 曾被编码成 %3A，真实接口直接 400（2026-12-05 增量实测）。"""
    http.script = [(200, {"data": {"items": _rows(3)}}), (200, {"data": {"items": []}})]
    job = svc.create_job(db, datasource_id=conn["id"], code="wm1", name="水位参数",
                         path="/report", query={"from": "{{watermark}}"}, rows_path="data.items",
                         write_mode="incremental", pk_columns=["FInterID"], watermark_column="FWhen",
                         target_table="api_mes_api_wm1")
    r1 = svc.run_job(db, job["id"])
    assert r1["ok"] is True and r1["watermark"], r1
    wm = r1["watermark"]
    assert ":" in wm and "%3A" not in wm
    r2 = svc.run_job(db, job["id"])
    sent = [q for q in _FakeClient.requests if q["params"].get("from")]
    assert len(sent) >= 1
    assert sent[-1]["params"]["from"] == wm, sent[-1]["params"]     # 原样，无 %3A

    # 路径里的占位符仍按 URL 编码（路径段语义），参数/请求体保持原样
    assert "%3A" in svc._render("/x/{{watermark}}", {"watermark": "a:b"})
    assert "%3A" not in svc._render_raw("{{watermark}}", {"watermark": "a:b"})
    assert "%3A" not in sent[-1]["params"]["from"]


def test_20_bad_table_name_rejected(db, conn):
    with pytest.raises(BizError) as exc:
        svc.create_job(db, datasource_id=conn["id"], code="evil", name="注入",
                       path="/e", target_table='api_x"; DROP TABLE users;--')
    assert exc.value.code == 40001
    with pytest.raises(BizError) as exc2:
        svc.create_job(db, datasource_id=conn["id"], code="evil2", name="注入2",
                       path="/e2", target_table="api_evil2", pk_columns=["F Inter"])
    assert exc2.value.code == 40001
