"""本地 M10 CLOUD 用户同步测试（034 内置方案）。

覆盖：sync:manage 闸（40301）；内置方案列表含 m10cloud；两步流（预览 skip/exists 标注、
FStatus 停用映射（1=停用）、Administrator 内设跳过、勾选同步 upsert source='m10cloud'/ext_id、
重跑状态联动）；M10 层全程 fetch_users_override 注入（单测不真连业务账套库）。
"""
from __future__ import annotations

import pytest

from app.core.database import SessionLocal
from app.models.rbac import SysUser
from app.models.sync import SyncScheme
from tests.conftest import _ensure_test_user_with_role, login

SCHEME_URL = "/api/v1/sync/schemes"

PFX = "m10t_"


def _fake_rows():
    """构造 T_SEC_USER 形状行（dict 键与真实表列一致）。"""
    return [
        {"FUserID": 800001, "FNumber": f"{PFX}a", "FDesc": "同步甲", "FStatus": 0, "FCreateDate": None},
        {"FUserID": 800002, "FNumber": f"{PFX}b", "FDesc": "同步乙", "FStatus": 1, "FCreateDate": None},
        {"FUserID": 1, "FNumber": "Administrator", "FDesc": "系统内置管理员", "FStatus": 0, "FCreateDate": None},
        {"FUserID": 800003, "FNumber": "", "FDesc": "空账号", "FStatus": 0, "FCreateDate": None},
        {"FUserID": 800004, "FNumber": "M10T_CASE", "FDesc": "大小写甲", "FStatus": 0, "FCreateDate": None},
        {"FUserID": 800001, "FNumber": f"{PFX}a", "FDesc": "同步甲", "FStatus": 0, "FCreateDate": None},  # 重复
    ]


