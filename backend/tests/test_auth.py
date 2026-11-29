"""认证契约用例（8.T02 验收 1/3/4）：登录成功/失败/锁定/刷新/过期/吊销/限流。"""
from __future__ import annotations

from sqlalchemy import text

from app.core.database import SessionLocal
from tests.conftest import clear_redis_keys, login


class TestLogin:
    """登录契约（7.2）。"""

    def test_login_success_structure(self, client):
        resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin@123"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["code"] == 0 and body["message"] == "ok"
        data = body["data"]
        assert data["token_type"] == "bearer"
        assert data["expires_in"] == 7200
        assert data["refresh_expires_in"] == 604800
        assert data["access_token"] and data["refresh_token"]
        user = data["user"]
        assert user["id"] == 1 and user["username"] == "admin"
        # 结构断言只验字段存在且为布尔：种子态为 True，但共享开发库中 admin 可能
        # 已通过个人设置改密清除该标记（真实状态漂移，不能硬编码）
        assert isinstance(user["must_change_pwd"], bool)
        assert {"code": "r_admin", "name": "系统管理员"} in user["roles"]
        assert "menu:dev" in user["permissions"]
        assert "user:manage" in user["permissions"]

    def test_wrong_password_returns_40101_with_remaining(self, client):
        resp = client.post("/api/v1/auth/login", json={"username": "demo", "password": "Wrong@123"})
        assert resp.status_code == 401
        body = resp.json()
        assert body["code"] == 40101
        assert body["data"]["remaining_attempts"] == 4

    def test_lock_after_5_failures_then_40103(self, client):
        # 前 4 次失败：40101 且剩余次数递减
        for i in range(1, 5):
            resp = client.post("/api/v1/auth/login", json={"username": "demo", "password": f"Wrong@{i}23x"})
            assert resp.status_code == 401
            assert resp.json()["code"] == 40101
            assert resp.json()["data"]["remaining_attempts"] == 5 - i
        # 第 5 次失败：触发锁定，直接 40103 附解锁秒数
        resp = client.post("/api/v1/auth/login", json={"username": "demo", "password": "Wrong@523x"})
        assert resp.status_code == 401
        assert resp.json()["code"] == 40103
        assert resp.json()["data"]["unlock_seconds"] > 0
        # 限流键与锁定键不同前缀：仅清限流键后，正确密码仍 40103（锁定未解除）
        clear_redis_keys("rl:login:*")
        resp = client.post("/api/v1/auth/login", json={"username": "demo", "password": "Demo@123"})
        assert resp.status_code == 401
        assert resp.json()["code"] == 40103

    def test_disabled_account_40302(self, client, admin_headers):
        create = client.post(
            "/api/v1/users",
            headers=admin_headers,
            json={"username": "test.disabled", "name": "停用验证", "password": "Test@1234", "role_ids": []},
        )
        assert create.status_code == 200
        user_id = create.json()["data"]["id"]
        update = client.put(f"/api/v1/users/{user_id}", headers=admin_headers, json={"status": "disabled"})
        assert update.status_code == 200
        resp = client.post("/api/v1/auth/login", json={"username": "test.disabled", "password": "Test@1234"})
        assert resp.status_code == 403
        assert resp.json()["code"] == 40302

    def test_login_rate_limit_42901(self, client):
        # 登录 5 次/分/IP：连续 6 次，第 6 次触发 42901（第 5 次失败先触发锁定 40103）
        codes = []
        for i in range(6):
            resp = client.post("/api/v1/auth/login", json={"username": "probe.nobody", "password": f"Wrong@{i}23x"})
            codes.append(resp.json()["code"])
        assert codes[-1] == 42901
        assert 40103 in codes


