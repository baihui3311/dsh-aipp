"""安全策略与认证链路接入用例（迭代 5 / T02 验收 1/4，契约 7.4/7.6）。

覆盖：
- 策略 GET/PUT（默认值/全字段替换/范围校验 40001/extra='forbid'/缺字段 40001）
- 缓存口径（D5-1：写后本进程即刻刷新，非等 TTL）
- policy.update 审计（changes 前后值摘要）
- 密码校验三接入点（建用户/管理员重置/改密）：策略 8→10 后 9 位密码 40001
  且文案含「10」，改回 8 恢复（A1③ 生效链机器断言）
- 登录锁定阈值/时长读策略（D5-3：阈值 5→3 第 3 次失败即锁 40103，分钟文案动态化）
- 密码有效期推导置旗（D5-4：expire=1 + pwd_changed_at 2 天前 → 登录成功且
  must_change_pwd=1 落库；改密后锚刷新、flag 清除）
- 权限：demo / r_noperm 直调 policy/purge 40301（A2②）
- R5-13 回归：PUT /roles 带 permission_ids 40001

策略行每用例自动恢复默认（conftest security_policy_isolation，种子铁律延伸）。
"""
from __future__ import annotations

import json
from datetime import timedelta

from sqlalchemy import text

from app.core.database import SessionLocal, utcnow
from app.services import security_service
from tests.conftest import login

_DEFAULT_POLICY = {
    "pwd_min_length": 8,
    "pwd_require_upper": True,
    "pwd_require_lower": True,
    "pwd_require_digit": True,
    "pwd_history_count": 0,
    "pwd_expire_days": 0,
    "login_fail_threshold": 5,
    "login_lock_seconds": 600,
    "session_retention_days": 30,
}


def _put_policy(client, headers, **overrides):
    """全字段替换 PUT（缺省=种子默认，overrides 覆盖指定字段）。"""
    payload = dict(_DEFAULT_POLICY)
    payload.update(overrides)
    return client.put("/api/v1/security/policy", headers=headers, json=payload)


def _scalar(sql: str, **params):
    db = SessionLocal()
    try:
        return db.execute(text(sql), params).scalar()
    finally:
        db.close()


