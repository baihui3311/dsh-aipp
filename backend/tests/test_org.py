"""组织架构契约用例（迭代 10 / T03，§7.2 全 9 端点 + users PUT dept_id 扩展）。

覆盖：树 CRUD / 移动成环 40001 / 删除保护两分支（子部门+在职用户，detail 含数量）/
用户挂部门与校验（不存在/已停用 40001）/ 无点 40301 / 审计 org.* 落库核验。

测试部门 code 统一前缀 t03-，用例级夹具收尾：用户解挂 → 逆序删部门 → 清本文件
产生的 org.* 审计行（按 target 精确匹配，不触碰他人审计面）。测试用户 test.*
前缀由 conftest 会话级清理兜底。
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from app.core.database import SessionLocal


@pytest.fixture
def dept_factory(client, admin_headers):
    """测试部门工厂：经 API 建部门（顺带覆盖 POST 主流程），用例收尾逆序清理。"""
    created_ids: list[int] = []

    def _create(code: str, name: str, parent_id=None, sort: int = 0) -> dict:
        resp = client.post(
            "/api/v1/orgs",
            headers=admin_headers,
            json={"code": code, "name": name, "parent_id": parent_id, "sort": sort},
        )
        assert resp.status_code == 200, f"建部门失败 {code}: {resp.text}"
        data = resp.json()["data"]
        created_ids.append(data["id"])
        return data

    yield _create

    db = SessionLocal()
    try:
        # 先解挂用户（FK_sys_user_dept NO ACTION），再逆序删部门（子先于父）
        if created_ids:
            db.execute(
                text(f"UPDATE dbo.sys_user SET dept_id = NULL WHERE dept_id IN "
                     f"({','.join(str(i) for i in created_ids)})")
            )
            for dept_id in reversed(created_ids):
                db.execute(text("DELETE FROM dbo.sys_dept WHERE id = :id"), {"id": dept_id})
            targets = ",".join(f"N'dept:{i}'" for i in created_ids)
            db.execute(
                text(f"DELETE FROM dbo.audit_log WHERE action LIKE N'org.%' "
                     f"AND target IN ({targets})")
            )
        # 兜底：崩溃残留的 t03- 前缀部门（含其子树，叶子优先循环删）
        for _ in range(8):
            res = db.execute(
                text("DELETE FROM dbo.sys_dept WHERE code LIKE N't03-%' AND id NOT IN "
                     "(SELECT ISNULL(parent_id, 0) FROM dbo.sys_dept)")
            )
            if res.rowcount == 0:
                break
        db.commit()
    finally:
        db.close()


def _find_node(nodes, code):
    """树中按 code 找节点（递归）。"""
    for node in nodes:
        if node["code"] == code:
            return node
        found = _find_node(node["children"], code)
        if found is not None:
            return found
    return None


def _audit_actions_for(dept_ids: list[int]) -> set[str]:
    db = SessionLocal()
    try:
        targets = ",".join(f"N'dept:{i}'" for i in dept_ids)
        rows = db.execute(
            text(f"SELECT DISTINCT action FROM dbo.audit_log "
                 f"WHERE action LIKE N'org.%' AND target IN ({targets})")
        ).all()
        return {row[0] for row in rows}
    finally:
        db.close()


class TestOrgTree:
    """树查询与权限闸（GET /orgs/tree、GET /orgs/options）。"""

    def test_tree_structure_and_seed(self, client, admin_headers):
        resp = client.get("/api/v1/orgs/tree", headers=admin_headers)
        assert resp.status_code == 200
        body = resp.json()
        assert body["code"] == 0
        tree = body["data"]
        assert isinstance(tree, list) and len(tree) >= 1

        root = _find_node(tree, "demo-root")
        assert root is not None, "种子演示根节点 demo-root 应存在"
        for field in ("id", "parent_id", "code", "name", "sort", "status",
                      "leader_user_id", "user_count", "children", "level"):
            assert field in root, f"树节点缺字段 {field}"
        # 042：demo-root 挂默认集团下作公司（level=2），不再为根
        assert root["parent_id"] is not None
        assert root["level"] == 2
        assert root["leader_user_id"] == 1
        assert isinstance(root["user_count"], int)
        child_codes = {c["code"] for c in root["children"]}
        assert {"demo-cg", "demo-sc"} <= child_codes

    def test_tree_forbidden_no_perm(self, client, demo_headers):
        resp = client.get("/api/v1/orgs/tree", headers=demo_headers)
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301

    def test_options_ok_and_forbidden(self, client, admin_headers, demo_headers):
        resp = client.get("/api/v1/orgs/options", headers=admin_headers)
        assert resp.status_code == 200
        options = resp.json()["data"]
        assert isinstance(options, list)
        demo_root = next((o for o in options if o["name"] == "演示公司"), None)
        assert demo_root is not None
        assert set(demo_root.keys()) == {"id", "name", "parent_id", "level"}  # 042 options 带 level

        forbidden = client.get("/api/v1/orgs/options", headers=demo_headers)
        assert forbidden.status_code == 403
        assert forbidden.json()["code"] == 40301


class TestOrgCrud:
    """建/改/移动/停用/删除 + 审计 org.* 落库。"""

    def test_create_duplicate_and_parent_404(self, client, admin_headers, dept_factory):
        dept = dept_factory("t03-root", "T03根部门")
        assert dept["code"] == "t03-root"
        assert dept["parent_id"] is None
        assert dept["status"] == "active"
        assert dept["user_count"] == 0
        assert dept["created_at"].endswith("Z")

        dup = client.post(
            "/api/v1/orgs", headers=admin_headers,
            json={"code": "t03-root", "name": "重复编码"},
        )
        assert dup.status_code == 409
        assert dup.json()["code"] == 40901

        orphan = client.post(
            "/api/v1/orgs", headers=admin_headers,
            json={"code": "t03-orphan", "name": "孤儿", "parent_id": 999999},
        )
        assert orphan.status_code == 404
        assert orphan.json()["code"] == 40401

    def test_create_forbidden_no_perm(self, client, demo_headers):
        resp = client.post(
            "/api/v1/orgs", headers=demo_headers,
            json={"code": "t03-noperm", "name": "无点"},
        )
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301

    def test_update_dept_and_code_conflict(self, client, admin_headers, dept_factory):
        dept = dept_factory("t03-upd", "改名前", sort=1)
        resp = client.put(
            f"/api/v1/orgs/{dept['id']}", headers=admin_headers,
            json={"name": "改名后", "sort": 9, "code": "t03-upd2"},
        )
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["name"] == "改名后"
        assert data["sort"] == 9
        assert data["code"] == "t03-upd2"

        conflict = client.put(
            f"/api/v1/orgs/{dept['id']}", headers=admin_headers,
            json={"code": "demo-root"},
        )
        assert conflict.status_code == 409
        assert conflict.json()["code"] == 40901

        missing = client.put(
            "/api/v1/orgs/999999", headers=admin_headers, json={"name": "不存在"}
        )
        assert missing.status_code == 404
        assert missing.json()["code"] == 40401

    def test_move_cycle_and_normal(self, client, admin_headers, dept_factory):
        parent = dept_factory("t03-mv-a", "移动父")
        child = dept_factory("t03-mv-b", "移动子", parent_id=parent["id"])

        # 父移到自身 → 40001
        self_move = client.put(
            f"/api/v1/orgs/{parent['id']}/move", headers=admin_headers,
            json={"new_parent_id": parent["id"]},
        )
        assert self_move.status_code == 400
        assert self_move.json()["code"] == 40001

        # 父移到自身子树下 → 40001（成环）
        cycle = client.put(
            f"/api/v1/orgs/{parent['id']}/move", headers=admin_headers,
            json={"new_parent_id": child["id"]},
        )
        assert cycle.status_code == 400
        assert cycle.json()["code"] == 40001

        # 目标父级不存在 → 40401
        missing = client.put(
            f"/api/v1/orgs/{child['id']}/move", headers=admin_headers,
            json={"new_parent_id": 999999},
        )
        assert missing.status_code == 404
        assert missing.json()["code"] == 40401

        # 正常移动：子移到根（null）
        ok_move = client.put(
            f"/api/v1/orgs/{child['id']}/move", headers=admin_headers,
            json={"new_parent_id": None},
        )
        assert ok_move.status_code == 200
        assert ok_move.json()["data"]["parent_id"] is None

    def test_status_disable_enable(self, client, admin_headers, dept_factory):
        dept = dept_factory("t03-st", "停用部门")
        resp = client.put(
            f"/api/v1/orgs/{dept['id']}/status", headers=admin_headers,
            json={"status": "disabled"},
        )
        assert resp.status_code == 200
        assert resp.json()["data"]["status"] == "disabled"

        # 停用后不出现在 options
        options = client.get("/api/v1/orgs/options", headers=admin_headers).json()["data"]
        assert dept["id"] not in {o["id"] for o in options}

        enable = client.put(
            f"/api/v1/orgs/{dept['id']}/status", headers=admin_headers,
            json={"status": "active"},
        )
        assert enable.status_code == 200
        assert enable.json()["data"]["status"] == "active"

        bad = client.put(
            f"/api/v1/orgs/{dept['id']}/status", headers=admin_headers,
            json={"status": "archived"},
        )
        assert bad.status_code == 400
        assert bad.json()["code"] == 40001

    def test_delete_protection_children(self, client, admin_headers, dept_factory):
        parent = dept_factory("t03-del-p", "删保护父")
        dept_factory("t03-del-c", "删保护子", parent_id=parent["id"])

        resp = client.delete(f"/api/v1/orgs/{parent['id']}", headers=admin_headers)
        assert resp.status_code == 400
        body = resp.json()
        assert body["code"] == 40001
        assert "1" in body["message"], "拒绝文案应含子部门数量"
        assert body["data"]["children_count"] == 1

    def test_delete_protection_users(self, client, admin_headers, dept_factory):
        dept = dept_factory("t03-del-u", "删保护挂人")
        user_resp = client.post(
            "/api/v1/users", headers=admin_headers,
            json={"username": "test.t03hang", "name": "T03挂接", "password": "Init@123",
                  "role_ids": [], "dept_id": dept["id"]},
        )
        assert user_resp.status_code == 200
        uid = user_resp.json()["data"]["id"]

        resp = client.delete(f"/api/v1/orgs/{dept['id']}", headers=admin_headers)
        assert resp.status_code == 400
        body = resp.json()
        assert body["code"] == 40001
        assert "1" in body["message"], "拒绝文案应含在职用户数量"
        assert body["data"]["user_count"] == 1

        # 解挂后可删
        unbind = client.put(f"/api/v1/users/{uid}", headers=admin_headers,
                            json={"dept_id": None})
        assert unbind.status_code == 200
        assert unbind.json()["data"]["dept_id"] is None
        deleted = client.delete(f"/api/v1/orgs/{dept['id']}", headers=admin_headers)
        assert deleted.status_code == 200
        assert deleted.json()["data"] == {"deleted": True}

    def test_audit_org_actions(self, client, admin_headers, dept_factory):
        dept = dept_factory("t03-audit", "审计部门")
        dept_id = dept["id"]
        client.put(f"/api/v1/orgs/{dept_id}", headers=admin_headers,
                   json={"name": "审计部门改"})
        client.put(f"/api/v1/orgs/{dept_id}/move", headers=admin_headers,
                   json={"new_parent_id": None})
        client.put(f"/api/v1/orgs/{dept_id}/status", headers=admin_headers,
                   json={"status": "disabled"})
        client.put(f"/api/v1/orgs/{dept_id}/status", headers=admin_headers,
                   json={"status": "active"})
        client.delete(f"/api/v1/orgs/{dept_id}", headers=admin_headers)

        actions = _audit_actions_for([dept_id])
        assert {"org.create", "org.update", "org.move", "org.disable", "org.delete"} <= actions

        # detail 核验：org.move 落新旧 parent_id
        db = SessionLocal()
        try:
            row = db.execute(
                text("SELECT detail_json FROM dbo.audit_log "
                     "WHERE action = N'org.move' AND target = :t ORDER BY id DESC"),
                {"t": f"dept:{dept_id}"},
            ).first()
            assert row is not None
            assert '"new_parent_id": null' in row[0]
        finally:
            db.close()


class TestOrgUserLink:
    """用户挂部门：GET /orgs/{id}/users + users 出入参 dept_id 校验（契约 §7.2 末行）。"""

    def test_dept_users_list(self, client, admin_headers, dept_factory):
        dept = dept_factory("t03-lu", "用户列部门")
        user_resp = client.post(
            "/api/v1/users", headers=admin_headers,
            json={"username": "test.t03list", "name": "T03列", "password": "Init@123",
                  "role_ids": [], "dept_id": dept["id"]},
        )
        assert user_resp.status_code == 200
        uid = user_resp.json()["data"]["id"]
        assert user_resp.json()["data"]["dept_id"] == dept["id"]

        resp = client.get(f"/api/v1/orgs/{dept['id']}/users", headers=admin_headers)
        assert resp.status_code == 200
        users = resp.json()["data"]
        hit = next((u for u in users if u["id"] == uid), None)
        assert hit is not None
        assert set(hit.keys()) == {"id", "username", "name", "status"}
        assert hit["username"] == "test.t03list"

        # 树节点 user_count 反映挂接
        tree = client.get("/api/v1/orgs/tree", headers=admin_headers).json()["data"]
        node = _find_node(tree, "t03-lu")
        assert node is not None and node["user_count"] == 1

        missing = client.get("/api/v1/orgs/999999/users", headers=admin_headers)
        assert missing.status_code == 404
        assert missing.json()["code"] == 40401

    def test_user_dept_validation(self, client, admin_headers, dept_factory):
        active = dept_factory("t03-val-a", "校验在用")
        disabled = dept_factory("t03-val-d", "校验停用")
        client.put(f"/api/v1/orgs/{disabled['id']}/status", headers=admin_headers,
                   json={"status": "disabled"})

        # 创建：部门不存在 → 40001
        bad = client.post(
            "/api/v1/users", headers=admin_headers,
            json={"username": "test.t03bad1", "name": "T03坏", "password": "Init@123",
                  "role_ids": [], "dept_id": 999999},
        )
        assert bad.status_code == 400
        assert bad.json()["code"] == 40001

        # 创建：部门已停用 → 40001
        bad2 = client.post(
            "/api/v1/users", headers=admin_headers,
            json={"username": "test.t03bad2", "name": "T03坏二", "password": "Init@123",
                  "role_ids": [], "dept_id": disabled["id"]},
        )
        assert bad2.status_code == 400
        assert bad2.json()["code"] == 40001

        # 创建：合法部门 → 200 且回显
        ok = client.post(
            "/api/v1/users", headers=admin_headers,
            json={"username": "test.t03good", "name": "T03好", "password": "Init@123",
                  "role_ids": [], "dept_id": active["id"]},
        )
        assert ok.status_code == 200
        uid = ok.json()["data"]["id"]
        assert ok.json()["data"]["dept_id"] == active["id"]

        # 改挂停用部门 → 40001
        bad3 = client.put(f"/api/v1/users/{uid}", headers=admin_headers,
                          json={"dept_id": disabled["id"]})
        assert bad3.status_code == 400
        assert bad3.json()["code"] == 40001

        # 改挂合法部门（demo-root）→ 200，审计 user.update detail 含 dept 变更
        seed_root = client.get("/api/v1/orgs/tree", headers=admin_headers).json()["data"]
        root_id = _find_node(seed_root, "demo-root")["id"]
        ok2 = client.put(f"/api/v1/users/{uid}", headers=admin_headers,
                         json={"dept_id": root_id})
        assert ok2.status_code == 200
        assert ok2.json()["data"]["dept_id"] == root_id

        db = SessionLocal()
        try:
            row = db.execute(
                text("SELECT detail_json FROM dbo.audit_log "
                     "WHERE action = N'user.update' AND target = :t ORDER BY id DESC"),
                {"t": f"user:{uid}"},
            ).first()
            assert row is not None
            assert '"dept_id"' in row[0]
        finally:
            db.close()