class TestRefreshRotation:
    """refresh 旋转签发（7.2 / D-8）。"""

    def test_refresh_rotation_and_old_refresh_invalid(self, client):
        data = login(client, "demo", "Demo@123")
        resp = client.post("/api/v1/auth/refresh", json={"refresh_token": data["refresh_token"]})
        assert resp.status_code == 200
        new_pair = resp.json()["data"]
        assert new_pair["token_type"] == "bearer"
        assert new_pair["expires_in"] == 7200
        assert new_pair["access_token"] and new_pair["refresh_token"]
        assert new_pair["refresh_token"] != data["refresh_token"]

        # 旧 refresh 已旋转作废 → 40102
        replay = client.post("/api/v1/auth/refresh", json={"refresh_token": data["refresh_token"]})
        assert replay.status_code == 401
        assert replay.json()["code"] == 40102

        # 新 refresh 可用
        again = client.post("/api/v1/auth/refresh", json={"refresh_token": new_pair["refresh_token"]})
        assert again.status_code == 200

    def test_access_token_cannot_refresh(self, client):
        data = login(client, "demo", "Demo@123")
        resp = client.post("/api/v1/auth/refresh", json={"refresh_token": data["access_token"]})
        assert resp.status_code == 401
        assert resp.json()["code"] == 40102


class TestLogoutAndMe:
    """注销吊销与 /auth/me（7.2）。"""

    def test_logout_revokes_access_and_refresh(self, client):
        data = login(client, "admin", "Admin@123")
        headers = {"Authorization": f"Bearer {data['access_token']}"}
        assert client.get("/api/v1/auth/me", headers=headers).status_code == 200

        resp = client.post("/api/v1/auth/logout", headers=headers, json={"refresh_token": data["refresh_token"]})
        assert resp.status_code == 200
        assert resp.json() == {"code": 0, "message": "ok", "data": None}

        # 注销后 access 调 /auth/me → 40102
        after = client.get("/api/v1/auth/me", headers=headers)
        assert after.status_code == 401
        assert after.json()["code"] == 40102

        # 随注销携带的 refresh 也已吊销
        refresh = client.post("/api/v1/auth/refresh", json={"refresh_token": data["refresh_token"]})
        assert refresh.status_code == 401
        assert refresh.json()["code"] == 40102

    def test_me_restores_profile(self, client, admin_headers):
        resp = client.get("/api/v1/auth/me", headers=admin_headers)
        assert resp.status_code == 200
        user = resp.json()["data"]
        assert user["username"] == "admin"
        assert {"code": "r_admin", "name": "系统管理员"} in user["roles"]
        assert "role:manage" in user["permissions"]

    def test_me_without_token_40102(self, client):
        resp = client.get("/api/v1/auth/me")
        assert resp.status_code == 401
        assert resp.json()["code"] == 40102

    def test_me_with_garbage_token_40102(self, client):
        resp = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer not-a-token"})
        assert resp.status_code == 401
        assert resp.json()["code"] == 40102


class TestJtiFailClosed:
    """P0-4（2026-09-04）：Redis 不可用时 jti 吊销校验按已吊销拒绝（fail-closed，
    不再放行——Redis 故障期登出/改密后的旧 token 必须失效）。"""

    def test_is_jti_revoked_fail_closed(self, monkeypatch):
        import redis as redis_pkg

        from app.core import security

        def _raise():
            raise redis_pkg.RedisError("connection down")

        monkeypatch.setattr(security, "get_redis", _raise)
        assert security.is_jti_revoked("p0-4-probe-jti") is True


class TestAuditTrail:
    """审计落库（8.T02 验收 4）：auth.login / auth.login_failed 且 detail 不含密码原文。"""

    def test_auth_audit_written_without_password(self):
        db = SessionLocal()
        try:
            actions = set(db.execute(text("SELECT DISTINCT action FROM dbo.audit_log")).scalars().all())
            assert "auth.login" in actions
            assert "auth.login_failed" in actions
            leaked = db.execute(
                text(
                    "SELECT COUNT(*) FROM dbo.audit_log "
                    "WHERE detail_json LIKE N'%Admin@123%' OR detail_json LIKE N'%Demo@123%'"
                )
            ).scalar()
            assert leaked == 0
        finally:
            db.close()


# ---------------------------------------------------------------------------
# 自注册 + admin 审核（2026-10-07 注册审核批次）
# ---------------------------------------------------------------------------

_REGISTER_USERNAMES = ["test.reg.pending", "test.reg.reject", "test.reg.dup", "test.reg.白名单"]