class TestPolicyApi:
    """策略读写与校验（契约 7.4）。"""

    def test_get_policy_defaults(self, client, admin_headers):
        resp = client.get("/api/v1/security/policy", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()["data"]
        for key, value in _DEFAULT_POLICY.items():
            assert data[key] == value, key
        # 时间/操作者字段存在（值随演练变化，不锁）
        assert "purge_last_run_at" in data and "updated_at" in data and "updated_by" in data

    def test_put_policy_full_replace(self, client, admin_headers):
        resp = _put_policy(client, admin_headers, pwd_min_length=12, login_fail_threshold=4)
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["pwd_min_length"] == 12
        assert data["login_fail_threshold"] == 4
        assert data["updated_by"] == 1  # admin
        # GET 回读一致（保存即生效）
        got = client.get("/api/v1/security/policy", headers=admin_headers).json()["data"]
        assert got["pwd_min_length"] == 12 and got["login_fail_threshold"] == 4

    def test_put_policy_out_of_range_40001(self, client, admin_headers):
        # 范围校验=005 DDL CHECK 同域
        for overrides in (
            {"pwd_min_length": 3},
            {"pwd_min_length": 65},
            {"pwd_history_count": 25},
            {"pwd_expire_days": 366},
            {"login_fail_threshold": 2},
            {"login_lock_seconds": 59},
            {"session_retention_days": 6},
        ):
            resp = _put_policy(client, admin_headers, **overrides)
            assert resp.status_code == 400, overrides
            assert resp.json()["code"] == 40001, overrides

    def test_put_policy_extra_forbidden_40001(self, client, admin_headers):
        # purge_last_run_at / updated_by / updated_at 不接受写入（extra='forbid'）
        for extra in ({"purge_last_run_at": None}, {"updated_by": 1}, {"updated_at": "x"}):
            payload = dict(_DEFAULT_POLICY)
            payload.update(extra)
            resp = client.put("/api/v1/security/policy", headers=admin_headers, json=payload)
            assert resp.status_code == 400, extra
            assert resp.json()["code"] == 40001, extra

    def test_put_policy_missing_field_40001(self, client, admin_headers):
        payload = dict(_DEFAULT_POLICY)
        payload.pop("pwd_min_length")  # PolicyIn 全字段必填
        resp = client.put("/api/v1/security/policy", headers=admin_headers, json=payload)
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_policy_update_audit_before_after(self, client, admin_headers):
        assert _put_policy(client, admin_headers, pwd_min_length=10).status_code == 200
        db = SessionLocal()
        try:
            row = db.execute(
                text(
                    "SELECT TOP 1 detail_json, user_id, target FROM dbo.audit_log "
                    "WHERE action = N'policy.update' ORDER BY id DESC"
                )
            ).fetchone()
        finally:
            db.close()
        assert row is not None
        detail = json.loads(row[0])
        # 仅实际变更字段入 changes（D5-16），含前后值、不含敏感
        assert detail["changes"] == {"pwd_min_length": {"before": 8, "after": 10}}
        assert detail["operator"] == "admin"
        assert row[1] == 1 and row[2] == "security_policy:1"

    def test_write_refreshes_cache_immediately(self, client, admin_headers):
        """D5-1：PUT 写库后本进程缓存即刻刷新（保存即生效，非等 60s TTL）。"""
        db = SessionLocal()
        try:
            assert security_service.get_policy(db).pwd_min_length == 8  # 先回填缓存
            assert _put_policy(client, admin_headers, pwd_min_length=12).status_code == 200
            assert security_service.get_policy(db).pwd_min_length == 12
        finally:
            db.close()


class TestPasswordPolicyChain:
    """密码校验三接入点生效链（A1③：8→10→8，文案含当前策略值）。"""

    def test_min_length_chain_three_entries(self, client, admin_headers):
        # 默认 8 位：9 位合规密码可建用户
        create = client.post(
            "/api/v1/users",
            headers=admin_headers,
            json={"username": "test.pwdchain", "name": "策略链", "password": "Abcdef123", "role_ids": []},
        )
        assert create.status_code == 200
        uid = create.json()["data"]["id"]

        # 8 → 10 保存即生效
        assert _put_policy(client, admin_headers, pwd_min_length=10).status_code == 200

        # ① 建用户：9 位 → 40001 且文案含「10」
        resp = client.post(
            "/api/v1/users",
            headers=admin_headers,
            json={"username": "test.pwdchain2", "name": "策略链2", "password": "Abcdef123", "role_ids": []},
        )
        assert resp.status_code == 400 and resp.json()["code"] == 40001
        assert "10" in resp.json()["message"]

        # ② 管理员重置：同口径
        resp = client.put(
            f"/api/v1/users/{uid}/password",
            headers=admin_headers,
            json={"new_password": "Abcdef123"},
        )
        assert resp.status_code == 400 and resp.json()["code"] == 40001
        assert "10" in resp.json()["message"]

        # ③ 自助改密：同口径
        data = login(client, "test.pwdchain", "Abcdef123")
        resp = client.post(
            "/api/v1/auth/change-password",
            headers={"Authorization": f"Bearer {data['access_token']}"},
            json={"old_password": "Abcdef123", "new_password": "Xyzabc123"},
        )
        assert resp.status_code == 400 and resp.json()["code"] == 40001
        assert "10" in resp.json()["message"]

        # 改回 8 恢复：9 位可建（生效链闭环）
        assert _put_policy(client, admin_headers, pwd_min_length=8).status_code == 200
        resp = client.post(
            "/api/v1/users",
            headers=admin_headers,
            json={"username": "test.pwdchain2", "name": "策略链2", "password": "Abcdef123", "role_ids": []},
        )
        assert resp.status_code == 200

    def test_complexity_switches_respected(self, client, admin_headers):
        # 关闭大写要求后，无大写但满足长度+小写+数字的密码可通过（复杂度组合读策略行）
        assert _put_policy(client, admin_headers, pwd_require_upper=False).status_code == 200
        resp = client.post(
            "/api/v1/users",
            headers=admin_headers,
            json={"username": "test.noupp", "name": "无大写", "password": "abcdef123", "role_ids": []},
        )
        assert resp.status_code == 200
        # 恢复默认后同密码被拒（fixture 亦兜底恢复）
        assert _put_policy(client, admin_headers).status_code == 200
        resp = client.post(
            "/api/v1/users",
            headers=admin_headers,
            json={"username": "test.noupp2", "name": "无大写2", "password": "abcdef123", "role_ids": []},
        )
        assert resp.status_code == 400 and resp.json()["code"] == 40001


class TestLockThreshold:
    """登录失败锁定阈值/时长读策略行（D5-3）。"""

    def test_threshold_3_locks_on_third_failure(self, client, admin_headers):
        assert _put_policy(
            client, admin_headers, login_fail_threshold=3, login_lock_seconds=300
        ).status_code == 200
        # 前 2 次失败：40101 且剩余次数按新阈值递减
        for i in (1, 2):
            resp = client.post(
                "/api/v1/auth/login", json={"username": "demo", "password": f"Wrong@{i}23x"}
            )
            assert resp.status_code == 401
            assert resp.json()["code"] == 40101
            assert resp.json()["data"]["remaining_attempts"] == 3 - i
        # 第 3 次失败即锁 40103（阈值收窄即时生效）；分钟文案动态化（300s → 5 分钟）
        resp = client.post("/api/v1/auth/login", json={"username": "demo", "password": "Wrong@323x"})
        assert resp.status_code == 401
        assert resp.json()["code"] == 40103
        assert "锁定 5 分钟" in resp.json()["message"]
        assert resp.json()["data"]["unlock_seconds"] > 0
        # 锁定中正确密码仍 40103
        resp = client.post("/api/v1/auth/login", json={"username": "demo", "password": "Demo@123"})
        assert resp.status_code == 401
        assert resp.json()["code"] == 40103


class TestPasswordExpiry:
    """密码有效期推导置旗（D5-4；A3② 后端半）。"""

    def test_expired_login_sets_flag_and_change_refreshes_anchor(self, client, admin_headers):
        create = client.post(
            "/api/v1/users",
            headers=admin_headers,
            json={"username": "test.expire", "name": "有效期", "password": "Init@12345", "role_ids": []},
        )
        assert create.status_code == 200
        uid = create.json()["data"]["id"]

        # 模拟老账号：锚置 2 天前、flag 清 0（隔离建用户默认 flag=1 的干扰）
        db = SessionLocal()
        try:
            db.execute(
                text(
                    "UPDATE dbo.sys_user SET pwd_changed_at = DATEADD(day, -2, SYSUTCDATETIME()), "
                    "must_change_pwd = 0 WHERE id = :uid"
                ),
                {"uid": uid},
            )
            db.commit()
        finally:
            db.close()

        # expire=1 天 → 登录成功不拦截，但响应与库内 flag 均置 1（置位落库，D5-4 定稿）
        assert _put_policy(client, admin_headers, pwd_expire_days=1).status_code == 200
        data = login(client, "test.expire", "Init@12345")
        assert data["user"]["must_change_pwd"] is True
        assert _scalar("SELECT must_change_pwd FROM dbo.sys_user WHERE id = :uid", uid=uid) is True

        # 强制改密闭环：改密成功 → flag 清除 + 锚刷新 + tv+1
        resp = client.post(
            "/api/v1/auth/change-password",
            headers={"Authorization": f"Bearer {data['access_token']}"},
            json={"old_password": "Init@12345", "new_password": "Newpass@2026"},
        )
        assert resp.status_code == 200
        assert _scalar("SELECT must_change_pwd FROM dbo.sys_user WHERE id = :uid", uid=uid) is False
        refreshed = _scalar("SELECT pwd_changed_at FROM dbo.sys_user WHERE id = :uid", uid=uid)
        assert refreshed is not None and refreshed > utcnow() - timedelta(minutes=5)

        # 新密码再登录：锚在有效期内，不再置旗
        relogin = login(client, "test.expire", "Newpass@2026")
        assert relogin["user"]["must_change_pwd"] is False


class TestAdminPermission:
    """demo / r_noperm 直调本期接口 40301（A2②）。"""

    def test_demo_forbidden(self, client, demo_headers):
        resp = client.get("/api/v1/security/policy", headers=demo_headers)
        assert resp.status_code == 403 and resp.json()["code"] == 40301
        resp = client.put("/api/v1/security/policy", headers=demo_headers, json=dict(_DEFAULT_POLICY))
        assert resp.status_code == 403 and resp.json()["code"] == 40301
        resp = client.post("/api/v1/sessions/purge", headers=demo_headers, json={"dry_run": True})
        assert resp.status_code == 403 and resp.json()["code"] == 40301

    def test_noperm_forbidden(self, client, noperm_headers):
        resp = client.get("/api/v1/security/policy", headers=noperm_headers)
        assert resp.status_code == 403 and resp.json()["code"] == 40301
        resp = client.put("/api/v1/security/policy", headers=noperm_headers, json=dict(_DEFAULT_POLICY))
        assert resp.status_code == 403 and resp.json()["code"] == 40301
        resp = client.post("/api/v1/sessions/purge", headers=noperm_headers, json={"dry_run": True})
        assert resp.status_code == 403 and resp.json()["code"] == 40301


class TestRoleUpdateForbidRegression:
    """R5-13 回归：PUT /roles/{id} 带未定义字段（permission_ids）40001（D5-12）。"""

    def test_put_roles_with_permission_ids_40001(self, client, admin_headers):
        resp = client.put(
            "/api/v1/roles/2",
            headers=admin_headers,
            json={"name": "普通用户", "permission_ids": [1, 2]},
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
