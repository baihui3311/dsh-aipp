"""数据权限同步测试（迭代 15 / dataperm；032 方案制改版）。

覆盖：sync:manage 闸（40301）；星空授权派生主数据（角色/表单/可查表/字段/规则计数、
无角色用户、缺 ext_id 用户、生成数据源标注）；生成用户数据源（code=k3perm-<内码>、
备注摘要、重复生成=regenerate、缺内码 40001、未知用户 404）；
数据权限方案（032）：方案 CRUD（编码对齐用户同步方案/内置 k3cloud 保留/内置不可删）、
按方案派生预览（缺安全表=尚未分析接入）、按方案生成（方案段编码 k3perm-<方案编码>-<内码>）。
星空层与账套数据源定位全程 override 注入（单测不真连账套库）。
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import text

from app.core.database import SessionLocal
from app.models.datasource import Datasource
from app.models.rbac import SysUser
from tests.conftest import _ensure_test_user_with_role, login

PERM_URL = "/api/v1/sync/dataperm"
DP_SCHEME_URL = "/api/v1/sync/dataperm/schemes"

# 测试专用账号前缀与账套数据源编码（测后清理只碰本前缀）
PFX = "dpt_"
DS_CODE = "dpt-ds"
# 数据权限方案专用编码（须与前置用户同步方案同编码）
SPFX = "dpt-dpscheme"


def _fake_snapshot(db, ds, ext_ids):
    def _empty():
        return {"roles": [], "forms": [], "fields": [], "rules": []}

    out = {eid: _empty() for eid in ext_ids}
    if 8001 in out:
        out[8001] = {
            "roles": [{"id": 501, "name": "全能角色"}],
            "forms": [{
                "form_id": "DEMO_Order", "form_name": "演示订单",
                "tables": ["T_DEMO_ORDER", "T_DEMO_ENTRY"],
                "items": [{"name": "新增", "status": "A"}, {"name": "审核", "status": "A"}],
            }],
            "fields": [{"form_id": "DEMO_Order", "entity": "FEntity", "field": "FAmount",
                        "view": True, "edit": False}],
            "rules": [{"form_id": "DEMO_Order", "name": "按组织", "filter": "( FSELLER in (-1) )"}],
        }
    return out


@pytest.fixture(scope="module")
def dp_headers(client):
    _ensure_test_user_with_role(
        "r_testdp", "测试-数据权限同步", ["menu:app", "agent:chat", "sync:manage"],
        "test.dataperm", "测试数据权限",
    )
    tok = login(client, "test.dataperm", "Test@1234")["access_token"]
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(scope="module")
def nodep_headers(client):
    _ensure_test_user_with_role(
        "r_testnodep", "测试-无数据权限", ["menu:app", "agent:chat"],
        "test.nodep", "测试无数据权限",
    )
    tok = login(client, "test.nodep", "Test@1234")["access_token"]
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(autouse=True)
def _clean_rows(client):
    from app.models.sync import SyncDatapermScheme, SyncScheme

    def _wipe():
        # 只清测试自有行：数据源按测试 ext_id 后缀集合（先取后删）。
        # 严禁按 code LIKE 'k3perm-%' 全量清——共享库上会把真实生成的用户数据源一并删掉。
        db = SessionLocal()
        try:
            ext_ids = [
                r[0] for r in db.execute(
                    text("SELECT ext_id FROM dbo.sys_user WHERE username LIKE :p"),
                    {"p": f"{PFX}%"},
                ).fetchall()
            ]
            codes = ({f"k3perm-{e}" for e in ext_ids if e is not None}
                     | {f"k3perm-{SPFX}-{e}" for e in ext_ids if e is not None}
                     | {DS_CODE})
            db.query(SysUser).filter(SysUser.username.like(f"{PFX}%")).delete(synchronize_session=False)
            db.query(Datasource).filter(Datasource.code.in_(codes)).delete(synchronize_session=False)
            db.query(SyncDatapermScheme).filter(SyncDatapermScheme.code.like("dpt-%")).delete(synchronize_session=False)
            db.query(SyncScheme).filter(SyncScheme.code.like("dpt-%")).delete(synchronize_session=False)
            db.commit()
        finally:
            db.close()

    _wipe()
    yield
    _wipe()


@pytest.fixture()
def account_ds(client):
    """账套数据源行：真 DPAPI 密文（generate 链路要解密重组）。"""
    from app.core.dpapi import protect

    conn = json.dumps({
        "host": "127.0.0.1", "port": 1433, "database": "DptTest",
        "auth_type": "sql", "username": "tester", "password": "not-a-real-pwd",
    }, ensure_ascii=False)
    db = SessionLocal()
    try:
        ds = Datasource(
            name="测试-账套数据源", code=DS_CODE, type="mssql", host="127.0.0.1",
            port=1433, database_name="DptTest", auth_type="sql", username="tester",
            conn_json_encrypted=protect(conn.encode("utf-8")), status="connected",
        )
        db.add(ds)
        db.commit()
        ds_id = ds.id
    finally:
        db.close()
    return ds_id


@pytest.fixture()
def k3_users(client):
    """星空同步来源测试用户：a=有权限派生、b=星空无角色、c=缺内码。"""
    db = SessionLocal()
    try:
        rows = [
            SysUser(tenant_id=1, username=f"{PFX}a", name="甲", pwd_hash="x" * 60,
                    status="active", must_change_pwd=False, token_version=0,
                    source="k3cloud", ext_id=8001),
            SysUser(tenant_id=1, username=f"{PFX}b", name="乙", pwd_hash="x" * 60,
                    status="active", must_change_pwd=False, token_version=0,
                    source="k3cloud", ext_id=8002),
            SysUser(tenant_id=1, username=f"{PFX}c", name="丙", pwd_hash="x" * 60,
                    status="active", must_change_pwd=False, token_version=0,
                    source="k3cloud", ext_id=None),
        ]
        db.add_all(rows)
        db.commit()
    finally:
        db.close()


@pytest.fixture()
def _override(monkeypatch, account_ds):
    """账套数据源定位 + 星空快照双注入（生产恒 None）。"""
    from app.services import sync_dataperm_service

    def fake_account(db):
        return db.query(Datasource).filter(Datasource.code == DS_CODE).one()

    monkeypatch.setattr(sync_dataperm_service, "account_ds_override", fake_account)
    monkeypatch.setattr(sync_dataperm_service, "k3_snapshot_override", _fake_snapshot)
    sync_dataperm_service._cached_account_ds_id = None
    yield
    sync_dataperm_service._cached_account_ds_id = None


# ---------------------------------------------------------------------------
# 用例
# ---------------------------------------------------------------------------


def test_dataperm_requires_perm(client, nodep_headers):
    resp = client.get(PERM_URL, headers=nodep_headers)
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301
    resp = client.post(f"{PERM_URL}/{PFX}a/generate", headers=nodep_headers, json={})
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301


def test_dataperm_list_derivation(client, dp_headers, k3_users, _override):
    resp = client.get(PERM_URL, headers=dp_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["account"]["database"] == "DptTest"
    by_name = {i["username"]: i for i in data["items"]}

    a = by_name[f"{PFX}a"]
    assert a["ext_id"] == 8001
    assert a["role_count"] == 1 and a["roles"][0]["name"] == "全能角色"
    assert a["form_count"] == 1 and a["forms"][0]["form_name"] == "演示订单"
    assert a["table_count"] == 2
    assert a["tables"] == ["T_DEMO_ENTRY", "T_DEMO_ORDER"]
    assert a["field_count"] == 1 and a["fields"][0]["field"] == "FAmount"
    assert a["rule_count"] == 1 and "FSELLER" in a["rules"][0]["filter"]
    assert a["datasource"] is None

    b = by_name[f"{PFX}b"]
    assert b["role_count"] == 0 and b["form_count"] == 0 and b["table_count"] == 0
    c = by_name[f"{PFX}c"]
    assert c["ext_id"] is None and c["table_count"] == 0


def test_dataperm_generate_creates_and_regenerates(client, dp_headers, k3_users, _override):
    resp = client.post(f"{PERM_URL}/{PFX}a/generate", headers=dp_headers, json={})
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["action"] == "created"
    ds = data["datasource"]
    assert ds["code"] == "k3perm-8001"
    assert ds["status"] == "untested"

    db = SessionLocal()
    try:
        row = db.query(Datasource).filter(Datasource.code == "k3perm-8001").one()
        assert row.database_name == "DptTest"
        assert row.remark and "可查表" in row.remark
        assert row.conn_json_encrypted and row.conn_json_encrypted.startswith("{") is False
    finally:
        db.close()

    # 重复生成 → regenerate（同一行，不重复建）
    resp = client.post(f"{PERM_URL}/{PFX}a/generate", headers=dp_headers, json={})
    assert resp.status_code == 200
    data2 = resp.json()["data"]
    assert data2["action"] == "regenerated"
    assert data2["datasource"]["id"] == ds["id"]
    db = SessionLocal()
    try:
        assert db.query(Datasource).filter(Datasource.code == "k3perm-8001").count() == 1
    finally:
        db.close()

    # 列表回填数据源标注
    resp = client.get(PERM_URL, headers=dp_headers)
    by_name = {i["username"]: i for i in resp.json()["data"]["items"]}
    assert by_name[f"{PFX}a"]["datasource"]["code"] == "k3perm-8001"


def test_dataperm_generate_no_ext_id_and_unknown(client, dp_headers, k3_users, _override):
    resp = client.post(f"{PERM_URL}/{PFX}c/generate", headers=dp_headers, json={})
    assert resp.status_code == 400
    assert resp.json()["code"] == 40001

    resp = client.post(f"{PERM_URL}/no_such_user/generate", headers=dp_headers, json={})
    assert resp.status_code == 404
    assert resp.json()["code"] == 40401


# ---------------------------------------------------------------------------
# 数据权限方案（032）
# ---------------------------------------------------------------------------


@pytest.fixture()
def dpx_users(client):
    """方案专属来源测试用户：x=有权限派生（ext 8001 命中 _fake_snapshot）、y=缺内码。"""
    db = SessionLocal()
    try:
        rows = [
            SysUser(tenant_id=1, username=f"{PFX}x", name="甲二", pwd_hash="x" * 60,
                    status="active", must_change_pwd=False, token_version=0,
                    source=SPFX, ext_id=8001),
            SysUser(tenant_id=1, username=f"{PFX}y", name="乙二", pwd_hash="x" * 60,
                    status="active", must_change_pwd=False, token_version=0,
                    source=SPFX, ext_id=None),
        ]
        db.add_all(rows)
        db.commit()
    finally:
        db.close()


@pytest.fixture()
def dp_sync_scheme(client, dp_headers, account_ds):
    """前置：同编码 datasource 型用户同步方案（经 030 API 创建）。"""
    resp = client.post("/api/v1/sync/schemes", headers=dp_headers, json={
        "name": "测试-数据权限对应用户方案", "code": SPFX, "source_type": "datasource",
        "datasource_id": account_ds, "object_name": "dbo.T_SEC_USER",
        "column_map": {"username": "FUSERID", "ext_id": "FUSERID"},
    })
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]["id"]


def _mk_dp_scheme(client, headers, account_ds_id: int) -> dict:
    resp = client.post(DP_SCHEME_URL, headers=headers, json={
        "name": "测试-数据权限方案", "code": SPFX, "source_type": "datasource",
        "datasource_id": account_ds_id,
    })
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def test_dataperm_scheme_requires_perm(client, nodep_headers):
    resp = client.get(DP_SCHEME_URL, headers=nodep_headers)
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301
    resp = client.post(DP_SCHEME_URL, headers=nodep_headers, json={
        "name": "x", "code": "dpt-x", "source_type": "k3cloud",
    })
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301


def test_dataperm_scheme_list_contains_builtin(client, dp_headers):
    resp = client.get(DP_SCHEME_URL, headers=dp_headers)
    assert resp.status_code == 200, resp.text
    items = resp.json()["data"]["items"]
    builtin = [i for i in items if i["code"] == "k3cloud"]
    assert len(builtin) == 1
    assert builtin[0]["built_in"] is True and builtin[0]["source_type"] == "k3cloud"


def test_dataperm_scheme_crud_flow(client, dp_headers, dp_sync_scheme, account_ds):
    # 新建成功：user_count=0、generated_count=0、ds 快照回显
    data = _mk_dp_scheme(client, dp_headers, account_ds)
    assert data["built_in"] is False and data["user_count"] == 0
    assert data["generated_count"] == 0 and data["ds_name"] == "测试-账套数据源"

    # 无同编码用户同步方案 → 40001
    resp = client.post(DP_SCHEME_URL, headers=dp_headers, json={
        "name": "无前置", "code": "dpt-nosync", "source_type": "datasource",
        "datasource_id": account_ds,
    })
    assert resp.status_code == 400 and resp.json()["code"] == 40001

    # 内置编码保留 → 40001
    resp = client.post(DP_SCHEME_URL, headers=dp_headers, json={
        "name": "内置保留", "code": "k3cloud", "source_type": "k3cloud",
    })
    assert resp.status_code == 400 and resp.json()["code"] == 40001

    # 编码重复 → 409
    resp = client.post(DP_SCHEME_URL, headers=dp_headers, json={
        "name": "重复", "code": SPFX, "source_type": "datasource",
        "datasource_id": account_ds,
    })
    assert resp.status_code == 409

    # 列表含方案
    resp = client.get(DP_SCHEME_URL, headers=dp_headers)
    codes = [i["code"] for i in resp.json()["data"]["items"]]
    assert SPFX in codes

    # 编辑名称/启停
    resp = client.put(f"{DP_SCHEME_URL}/{data['id']}", headers=dp_headers,
                      json={"name": "测试-数据权限方案改"})
    assert resp.status_code == 200 and resp.json()["data"]["name"] == "测试-数据权限方案改"
    # 编码不可改
    resp = client.put(f"{DP_SCHEME_URL}/{data['id']}", headers=dp_headers,
                      json={"code": "dpt-changed"})
    assert resp.status_code == 400 and resp.json()["code"] == 40001

    # 删除
    resp = client.delete(f"{DP_SCHEME_URL}/{data['id']}", headers=dp_headers)
    assert resp.status_code == 200
    resp = client.get(DP_SCHEME_URL, headers=dp_headers)
    assert SPFX not in [i["code"] for i in resp.json()["data"]["items"]]

    # 内置方案不可删（k3cloud 方案 id 反查）
    resp = client.get(DP_SCHEME_URL, headers=dp_headers)
    k3id = next(i["id"] for i in resp.json()["data"]["items"] if i["code"] == "k3cloud")
    resp = client.delete(f"{DP_SCHEME_URL}/{k3id}", headers=dp_headers)
    assert resp.status_code == 400 and resp.json()["code"] == 40001


def test_dataperm_scheme_preview_not_analyzed(client, dp_headers, dp_sync_scheme, account_ds, dpx_users):
    data = _mk_dp_scheme(client, dp_headers, account_ds)
    # 假数据源 DptTest 无星空安全表 → 尚未分析接入口径（明细列保留，计数为零）
    resp = client.get(f"{DP_SCHEME_URL}/{data['id']}/preview", headers=dp_headers)
    assert resp.status_code == 200, resp.text
    out = resp.json()["data"]
    assert out["derive_available"] is False
    assert "尚未分析接入" in out["message"]
    assert out["account"]["database"] == "DptTest"
    by_name = {i["username"]: i for i in out["items"]}
    assert by_name[f"{PFX}x"]["table_count"] == 0
    assert by_name[f"{PFX}y"]["ext_id"] is None

    # 缺安全表 → 生成拒绝（40001）
    resp = client.post(f"{DP_SCHEME_URL}/{data['id']}/generate/{PFX}x", headers=dp_headers, json={})
    assert resp.status_code == 400 and resp.json()["code"] == 40001
    assert "尚未分析接入" in resp.json()["message"]


def test_dataperm_scheme_generate_scoped_code(
    client, dp_headers, dp_sync_scheme, account_ds, k3_users, dpx_users, _override, monkeypatch
):
    from app.services import sync_dataperm_service

    monkeypatch.setattr(sync_dataperm_service, "_probe_account_tables", lambda ds: True)
    data = _mk_dp_scheme(client, dp_headers, account_ds)

    # 预览：安全表齐备（override 探测=True）→ 派生可用且命中 fake 快照
    resp = client.get(f"{DP_SCHEME_URL}/{data['id']}/preview", headers=dp_headers)
    assert resp.status_code == 200, resp.text
    out = resp.json()["data"]
    assert out["derive_available"] is True and out["message"] is None
    by_name = {i["username"]: i for i in out["items"]}
    assert by_name[f"{PFX}x"]["table_count"] == 2
    assert by_name[f"{PFX}x"]["datasource"] is None

    # 按方案生成：编码带方案段
    resp = client.post(f"{DP_SCHEME_URL}/{data['id']}/generate/{PFX}x", headers=dp_headers, json={})
    assert resp.status_code == 200, resp.text
    gen = resp.json()["data"]
    assert gen["action"] == "created"
    assert gen["datasource"]["code"] == "k3perm-dpt-dpscheme-8001"

    # 重复生成 → regenerate
    resp = client.post(f"{DP_SCHEME_URL}/{data['id']}/generate/{PFX}x", headers=dp_headers, json={})
    assert resp.status_code == 200
    assert resp.json()["data"]["action"] == "regenerated"

    # 列表 generated_count 回填
    resp = client.get(DP_SCHEME_URL, headers=dp_headers)
    item = next(i for i in resp.json()["data"]["items"] if i["code"] == SPFX)
    assert item["user_count"] == 2 and item["generated_count"] == 1

    # 非本方案来源用户 → 404（k3cloud 来源的 {PFX}a 不属于本方案）
    resp = client.post(f"{DP_SCHEME_URL}/{data['id']}/generate/{PFX}a", headers=dp_headers, json={})
    assert resp.status_code == 404 and resp.json()["code"] == 40401
