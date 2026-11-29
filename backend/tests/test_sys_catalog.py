"""分类管理 + 用户企业应用分类授权测试（039）。

覆盖：
1. 分类 CRUD：创建（业务/AI大脑组）、重名 40901、部分更新、列表含 entry_count、
   启停、删除（空分类可删；有条目 40902 服务端阻断）
2. xlsx 导入：内存 openpyxl 构造工作簿 multipart 上传，按名称 upsert（新建+更新），
   未知/坏文件 40001
3. 用户分类授权：PUT/GET 全量覆盖、未知 code 40001、用户不存在 40401、空列表=清空
4. 目录过滤：授权用户 app-catalog 仅见名单内分类；清空授权恢复全量；
   admin（catalog:manage）豁免恒全量
5. 权限闸：demo（无 catalog:manage）调 /sys/categories → 40301；sys 菜单按点过滤

测试自清理：创建的分类（名称前缀「测试分类」）与授权行、审计行用例后删除，
不污染种子铁律（check_seed.py 可随时复核）；test.* 用户由 conftest cleanup_test_data 清理。
"""
from __future__ import annotations

import io
from typing import Any, Dict, List

import pytest
from openpyxl import Workbook
from sqlalchemy import text

from app.core.database import SessionLocal

PREFIX = "测试分类"


def _cleanup() -> None:
    """删除本测试创建的分类 + 关联授权行 + 审计行（按名称前缀钉值，禁宽口径）。"""
    db = SessionLocal()
    try:
        db.execute(
            text(
                "DELETE FROM dbo.app_user_category WHERE category_code IN "
                "(SELECT code FROM dbo.app_category WHERE name LIKE N'测试分类%')"
            )
        )
        db.execute(text("DELETE FROM dbo.app_category WHERE name LIKE N'测试分类%'"))
        db.execute(
            text(
                "DELETE FROM dbo.audit_log WHERE action IN "
                "(N'category.create', N'category.update', N'category.delete', "
                "N'category.import', N'user.category_grants')"
            )
        )
        db.commit()
    finally:
        db.close()


@pytest.fixture(autouse=True)
def _cleanup_categories():
    _cleanup()
    yield
    _cleanup()


