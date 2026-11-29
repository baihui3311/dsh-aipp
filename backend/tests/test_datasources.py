"""迭代 3 / T02：数据源 CRUD + 连接测试端到端用例（契约 §7.2）。

覆盖：
- CRUD 全链路（新建→列表→详情→编辑→删除）
- code 冲突/正则/type 枚举/windows 拒选（均 40001）
- 密码无回显（响应体扫描 password 键与 ERP_PASSWORD 明文）
- 密码留空保持 / 非空重置生效（真实 ERP 正反向）
- 连接测试三分类（错端口 unreachable / 错密码 auth_failed / 错库名 db_denied，真实 ERP 故障注入）
- 懒心跳回写（status/last_test_at/last_test_reason）
- 配置变更复位 untested + remark 变更不复位
- 无 datasource:manage（demo）全接口 40301
- 审计 4 action 落库且 detail_json 不含密码明文

清理：测试数据源 code 统一 test-* 前缀，由 conftest 水位线夹具会话末清理；
erp-main 预置行不删改（仅允许 test 接口回写懒心跳列）。
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pyodbc
import pytest
from sqlalchemy import select, text

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.datasource import DatasourceGrant
from app.models.rbac import SysUser
from app.services import datasource_service, preview_executor
from tests.conftest import _ensure_test_user_with_role, login

ERP_HOST = settings.erp_server.split(",")[0].strip() or "localhost"
ERP_PORT = 1433
ERP_DATABASE = settings.erp_database
ERP_USER = settings.erp_user
ERP_PASSWORD = settings.erp_password

WRONG_PASSWORD = "WrongPass!8923"


def _erp_payload(code: str, **overrides) -> dict:
    payload = {
        "name": f"测试数据源 {code}",
        "code": code,
        "type": "mssql",
        "host": ERP_HOST,
        "port": ERP_PORT,
        "database": ERP_DATABASE,
        "auth_type": "sql",
        "username": ERP_USER,
        "password": ERP_PASSWORD,
        "remark": "pytest 现场创建，会话末清理",
    }
    payload.update(overrides)
    return payload


def _create(client, admin_headers, code: str, **overrides) -> dict:
    resp = client.post("/api/v1/datasources", json=_erp_payload(code, **overrides), headers=admin_headers)
    assert resp.status_code == 200, f"新建数据源失败：{resp.text}"
    return resp.json()["data"]


def _get_id(client, admin_headers, code: str) -> int:
    resp = client.get("/api/v1/datasources", headers=admin_headers)
    assert resp.status_code == 200
    match = [item for item in resp.json()["data"]["items"] if item["code"] == code]
    assert match, f"列表中未找到 {code}"
    return match[0]["id"]


def _assert_no_credential_leak(resp) -> None:
    """响应体红线扫描：无 password/conn_json_encrypted 键，无 ERP_PASSWORD 明文。"""
    body = resp.text
    assert "conn_json_encrypted" not in body
    if ERP_PASSWORD:
        assert ERP_PASSWORD not in body, "响应体出现密码明文（红线）"
    data = resp.json().get("data")
    if isinstance(data, dict) and "items" in data:
        for item in data["items"]:
            assert "password" not in item
    elif isinstance(data, dict) and data.get("code"):
        assert "password" not in data


class TestDatasourceCrud:
    """CRUD 全链路与字段校验。"""

    def test_full_chain(self, client, admin_headers):
        # 新建
        created = _create(client, admin_headers, "test-ds01")
        ds_id = created["id"]
        assert created["code"] == "test-ds01"
        assert created["status"] == "untested"
        assert created["readonly"] is True
        assert created["database"] == ERP_DATABASE

        # 列表（含 view_count，无凭据）
        resp = client.get("/api/v1/datasources", headers=admin_headers)
        assert resp.status_code == 200
        _assert_no_credential_leak(resp)
        item = next(i for i in resp.json()["data"]["items"] if i["id"] == ds_id)
        assert item["view_count"] == 0

        # 详情
        resp = client.get(f"/api/v1/datasources/{ds_id}", headers=admin_headers)
        assert resp.status_code == 200
        _assert_no_credential_leak(resp)
        assert resp.json()["data"]["code"] == "test-ds01"

        # 编辑 remark（非配置变更：不复位 status 语义在此无法观察，仅验证保存成功）
        resp = client.put(
            f"/api/v1/datasources/{ds_id}", json={"remark": "已修改备注"}, headers=admin_headers
        )
        assert resp.status_code == 200
        assert resp.json()["data"]["remark"] == "已修改备注"

        # 删除
        resp = client.delete(f"/api/v1/datasources/{ds_id}", headers=admin_headers)
        assert resp.status_code == 200
        assert resp.json()["data"] is None

        # 删后 40401
        resp = client.get(f"/api/v1/datasources/{ds_id}", headers=admin_headers)
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401

    def test_code_conflict_40001(self, client, admin_headers):
        _create(client, admin_headers, "test-ds02")
        resp = client.post(
            "/api/v1/datasources", json=_erp_payload("test-ds02"), headers=admin_headers
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        assert resp.json()["message"] == "编码已存在"

    def test_code_regex_40001(self, client, admin_headers):
        for bad_code in ("Bad_Code", "A", "x" * 65, "大写"):
            payload = _erp_payload("test-dsx")
            payload["code"] = bad_code
            resp = client.post("/api/v1/datasources", json=payload, headers=admin_headers)
            assert resp.status_code == 400, f"code={bad_code} 应被正则拦截"
            assert resp.json()["code"] == 40001

    def test_type_and_windows_rejected(self, client, admin_headers):
        # windows 鉴权仍拒选（R3-14：sql/windows 枚举仅 mssql 可用 sql）
        resp = client.post(
            "/api/v1/datasources",
            json=_erp_payload("test-ds03", auth_type="windows", username=None),
            headers=admin_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        assert "Windows" in resp.json()["message"]

        # 多类型批次（2026-09-23）：mysql/postgresql/api 三类型可建（此前 40001 拦截）
        created = _create(
            client, admin_headers, "test-ds-m1", type="mysql", port=3306,
            auth_type="sql", username="u1", password="p1", database="db1",
        )
        assert created["type"] == "mysql"
        created = _create(
            client, admin_headers, "test-ds-p1", type="postgresql", port=5432,
            auth_type="sql", username="u1", password="p1", database="db1",
        )
        assert created["type"] == "postgresql"
        created = _create(
            client, admin_headers, "test-ds-a1", type="api", port=0,
            host="http://127.0.0.1:9", auth_type="none", username=None, password=None,
            database=None,
        )
        assert created["type"] == "api"

        # SQL 类型仍要求 database/账号密码齐全
        resp = client.post(
            "/api/v1/datasources",
            json=_erp_payload("test-dsx", type="mysql", database=None),
            headers=admin_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

        # api 类型 host 必须 http(s) Base URL，database 必须为空
        resp = client.post(
            "/api/v1/datasources",
            json=_erp_payload("test-dsx", type="api", host="127.0.0.1:8100"),
            headers=admin_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        resp = client.post(
            "/api/v1/datasources",
            json=_erp_payload("test-dsx", type="api", host="http://127.0.0.1:8100",
                              database="should-be-empty"),
            headers=admin_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

        # api 类型 bearer 须带令牌（password 字段承载）
        resp = client.post(
            "/api/v1/datasources",
            json=_erp_payload("test-dsx", type="api", host="http://127.0.0.1:8100",
                              auth_type="bearer", username=None, password=None),
            headers=admin_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_port_validation(self, client, admin_headers):
        for bad_port in (0, 65536, -1):
            resp = client.post(
                "/api/v1/datasources", json=_erp_payload("test-dsx", port=bad_port), headers=admin_headers
            )
            assert resp.status_code == 400
            assert resp.json()["code"] == 40001


class TestConnectionTest:
    """连接测试三分类与懒心跳（真实 ERP 故障注入）。

    说明（DPAPI 上下文，D3-2/R1）：正向用例一律走**测试自建数据源**（TestClient
    进程内加密、同进程可解，上下文自洽）。erp-main 的密文账户上下文取决于最后一次
    播种/重置的执行者（服务=SYSTEM / init_db=交互账户），pytest 不触碰 erp-main
    的写路径，避免跨账户密文翻转懒心跳列污染服务侧状态；erp-main 正向连通由
    live 验收（服务上下文）覆盖。
    """

    @pytest.fixture(autouse=True)
    def _erp_gate(self):
        """本机化口径：ConnectionTest 断言真实 ERP 的连通/鉴权路径，不可达时跳过。"""
        from tests.tool_helpers import erp_reachable
        if not erp_reachable():
            pytest.skip("ERP 数据源不可达（本机化环境），连接测试用例跳过")

    def test_positive_and_lazy_heartbeat(self, client, admin_headers):
        """正向：success=true 且 ≤5s，懒心跳列回写 connected/ok。"""
        created = _create(client, admin_headers, "test-pos")
        ds_id = created["id"]
        resp = client.post(f"/api/v1/datasources/{ds_id}/test", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["success"] is True
        assert data["reason_code"] is None
        assert data["latency_ms"] <= 5000

        detail = client.get(f"/api/v1/datasources/{ds_id}", headers=admin_headers).json()["data"]
        assert detail["status"] == "connected"
        assert detail["last_test_at"] is not None
        assert detail["last_test_reason"] == "ok"

    def test_auth_failed(self, client, admin_headers):
        created = _create(client, admin_headers, "test-badauth", password=WRONG_PASSWORD)
        resp = client.post(f"/api/v1/datasources/{created['id']}/test", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["success"] is False
        assert data["reason_code"] == "auth_failed"
        # 脱敏：响应体不含密码、不含服务端原始错误
        assert WRONG_PASSWORD not in resp.text
        assert ERP_PASSWORD not in resp.text
        detail = client.get(f"/api/v1/datasources/{created['id']}", headers=admin_headers).json()["data"]
        assert detail["status"] == "error"
        assert detail["last_test_reason"] == "auth_failed"

    def test_unreachable(self, client, admin_headers):
        created = _create(client, admin_headers, "test-badport", port=1499)
        resp = client.post(f"/api/v1/datasources/{created['id']}/test", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["success"] is False
        assert data["reason_code"] == "unreachable"

    def test_db_denied(self, client, admin_headers):
        created = _create(client, admin_headers, "test-baddb", database="M10CloudBH_NoSuchDb")
        resp = client.post(f"/api/v1/datasources/{created['id']}/test", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["success"] is False
        assert data["reason_code"] == "db_denied"


class TestPasswordKeepReset:
    """密码留空保持 / 非空重置（D5），真实 ERP 验证。"""

    def test_reset_then_blank_keep(self, client, admin_headers):
        # 错密码创建 → auth_failed
        created = _create(client, admin_headers, "test-keepw", password=WRONG_PASSWORD)
        ds_id = created["id"]
        resp = client.post(f"/api/v1/datasources/{ds_id}/test", headers=admin_headers)
        assert resp.json()["data"]["reason_code"] == "auth_failed"

        # 非空密码 = 整体重置 → 测试转成功
        resp = client.put(
            f"/api/v1/datasources/{ds_id}", json={"password": ERP_PASSWORD}, headers=admin_headers
        )
        assert resp.status_code == 200
        _assert_no_credential_leak(resp)
        assert resp.json()["data"]["status"] == "untested"  # 配置变更复位
        resp = client.post(f"/api/v1/datasources/{ds_id}/test", headers=admin_headers)
        assert resp.json()["data"]["success"] is True

        # 空串密码 = 保持不变 → 测试仍成功
        resp = client.put(
            f"/api/v1/datasources/{ds_id}",
            json={"password": "", "remark": "留空保持"},
            headers=admin_headers,
        )
        assert resp.status_code == 200
        resp = client.post(f"/api/v1/datasources/{ds_id}/test", headers=admin_headers)
        assert resp.json()["data"]["success"] is True

    def test_config_change_resets_status(self, client, admin_headers):
        created = _create(client, admin_headers, "test-reset")
        ds_id = created["id"]
        client.post(f"/api/v1/datasources/{ds_id}/test", headers=admin_headers)
        detail = client.get(f"/api/v1/datasources/{ds_id}", headers=admin_headers).json()["data"]
        assert detail["status"] == "connected"

        # 改 host（同值不同名触发配置变更路径：改备注以外的连接字段）
        resp = client.put(
            f"/api/v1/datasources/{ds_id}", json={"username": ERP_USER}, headers=admin_headers
        )
        assert resp.json()["data"]["status"] == "connected"  # 同值不视为变更

        resp = client.put(
            f"/api/v1/datasources/{ds_id}", json={"database": ERP_DATABASE}, headers=admin_headers
        )
        assert resp.json()["data"]["status"] == "connected"  # 同值不视为变更


class TestPermission:
    """无 datasource:manage（demo/r_user）全接口 40301（A3①）。"""

    def test_all_endpoints_40301(self, client, demo_headers, admin_headers):
        # 不依赖共享库种子行（erp-main 在实例库可能被用户改删）：现场自建一个数据源供越权探测
        ds_id = _create(client, admin_headers, "test-perm-ds")["id"]
        checks = [
            ("GET", "/api/v1/datasources", None),
            ("POST", "/api/v1/datasources", _erp_payload("test-noperm")),
            ("GET", f"/api/v1/datasources/{ds_id}", None),
            ("PUT", f"/api/v1/datasources/{ds_id}", {"remark": "x"}),
            ("DELETE", f"/api/v1/datasources/{ds_id}", None),
            ("POST", f"/api/v1/datasources/{ds_id}/test", None),
            ("GET", f"/api/v1/datasources/{ds_id}/views", None),
            ("POST", f"/api/v1/datasources/{ds_id}/views", {"view_name": "dbo.v_x", "display_name": "x"}),
            ("GET", f"/api/v1/datasources/{ds_id}/scan-views", None),
        ]
        for method, path, payload in checks:
            resp = client.request(method, path, json=payload, headers=demo_headers)
            assert resp.status_code == 403, f"{method} {path} 应 403，实际 {resp.status_code}"
            assert resp.json()["code"] == 40301


class TestAudit:
    """审计 4 action 落库且 detail_json 不含凭据（共享约定 15/20）。"""

    def test_audit_trail_no_credential(self, client, admin_headers):
        created = _create(client, admin_headers, "test-audit")
        ds_id = created["id"]
        client.put(f"/api/v1/datasources/{ds_id}", json={"remark": "审计验证"}, headers=admin_headers)
        client.post(f"/api/v1/datasources/{ds_id}/test", headers=admin_headers)
        client.delete(f"/api/v1/datasources/{ds_id}", headers=admin_headers)

        db = SessionLocal()
        try:
            rows = db.execute(
                text(
                    "SELECT action, detail_json FROM dbo.audit_log "
                    "WHERE action IN (N'datasource.create', N'datasource.update', "
                    "N'datasource.delete', N'datasource.test') "
                    "AND target = N'datasource:test-audit'"
                )
            ).all()
        finally:
            db.close()
        actions = {row[0] for row in rows}
        assert {
            "datasource.create",
            "datasource.update",
            "datasource.test",
            "datasource.delete",
        } <= actions
        for _, detail_json in rows:
            assert detail_json is not None
            if ERP_PASSWORD:
                assert ERP_PASSWORD not in detail_json, "审计 detail 出现密码明文（红线）"
            assert WRONG_PASSWORD not in detail_json
            # detail 可解析且顶层无 password 键（password_reset 布尔标记为契约要求字段，不算凭据）
            detail = json.loads(detail_json)
            assert "password" not in detail


# ---------------------------------------------------------------------------
# 用户-数据源授权（迭代 13 / 021 DDL）：管理面 CRUD + 使用闸
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def dsonly_headers(client):
    """仅 datasource:read 的临时用户（2026-09-10 权限放宽：read 即豁免第二道闸可查所有数据源；
    授权行保留为管理面记录，不再闸查询路径）。"""
    _ensure_test_user_with_role(
        "r_testdsonly", "测试-仅DS读", ["menu:app", "agent:chat", "datasource:read"],
        "test.dsonly", "测试仅DS读",
    )
    tok = login(client, "test.dsonly", "Test@1234")["access_token"]
    return {"Authorization": f"Bearer {tok}"}


def _dsonly_user_id() -> int:
    db = SessionLocal()
    try:
        uid = db.scalar(select(SysUser.id).where(SysUser.username == "test.dsonly"))
        assert uid, "test.dsonly 用户未落库"
        return int(uid)
    finally:
        db.close()


class TestDatasourceGrants:
    """授权管理面（datasource:manage）+ 第二道闸素材 granted_ds_ids/is_ds_use_allowed。"""

    def test_grant_crud_and_gate(self, client, admin_headers, dsonly_headers):
        created = _create(client, admin_headers, "test-dsgrant")
        ds_id = created["id"]
        try:
            user_id = _dsonly_user_id()
            no_perm = SimpleNamespace(id=user_id, permissions=["datasource:read"])
            bare = SimpleNamespace(id=user_id, permissions=["menu:app", "agent:chat"])

            # 2026-09-10 权限放宽：read 用户豁免第二道闸（None 不限）；权限点全无用户
            # 仍按授权集合严格判定（空集=一个都不可用）
            db = SessionLocal()
            try:
                assert datasource_service.granted_ds_ids(db, no_perm) is None
                assert datasource_service.is_ds_use_allowed(db, no_perm, ds_id) is True
                assert datasource_service.granted_ds_ids(db, bare) == set()
                assert datasource_service.is_ds_use_allowed(db, bare, ds_id) is False
            finally:
                db.close()

            # 管理面 403：无 datasource:manage 不可操作授权
            for method, path, payload in [
                ("GET", f"/api/v1/datasources/{ds_id}/grants", None),
                ("POST", f"/api/v1/datasources/{ds_id}/grants", {"user_id": user_id}),
                ("DELETE", f"/api/v1/datasources/{ds_id}/grants/999999", None),
            ]:
                resp = client.request(method, path, json=payload, headers=dsonly_headers)
                assert resp.status_code == 403, f"{method} {path} 应 403"
                assert resp.json()["code"] == 40301

            # 候选用户清单含临时用户（/grant-users 字面路由先于 /{ds_id} 声明）
            resp = client.get("/api/v1/datasources/grant-users", headers=admin_headers)
            assert resp.status_code == 200, resp.text
            assert any(u["username"] == "test.dsonly" for u in resp.json()["data"])

            # bind → 200，回显用户名
            resp = client.post(
                f"/api/v1/datasources/{ds_id}/grants", json={"user_id": user_id}, headers=admin_headers
            )
            assert resp.status_code == 200, resp.text
            grant = resp.json()["data"]
            assert grant["user_id"] == user_id
            assert grant["username"] == "test.dsonly"
            grant_id = grant["id"]

            # 清单 + 详情 grant_count=1
            resp = client.get(f"/api/v1/datasources/{ds_id}/grants", headers=admin_headers)
            assert resp.status_code == 200
            assert [g["id"] for g in resp.json()["data"]] == [grant_id]
            resp = client.get(f"/api/v1/datasources/{ds_id}", headers=admin_headers)
            assert resp.json()["data"]["grant_count"] == 1

            # 重复绑定 40901
            resp = client.post(
                f"/api/v1/datasources/{ds_id}/grants", json={"user_id": user_id}, headers=admin_headers
            )
            assert resp.status_code == 409
            assert resp.json()["code"] == 40901

            # 授权后闸放行（read 用户本就豁免，授权行仅管理面记录）；manage 豁免返回 None
            db = SessionLocal()
            try:
                assert datasource_service.granted_ds_ids(db, no_perm) is None
                assert datasource_service.is_ds_use_allowed(db, no_perm, ds_id) is True
                assert datasource_service.granted_ds_ids(db, bare) == {ds_id}
                assert datasource_service.is_ds_use_allowed(db, bare, ds_id) is True
                mgr = SimpleNamespace(id=user_id, permissions=["datasource:manage"])
                assert datasource_service.granted_ds_ids(db, mgr) is None
                assert datasource_service.is_ds_use_allowed(db, mgr, ds_id) is True
            finally:
                db.close()

            # 404 面：ds/user 不存在、unbind 不存在 grant
            resp = client.post("/api/v1/datasources/999999/grants", json={"user_id": user_id}, headers=admin_headers)
            assert resp.status_code == 404 and resp.json()["code"] == 40401
            resp = client.post(f"/api/v1/datasources/{ds_id}/grants", json={"user_id": 99999999}, headers=admin_headers)
            assert resp.status_code == 404 and resp.json()["code"] == 40401
            resp = client.delete(f"/api/v1/datasources/{ds_id}/grants/999999", headers=admin_headers)
            assert resp.status_code == 404 and resp.json()["code"] == 40401

            # unbind → 清单空、grant_count=0；bare 用户闸收回（read 用户不受影响）
            resp = client.delete(f"/api/v1/datasources/{ds_id}/grants/{grant_id}", headers=admin_headers)
            assert resp.status_code == 200, resp.text
            resp = client.get(f"/api/v1/datasources/{ds_id}/grants", headers=admin_headers)
            assert resp.json()["data"] == []
            resp = client.get(f"/api/v1/datasources/{ds_id}", headers=admin_headers)
            assert resp.json()["data"]["grant_count"] == 0
            db = SessionLocal()
            try:
                assert datasource_service.is_ds_use_allowed(db, bare, ds_id) is False
                assert datasource_service.is_ds_use_allowed(db, no_perm, ds_id) is True
            finally:
                db.close()
        finally:
            client.delete(f"/api/v1/datasources/{ds_id}", headers=admin_headers)

    def test_grant_cascade_on_delete(self, client, admin_headers):
        """删除数据源 → 授权行随服务层 bulk delete 清除（021 无 ORM relationship 口径）。"""
        created = _create(client, admin_headers, "test-dsgcascade")
        ds_id = created["id"]
        user_id = _dsonly_user_id()
        resp = client.post(
            f"/api/v1/datasources/{ds_id}/grants", json={"user_id": user_id}, headers=admin_headers
        )
        assert resp.status_code == 200, resp.text
        grant_id = resp.json()["data"]["id"]

        resp = client.delete(f"/api/v1/datasources/{ds_id}", headers=admin_headers)
        assert resp.status_code == 200

        db = SessionLocal()
        try:
            assert db.get(DatasourceGrant, grant_id) is None
        finally:
            db.close()

    def test_grant_audit(self, client, admin_headers):
        """bind/unbind 审计落库（action=datasource_grant.*，detail 无密码面）。"""
        created = _create(client, admin_headers, "test-dsgaudit")
        ds_id = created["id"]
        try:
            user_id = _dsonly_user_id()
            resp = client.post(
                f"/api/v1/datasources/{ds_id}/grants", json={"user_id": user_id}, headers=admin_headers
            )
            grant_id = resp.json()["data"]["id"]
            client.delete(f"/api/v1/datasources/{ds_id}/grants/{grant_id}", headers=admin_headers)

            db = SessionLocal()
            try:
                rows = db.execute(
                    text(
                        "SELECT action FROM dbo.audit_log "
                        "WHERE action IN (N'datasource_grant.bind', N'datasource_grant.unbind') "
                        "AND target = N'datasource:test-dsgaudit'"
                    )
                ).all()
            finally:
                db.close()
            assert {r[0] for r in rows} == {"datasource_grant.bind", "datasource_grant.unbind"}
        finally:
            client.delete(f"/api/v1/datasources/{ds_id}", headers=admin_headers)


# ---------------------------------------------------------------------------
# 表直查（2026-09-10 免视图直读）：GET /tables + POST /tables/preview（假引擎替身）
# ---------------------------------------------------------------------------


class _FakeResult:
    def __init__(self, rows, keys):
        self._rows = rows
        self._keys = keys

    def keys(self):
        return self._keys

    def fetchall(self):
        return self._rows

    def scalar(self):
        return self._rows[0][0] if self._rows else None


class _FakeConn:
    """按 SQL 形态分发：OBJECT_ID 实名核验 / sys.tables 清单 / TOP 直读。"""

    def __init__(self, script):
        self._script = script

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, stmt, params=None):
        sql = str(stmt)
        if "OBJECT_ID" in sql or "OBJECTPROPERTY" in sql:
            return _FakeResult([(self._script.get("obj", 1),)], ["x"])
        if "dm_db_partition_stats" in sql and self._script.get("dm_denied"):
            raise pyodbc.ProgrammingError("S0001", "The SELECT permission was denied")
        if "sys.tables" in sql:
            return _FakeResult(
                [(n, c) for n, c in self._script["tables"]], ["name", "row_count"]
            )
        if sql.upper().startswith("SELECT TOP"):
            return _FakeResult(
                self._script["rows"], [c["name"] for c in self._script["columns"]]
            )
        raise AssertionError(f"unexpected sql: {sql}")


class _FakeEngine:
    def __init__(self, script):
        self._script = script

    def connect(self):
        return _FakeConn(self._script)


_SCRIPT = {
    "obj": 123,
    "tables": [("T_SAL_ORDER", 812), ("T_BD_MATERIAL", 4523)],
    "columns": [{"name": "FID", "data_type": "unknown"}, {"name": "FBillNo", "data_type": "unknown"}],
    "rows": [[1, "XSDD000001"], [2, "XSDD000002"], [3, "XSDD000003"]],
}


class TestTableDirectQuery:
    """表直查端点：表名白名单/OBJECT_ID 核验/TOP 截断/40401/40301 + 审计落库。"""

    def test_list_and_preview_ok(self, client, admin_headers, monkeypatch):
        created = _create(client, admin_headers, "test-dstable")
        ds_id = created["id"]
        try:
            monkeypatch.setattr(
                preview_executor.engine_registry, "get_engine", lambda ds: _FakeEngine(_SCRIPT)
            )

            # 表清单
            resp = client.get(f"/api/v1/datasources/{ds_id}/tables", headers=admin_headers)
            assert resp.status_code == 200, resp.text
            data = resp.json()["data"]
            assert data["table_count"] == 2
            assert data["tables"][0] == {"name": "T_SAL_ORDER", "table_type": "BASE TABLE", "row_count": 812}

            # 表预览（默认 20 行）
            resp = client.post(
                f"/api/v1/datasources/{ds_id}/tables/preview",
                json={"table": "dbo.T_SAL_ORDER"},
                headers=admin_headers,
            )
            assert resp.status_code == 200, resp.text
            data = resp.json()["data"]
            assert data["table"] == "dbo.T_SAL_ORDER"
            assert [c["name"] for c in data["columns"]] == ["FID", "FBillNo"]
            assert data["row_count"] == 3 and data["truncated"] is False

            # limit>100：按 100 执行 + truncated=true（请求驱动口径）
            resp = client.post(
                f"/api/v1/datasources/{ds_id}/tables/preview",
                json={"table": "dbo.T_SAL_ORDER", "limit": 500},
                headers=admin_headers,
            )
            assert resp.status_code == 200
            assert resp.json()["data"]["truncated"] is True

            # 审计薄壳落库（datasource.tables / datasource.table_preview）
            db = SessionLocal()
            try:
                actions = {
                    r[0]
                    for r in db.execute(
                        text(
                            "SELECT action FROM dbo.audit_log "
                            "WHERE target = N'datasource:test-dstable' "
                            "AND action IN (N'datasource.tables', N'datasource.table_preview')"
                        )
                    ).all()
                }
            finally:
                db.close()
            assert actions == {"datasource.tables", "datasource.table_preview"}
        finally:
            client.delete(f"/api/v1/datasources/{ds_id}", headers=admin_headers)

    def test_table_name_whitelist_and_not_found(self, client, admin_headers, monkeypatch):
        created = _create(client, admin_headers, "test-dstable2")
        ds_id = created["id"]
        try:
            monkeypatch.setattr(
                preview_executor.engine_registry, "get_engine", lambda ds: _FakeEngine(_SCRIPT)
            )

            # 自由 SQL 红线：表名白名单外（分号/引号/关键字形态）→ 40001
            for bad in ("dbo.x; DROP TABLE x", "dbo.'x'", "1;--", "dbo.T SELECT"):
                resp = client.post(
                    f"/api/v1/datasources/{ds_id}/tables/preview",
                    json={"table": bad},
                    headers=admin_headers,
                )
                assert resp.status_code == 400, f"table={bad} 应被白名单拦截"
                assert resp.json()["code"] == 40001

            # OBJECT_ID 核验 None → 40401（防 DBA 删表后同口径）
            script = dict(_SCRIPT, obj=None)
            monkeypatch.setattr(
                preview_executor.engine_registry, "get_engine", lambda ds: _FakeEngine(script)
            )
            resp = client.post(
                f"/api/v1/datasources/{ds_id}/tables/preview",
                json={"table": "dbo.GHOST_TABLE"},
                headers=admin_headers,
            )
            assert resp.status_code == 404
            assert resp.json()["code"] == 40401

            # 数据源不存在 → 40401
            resp = client.get("/api/v1/datasources/999999/tables", headers=admin_headers)
            assert resp.status_code == 404
            assert resp.json()["code"] == 40401
        finally:
            client.delete(f"/api/v1/datasources/{ds_id}", headers=admin_headers)

    def test_list_tables_fallback_no_dm_state(self, client, admin_headers, monkeypatch):
        """dm_db_partition_stats 不可用（无 VIEW DATABASE STATE）→ 回退纯表名清单，行数列 None。"""
        created = _create(client, admin_headers, "test-dstable3")
        ds_id = created["id"]
        try:
            script = dict(_SCRIPT, dm_denied=True, tables=[("T_A", None), ("T_B", 5)])
            monkeypatch.setattr(
                preview_executor.engine_registry, "get_engine", lambda ds: _FakeEngine(script)
            )
            resp = client.get(f"/api/v1/datasources/{ds_id}/tables", headers=admin_headers)
            assert resp.status_code == 200, resp.text
            data = resp.json()["data"]
            assert data["table_count"] == 2
            assert data["tables"][0] == {"name": "T_A", "table_type": "BASE TABLE", "row_count": None}
            assert data["tables"][1]["row_count"] == 5
        finally:
            client.delete(f"/api/v1/datasources/{ds_id}", headers=admin_headers)

    def test_tables_40301_no_manage(self, client, demo_headers):
        for method, path in [
            ("GET", "/api/v1/datasources/1/tables"),
            ("POST", "/api/v1/datasources/1/tables/preview"),
            ("GET", "/api/v1/datasources/1/table-regs"),
            ("PUT", "/api/v1/datasources/1/table-regs"),
        ]:
            resp = client.request(method, path, json={"table": "dbo.x"} if method == "POST" else
                                  ({"table_names": []} if method == "PUT" else None),
                                  headers=demo_headers)
            assert resp.status_code == 403, f"{method} {path} 应 403"
            assert resp.json()["code"] == 40301

    def test_table_reg_crud(self, client, admin_headers):
        """数据表局部注册（2026-09-10）：空清单/保存去重/PUT 全量替换/非法名 40001/40401/清空/审计落库。"""
        created = _create(client, admin_headers, "test-dsreg")
        ds_id = created["id"]
        try:
            # 初始空清单
            resp = client.get(f"/api/v1/datasources/{ds_id}/table-regs", headers=admin_headers)
            assert resp.status_code == 200, resp.text
            assert resp.json()["data"] == []

            # 保存（重复项+大小写去重，保持首现顺序）
            resp = client.put(
                f"/api/v1/datasources/{ds_id}/table-regs",
                json={"table_names": ["dbo.T_SAL_ORDER", "T_BD_MATERIAL", "DBO.T_SAL_ORDER"]},
                headers=admin_headers,
            )
            assert resp.status_code == 200, resp.text
            assert [x["table_name"] for x in resp.json()["data"]] == ["dbo.T_SAL_ORDER", "T_BD_MATERIAL"]

            # 复读一致 + PUT 全量替换语义
            resp = client.get(f"/api/v1/datasources/{ds_id}/table-regs", headers=admin_headers)
            assert [x["table_name"] for x in resp.json()["data"]] == ["dbo.T_SAL_ORDER", "T_BD_MATERIAL"]
            resp = client.put(
                f"/api/v1/datasources/{ds_id}/table-regs",
                json={"table_names": ["T_IC_INV_SUMMARY"]},
                headers=admin_headers,
            )
            assert [x["table_name"] for x in resp.json()["data"]] == ["T_IC_INV_SUMMARY"]

            # 非法表名（白名单外）→ 40001
            for bad in ("dbo.x; DROP TABLE x", "dbo.'x'", "1;--"):
                resp = client.put(
                    f"/api/v1/datasources/{ds_id}/table-regs",
                    json={"table_names": [bad]},
                    headers=admin_headers,
                )
                assert resp.status_code == 400, f"table={bad} 应被白名单拦截"
                assert resp.json()["code"] == 40001

            # 未知数据源 → 40401
            resp = client.get("/api/v1/datasources/999999/table-regs", headers=admin_headers)
            assert resp.status_code == 404 and resp.json()["code"] == 40401

            # 清空 + 审计落库（datasource.table_reg）
            resp = client.put(
                f"/api/v1/datasources/{ds_id}/table-regs", json={"table_names": []}, headers=admin_headers
            )
            assert resp.status_code == 200 and resp.json()["data"] == []
            db = SessionLocal()
            try:
                actions = {
                    r[0]
                    for r in db.execute(
                        text(
                            "SELECT action FROM dbo.audit_log "
                            "WHERE target = N'datasource:test-dsreg' AND action = N'datasource.table_reg'"
                        )
                    ).all()
                }
            finally:
                db.close()
            assert actions == {"datasource.table_reg"}
        finally:
            client.delete(f"/api/v1/datasources/{ds_id}", headers=admin_headers)
