"""知识库权限矩阵测试（052，设计稿 §四验收：3 权限点 × 5 读路径 × 库级场景）。

主体：
- admin：kb:manage（全量短路）
- test.kbreader（r_testkbread：menu:app+agent:chat+kb:read）：只读检索面
- test.kbgranted（r_testkbread 同款）：点状授权验证载体
- tighten 角色集合用独立角色 r_testkbother（reader 不在其中）

场景（顺序执行）：
  1. visibility NULL（默认全员）→ reader 五读路径全通（列表/文档/分块/检索/access）
  2. 收紧为指定角色（reader 不在）→ 列表剔除、docs/chunks/search/access 一律 40401（不泄露存在性）
  3. 点状授权 user read → 恢复可见；撤销 → 再隐
  4. 读面不可写：reader 写面（含 access/grants/purge）全 40301
  5. 软删库：admin 删除 → 所有主体（含 admin）40401，列表剔除；purge 后行清
  6. 检索管线 L3：doc_ids_allowed 白名单过滤（命中仅白名单文档；空集零候选）

测试自清理：库名前缀「KB权限矩阵」+ kb_grant + 审计行用例后删除；
test.* 用户由 conftest cleanup_test_data 清理。
"""
from __future__ import annotations

import json
from typing import Any, Dict

import pytest
from sqlalchemy import text

from app.core.database import SessionLocal
from app.services.kb_search_service import search as kb_search
from app.services.kb_service import kb_files_root

KB_URL = "/api/v1/kb"
PREFIX = "KB权限矩阵"


def scalar(sql: str, **params):
    db = SessionLocal()
    try:
        return db.execute(text(sql), params).scalar()
    finally:
        db.close()


def execute(sql: str, **params) -> None:
    db = SessionLocal()
    try:
        db.execute(text(sql), params)
        db.commit()
    finally:
        db.close()


def _ensure_role_with_perms(role_code: str, perm_codes: list) -> int:
    db = SessionLocal()
    try:
        role_id = db.execute(
            text("SELECT id FROM dbo.sys_role WHERE code = :code"), {"code": role_code}
        ).scalar()
        if role_id is None:
            db.execute(
                text(
                    "INSERT INTO dbo.sys_role (code, name, description, builtin) "
                    "VALUES (:code, :name, N'052 矩阵用例现场创建', 0)"
                ),
                {"code": role_code, "name": role_code},
            )
            role_id = db.execute(
                text("SELECT id FROM dbo.sys_role WHERE code = :code"), {"code": role_code}
            ).scalar()
        for pcode in perm_codes:
            db.execute(
                text(
                    "INSERT INTO dbo.sys_role_permission (role_id, permission_id) "
                    "SELECT :rid, p.id FROM dbo.sys_permission p "
                    "WHERE p.code = :pcode AND NOT EXISTS ("
                    "  SELECT 1 FROM dbo.sys_role_permission rp "
                    "  WHERE rp.role_id = :rid AND rp.permission_id = p.id)"
                ),
                {"rid": role_id, "pcode": pcode},
            )
        db.commit()
        return int(role_id)
    finally:
        db.close()


def _ensure_user_with_role(role_code: str, username: str) -> None:
    import bcrypt

    db = SessionLocal()
    try:
        role_id = db.execute(
            text("SELECT id FROM dbo.sys_role WHERE code = :code"), {"code": role_code}
        ).scalar()
        assert role_id is not None
        uid = db.execute(
            text("SELECT id FROM dbo.sys_user WHERE username = :u"), {"u": username}
        ).scalar()
        if uid is None:
            pwd_hash = bcrypt.hashpw(b"Test@1234", bcrypt.gensalt(rounds=12)).decode("ascii")
            db.execute(
                text(
                    "INSERT INTO dbo.sys_user (tenant_id, username, name, pwd_hash, status, "
                    "must_change_pwd, token_version, created_at, updated_at, "
                    "web_search_enabled, chat_input_enabled) "
                    "VALUES (1, :u, :n, :p, N'active', 0, 1, SYSUTCDATETIME(), "
                    "SYSUTCDATETIME(), 0, 1)"
                ),
                {"u": username, "n": username, "p": pwd_hash},
            )
            uid = db.execute(
                text("SELECT id FROM dbo.sys_user WHERE username = :u"), {"u": username}
            ).scalar()
        db.execute(text("DELETE FROM dbo.sys_user_role WHERE user_id = :i"), {"i": uid})
        db.execute(
            text("INSERT INTO dbo.sys_user_role (user_id, role_id) VALUES (:u, :r)"),
            {"u": uid, "r": role_id},
        )
        db.commit()
    finally:
        db.close()


