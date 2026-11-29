"""星空用户同步测试（迭代 15 / 029 DDL + 030 方案改版）。

覆盖：sync:manage 闸（40301）；upsert 语义（新建 source/ext_id/随机密码哈希/禁用态映射、
重跑状态联动、内置账号跳过、admin 保护、去重）；同步名单 GET；星空层全程
fetch_users_override 注入（单测不真连星空）；
方案改版（030）：内置方案列表/编码不可改/内置不可删、数据源方案 CRUD 校验、
两步流（预览标注 exists/skip → 勾选同步 admin 保护/缺失账号 skipped/name 列映射）。
"""
from __future__ import annotations

import pytest

from app.core.database import SessionLocal
from app.models.rbac import SysUser
from tests.conftest import _ensure_test_user_with_role, login

SYNC_URL = "/api/v1/sync/k3/users"

# 测试专用账号前缀（与真实星空账号隔离，测后清理只碰本前缀）
PFX = "k3t_"


def _fake_rows():
    """构造星空 SEC_User 形状行：{ext_id, username, forbid, description, created_at}。"""
    return [
        {"ext_id": 900001, "username": f"{PFX}a", "forbid": "A", "description": None, "created_at": None},
        {"ext_id": 900002, "username": f"{PFX}b", "forbid": "B", "description": "星空禁用", "created_at": None},
        {"ext_id": 1, "username": "Administrator", "forbid": "A", "description": None, "created_at": None},
        {"ext_id": 100, "username": "Guest", "forbid": "A", "description": None, "created_at": None},
        {"ext_id": 900003, "username": "", "forbid": "A", "description": None, "created_at": None},
        {"ext_id": 900001, "username": f"{PFX}a", "forbid": "A", "description": None, "created_at": None},  # 重复
    ]


@pytest.fixture(scope="module")
def syncmgr_headers(client):
    _ensure_test_user_with_role(
        "r_testsyncmgr", "测试-同步管理", ["menu:app", "agent:chat", "sync:manage"],
        "test.syncmgr", "测试同步管理",
    )
    tok = login(client, "test.syncmgr", "Test@1234")["access_token"]
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(scope="module")
def nosync_headers(client):
    _ensure_test_user_with_role(
        "r_testnosync", "测试-无同步权限", ["menu:app", "agent:chat"],
        "test.nosync", "测试无同步权限",
    )
    tok = login(client, "test.nosync", "Test@1234")["access_token"]
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(autouse=True)
def _clean_k3t_users(client):
    """前置清场：删本前缀残留（新用户无会话/审计引用，直接删行安全）。"""
    db = SessionLocal()
    try:
        db.query(SysUser).filter(SysUser.username.like(f"{PFX}%")).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()
    yield


@pytest.fixture()
def _override(monkeypatch):
    """fetch_users_override 注入 + 测后还原（生产恒 None）。"""
    from app.services import k3_user_sync

    monkeypatch.setattr(k3_user_sync, "fetch_users_override", lambda db: _fake_rows())
    yield


# ---------------------------------------------------------------------------
# 用例
# ---------------------------------------------------------------------------


def test_sync_requires_perm(client, nosync_headers):
    resp = client.post(SYNC_URL, headers=nosync_headers, json={})
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301


def test_roster_requires_perm(client, nosync_headers):
    resp = client.get(SYNC_URL, headers=nosync_headers)
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301


def test_sync_creates_with_status_mapping(client, syncmgr_headers, _override):
    resp = client.post(SYNC_URL, headers=syncmgr_headers, json={})
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    # 6 行：新建 2（a/b）+ 内设跳过 2（Administrator/Guest）+ 空账号跳过 1 + 重复去重 1
    assert data["created"] == 2
    assert data["skipped"] == 3
    assert data["total"] == 6

    db = SessionLocal()
    try:
        ua = db.query(SysUser).filter(SysUser.username == f"{PFX}a").one()
        assert ua.source == "k3cloud"
        assert ua.ext_id == 900001
        assert ua.status == "active"
        assert ua.must_change_pwd is False  # 随机密码不发放，登录前须管理员重置
        assert ua.pwd_hash and len(ua.pwd_hash) >= 50  # bcrypt 哈希（明文不落地）
        ub = db.query(SysUser).filter(SysUser.username == f"{PFX}b").one()
        assert ub.status == "disabled"  # FForbidStatus B → 平台停用
        assert ub.ext_id == 900002
        assert db.query(SysUser).filter(SysUser.username == "Administrator").count() == 0
    finally:
        db.close()

    # 名单可见
    resp = client.get(SYNC_URL, headers=syncmgr_headers)
    assert resp.status_code == 200
    names = {r["username"] for r in resp.json()["data"]["items"]}
    assert {f"{PFX}a", f"{PFX}b"} <= names