def _cleanup_register_users():
    db = SessionLocal()
    try:
        # 先删测试用户的审计行（FK_al_user 挡用户删除），再按精确用户名删用户
        db.execute(
            text(
                "DELETE FROM dbo.audit_log WHERE user_id IN "
                "(SELECT id FROM dbo.sys_user WHERE username IN "
                "('test.reg.pending','test.reg.reject','test.reg.dup'))"
            )
        )
        for name in _REGISTER_USERNAMES:
            db.execute(
                text("DELETE FROM dbo.sys_user WHERE username = :n"),
                {"n": name},
            )
        db.commit()
    finally:
        db.close()


class TestRegisterApproval:
    """自注册建 pending 账号，admin 审核通过后方可登录；拒绝即删行。"""

    def test_register_login_pending_approve_login(self, client, admin_headers):
        _cleanup_register_users()
        try:
            resp = client.post(
                "/api/v1/auth/register",
                json={"username": "test.reg.pending", "name": "注册审核", "password": "Reg@12345"},
            )
            assert resp.status_code == 200
            assert resp.json()["data"]["status"] == "pending"

            # 未审核登录 → 40305（密码正确，状态拦）
            denied = client.post(
                "/api/v1/auth/login", json={"username": "test.reg.pending", "password": "Reg@12345"}
            )
            assert denied.status_code == 403
            assert denied.json()["code"] == 40305

            # admin 通过 → active → 登录成功（零角色仅登录态）
            uid = resp.json()["data"]["id"]
            approve = client.post(f"/api/v1/users/{uid}/approve", headers=admin_headers)
            assert approve.status_code == 200
            assert approve.json()["data"]["status"] == "active"
            ok_login = client.post(
                "/api/v1/auth/login", json={"username": "test.reg.pending", "password": "Reg@12345"}
            )
            assert ok_login.status_code == 200
        finally:
            _cleanup_register_users()

    def test_register_duplicate_40901_and_whitelist_40001(self, client, admin_headers):
        _cleanup_register_users()
        try:
            first = client.post(
                "/api/v1/auth/register",
                json={"username": "test.reg.dup", "name": "重复验证", "password": "Reg@12345"},
            )
            assert first.status_code == 200
            dup = client.post(
                "/api/v1/auth/register",
                json={"username": "test.reg.dup", "name": "重复验证", "password": "Reg@12345"},
            )
            assert dup.status_code == 409
            assert dup.json()["code"] == 40901

            bad = client.post(
                "/api/v1/auth/register",
                json={"username": "test.reg.白 名", "name": "非法名", "password": "Reg@12345"},
            )
            assert bad.status_code == 400
            assert bad.json()["code"] == 40001
        finally:
            _cleanup_register_users()

    def test_reject_deletes_pending_row(self, client, admin_headers):
        _cleanup_register_users()
        try:
            resp = client.post(
                "/api/v1/auth/register",
                json={"username": "test.reg.reject", "name": "拒绝验证", "password": "Reg@12345"},
            )
            assert resp.status_code == 200
            uid = resp.json()["data"]["id"]

            # 非 pending 账号不可走拒绝（用 admin 自身验证 40001；拒绝=DELETE）
            non_pending = client.delete("/api/v1/users/1", headers=admin_headers)
            assert non_pending.status_code == 400
            assert non_pending.json()["code"] == 40001

            deleted = client.delete(f"/api/v1/users/{uid}", headers=admin_headers)
            assert deleted.status_code == 200
            # 拒绝后登录 → 用户不存在按 40101 同口径
            gone = client.post(
                "/api/v1/auth/login", json={"username": "test.reg.reject", "password": "Reg@12345"}
            )
            assert gone.status_code == 401
            assert gone.json()["code"] == 40101

            # 重复拒绝 → 40401
            again = client.delete(f"/api/v1/users/{uid}", headers=admin_headers)
            assert again.status_code == 404
            assert again.json()["code"] == 40401
        finally:
            _cleanup_register_users()

    def test_approve_non_pending_40001(self, client, admin_headers):
        # admin（active）不可被 approve
        resp = client.post("/api/v1/users/1/approve", headers=admin_headers)
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