def _cleanup() -> None:
    db = SessionLocal()
    try:
        db.execute(
            text(
                "DELETE g FROM dbo.kb_grant g "
                "JOIN dbo.kb_base b ON b.id = g.scope_id AND g.scope_type = N'base' "
                "WHERE b.name LIKE N'KB权限矩阵%'"
            )
        )
        db.execute(
            text(
                "DELETE c FROM dbo.kb_chunk c "
                "JOIN dbo.kb_doc d ON d.id = c.doc_id "
                "JOIN dbo.kb_base b ON b.id = d.base_id WHERE b.name LIKE N'KB权限矩阵%'"
            )
        )
        db.execute(
            text(
                "DELETE d FROM dbo.kb_doc d "
                "JOIN dbo.kb_base b ON b.id = d.base_id WHERE b.name LIKE N'KB权限矩阵%'"
            )
        )
        db.execute(text("DELETE FROM dbo.kb_base WHERE name LIKE N'KB权限矩阵%'"))
        db.execute(
            text(
                "DELETE FROM dbo.audit_log WHERE action LIKE N'kb.%' AND "
                "(detail_json LIKE N'%KB权限矩阵%' OR target LIKE 'kb_base:%')"
            )
        )
        db.commit()
    finally:
        db.close()


ROLE_KBREAD = "r_testkbread"
ROLE_OTHER = "r_testkbother"


