"""M10 CLOUD 数据权限同步测试（035 内置方案）。

覆盖：内置 m10cloud 方案在方案列表可见；按方案派生预览（页面/可查表/输出字段计数、
无授权用户零计数、生成数据源标注）；按方案生成用户数据源（code=m10perm-<内码>、
名称/备注摘要、重复生成=regenerate）；sync:manage 闸（40301）；保留编码 m10cloud
不可新建。M10 层全程 m10_ds_override/m10_snapshot_override 注入（单测不真连账套库）。
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from app.core.database import SessionLocal
from app.models.datasource import Datasource
from app.models.rbac import SysUser
from app.models.sync import SyncDatapermScheme
from tests.conftest import _ensure_test_user_with_role, login

DP_SCHEME_URL = "/api/v1/sync/dataperm/schemes"

PFX = "m10p_"


def _fake_snapshot(db, ds, usernames):
    def _empty():
        return {"roles": [], "forms": [], "fields": [], "rules": []}

    out = {un: _empty() for un in usernames}
    if f"{PFX}a" in out:
        out[f"{PFX}a"] = {
            "roles": [],
            "forms": [
                {
                    "form_id": "1.01", "form_name": "收料汇总[签核]",
                    "tables": ["T_BD_MATERIAL", "T_BD_STOCK"], "items": [],
                },
                {
                    "form_id": "6.02", "form_name": None,
                    "tables": ["T_BD_CUSTOMER_l"], "items": [],
                },
            ],
            "fields": [
                {"form_id": None, "entity": None, "field": "物料编码",
                 "view": True, "edit": False},
                {"form_id": None, "entity": None, "field": "仓库名称",
                 "view": True, "edit": False},
            ],
            "rules": [],
        }
    return out


@pytest.fixture(scope="module")
def syncmgr_headers(client):
    _ensure_test_user_with_role(
        "r_testm10dp", "测试-M10数据权限", ["menu:app", "agent:chat", "sync:manage"],
        "test.m10dp", "测试M10数据权限",
    )
    tok = login(client, "test.m10dp", "Test@1234")["access_token"]
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(scope="module")
def nosync_headers(client):
    _ensure_test_user_with_role(
        "r_testm10dpx", "测试-无M10数据权限", ["menu:app", "agent:chat"],
        "test.m10dpx", "测试无M10数据权限",
    )
    tok = login(client, "test.m10dpx", "Test@1234")["access_token"]
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(autouse=True)
def _clean_rows(client):
    def _wipe():
        # 只清测试自有行：用户按 PFX 前缀，数据源按测试 ext_id 后缀集合。
        # 严禁按 code LIKE 'm10perm-%' 全量清——共享库上会把真实生成的用户数据源一并删掉。
        db = SessionLocal()
        try:
            ext_ids = [
                r[0] for r in db.execute(
                    text("SELECT ext_id FROM dbo.sys_user WHERE username LIKE :p"),
                    {"p": f"{PFX}%"},
                ).fetchall()
            ]
            codes = {f"m10perm-{e}" for e in ext_ids if e is not None} | {"m10perm-test-acct"}
            db.query(Datasource).filter(Datasource.code.in_(codes)).delete(synchronize_session=False)
            db.query(SysUser).filter(SysUser.username.like(f"{PFX}%")).delete(synchronize_session=False)
            db.commit()
        finally:
            db.close()

    _wipe()
    yield
    _wipe()


@pytest.fixture(autouse=True)
def _scheme_id(client):
    """内置 m10cloud 数据权限方案行（幂等补种，与 035 DDL 种子同口径）。"""
    db = SessionLocal()
    try:
        s = db.query(SyncDatapermScheme).filter(
            SyncDatapermScheme.tenant_id == 1, SyncDatapermScheme.code == "m10cloud"
        ).one_or_none()
        if s is None:
            s = SyncDatapermScheme(
                tenant_id=1, code="m10cloud", name="M10 CLOUD 数据权限",
                description="内置方案（测试补种）", source_type="m10cloud",
                enabled=True, built_in=True,
            )
            db.add(s)
            db.commit()
            db.refresh(s)
        sid = s.id
    finally:
        db.close()
    yield sid


@pytest.fixture()
def m10_users(client):
    """m10cloud 同步来源测试用户：a=有权限派生、b=源系统无授权。"""
    db = SessionLocal()
    try:
        rows = [
            SysUser(username=f"{PFX}a", name="派生甲", pwd_hash="x" * 60,
                    status="active", source="m10cloud", ext_id=9101),
            SysUser(username=f"{PFX}b", name="派生乙", pwd_hash="x" * 60,
                    status="active", source="m10cloud", ext_id=9102),
        ]
        db.add_all(rows)
        db.commit()
    finally:
        db.close()
    yield


@pytest.fixture()
def account_ds(client):
    """账套数据源行：真 DPAPI 密文（generate 链路要解密重组）。"""
    import json

    from app.core.dpapi import protect

    conn = json.dumps({
        "host": "127.0.0.1", "port": 1433, "database": "M10CloudBH",
        "auth_type": "sql", "username": "tester", "password": "not-a-real-pwd",
    }, ensure_ascii=False)
    db = SessionLocal()
    try:
        ds = db.query(Datasource).filter(Datasource.code == "m10perm-test-acct").one_or_none()
        if ds is None:
            ds = Datasource(
                name="测试-M10账套数据源", code="m10perm-test-acct", type="mssql",
                host="127.0.0.1", port=1433, database_name="M10CloudBH",
                auth_type="sql", username="tester",
                conn_json_encrypted=protect(conn.encode("utf-8")), status="connected",
            )
            db.add(ds)
            db.commit()
            db.refresh(ds)
        ds_id = ds.id
    finally:
        db.close()
    return ds_id


@pytest.fixture()
def _override(monkeypatch, account_ds):
    from app.services import sync_dataperm_service

    db = SessionLocal()
    try:
        ds = db.get(Datasource, account_ds)
    finally:
        db.close()
    monkeypatch.setattr(sync_dataperm_service, "m10_ds_override", lambda _db: ds)
    monkeypatch.setattr(sync_dataperm_service, "m10_snapshot_override", _fake_snapshot)
    yield


def _scheme_id_real() -> int:
    db = SessionLocal()
    try:
        return db.query(SyncDatapermScheme).filter(
            SyncDatapermScheme.tenant_id == 1, SyncDatapermScheme.code == "m10cloud"
        ).one().id
    finally:
        db.close()


def test_m10_dp_scheme_list_contains_builtin(client, syncmgr_headers):
    resp = client.get(DP_SCHEME_URL, headers=syncmgr_headers)
    assert resp.status_code == 200
    items = {i["code"]: i for i in resp.json()["data"]["items"]}
    assert "m10cloud" in items
    m = items["m10cloud"]
    assert m["built_in"] is True
    assert m["source_type"] == "m10cloud"


def test_m10_dp_requires_perm(client, nosync_headers):
    sid = _scheme_id_real()
    resp = client.get(f"{DP_SCHEME_URL}/{sid}/preview", headers=nosync_headers)
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301
    resp = client.post(
        f"{DP_SCHEME_URL}/{sid}/generate/{PFX}a", headers=nosync_headers, json={}
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301


def test_m10_dp_create_reserved_code(client, syncmgr_headers):
    resp = client.post(DP_SCHEME_URL, headers=syncmgr_headers, json={
        "code": "m10cloud", "name": "冒名", "source_type": "m10cloud",
    })
    assert resp.status_code == 400
    assert "内置方案保留" in resp.json()["message"]


def test_m10_dp_preview_derivation(client, syncmgr_headers, m10_users, _override):
    sid = _scheme_id_real()
    resp = client.get(f"{DP_SCHEME_URL}/{sid}/preview", headers=syncmgr_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["derive_available"] is True
    assert data["scheme"]["code"] == "m10cloud"
    assert data["account"]["database"] == "M10CloudBH"
    rows = {i["username"]: i for i in data["items"]}
    a = rows[f"{PFX}a"]
    assert a["table_count"] == 3
    assert a["form_count"] == 2
    assert a["field_count"] == 2
    assert a["role_count"] == 0
    assert a["rule_count"] == 0
    assert a["datasource"] is None
    b = rows[f"{PFX}b"]
    assert b["table_count"] == 0 and b["form_count"] == 0 and b["field_count"] == 0


def test_m10_dp_generate_creates_and_regenerates(client, syncmgr_headers, m10_users, _override):
    sid = _scheme_id_real()
    resp = client.post(
        f"{DP_SCHEME_URL}/{sid}/generate/{PFX}a", headers=syncmgr_headers, json={}
    )
    assert resp.status_code == 200, resp.text
    out = resp.json()["data"]
    assert out["action"] == "created"
    assert out["datasource"]["code"] == "m10perm-9101"
    assert out["datasource"]["name"] == "M10数据权限·m10p_a"

    db = SessionLocal()
    try:
        ds = db.query(Datasource).filter(Datasource.code == "m10perm-9101").one()
        assert ds.remark.startswith("M10 CLOUD 数据权限同步派生")
        assert "可查表" in ds.remark
    finally:
        db.close()

    # 重跑 → regenerate（不重复建）
    resp = client.post(
        f"{DP_SCHEME_URL}/{sid}/generate/{PFX}a", headers=syncmgr_headers, json={}
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["action"] == "regenerated"
    db = SessionLocal()
    try:
        assert db.query(Datasource).filter(Datasource.code == "m10perm-9101").count() == 1
    finally:
        db.close()


def test_m10_dp_generate_unknown_user(client, syncmgr_headers, _override):
    sid = _scheme_id_real()
    resp = client.post(
        f"{DP_SCHEME_URL}/{sid}/generate/{PFX}zzz", headers=syncmgr_headers, json={}
    )
    assert resp.status_code == 404