@pytest.fixture(scope="module")
def syncmgr_headers(client):
    _ensure_test_user_with_role(
        "r_testm10sync", "测试-M10同步", ["menu:app", "agent:chat", "sync:manage"],
        "test.m10sync", "测试M10同步",
    )
    tok = login(client, "test.m10sync", "Test@1234")["access_token"]
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(scope="module")
def nosync_headers(client):
    _ensure_test_user_with_role(
        "r_testm10nosync", "测试-无M10同步权限", ["menu:app", "agent:chat"],
        "test.m10nosync", "测试无M10同步权限",
    )
    tok = login(client, "test.m10nosync", "Test@1234")["access_token"]
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(autouse=True)
def _scheme_id(client):
    """内置 m10cloud 方案行（幂等补种，与 034 DDL 种子同口径）。"""
    db = SessionLocal()
    try:
        s = db.query(SyncScheme).filter(SyncScheme.tenant_id == 1, SyncScheme.code == "m10cloud").one_or_none()
        if s is None:
            s = SyncScheme(
                tenant_id=1, code="m10cloud", name="本地 M10 CLOUD 用户",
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


@pytest.fixture(autouse=True)
def _clean_m10t_users(client):
    def _wipe():
        db = SessionLocal()
        try:
            # 只清测试自有账号（PFX 前缀在 CI 排序规则下连大小写变体 M10T_CASE 一起命中）。
            # 严禁按 source='m10cloud' 全量清——共享库上会把真实同步用户一并删掉。
            db.query(SysUser).filter(SysUser.username.like(f"{PFX}%")).delete(synchronize_session=False)
            db.commit()
        finally:
            db.close()

    _wipe()
    yield
    _wipe()


@pytest.fixture()
def _override(monkeypatch):
    from app.services import m10_user_sync

    monkeypatch.setattr(m10_user_sync, "fetch_users_override", lambda db: _fake_rows())
    yield


def _get_scheme(client, headers):
    resp = client.get(SCHEME_URL, headers=headers)
    assert resp.status_code == 200
    items = {i["code"]: i for i in resp.json()["data"]["items"]}
    return items


def test_scheme_list_contains_builtin_m10cloud(client, syncmgr_headers):
    items = _get_scheme(client, syncmgr_headers)
    assert "m10cloud" in items
    m = items["m10cloud"]
    assert m["built_in"] is True
    assert m["source_type"] == "m10cloud"
    assert m["synced_count"] >= 0


def test_m10_sync_requires_perm(client, nosync_headers, _scheme_id):
    resp = client.get(f"{SCHEME_URL}/{_scheme_id}/preview", headers=nosync_headers)
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301
    resp = client.post(f"{SCHEME_URL}/{_scheme_id}/sync", headers=nosync_headers, json={"usernames": ["x"]})
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301


def test_m10_preview_skip_and_exists(client, syncmgr_headers, _scheme_id, _override):
    resp = client.get(f"{SCHEME_URL}/{_scheme_id}/preview", headers=syncmgr_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["total"] == 5  # 重复行预览去重
    rows = {i["username"]: i for i in data["items"]}
    assert rows[f"{PFX}a"]["skip"] is False
    assert rows[f"{PFX}a"]["status"] == "active"
    assert rows[f"{PFX}b"]["status"] == "disabled"  # FStatus 1 → 停用映射
    assert rows["Administrator"]["skip"] is True  # 内设账号跳过
    assert rows[""]["skip"] is True
    assert rows[f"{PFX}a"]["exists"] is False


def test_m10_run_sync_upsert_and_rerun(client, syncmgr_headers, _scheme_id, _override):
    resp = client.post(
        f"{SCHEME_URL}/{_scheme_id}/sync",
        headers=syncmgr_headers,
        json={"usernames": [f"{PFX}a", f"{PFX}b", "Administrator"]},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["created"] == 2
    assert data["skipped"] == 1  # Administrator

    db = SessionLocal()
    try:
        ua = db.query(SysUser).filter(SysUser.username == f"{PFX}a").one()
        assert ua.source == "m10cloud"
        assert ua.ext_id == 800001
        assert ua.name == "同步甲"
        assert ua.status == "active"
        assert ua.pwd_hash and len(ua.pwd_hash) >= 50  # bcrypt（明文不落地）
        ub = db.query(SysUser).filter(SysUser.username == f"{PFX}b").one()
        assert ub.status == "disabled"
        assert ub.ext_id == 800002
        assert db.query(SysUser).filter(SysUser.username == "Administrator").count() == 0
    finally:
        db.close()

    # 名单：方案详情侧 source=m10cloud
    resp = client.get(f"{SCHEME_URL}/{_scheme_id}/users", headers=syncmgr_headers)
    assert resp.status_code == 200
    names = {r["username"] for r in resp.json()["data"]["items"]}
    assert {f"{PFX}a", f"{PFX}b"} <= names

    # 重跑（源不变）→ 全 unchanged；随后源启用 b → 状态联动
    resp = client.post(
        f"{SCHEME_URL}/{_scheme_id}/sync", headers=syncmgr_headers, json={"usernames": [f"{PFX}a", f"{PFX}b"]}
    )
    data = resp.json()["data"]
    assert data["created"] == 0
    assert data["updated"] == 0

    from app.services import m10_user_sync

    rows = _fake_rows()
    rows[1]["FStatus"] = 0  # 源启用 b（FStatus 1→0）
    m10_user_sync.fetch_users_override = lambda db: rows
    try:
        resp = client.post(
            f"{SCHEME_URL}/{_scheme_id}/sync", headers=syncmgr_headers, json={"usernames": [f"{PFX}b"]}
        )
        data = resp.json()["data"]
        assert data["updated"] == 1
        db = SessionLocal()
        try:
            ub = db.query(SysUser).filter(SysUser.username == f"{PFX}b").one()
            assert ub.status == "active"
            assert ub.source == "m10cloud"
        finally:
            db.close()
    finally:
        m10_user_sync.fetch_users_override = None


def test_m10_sync_casefold_collision(client, syncmgr_headers, _scheme_id, _override):
    """平台已有小写同名账号（k3cloud 来源）→ 大写源账号 casefold 命中 update，
    不 INSERT 撞 UQ_sys_user_tenant_username（SQL Server 排序规则不区分大小写）。"""
    from app.services.k3_user_sync import upsert_synced_users

    db = SessionLocal()
    try:
        upsert_synced_users(db, "k3cloud", [
            {"username": f"{PFX}case", "name": "旧源甲", "status": "active", "ext_id": 700001},
        ])
        db.commit()
    finally:
        db.close()

    resp = client.post(
        f"{SCHEME_URL}/{_scheme_id}/sync",
        headers=syncmgr_headers,
        json={"usernames": ["M10T_CASE"]},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["created"] == 0  # casefold 命中既有账号，未 INSERT
    assert data["updated"] == 0  # 状态一致（仅 source/ext_id 接管）

    db = SessionLocal()
    try:
        u = db.query(SysUser).filter(SysUser.username == f"{PFX}case").one()
        assert u.source == "m10cloud"  # 后同步方案接管 source/ext_id
        assert u.ext_id == 800004
        assert u.name == "旧源甲"  # 既有账号不回写 name（与精确匹配 rerun 同语义）
    finally:
        db.close()

    # 名单按 source=m10cloud 口径可见（username 保留平台既有小写形态）
    resp = client.get(f"{SCHEME_URL}/{_scheme_id}/users", headers=syncmgr_headers)
    assert resp.status_code == 200
    names = {r["username"] for r in resp.json()["data"]["items"]}
    assert f"{PFX}case" in names