def _admin(client, headers: Dict[str, str]) -> Dict[str, Any]:
    resp = client.get("/api/v1/sys/categories", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["code"] == 0
    return body["data"]


def _create(client, headers: Dict[str, str], name: str, group: str | None = None, sort: int = 99) -> Dict[str, Any]:
    resp = client.post(
        "/api/v1/sys/categories",
        headers=headers,
        json={"name": name, "group_code": group, "sort": sort},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["code"] == 0
    return resp.json()["data"]


def _create_user(client, headers: Dict[str, str], username: str, role_ids: List[int]) -> int:
    resp = client.post(
        "/api/v1/users",
        headers=headers,
        json={"username": username, "name": username, "password": "Init@123", "role_ids": role_ids},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]["id"]


def _get_catalog(client, headers: Dict[str, str]) -> List[Dict[str, Any]]:
    resp = client.get("/api/v1/app-catalog", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]["app_panel"]["categories"]


class TestCategoryCrud:
    def test_create_update_list_delete(self, client, admin_headers):
        # 创建：业务组 + AI大脑组
        a = _create(client, admin_headers, f"{PREFIX}A", None, 50)
        assert a["code"].startswith("cat_")
        b = _create(client, admin_headers, f"{PREFIX}B", "ai-brain", 51)
        assert b["id"] != a["id"]

        # 重名 40901
        dup = client.post(
            "/api/v1/sys/categories", headers=admin_headers, json={"name": f"{PREFIX}A", "sort": 1}
        )
        assert dup.status_code == 409
        assert dup.json()["code"] == 40901

        # 部分更新：改名 + 换组 + 排序
        upd = client.put(
            f"/api/v1/sys/categories/{a['id']}",
            headers=admin_headers,
            json={"name": f"{PREFIX}A2", "group_code": "ai-brain", "sort": 52},
        )
        assert upd.status_code == 200, upd.text
        row = upd.json()["data"]
        assert row["name"] == f"{PREFIX}A2"
        assert row["group_code"] == "ai-brain"
        assert row["sort"] == 52

        # 列表含 entry_count 且 AI大脑组在前
        items = _admin(client, admin_headers)["items"]
        codes = {i["code"] for i in items}
        assert a["code"] in codes and b["code"] in codes
        # AI大脑组整体排在业务组之前（组序优先，组内再按 sort/id）
        first_biz_idx = next(i for i, x in enumerate(items) if x["group_code"] is None)
        first_ai_idx = next(i for i, x in enumerate(items) if x["group_code"] == "ai-brain")
        assert first_ai_idx < first_biz_idx
        for i in items:
            assert isinstance(i["entry_count"], int)

        # 启停
        dis = client.put(
            f"/api/v1/sys/categories/{b['id']}", headers=admin_headers, json={"enabled": False}
        )
        assert dis.status_code == 200
        assert dis.json()["data"]["enabled"] is False

        # 删除空分类成功
        dele = client.delete(f"/api/v1/sys/categories/{a['id']}", headers=admin_headers)
        assert dele.status_code == 200, dele.text
        assert dele.json()["data"]["deleted"] is True

    def test_delete_blocked_with_entries(self, client, admin_headers):
        # 种子分类 general 必有条目（通用智能体），删除须 40902 服务端阻断
        items = _admin(client, admin_headers)["items"]
        general = next(i for i in items if i["code"] == "general")
        assert general["entry_count"] >= 1
        resp = client.delete(f"/api/v1/sys/categories/{general['id']}", headers=admin_headers)
        assert resp.status_code == 409
        assert resp.json()["code"] == 40902
        # 分类仍在（未被误删）
        items2 = _admin(client, admin_headers)["items"]
        assert any(i["code"] == "general" for i in items2)

    def test_not_found_40401(self, client, admin_headers):
        resp = client.put(
            "/api/v1/sys/categories/999999", headers=admin_headers, json={"name": f"{PREFIX}X"}
        )
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401

    def test_demo_forbidden_40301(self, client, demo_headers):
        resp = client.get("/api/v1/sys/categories", headers=demo_headers)
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301


class TestCategoryImport:
    def _xlsx_bytes(self, rows: List[List[Any]]) -> bytes:
        wb = Workbook()
        ws = wb.active
        ws.append(["分组", "分类名称", "排序"])
        for r in rows:
            ws.append(r)
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    def test_import_upsert(self, client, admin_headers):
        # 先建一个，导入命中更新分支；另一行新建
        existing = _create(client, admin_headers, f"{PREFIX}导入已存在", None, 60)
        data = self._xlsx_bytes(
            [
                ["业务分类", f"{PREFIX}导入已存在", 61],
                ["AI大脑", f"{PREFIX}导入新建", 62],
            ]
        )
        resp = client.post(
            "/api/v1/sys/categories/import",
            headers=admin_headers,
            files={"file": ("cats.xlsx", data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        assert resp.status_code == 200, resp.text
        out = resp.json()["data"]
        assert out["created"] == 1
        assert out["updated"] == 1

        items = _admin(client, admin_headers)["items"]
        upd = next(i for i in items if i["id"] == existing["id"])
        assert upd["sort"] == 61
        new = next(i for i in items if i["name"] == f"{PREFIX}导入新建")
        assert new["group_code"] == "ai-brain"
        assert new["code"].startswith("cat_")

    def test_import_bad_file_40001(self, client, admin_headers):
        resp = client.post(
            "/api/v1/sys/categories/import",
            headers=admin_headers,
            files={"file": ("bad.xlsx", b"not-an-xlsx", "application/octet-stream")},
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_import_template_download(self, client, admin_headers):
        resp = client.get("/api/v1/sys/categories/import-template", headers=admin_headers)
        assert resp.status_code == 200
        assert "spreadsheetml" in resp.headers["content-type"]
        wb = load_workbook_safe(resp.content)
        ws = wb.active
        assert [c.value for c in next(ws.iter_rows(max_row=1))] == ["分组", "分类名称", "排序"]


def load_workbook_safe(data: bytes):
    from openpyxl import load_workbook

    return load_workbook(io.BytesIO(data), read_only=True, data_only=True)


class TestUserCategoryGrants:
    def test_grants_roundtrip(self, client, admin_headers):
        a = _create(client, admin_headers, f"{PREFIX}授权A", None, 70)
        b = _create(client, admin_headers, f"{PREFIX}授权B", "ai-brain", 71)
        uid = _create_user(client, admin_headers, "test.catgrant", [])

        # 初始为空（无授权行=全可见）
        g0 = client.get(f"/api/v1/users/{uid}/category-grants", headers=admin_headers)
        assert g0.status_code == 200
        assert g0.json()["data"]["items"] == []

        # 全量覆盖
        put = client.put(
            f"/api/v1/users/{uid}/category-grants",
            headers=admin_headers,
            json={"category_codes": [a["code"], b["code"]]},
        )
        assert put.status_code == 200, put.text
        assert put.json()["data"]["items"] == [a["code"], b["code"]]
        # GET 回读
        g1 = client.get(f"/api/v1/users/{uid}/category-grants", headers=admin_headers)
        assert g1.json()["data"]["items"] == [a["code"], b["code"]]

        # 未知 code 40001
        bad = client.put(
            f"/api/v1/users/{uid}/category-grants",
            headers=admin_headers,
            json={"category_codes": ["cat_nosuch"]},
        )
        assert bad.status_code == 400
        assert bad.json()["code"] == 40001

        # 用户不存在 40401
        nf = client.get("/api/v1/users/999999/category-grants", headers=admin_headers)
        assert nf.status_code == 404
        assert nf.json()["code"] == 40401

        # 空列表=清空（回到全可见语义）
        clr = client.put(
            f"/api/v1/users/{uid}/category-grants", headers=admin_headers, json={"category_codes": []}
        )
        assert clr.status_code == 200
        assert clr.json()["data"]["items"] == []

    def test_catalog_grant_filtering(self, client, admin_headers):
        a = _create(client, admin_headers, f"{PREFIX}过滤A", None, 72)
        b = _create(client, admin_headers, f"{PREFIX}过滤B", "ai-brain", 73)
        uid = _create_user(client, admin_headers, "test.catfilter", [])

        user_token = self._login(client, "test.catfilter", "Init@123")
        user_headers = {"Authorization": f"Bearer {user_token}"}

        cats = _get_catalog(client, user_headers)
        codes = {c["code"] for c in cats}
        assert a["code"] in codes and b["code"] in codes

        # 授权仅 A → 目录只见 A（allow-list）
        put = client.put(
            f"/api/v1/users/{uid}/category-grants",
            headers=admin_headers,
            json={"category_codes": [a["code"]]},
        )
        assert put.status_code == 200
        cats2 = _get_catalog(client, user_headers)
        assert [c["code"] for c in cats2] == [a["code"]]

        # 清空授权 → 恢复全可见
        client.put(
            f"/api/v1/users/{uid}/category-grants", headers=admin_headers, json={"category_codes": []}
        )
        cats3 = _get_catalog(client, user_headers)
        assert a["code"] in {c["code"] for c in cats3}

        # admin（catalog:manage）豁免：授权名单不影响其目录全量
        client.put(
            f"/api/v1/users/{uid}/category-grants",
            headers=admin_headers,
            json={"category_codes": [a["code"]]},
        )
        admin_cats = _get_catalog(client, admin_headers)
        assert len(admin_cats) >= 20

    @staticmethod
    def _login(client, username: str, password: str) -> str:
        resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
        assert resp.status_code == 200, resp.text
        return resp.json()["data"]["access_token"]


class TestSysMenuSeed:
    def test_sys_catalog_menu_visible_to_admin_only(self, client, admin_headers, demo_headers):
        admin_data = client.get("/api/v1/app-catalog", headers=admin_headers).json()["data"]
        sys_codes = {m["code"] for m in admin_data["sys_panel"]["menus"]}
        assert "sys-catalog" in sys_codes
        demo_data = client.get("/api/v1/app-catalog", headers=demo_headers).json()["data"]
        assert "sys-catalog" not in {m["code"] for m in demo_data["sys_panel"]["menus"]}
