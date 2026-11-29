"""用户/角色/权限点契约用例（8.T02 验收 2）：CRUD + 越权 40301 + 唯一冲突 40901 + 内置保护 40303。"""
from __future__ import annotations

import re

from tests.conftest import login


def _user_id_by_keyword(client, headers, keyword: str) -> int:
    resp = client.get(f"/api/v1/users?keyword={keyword}", headers=headers)
    assert resp.status_code == 200
    items = resp.json()["data"]["items"]
    # 精确用户名优先（共享库漂移防御：029 星空同步可能带来 demo2 等同前缀账号，
    # LIKE 检索不再唯一，但业务语义「取 demo 这个用户」= username 精确相等）
    exact = [i for i in items if i["username"] == keyword]
    assert len(exact) == 1, f"keyword={keyword} 应精确唯一命中，实际 {len(exact)}（候选 {len(items)}）"
    return exact[0]["id"]


class TestUsers:
    """用户组（7.4，需 user:manage）。"""

    def test_list_users_admin(self, client, admin_headers):
        resp = client.get("/api/v1/users?page=1&size=20", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["total"] >= 2
        assert data["page"] == 1 and data["size"] == 20
        usernames = {u["username"] for u in data["items"]}
        assert {"admin", "demo"} <= usernames
        demo = next(u for u in data["items"] if u["username"] == "demo")
        assert demo["roles"][0]["code"] == "r_user"
        assert demo["created_at"].endswith("Z")
        assert demo["status"] == "active"

    def test_list_users_forbidden_demo(self, client, demo_headers):
        resp = client.get("/api/v1/users", headers=demo_headers)
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301

    def test_create_user_then_duplicate_40901(self, client, admin_headers):
        payload = {
            "username": "test.zhang",
            "name": "张伟",
            "password": "Init@123",
            "role_ids": [2],
            "dept_id": None,
        }
        resp = client.post("/api/v1/users", headers=admin_headers, json=payload)
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["username"] == "test.zhang"
        assert data["must_change_pwd"] is True
        assert data["status"] == "active"
        assert data["roles"][0]["code"] == "r_user"

        dup = client.post("/api/v1/users", headers=admin_headers, json=payload)
        assert dup.status_code == 409
        assert dup.json()["code"] == 40901

    def test_create_user_weak_password_40001(self, client, admin_headers):
        resp = client.post(
            "/api/v1/users",
            headers=admin_headers,
            json={"username": "test.weak", "name": "弱密码", "password": "12345678", "role_ids": []},
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_create_user_role_not_found_40401(self, client, admin_headers):
        resp = client.post(
            "/api/v1/users",
            headers=admin_headers,
            json={"username": "test.norole", "name": "无角色", "password": "Init@123", "role_ids": [9999]},
        )
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401

    def test_update_user_and_self_disable_guard(self, client, admin_headers):
        me = client.get("/api/v1/auth/me", headers=admin_headers).json()["data"]
        # 禁用自己账号 → 40001
        guard = client.put(f"/api/v1/users/{me['id']}", headers=admin_headers, json={"status": "disabled"})
        assert guard.status_code == 400
        assert guard.json()["code"] == 40001

        target_id = _user_id_by_keyword(client, admin_headers, "test.zhang")
        updated = client.put(f"/api/v1/users/{target_id}", headers=admin_headers, json={"name": "张三丰"})
        assert updated.status_code == 200
        assert updated.json()["data"]["name"] == "张三丰"

        # status 枚举外 → 40001
        bad = client.put(f"/api/v1/users/{target_id}", headers=admin_headers, json={"status": "unknown"})
        assert bad.status_code == 400
        assert bad.json()["code"] == 40001

    def test_get_user_detail_and_40401(self, client, admin_headers):
        target_id = _user_id_by_keyword(client, admin_headers, "test.zhang")
        detail = client.get(f"/api/v1/users/{target_id}", headers=admin_headers)
        assert detail.status_code == 200
        assert detail.json()["data"]["role_ids"] == [2]

        missing = client.get("/api/v1/users/999999", headers=admin_headers)
        assert missing.status_code == 404
        assert missing.json()["code"] == 40401

    def test_assign_roles_full_overwrite(self, client, admin_headers):
        target_id = _user_id_by_keyword(client, admin_headers, "test.zhang")
        resp = client.put(f"/api/v1/users/{target_id}/roles", headers=admin_headers, json={"role_ids": [1, 2]})
        assert resp.status_code == 200
        detail = client.get(f"/api/v1/users/{target_id}", headers=admin_headers).json()["data"]
        assert sorted(detail["role_ids"]) == [1, 2]

        bad = client.put(f"/api/v1/users/{target_id}/roles", headers=admin_headers, json={"role_ids": [8888]})
        assert bad.status_code == 404
        assert bad.json()["code"] == 40401

        # 还原为 r_user
        client.put(f"/api/v1/users/{target_id}/roles", headers=admin_headers, json={"role_ids": [2]})

    def test_reset_password_bumps_token_version(self, client, admin_headers):
        # 目标用户先登录拿到旧 token
        old = login(client, "test.zhang", "Init@123")
        old_headers = {"Authorization": f"Bearer {old['access_token']}"}

        target_id = _user_id_by_keyword(client, admin_headers, "test.zhang")
        resp = client.put(
            f"/api/v1/users/{target_id}/password",
            headers=admin_headers,
            json={"new_password": "Reset@456"},
        )
        assert resp.status_code == 200
        assert resp.json()["data"]["must_change_pwd"] is True

        # token_version+1 → 旧 access 全端失效（40102）
        stale = client.get("/api/v1/auth/me", headers=old_headers)
        assert stale.status_code == 401
        assert stale.json()["code"] == 40102

        # 新密码可登录
        relogin = client.post("/api/v1/auth/login", json={"username": "test.zhang", "password": "Reset@456"})
        assert relogin.status_code == 200

        # 弱密码 → 40001
        weak = client.put(
            f"/api/v1/users/{target_id}/password",
            headers=admin_headers,
            json={"new_password": "weak"},
        )
        assert weak.status_code == 400
        assert weak.json()["code"] == 40001


class TestRoles:
    """角色与权限点组（7.5，需 role:manage）。"""

    def test_list_roles(self, client, admin_headers):
        resp = client.get("/api/v1/roles", headers=admin_headers)
        assert resp.status_code == 200
        items = resp.json()["data"]["items"]
        admin_role = next(r for r in items if r["code"] == "r_admin")
        assert admin_role["builtin"] is True
        # 迭代 3 / 003 种子：+datasource:manage（8 → 9）；
        # 迭代 5 / 005 种子：+stats:read/audit:read/policy:manage/session:purge（9 → 13）；
        # 迭代 6 / 006 种子：+agent:manage/task:manage（13 → 15，D6-10）；
        # 迭代 7 / 007 种子：+kb:manage（15 → 16，r_admin CROSS JOIN 自动覆盖）；
        # 迭代 8 / 008 种子：+biz:po-tracking:use（16 → 17，D8-7 同 CROSS JOIN 覆盖）；
        # 迭代 10 / 009 种子：+11 新点（10 管理点+示例技能使用点，17 → 28，同 CROSS JOIN 覆盖；
        # ※ §6 标题「17→27」与枚举 5+5+1=11 算术矛盾，按枚举执行 28）；
        # 迭代 11 / 010 种子：+chat:web-search（28 → 29，同 CROSS JOIN 覆盖）；
        # 种子口径改为「≥29 + 种子点全覆盖」：技能启用会运行期创建 skill:{code}:use
        # 使用点并授予持 skill:manage 角色（r_admin 恒中），精确总数随运行期装技能合法漂移
        assert len(admin_role["permission_ids"]) >= 29
        assert admin_role["user_count"] >= 1
        user_role = next(r for r in items if r["code"] == "r_user")
        # 迭代 8 / 008 种子：r_user 显式授予 biz:po-tracking:use（2 → 3，D8-7 使用点显式授予）；
        # 迭代 10 / 009 种子：r_user 显式授予 command:confirm + skill:iter10-demo-skill:use（3 → 5，§6 授权行）；
        # 2026-09-22 追补4：r_user 运行期授予 chat:web-search（5 → 6，业务用户联网搜索三闸），
        # 与 r_admin 同口径按「≥5 + 合法漂移」放宽
        assert len(user_role["permission_ids"]) >= 5

    def test_roles_forbidden_demo(self, client, demo_headers):
        resp = client.get("/api/v1/roles", headers=demo_headers)
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301

    def test_role_crud_flow(self, client, admin_headers):
        create = client.post(
            "/api/v1/roles",
            headers=admin_headers,
            json={"code": "r_test1", "name": "测试角色", "description": "测试用"},
        )
        assert create.status_code == 200
        role_id = create.json()["data"]["id"]

        dup = client.post(
            "/api/v1/roles",
            headers=admin_headers,
            json={"code": "r_test1", "name": "重复", "description": ""},
        )
        assert dup.status_code == 409
        assert dup.json()["code"] == 40901

        updated = client.put(
            f"/api/v1/roles/{role_id}",
            headers=admin_headers,
            json={"name": "测试角色改", "description": "已修改"},
        )
        assert updated.status_code == 200
        assert updated.json()["data"]["name"] == "测试角色改"

        detail = client.get(f"/api/v1/roles/{role_id}", headers=admin_headers)
        assert detail.status_code == 200
        assert detail.json()["data"]["permission_ids"] == []

        missing = client.get("/api/v1/roles/999999", headers=admin_headers)
        assert missing.status_code == 404
        assert missing.json()["code"] == 40401

    def test_assign_permissions_flow(self, client, admin_headers):
        create = client.post(
            "/api/v1/roles",
            headers=admin_headers,
            json={"code": "r_test3", "name": "装配验证", "description": ""},
        )
        role_id = create.json()["data"]["id"]

        assigned = client.put(
            f"/api/v1/roles/{role_id}/permissions",
            headers=admin_headers,
            json={"permission_ids": [1, 7]},
        )
        assert assigned.status_code == 200
        assert sorted(assigned.json()["data"]["permission_ids"]) == [1, 7]

        bad = client.put(
            f"/api/v1/roles/{role_id}/permissions",
            headers=admin_headers,
            json={"permission_ids": [9999]},
        )
        assert bad.status_code == 404
        assert bad.json()["code"] == 40401

    def test_builtin_role_protection(self, client, admin_headers):
        roles = client.get("/api/v1/roles", headers=admin_headers).json()["data"]["items"]
        admin_id = next(r["id"] for r in roles if r["code"] == "r_admin")

        rename = client.put(f"/api/v1/roles/{admin_id}", headers=admin_headers, json={"name": "改名"})
        assert rename.status_code == 403
        assert rename.json()["code"] == 40303

        delete = client.delete(f"/api/v1/roles/{admin_id}", headers=admin_headers)
        assert delete.status_code == 403
        assert delete.json()["code"] == 40303

        perms = client.put(
            f"/api/v1/roles/{admin_id}/permissions",
            headers=admin_headers,
            json={"permission_ids": [1]},
        )
        assert perms.status_code == 403
        assert perms.json()["code"] == 40303

        # 内置角色仅改描述 → 允许
        desc = client.put(f"/api/v1/roles/{admin_id}", headers=admin_headers, json={"description": "平台最高权限"})
        assert desc.status_code == 200

    def test_delete_role_with_users_40902_then_ok(self, client, admin_headers):
        create = client.post(
            "/api/v1/roles",
            headers=admin_headers,
            json={"code": "r_test2", "name": "待删角色", "description": ""},
        )
        role_id = create.json()["data"]["id"]
        demo_id = _user_id_by_keyword(client, admin_headers, "demo")

        # 分给 demo 后删除 → 40902
        client.put(f"/api/v1/users/{demo_id}/roles", headers=admin_headers, json={"role_ids": [role_id]})
        blocked = client.delete(f"/api/v1/roles/{role_id}", headers=admin_headers)
        assert blocked.status_code == 409
        assert blocked.json()["code"] == 40902

        # 移出后删除成功（还原 demo 为 r_user）
        client.put(f"/api/v1/users/{demo_id}/roles", headers=admin_headers, json={"role_ids": [2]})
        deleted = client.delete(f"/api/v1/roles/{role_id}", headers=admin_headers)
        assert deleted.status_code == 200
        assert deleted.json() == {"code": 0, "message": "ok", "data": None}

    def test_update_role_extra_field_forbidden_40001(self, client, admin_headers):
        """R5-13 / D5-12（迭代 4 观察项收口，用例先行）：PUT /roles/{id} 带 permission_ids
        等未定义字段 → extra='forbid' → 40001（不再静默忽略）；合法 body 不受影响。"""
        create = client.post(
            "/api/v1/roles",
            headers=admin_headers,
            json={"code": "r_test4", "name": "禁额外字段", "description": ""},
        )
        assert create.status_code == 200
        role_id = create.json()["data"]["id"]

        # 携带 permission_ids（典型误用：以为能随编辑一并授权）→ 40001
        bad = client.put(
            f"/api/v1/roles/{role_id}",
            headers=admin_headers,
            json={"name": "禁额外字段改", "permission_ids": [1, 2]},
        )
        assert bad.status_code == 400
        assert bad.json()["code"] == 40001

        # 未定义字段被拒绝后角色未被部分修改（静默生效口径彻底收口）
        detail = client.get(f"/api/v1/roles/{role_id}", headers=admin_headers)
        assert detail.json()["data"]["name"] == "禁额外字段"
        assert detail.json()["data"]["permission_ids"] == []

        # 合法 body（仅 name/description）→ 200，回归不受影响
        ok = client.put(
            f"/api/v1/roles/{role_id}",
            headers=admin_headers,
            json={"name": "禁额外字段改", "description": "合法"},
        )
        assert ok.status_code == 200
        assert ok.json()["data"]["name"] == "禁额外字段改"

    def test_permissions_tree_and_auth(self, client, admin_headers, demo_headers):
        resp = client.get("/api/v1/permissions", headers=admin_headers)
        assert resp.status_code == 200
        items = resp.json()["data"]["items"]
        # 迭代 3 / 003 种子：权限点 8 → 9（+datasource:manage）；
        # 迭代 5 / 005 种子：权限点 9 → 13（+stats:read/audit:read/policy:manage/session:purge）；
        # 迭代 6 / 006 种子：权限点 13 → 15（+agent:manage/task:manage，D6-10）；
        # 迭代 7 / 007 种子：权限点 15 → 16（+kb:manage）；
        # 迭代 8 / 008 种子：权限点 16 → 17（+biz:po-tracking:use，type='agent'，D8-7）；
        # 迭代 10 / 009 种子：权限点 17 → 28（+11 新点：P0 档 org/skill/command/mcp/config
        # + P1 档 apikey/plugin/expert/scope/model + 示例技能使用点 skill:iter10-demo-skill:use；
        # ※ §6 标题「17→27」与枚举算术矛盾，按枚举执行 28）；
        # 迭代 11 / 010 种子：权限点 28 → 29（+chat:web-search，type='agent'）；
        # 迭代 11 / 011 种子：权限点 29 → 30（+webapp:manage，type='menu'，网页小程序）；
        # 迭代 13 / 020 种子：权限点 30 → 32（+api:manage/api:invoke，type='menu'，API管理）；
        # 迭代 14 / 024 种子：权限点 32 → 33（+session:read，type='menu'，管理面会话审计）；
        # 迭代 15 / 029 种子：权限点 33 → 34（+sync:manage，type='menu'，同步组）；
        # 036 种子：权限点 34 → 35（+bizalert:manage，type='menu'，业务预警）；
        # 种子口径同上：清单外仅允许运行期技能使用点 skill:{code}:use
        seed_codes = {"menu:app", "menu:dev", "menu:sys", "user:manage", "role:manage", "catalog:manage", "agent:chat", "datasource:read", "datasource:manage", "stats:read", "audit:read", "policy:manage", "session:purge", "agent:manage", "task:manage", "kb:manage", "biz:po-tracking:use", "org:manage", "skill:manage", "command:confirm", "mcp:manage", "config:manage", "apikey:manage", "plugin:manage", "expert:manage", "scope:manage", "model:manage", "skill:iter10-demo-skill:use", "chat:web-search", "webapp:manage", "api:manage", "api:invoke", "session:read", "sync:manage", "bizalert:manage", "i18n:manage", "dataapi:manage", "dataapi:invoke", "mcpconn:manage", "kb:read", "kb:use"}
        assert len(items) >= 35
        codes = {p["code"] for p in items}
        assert seed_codes <= codes
        assert all(re.fullmatch(r"skill:.+:use", c) for c in codes - seed_codes)
        assert all(p["children"] == [] for p in items)

        forbidden = client.get("/api/v1/permissions", headers=demo_headers)
        assert forbidden.status_code == 403
        assert forbidden.json()["code"] == 40301
