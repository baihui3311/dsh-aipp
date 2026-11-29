"""强制改密与 username 白名单测试（迭代 2 / T03，R2-10/R2-13①，契约 7.2）。

覆盖：
- 改密成功 → 旧 access/refresh 调任意接口 40102、新密码可登录、must_change_pwd=0、
  token_version+1、审计 auth.change_pwd 落库
- 旧密码错误 → 40101"旧密码不正确"；新密码不合策略 → 40001
- 同形用户名（"admin " 尾空格）：登录 40101（不泄露存在性）、注册 40001（白名单回归）

测试用户一律 test.* 前缀夹具现场创建，绝不动 admin/demo 种子密码（铁律）。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.database import SessionLocal

OLD_PWD = "Old@12345"
NEW_PWD = "New@12345"


def scalar(sql: str, **params):
    db = SessionLocal()
    try:
        return db.execute(text(sql), params).scalar()
    finally:
        db.close()


def login(client: TestClient, username: str, password: str) -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, f"登录失败：{resp.text}"
    return resp.json()["data"]


@pytest.fixture(scope="module")
def chgpwd_user(client: TestClient, admin_token: str) -> str:
    """夹具：经管理接口创建 test.chgpwd（must_change_pwd=1），返回其用户名。"""
    db = SessionLocal()
    try:
        db.execute(
            text(
                "DELETE ur FROM dbo.sys_user_role ur "
                "JOIN dbo.sys_user u ON u.id = ur.user_id WHERE u.username = N'test.chgpwd'"
            )
        )
        db.execute(text("DELETE FROM dbo.sys_user WHERE username = N'test.chgpwd'"))
        db.commit()
    finally:
        db.close()
    resp = client.post(
        "/api/v1/users",
        json={"username": "test.chgpwd", "name": "改密测试", "password": OLD_PWD, "role_ids": []},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert resp.status_code == 200, resp.text
    return "test.chgpwd"


class TestChangePassword:
    def test_wrong_old_password_40101(self, client: TestClient, chgpwd_user: str):
        data = login(client, chgpwd_user, OLD_PWD)
        resp = client.post(
            "/api/v1/auth/change-password",
            json={"old_password": "Wrong@999", "new_password": NEW_PWD},
            headers={"Authorization": f"Bearer {data['access_token']}"},
        )
        assert resp.status_code == 401
        assert resp.json()["code"] == 40101
        assert resp.json()["message"] == "旧密码不正确"

    def test_weak_new_password_40001(self, client: TestClient, chgpwd_user: str):
        data = login(client, chgpwd_user, OLD_PWD)
        for weak in ("short", "alllowercase1", "ALLUPPER1", "NoDigitsHere"):
            resp = client.post(
                "/api/v1/auth/change-password",
                json={"old_password": OLD_PWD, "new_password": weak},
                headers={"Authorization": f"Bearer {data['access_token']}"},
            )
            assert resp.status_code == 400, weak
            assert resp.json()["code"] == 40001

    def test_change_password_success_full_flow(self, client: TestClient, chgpwd_user: str):
        data = login(client, chgpwd_user, OLD_PWD)
        old_access = data["access_token"]
        old_refresh = data["refresh_token"]
        headers = {"Authorization": f"Bearer {old_access}"}
        uid = data["user"]["id"]
        tv_before = scalar("SELECT token_version FROM dbo.sys_user WHERE id = :uid", uid=uid)
        assert data["user"]["must_change_pwd"] is True

        # 改密成功（不签发新 token）
        resp = client.post(
            "/api/v1/auth/change-password",
            json={"old_password": OLD_PWD, "new_password": NEW_PWD},
            headers=headers,
        )
        assert resp.status_code == 200
        assert resp.json() == {"code": 0, "message": "ok", "data": None}

        # 旧 access 调任意接口 → 40102
        resp = client.get("/api/v1/auth/me", headers=headers)
        assert resp.status_code == 401
        assert resp.json()["code"] == 40102
        # 旧 refresh → 40102
        resp = client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
        assert resp.status_code == 401
        assert resp.json()["code"] == 40102

        # must_change_pwd=0、token_version+1
        assert scalar("SELECT must_change_pwd FROM dbo.sys_user WHERE id = :uid", uid=uid) is False
        assert scalar("SELECT token_version FROM dbo.sys_user WHERE id = :uid", uid=uid) == tv_before + 1

        # 审计 auth.change_pwd 落库
        assert scalar(
            "SELECT COUNT(*) FROM dbo.audit_log WHERE action = N'auth.change_pwd' AND user_id = :uid",
            uid=uid,
        ) >= 1

        # 新密码可登录且 must_change_pwd=0；旧密码不可登录
        new_data = login(client, chgpwd_user, NEW_PWD)
        assert new_data["user"]["must_change_pwd"] is False
        resp = client.post("/api/v1/auth/login", json={"username": chgpwd_user, "password": OLD_PWD})
        assert resp.status_code == 401
        assert resp.json()["code"] == 40101

    def test_change_password_requires_auth(self, client: TestClient):
        resp = client.post(
            "/api/v1/auth/change-password",
            json={"old_password": OLD_PWD, "new_password": NEW_PWD},
        )
        assert resp.status_code == 401
        assert resp.json()["code"] == 40102


class TestUsernameWhitelist:
    """R2-13①：白名单 ^[A-Za-z0-9._-]{2,64}$（登录侧 40101 / 建用户侧 40001）。"""

    def test_login_trailing_space_homoglyph_40101(self, client: TestClient):
        """"admin "（尾空格同形）登录被拒：40101 而非 40001，不泄露存在性（A3③）。"""
        resp = client.post("/api/v1/auth/login", json={"username": "admin ", "password": "Admin@123"})
        assert resp.status_code == 401
        assert resp.json()["code"] == 40101

    def test_login_illegal_chars_40101(self, client: TestClient):
        for bad in ("ad min", "admin!", "管理员", "a"):
            resp = client.post("/api/v1/auth/login", json={"username": bad, "password": "X@12345678"})
            assert resp.status_code == 401, bad
            assert resp.json()["code"] == 40101

    def test_register_trailing_space_40001(self, client: TestClient, admin_headers: dict):
        """"admin "（尾空格同形）注册被拒：40001（A3③）。"""
        resp = client.post(
            "/api/v1/users",
            json={"username": "admin ", "name": "同形", "password": "Abcd@1234", "role_ids": []},
            headers=admin_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_register_illegal_chars_40001(self, client: TestClient, admin_headers: dict):
        # 2026-10-03：白名单放宽 \w Unicode——中文用户名合法（刘凯/黄博等同步用户
        # 需登录，"测试用户" 从非法清单移除）；空白/符号仍拒绝
        from app.schemas.user import validate_username_whitelist as _vw
        assert _vw("测试用户") == "测试用户"
        for bad in ("te st", "test!x"):
            resp = client.post(
                "/api/v1/users",
                json={"username": bad, "name": "白名单", "password": "Abcd@1234", "role_ids": []},
                headers=admin_headers,
            )
            assert resp.status_code == 400, bad
            assert resp.json()["code"] == 40001

    def test_normal_login_unaffected(self, client: TestClient):
        """白名单不误伤正常用户：demo 正常登录（回归）。"""
        data = login(client, "demo", "Demo@123")
        assert data["user"]["username"] == "demo"