def test_sync_rerun_updates_status_only(client, syncmgr_headers, _override):
    client.post(SYNC_URL, headers=syncmgr_headers, json={})
    # 重跑：a 星空仍启用 → unchanged；b 禁用态不变 → 不再计 created
    resp = client.post(SYNC_URL, headers=syncmgr_headers, json={})
    data = resp.json()["data"]
    assert data["created"] == 0
    assert data["updated"] == 0

    # 星空将 a 停用 → 状态联动 disabled（不改姓名/密码）
    from app.services import k3_user_sync

    rows = _fake_rows()
    rows[0]["forbid"] = "B"
    k3_user_sync.fetch_users_override = lambda db: rows  # 绕过 monkeypatch 作用域直接覆盖
    try:
        resp = client.post(SYNC_URL, headers=syncmgr_headers, json={})
        data = resp.json()["data"]
        assert data["updated"] == 1
        db = SessionLocal()
        try:
            ua = db.query(SysUser).filter(SysUser.username == f"{PFX}a").one()
            assert ua.status == "disabled"
            assert ua.source == "k3cloud"
        finally:
            db.close()
    finally:
        k3_user_sync.fetch_users_override = None


def test_sync_admin_protected(client, syncmgr_headers):
    from app.services import k3_user_sync

    orig = k3_user_sync.fetch_users_override
    k3_user_sync.fetch_users_override = lambda db: [
        {"ext_id": 999, "username": "admin", "forbid": "B", "description": None, "created_at": None},
    ]
    try:
        resp = client.post(SYNC_URL, headers=syncmgr_headers, json={})
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["skipped"] == 1
        db = SessionLocal()
        try:
            admin = db.query(SysUser).filter(SysUser.username == "admin").one()
            assert admin.status == "active"  # 平台内置 admin 绝不被星空禁用态联动
            assert admin.source is None
        finally:
            db.close()
    finally:
        k3_user_sync.fetch_users_override = orig


# ---------------------------------------------------------------------------
# 方案改版（030）：列表 / CRUD / 两步流
# ---------------------------------------------------------------------------

SCH_PFX = "synt_"  # 方案测试用户前缀（source=synt-ds），测后清理
SCHEME_URL = "/api/v1/sync/schemes"


@pytest.fixture()
def _ds_row(client):
    """测试数据源行（conn_json_encrypted 填占位——单测不真连，取数层被 stub）。"""
    from app.models.datasource import Datasource

    db = SessionLocal()
    try:
        ds = Datasource(
            name="测试-同步数据源", code="synt-ds", host="127.0.0.1", port=1433,
            database_name="SyntTest", conn_json_encrypted="stub-not-used",
        )
        db.add(ds)
        db.commit()
        ds_id = ds.id
    finally:
        db.close()
    yield ds_id
    db = SessionLocal()
    try:
        db.query(Datasource).filter(Datasource.id == ds_id).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


@pytest.fixture(autouse=True)
def _clean_scheme_rows(client):
    """前置清场：测试方案 + 方案来源用户残留。"""
    from app.models.sync import SyncScheme

    db = SessionLocal()
    try:
        db.query(SyncScheme).filter(SyncScheme.code.like("synt-%")).delete(synchronize_session=False)
        db.query(SysUser).filter(SysUser.source.like("synt-%")).delete(synchronize_session=False)
        db.query(SysUser).filter(SysUser.username.like(f"{SCH_PFX}%")).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()
    yield