@pytest.fixture(scope="module", autouse=True)
def _module_setup(client, admin_token):
    """模块级：角色/用户现场创建 + 基库（1 库 1 文档 1 chunk done）+ 收尾清理。"""
    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    _cleanup()
    _ensure_role_with_perms(ROLE_KBREAD, ["menu:app", "agent:chat", "kb:read"])
    _ensure_role_with_perms(ROLE_OTHER, ["menu:app", "agent:chat"])
    _ensure_user_with_role(ROLE_KBREAD, "test.kbreader")
    _ensure_user_with_role(ROLE_KBREAD, "test.kbgranted")
    state: Dict[str, Any] = {}

    resp = client.post(
        KB_URL + "/bases",
        json={"name": f"{PREFIX}库", "description": "052 矩阵"},
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    state["base"] = resp.json()["data"]

    resp = client.post(
        f"{KB_URL}/bases/{state['base']['id']}/docs",
        files={"file": ("矩阵文档.pdf", b"%PDF-1.4 fake", "application/pdf")},
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    state["doc_id"] = resp.json()["data"]["id"]
    execute(
        "INSERT INTO dbo.kb_chunk (base_id, doc_id, seq, content, token_count) "
        "VALUES (:bid, :did, 0, N'权限矩阵独有词XYZ检索命中体', 10)",
        bid=state["base"]["id"], did=state["doc_id"],
    )
    execute("UPDATE dbo.kb_doc SET parse_status = N'done', chunk_count = 1 WHERE id = :i",
            i=state["doc_id"])
    state["other_role_id"] = _ensure_role_with_perms(ROLE_OTHER, ["menu:app", "agent:chat"])
    yield state
    _cleanup()


@pytest.fixture(scope="module")
def reader_headers(client) -> dict:
    from app.core.database import SessionLocal as _S  # noqa: F401

    resp = client.post(
        "/api/v1/auth/login", json={"username": "test.kbreader", "password": "Test@1234"}
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['data']['access_token']}"}


class TestKbAccessMatrix:
    """顺序执行：默认可见 → 收紧 → 点状授权 → 撤销 → 读面不可写 → 软删。"""

    def test_1_default_all_visible(self, client, admin_headers, reader_headers, _module_setup):
        base_id = _module_setup["base"]["id"]
        resp = client.get(f"{KB_URL}/bases", headers=reader_headers)
        assert resp.status_code == 200
        assert any(i["id"] == base_id for i in resp.json()["data"]["items"])
        assert resp.json()["data"]["items"][0]["my_perm"] == "read"

        assert client.get(f"{KB_URL}/bases/{base_id}/docs", headers=reader_headers).status_code == 200
        assert client.get(
            f"{KB_URL}/docs/{_module_setup['doc_id']}/chunks", headers=reader_headers
        ).status_code == 200
        resp = client.get(f"{KB_URL}/bases/{base_id}/access", headers=reader_headers)
        assert resp.status_code == 200

        resp = client.post(
            f"{KB_URL}/search",
            json={"base_ids": [base_id], "query": "XYZ检索命中"},
            headers=reader_headers,
        )
        assert resp.status_code == 200, resp.text
        items = resp.json()["data"]["items"]
        assert len(items) == 1 and items[0]["doc_id"] == _module_setup["doc_id"]

    def test_2_tighten_roles_hides(self, client, admin_headers, reader_headers, _module_setup):
        base_id = _module_setup["base"]["id"]
        other_role_id = _module_setup["other_role_id"]
        resp = client.put(
            f"{KB_URL}/bases/{base_id}/access",
            json={"visibility": {"mode": "roles", "role_ids": [other_role_id]}},
            headers=admin_headers,
        )
        assert resp.status_code == 200, resp.text

        resp = client.get(f"{KB_URL}/bases", headers=reader_headers)
        assert resp.status_code == 200
        # 诊断（临时）：reader 视角 roles/perms 与可见集
        me = client.get("/api/v1/auth/me", headers=reader_headers)
        print("ME:", me.status_code, me.text[:300])
        print("ITEMS:", [(i["id"], i.get("my_perm")) for i in resp.json()["data"]["items"]])
        assert not any(i["id"] == base_id for i in resp.json()["data"]["items"])
        # 详情级一律 40401（不泄露存在性）
        for url in (
            f"{KB_URL}/bases/{base_id}/docs",
            f"{KB_URL}/docs/{_module_setup['doc_id']}/chunks",
            f"{KB_URL}/bases/{base_id}/access",
        ):
            resp = client.get(url, headers=reader_headers)
            assert resp.status_code == 404, url
            assert resp.json()["code"] == 40401
        resp = client.post(
            f"{KB_URL}/search",
            json={"base_ids": [base_id], "query": "XYZ检索命中"},
            headers=reader_headers,
        )
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401

    def test_3_grant_restores_and_revoke_hides(
        self, client, admin_headers, reader_headers, _module_setup
    ):
        base_id = _module_setup["base"]["id"]
        reader_id = scalar("SELECT id FROM dbo.sys_user WHERE username = N'test.kbreader'")
        resp = client.post(
            f"{KB_URL}/grants",
            json={"base_id": base_id, "subject_type": "user", "subject_id": reader_id,
                  "perm": "read"},
            headers=admin_headers,
        )
        assert resp.status_code == 200, resp.text
        grant = resp.json()["data"]
        assert grant["added"] is True
        # UQ 幂等
        resp = client.post(
            f"{KB_URL}/grants",
            json={"base_id": base_id, "subject_type": "user", "subject_id": reader_id,
                  "perm": "read"},
            headers=admin_headers,
        )
        assert resp.json()["data"]["added"] is False

        # 授权恢复：五读路径全通（默认可见范围仍收紧）
        assert client.get(f"{KB_URL}/bases", headers=reader_headers).status_code == 200
        assert client.get(
            f"{KB_URL}/bases/{base_id}/docs", headers=reader_headers
        ).status_code == 200
        assert client.get(
            f"{KB_URL}/docs/{_module_setup['doc_id']}/chunks", headers=reader_headers
        ).status_code == 200
        resp = client.post(
            f"{KB_URL}/search",
            json={"base_ids": [base_id], "query": "XYZ检索命中"},
            headers=reader_headers,
        )
        assert resp.status_code == 200 and len(resp.json()["data"]["items"]) == 1

        # access 读面含授权行
        resp = client.get(f"{KB_URL}/bases/{base_id}/access", headers=reader_headers)
        grants = resp.json()["data"]["grants"]
        assert any(g["id"] == grant["id"] for g in grants)

        # 撤销 → 再隐
        resp = client.delete(f"{KB_URL}/grants/{grant['id']}", headers=admin_headers)
        assert resp.status_code == 200
        resp = client.get(f"{KB_URL}/bases/{base_id}/docs", headers=reader_headers)
        assert resp.status_code == 404

    def test_4_reader_cannot_write(self, client, admin_headers, reader_headers, _module_setup):
        base_id = _module_setup["base"]["id"]
        calls = [
            ("POST", f"{KB_URL}/bases", {"name": "x"}),
            ("PUT", f"{KB_URL}/bases/{base_id}/access", {"visibility": None}),
            ("POST", f"{KB_URL}/bases/{base_id}/purge", None),
            ("POST", f"{KB_URL}/grants",
             {"base_id": base_id, "subject_type": "role", "subject_id": 1, "perm": "read"}),
            ("DELETE", f"{KB_URL}/grants/1", None),
        ]
        for method, url, payload in calls:
            resp = client.request(method, url, json=payload, headers=reader_headers)
            assert resp.status_code == 403, f"{method} {url}: {resp.text}"
            assert resp.json()["code"] == 40301

    def test_5_soft_deleted_base_invisible_to_all(
        self, client, admin_headers, reader_headers, _module_setup
    ):
        base_id = _module_setup["base"]["id"]
        resp = client.delete(f"{KB_URL}/bases/{base_id}", headers=admin_headers)
        assert resp.status_code == 200
        # reader：软删行不可达 40401
        resp = client.get(f"{KB_URL}/bases/{base_id}/docs", headers=reader_headers)
        assert resp.status_code == 404
        # admin：软删行同样 40401（_load_base 过滤 is_active=0）
        resp = client.get(f"{KB_URL}/bases/{base_id}/docs", headers=admin_headers)
        assert resp.status_code == 404
        # 列表剔除
        resp = client.get(f"{KB_URL}/bases", headers=admin_headers)
        assert not any(
            i["id"] == base_id for i in resp.json()["data"]["items"]
        )
        # purge 物理清
        resp = client.post(f"{KB_URL}/bases/{base_id}/purge", headers=admin_headers)
        assert resp.status_code == 200


class TestDocLevelAccess:
    """054 文档级 ACL：收紧 → docs/chunks/search/RAG 四处一致；grant scope=doc 恢复；
    空 roles=仅拥有者。"""

    def test_doc_tighten_grant_restore(
        self, client, admin_headers, reader_headers, _module_setup
    ):
        # 自建基库（TestKbAccessMatrix.test_5 会 purge 模块共享库）
        base = client.post(
            KB_URL + "/bases",
            json={"name": f"{PREFIX}文档级-{id(object()) % 100000}"},
            headers=admin_headers,
        ).json()["data"]
        base_id = base["id"]
        doc_id = client.post(
            f"{KB_URL}/bases/{base_id}/docs",
            files={"file": ("doclevel.pdf", b"%PDF-1.4", "application/pdf")},
            headers=admin_headers,
        ).json()["data"]["id"]
        execute(
            "INSERT INTO dbo.kb_chunk (base_id, doc_id, seq, content, token_count) "
            "VALUES (:bid, :did, 0, N'文档级权限独有词UVW检索体', 10)",
            bid=base_id, did=doc_id,
        )
        execute("UPDATE dbo.kb_doc SET parse_status = N'done', chunk_count = 1 WHERE id = :i",
                i=doc_id)
        # 默认继承库级（全员）→ 可见
        resp = client.get(f"{KB_URL}/docs/{doc_id}/chunks", headers=reader_headers)
        assert resp.status_code == 200
        # 收紧为空 roles=仅拥有者与授权
        resp = client.put(
            f"{KB_URL}/docs/{doc_id}/access",
            json={"visibility": {"mode": "roles", "role_ids": []}},
            headers=admin_headers,
        )
        assert resp.status_code == 200, resp.text
        # reader：chunks 40401（不泄露）、search 不命中
        resp = client.get(f"{KB_URL}/docs/{doc_id}/chunks", headers=reader_headers)
        assert resp.status_code == 404
        resp = client.post(
            f"{KB_URL}/search",
            json={"base_ids": [base_id], "query": "XYZ检索命中"},
            headers=reader_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["data"]["items"] == []
        # admin 仍可见（kb:manage 短路）
        assert client.get(
            f"{KB_URL}/docs/{doc_id}/chunks", headers=admin_headers
        ).status_code == 200
        # scope=doc 点状授权恢复 reader 可见
        reader_id = scalar("SELECT id FROM dbo.sys_user WHERE username = N'test.kbreader'")
        resp = client.post(
            f"{KB_URL}/grants",
            json={"base_id": base_id, "doc_id": doc_id, "subject_type": "user",
                  "subject_id": reader_id, "perm": "read"},
            headers=admin_headers,
        )
        assert resp.status_code == 200 and resp.json()["data"]["added"] is True
        assert client.get(
            f"{KB_URL}/docs/{doc_id}/chunks", headers=reader_headers
        ).status_code == 200
        # access 读面含 scope=doc 授权行
        resp = client.get(f"{KB_URL}/docs/{doc_id}/access", headers=reader_headers)
        assert resp.json()["data"]["grants"], "scope=doc 授权行应存在"
        # 恢复继承
        resp = client.put(
            f"{KB_URL}/docs/{doc_id}/access", json={"visibility": None},
            headers=admin_headers,
        )
        assert resp.status_code == 200
        assert client.get(
            f"{KB_URL}/docs/{doc_id}/chunks", headers=reader_headers
        ).status_code == 200


class TestP3Features:
    """P3：org 主体、expire_at 过期、回收站恢复/彻底删、越权审计。"""

    def test_org_grant_and_expiry(self, client, admin_headers, _module_setup):
        # 自建基库（模块共享库可能已被 test_5 purge）
        import uuid

        base = client.post(
            KB_URL + "/bases",
            json={"name": f"{PREFIX}org授权-{uuid.uuid4().hex[:8]}"},
            headers=admin_headers,
        ).json()["data"]
        base_id = base["id"]
        doc_id = client.post(
            f"{KB_URL}/bases/{base_id}/docs",
            files={"file": ("org.pdf", b"%PDF-1.4", "application/pdf")},
            headers=admin_headers,
        ).json()["data"]["id"]
        execute(
            "INSERT INTO dbo.kb_chunk (base_id, doc_id, seq, content, token_count) "
            "VALUES (:bid, :did, 0, N'org授权独有词OPQ检索体', 10)",
            bid=base_id, did=doc_id,
        )
        execute("UPDATE dbo.kb_doc SET parse_status = N'done', chunk_count = 1 WHERE id = :i",
                i=doc_id)
        # 造一个带 company_id 的用户（r_testkbread 角色，kb:read）
        org_id = scalar("SELECT MIN(id) FROM dbo.sys_dept")
        assert org_id is not None, "sys_dept 种子应存在（042）"
        execute(
            "INSERT INTO dbo.sys_user (tenant_id, username, name, pwd_hash, status, "
            "must_change_pwd, token_version, created_at, updated_at, web_search_enabled, "
            "chat_input_enabled, company_id) "
            "SELECT 1, N'test.kborg', N'测试组织用户', "
            "(SELECT pwd_hash FROM dbo.sys_user WHERE username = N'test.kbreader'), "
            "N'active', 0, 1, SYSUTCDATETIME(), SYSUTCDATETIME(), 0, 1, :org "
            "WHERE NOT EXISTS (SELECT 1 FROM dbo.sys_user WHERE username = N'test.kborg')",
            org=org_id,
        )
        uid = scalar("SELECT id FROM dbo.sys_user WHERE username = N'test.kborg'")
        rid = scalar("SELECT id FROM dbo.sys_role WHERE code = N'r_testkbread'")
        execute(
            "DELETE FROM dbo.sys_user_role WHERE user_id = :u", u=uid
        )
        execute(
            "INSERT INTO dbo.sys_user_role (user_id, role_id) VALUES (:u, :r)",
            u=uid, r=rid,
        )
        # 先收紧库可见性（org 用户不在角色名单内），使可见性只来自 org 授权
        other_role_id = scalar("SELECT id FROM dbo.sys_role WHERE code = N'r_testkbother'")
        resp = client.put(
            f"{KB_URL}/bases/{base_id}/access",
            json={"visibility": {"mode": "roles", "role_ids": [other_role_id]}},
            headers=admin_headers,
        )
        assert resp.status_code == 200
        # org 授权（company=org_id read）
        resp = client.post(
            f"{KB_URL}/grants",
            json={"base_id": base_id, "subject_type": "org", "subject_id": org_id,
                  "perm": "read"},
            headers=admin_headers,
        )
        assert resp.status_code == 200 and resp.json()["data"]["added"] is True, resp.text
        # org 用户可检索命中
        tok = client.post(
            "/api/v1/auth/login", json={"username": "test.kborg", "password": "Test@1234"}
        ).json()["data"]["access_token"]
        resp = client.post(
            f"{KB_URL}/search",
            json={"base_ids": [base_id], "query": "XYZ检索命中"},
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert resp.status_code == 200 and len(resp.json()["data"]["items"]) == 1

        # org 授权过期（expire_at=过去）→ 库整体不可见（can_base False →
        # 40401 不泄露存在性；读时失效即 P3 到期口径）
        execute(
            "UPDATE dbo.kb_grant SET expire_at = DATEADD(day, -1, SYSUTCDATETIME()) "
            "WHERE scope_type = N'base' AND scope_id = :b AND subject_type = N'org'",
            b=base_id,
        )
        resp = client.post(
            f"{KB_URL}/search",
            json={"base_ids": [base_id], "query": "XYZ检索命中"},
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401

    def test_recycle_restore_and_denial_audit(
        self, client, admin_headers, reader_headers, _module_setup
    ):
        # 自建基库（模块共享库可能已被 test_5 purge）
        import uuid

        base = client.post(
            KB_URL + "/bases",
            json={"name": f"{PREFIX}回收站-{uuid.uuid4().hex[:8]}"},
            headers=admin_headers,
        ).json()["data"]
        base_id = base["id"]
        resp = client.delete(f"{KB_URL}/bases/{base_id}", headers=admin_headers)
        assert resp.status_code == 200
        # 回收站可见（manage）
        resp = client.get(f"{KB_URL}/bases", params={"deleted": "1"}, headers=admin_headers)
        assert resp.status_code == 200
        assert any(i["id"] == base_id for i in resp.json()["data"]["items"])
        # 回收站对 reader 40301（manage 闸）
        resp = client.get(f"{KB_URL}/bases", params={"deleted": "1"}, headers=reader_headers)
        assert resp.status_code == 403
        # purge 前恢复：同名冲突路径 → 直接恢复成功
        resp = client.post(f"{KB_URL}/bases/{base_id}/restore", headers=admin_headers)
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["status"] in ("active", "disabled")
        # 恢复后 reader 重新可见
        resp = client.get(f"{KB_URL}/bases", headers=reader_headers)
        assert any(i["id"] == base_id for i in resp.json()["data"]["items"])
        # 再软删 + purge（清场，恢复路径已验）
        client.delete(f"{KB_URL}/bases/{base_id}", headers=admin_headers)
        resp = client.post(f"{KB_URL}/bases/{base_id}/purge", headers=admin_headers)
        assert resp.status_code == 200
        # 越权审计：reader 搜已 purge 库（行已物理删 → 40401 无审计——存在才记）；
        # 用收紧场景验证审计：重建库 → 收紧 roles → reader 搜 → kb.search_denied 落库
        base2 = client.post(
            KB_URL + "/bases", json={"name": f"{PREFIX}越权审计"},
            headers=admin_headers,
        ).json()["data"]
        other_role_id = scalar("SELECT id FROM dbo.sys_role WHERE code = N'r_testkbother'")
        client.put(
            f"{KB_URL}/bases/{base2['id']}/access",
            json={"visibility": {"mode": "roles", "role_ids": [other_role_id]}},
            headers=admin_headers,
        )
        client.post(
            f"{KB_URL}/search",
            json={"base_ids": [base2["id"]], "query": "XYZ检索命中"},
            headers=reader_headers,
        )
        cnt = scalar(
            "SELECT COUNT(*) FROM dbo.audit_log WHERE action = N'kb.search_denied' "
            "AND target = :t",
            t=f"kb_base:{base2['id']}",
        )
        assert cnt >= 1
        client.delete(f"{KB_URL}/bases/{base2['id']}", headers=admin_headers)
        client.post(f"{KB_URL}/bases/{base2['id']}/purge", headers=admin_headers)


class TestSearchDocLevelFilter:
    """L3 文档可见集在检索管线的候选阶段过滤（两路一致）。"""

    def test_doc_ids_allowed_filters_candidates(self, client, admin_headers):
        base = _create_base_local(client, admin_headers)
        doc_ids = []
        for name, marker in (("白名单.pdf", "白名单命中词AAA"), ("黑名单.pdf", "黑名单命中词BBB")):
            resp = client.post(
                f"{KB_URL}/bases/{base['id']}/docs",
                files={"file": (name, b"%PDF-1.4", "application/pdf")},
                headers=admin_headers,
            )
            doc_id = resp.json()["data"]["id"]
            doc_ids.append(doc_id)
            execute(
                "INSERT INTO dbo.kb_chunk (base_id, doc_id, seq, content, token_count) "
                f"VALUES (:bid, :did, 0, N'{marker}', 10)",
                bid=base["id"], did=doc_id,
            )
            execute("UPDATE dbo.kb_doc SET parse_status = N'done', chunk_count = 1 WHERE id = :i",
                    i=doc_id)

        from app.core.database import SessionLocal as SL

        db = SL()
        try:
            # 白名单仅 doc1：AAA 命中、BBB 不出现
            result = kb_search(db, [base["id"]], "命中词", 10, doc_ids_allowed=[doc_ids[0]])
            assert [i.doc_id for i in result.items] == [doc_ids[0]]
            # 空集 = 零候选
            result = kb_search(db, [base["id"]], "命中词", 10, doc_ids_allowed=[])
            assert result.items == []
            # None = 不限制（存量口径）：两篇都可命中
            result = kb_search(db, [base["id"]], "命中词", 10)
            assert {i.doc_id for i in result.items} == set(doc_ids)
        finally:
            db.close()
        client.delete(f"{KB_URL}/bases/{base['id']}", headers=admin_headers)


def _create_base_local(client, headers: dict) -> Dict[str, Any]:
    import uuid

    resp = client.post(
        KB_URL + "/bases",
        json={"name": f"{PREFIX}L3-{uuid.uuid4().hex[:8]}"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]