def _create_scheme(client, headers, ds_id, **over):
    payload = {
        "name": "测试数据源方案", "code": "synt-ds", "source_type": "datasource",
        "datasource_id": ds_id, "object_name": "dbo.SysUsers",
        "column_map": {"username": "U", "name": "N", "status": "S",
                        "ext_id": "UID", "disabled_value": "D"},
        **over,
    }
    resp = client.post(SCHEME_URL, headers=headers, json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def test_scheme_list_contains_builtin_k3cloud(client, syncmgr_headers):
    resp = client.get(SCHEME_URL, headers=syncmgr_headers)
    assert resp.status_code == 200
    items = {i["code"]: i for i in resp.json()["data"]["items"]}
    assert "k3cloud" in items
    assert items["k3cloud"]["built_in"] is True
    assert items["k3cloud"]["source_type"] == "k3cloud"
    assert items["k3cloud"]["synced_count"] >= 0


def test_scheme_create_validation_and_delete(client, syncmgr_headers, _ds_row):
    # 缺账号列 → 40001
    resp = client.post(SCHEME_URL, headers=syncmgr_headers, json={
        "name": "坏方案", "code": "synt-bad", "source_type": "datasource",
        "datasource_id": _ds_row, "object_name": "t",
        "column_map": {"name": "N"},
    })
    assert resp.status_code == 400
    assert resp.json()["code"] == 40001
    # 编码格式 → 40001
    resp = client.post(SCHEME_URL, headers=syncmgr_headers, json={
        "name": "坏方案", "code": "Bad_Code", "source_type": "datasource",
        "datasource_id": _ds_row, "object_name": "t", "column_map": {"username": "U"},
    })
    assert resp.json()["code"] == 40001
    # 正常创建 → 列表可见 → 再创建同编码 409 → 删除成功
    data = _create_scheme(client, syncmgr_headers, _ds_row)
    assert data["ds_name"] == "测试-同步数据源"
    assert data["built_in"] is False
    resp = client.post(SCHEME_URL, headers=syncmgr_headers, json={
        "name": "重复", "code": "synt-ds", "source_type": "datasource",
        "datasource_id": _ds_row, "object_name": "t", "column_map": {"username": "U"},
    })
    assert resp.json()["code"] == 40901
    resp = client.delete(f"{SCHEME_URL}/{data['id']}", headers=syncmgr_headers)
    assert resp.status_code == 200


def test_scheme_builtin_protected_and_code_immutable(client, syncmgr_headers, _ds_row):
    # 内置方案不可删
    resp = client.get(SCHEME_URL, headers=syncmgr_headers)
    k3id = next(i["id"] for i in resp.json()["data"]["items"] if i["code"] == "k3cloud")
    resp = client.delete(f"{SCHEME_URL}/{k3id}", headers=syncmgr_headers)
    assert resp.status_code == 400
    assert resp.json()["code"] == 40001
    # 编码不可改
    data = _create_scheme(client, syncmgr_headers, _ds_row)
    resp = client.put(f"{SCHEME_URL}/{data['id']}", headers=syncmgr_headers,
                      json={"code": "synt-other"})
    assert resp.json()["code"] == 40001
    client.delete(f"{SCHEME_URL}/{data['id']}", headers=syncmgr_headers)


def test_scheme_two_step_preview_and_selected_sync(client, syncmgr_headers, _ds_row, monkeypatch):
    """两步流主链：预览标注 exists/skip → 勾选同步（admin 保护/缺失 skipped/name 映射）。"""
    from app.services import preview_executor

    async def fake_query(db, ds_id, table, limit, **kw):
        assert table == "dbo.SysUsers"
        return {
            "columns": [{"name": "U"}, {"name": "N"}, {"name": "S"}, {"name": "UID"}],
            "rows": [
                [f"{SCH_PFX}u1", "用户一", "A", 7001],
                [f"{SCH_PFX}u2", "用户二", "D", 7002],
                ["admin", "管理员", "A", 7003],
                ["", "空账号", "A", 7004],
                [f"{SCH_PFX}u1", "重复行", "A", 7001],
            ],
            "row_count": 5, "latency_ms": 1,
        }

    monkeypatch.setattr(preview_executor, "execute_table_query", fake_query)
    data = _create_scheme(client, syncmgr_headers, _ds_row)
    sid = data["id"]

    # 第一步：预览（去重后 4 行；空账号 skip；u2 禁用态）
    resp = client.get(f"{SCHEME_URL}/{sid}/preview", headers=syncmgr_headers)
    assert resp.status_code == 200, resp.text
    pv = resp.json()["data"]
    assert pv["total"] == 4
    by_name = {i["username"]: i for i in pv["items"]}
    assert by_name[f"{SCH_PFX}u2"]["status"] == "disabled"
    assert by_name[""]["skip"] is True
    assert by_name["admin"]["exists"] is True  # 平台已有同名（保护联动在第二步）
    assert all(i["exists"] is False for u, i in by_name.items() if u.startswith(SCH_PFX))

    # 第二步：勾选 u1/u2/admin/缺失账号 ghost → created 2 + skipped 2
    resp = client.post(f"{SCHEME_URL}/{sid}/sync", headers=syncmgr_headers,
                       json={"usernames": [f"{SCH_PFX}u1", f"{SCH_PFX}u2", "admin", "synt_ghost"]})
    assert resp.status_code == 200, resp.text
    run = resp.json()["data"]
    assert run["total"] == 4
    assert run["created"] == 2
    assert run["skipped"] == 2  # admin 保护 + ghost 缺失
    actions = {i["username"]: i["action"] for i in run["items"]}
    assert actions["admin"] == "skipped"
    assert actions["synt_ghost"] == "skipped"

    db = SessionLocal()
    try:
        u1 = db.query(SysUser).filter(SysUser.username == f"{SCH_PFX}u1").one()
        assert u1.source == "synt-ds"
        assert u1.name == "用户一"  # name 列映射生效（非 username 回填）
        assert u1.ext_id == 7001
        assert u1.status == "active"
        u2 = db.query(SysUser).filter(SysUser.username == f"{SCH_PFX}u2").one()
        assert u2.status == "disabled"
        assert u2.pwd_hash and len(u2.pwd_hash) >= 50
    finally:
        db.close()

    # 方案名单可见 + 重跑勾选（u2 源仍禁用 → unchanged）
    resp = client.get(f"{SCHEME_URL}/{sid}/users", headers=syncmgr_headers)
    assert resp.status_code == 200
    assert {f"{SCH_PFX}u1", f"{SCH_PFX}u2"} <= {
        r["username"] for r in resp.json()["data"]["items"]}
    resp = client.post(f"{SCHEME_URL}/{sid}/sync", headers=syncmgr_headers,
                       json={"usernames": [f"{SCH_PFX}u2"]})
    run = resp.json()["data"]
    assert run["created"] == 0 and run["updated"] == 0


def test_scheme_requires_perm(client, nosync_headers, _ds_row):
    resp = client.get(SCHEME_URL, headers=nosync_headers)
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301
