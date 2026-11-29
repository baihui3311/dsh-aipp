"""迭代 3 / T02：语义视图注册/注销/列实时读/从库扫描用例（契约 §7.3）。

前置：DBA 侧在 M10CloudBH 建测试视图 v_agent_smoke（本文件 module 夹具幂等代建，
保留不删——A2①/T03/T05 验收复用）。

覆盖：
- 注册成功且列元数据快照入库（columns_json）
- 注册不存在视图 / 同名表对象 / 非法视图名 → 40001
- 重复注册（active 同名）→ 40001「该视图已注册」
- 注销（软删）→ 列表默认不含、include_unregistered=1 含、列接口 40401
- 注销后可重注册（过滤唯一索引 UX_dsv_active）
- 列接口实时读；从库扫描含 v_agent_smoke
- 审计 view_register/view_unregister 落库且不含凭据
- 无权限（demo）40301

清理：注册的 datasource_view 行由 conftest 水位线夹具会话末清理；erp-main 不删改。
"""
from __future__ import annotations

import pyodbc
import pytest
from sqlalchemy import text

from app.core.config import settings
from app.core.database import SessionLocal

SMOKE_VIEW = "dbo.v_agent_smoke"


@pytest.fixture(scope="module", autouse=True)
def ensure_smoke_view():
    """DBA 侧建测试视图 v_agent_smoke（幂等；CREATE VIEW 须批首，用 EXEC 包裹）。

    视图保留不删：T03 预览熔断/T05 端到端验收复用（任务分解附录 C.4：由 DBA/QA 侧建）。
    """
    connect_str = (
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={settings.erp_server};"
        f"DATABASE={settings.erp_database};"
        f"UID={settings.app_db_user};"
        f"PWD={settings.app_db_password};"
        "Encrypt=no;TrustServerCertificate=yes;"
    )
    from tests.tool_helpers import erp_reachable
    if not erp_reachable():
        import pytest
        pytest.skip("ERP 数据源不可达（本机化环境），ERP 依赖用例跳过")
    conn = pyodbc.connect(connect_str, autocommit=True, timeout=15)
    try:
        conn.cursor().execute(
            "IF OBJECT_ID(N'dbo.v_agent_smoke', N'V') IS NULL "
            "EXEC(N'CREATE VIEW dbo.v_agent_smoke AS "
            "SELECT TOP (100) t.name AS table_name, SCHEMA_NAME(t.schema_id) AS schema_name, "
            "t.create_date AS created_at FROM sys.tables t')"
        )
    finally:
        conn.close()
    yield


@pytest.fixture(scope="module")
def vds_id(client, admin_token) -> int:
    """测试自建数据源（DPAPI 上下文自洽：TestClient 进程内加密、同进程可解）。

    不在 erp-main 上注册视图：erp-main 密文账户上下文取决于最后播种/重置执行者
    （服务=SYSTEM / init_db=交互账户），pytest 触碰其解密路径会翻转懒心跳列污染
    服务侧状态（D3-2/R1）。模块末删除，行清理由 conftest 水位线夹具兜底。
    """
    headers = {"Authorization": f"Bearer {admin_token}"}
    resp = client.post(
        "/api/v1/datasources",
        json={
            "name": "视图测试数据源",
            "code": "test-viewds",
            "type": "mssql",
            "host": settings.erp_server.split(",")[0].strip() or "localhost",
            "port": 1433,
            "database": settings.erp_database,
            "auth_type": "sql",
            "username": settings.erp_user,
            "password": settings.erp_password,
            "remark": "pytest 视图用例专用，模块末删除",
        },
        headers=headers,
    )
    assert resp.status_code == 200, f"创建视图测试数据源失败：{resp.text}"
    ds_id = resp.json()["data"]["id"]
    yield ds_id
    client.delete(f"/api/v1/datasources/{ds_id}", headers=headers)


def _register(client, admin_headers, ds_id: int, view_name: str, display: str = "验收烟测视图"):
    return client.post(
        f"/api/v1/datasources/{ds_id}/views",
        json={"view_name": view_name, "display_name": display, "description": "pytest 注册"},
        headers=admin_headers,
    )


def _unregister_all(client, admin_headers, ds_id: int, view_name: str) -> None:
    """清理指定视图名的全部 active 注册行（用例间隔离）。"""
    resp = client.get(f"/api/v1/datasources/{ds_id}/views", headers=admin_headers)
    for item in resp.json()["data"]["items"]:
        if item["view_name"] == view_name:
            client.delete(f"/api/v1/datasources/{ds_id}/views/{item['id']}", headers=admin_headers)


def _any_table_name() -> str:
    """取 ERP 库内任一真实表名（两段式），用于「非 VIEW 对象拒注册」故障注入。"""
    connect_str = (
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={settings.erp_server};"
        f"DATABASE={settings.erp_database};"
        f"UID={settings.erp_user};"
        f"PWD={settings.erp_password};"
        "Encrypt=no;TrustServerCertificate=yes;"
    )
    from tests.tool_helpers import erp_reachable
    if not erp_reachable():
        import pytest
        pytest.skip("ERP 数据源不可达（本机化环境），ERP 依赖用例跳过")
    conn = pyodbc.connect(connect_str, autocommit=True, timeout=15)
    try:
        row = conn.cursor().execute(
            "SELECT TOP 1 s.name + '.' + t.name FROM sys.tables t "
            "JOIN sys.schemas s ON s.schema_id = t.schema_id ORDER BY t.object_id"
        ).fetchone()
        assert row, "ERP 库内无用户表可用于故障注入"
        return str(row[0])
    finally:
        conn.close()


class TestViewRegister:
    """注册链路正反向。"""

    def test_register_smoke_view(self, client, admin_headers, vds_id):
        ds_id = vds_id
        _unregister_all(client, admin_headers, ds_id, SMOKE_VIEW)

        resp = _register(client, admin_headers, ds_id, SMOKE_VIEW)
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["view_name"] == SMOKE_VIEW
        assert data["status"] == "active"
        # 列元数据快照入库（v_agent_smoke 三列）
        assert data["columns"] is not None
        names = [c["name"] for c in data["columns"]]
        assert names == ["table_name", "schema_name", "created_at"]
        assert all("data_type" in c and "is_nullable" in c for c in data["columns"])

        # 列表可见
        resp = client.get(f"/api/v1/datasources/{ds_id}/views", headers=admin_headers)
        assert any(i["view_name"] == SMOKE_VIEW for i in resp.json()["data"]["items"])

    def test_register_duplicate_40001(self, client, admin_headers, vds_id):
        ds_id = vds_id
        _unregister_all(client, admin_headers, ds_id, SMOKE_VIEW)
        assert _register(client, admin_headers, ds_id, SMOKE_VIEW).status_code == 200
        resp = _register(client, admin_headers, ds_id, SMOKE_VIEW)
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        assert resp.json()["message"] == "该视图已注册"

    def test_register_nonexistent_view_40001(self, client, admin_headers, vds_id):
        ds_id = vds_id
        resp = _register(client, admin_headers, ds_id, "dbo.v_no_such_view_zz9")
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        assert resp.json()["message"] == "库中未找到该视图"

    def test_register_table_object_40001(self, client, admin_headers, vds_id):
        """同名表对象冒名视图 → 拒注册（IsView 核验，A2②）。"""
        ds_id = vds_id
        table_name = _any_table_name()
        resp = _register(client, admin_headers, ds_id, table_name)
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        assert resp.json()["message"] == "库中未找到该视图"

    def test_register_bad_view_name_40001(self, client, admin_headers, vds_id):
        ds_id = vds_id
        for bad_name in ("a.b.c", "x;DROP", "[dbo].[v]", "dbo.v x", "1abc", ""):
            resp = _register(client, admin_headers, ds_id, bad_name)
            assert resp.status_code == 400, f"view_name={bad_name!r} 应被两段式正则拦截"
            assert resp.json()["code"] == 40001

    def test_view_not_found_ds_40401(self, client, admin_headers, vds_id):
        resp = _register(client, admin_headers, 999999, SMOKE_VIEW)
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401

    def test_register_and_columns_unreachable_ds_50402(self, client, admin_headers, vds_id):
        """D-QA-01：连接类失败受控映射 50402（不得 500/50000；原始错误不透出）。

        ① 错误密码数据源注册视图 → 50402；
        ② 正常数据源改坏密码后列实时读 → 50402，恢复密码后回归正常。
        """
        bad_payload = {
            "name": "D-QA-01 错密码",
            "code": "test-dqa01",
            "type": "mssql",
            "host": settings.erp_server.split(",")[0].strip() or "localhost",
            "port": 1433,
            "database": settings.erp_database,
            "auth_type": "sql",
            "username": settings.erp_user,
            "password": "Dqa01Wrong!773",
        }
        resp = client.post("/api/v1/datasources", json=bad_payload, headers=admin_headers)
        assert resp.status_code == 200, resp.text
        bad_id = resp.json()["data"]["id"]
        try:
            # ① 错密码注册视图 → 50402
            resp = _register(client, admin_headers, bad_id, SMOKE_VIEW)
            assert resp.status_code == 504, f"应 504，实际 {resp.status_code}：{resp.text[:200]}"
            assert resp.json()["code"] == 50402
            assert resp.json()["message"] == "数据源连接失败，请先在数据源页测试连通性"
            assert "18456" not in resp.text, "原始错误透出（脱敏红线）"
            assert "Dqa01Wrong!773" not in resp.text
        finally:
            client.delete(f"/api/v1/datasources/{bad_id}", headers=admin_headers)

        # ② 正常数据源改坏密码 → 列实时读 50402（vds_id 注册行复用）
        _unregister_all(client, admin_headers, vds_id, SMOKE_VIEW)
        vid = _register(client, admin_headers, vds_id, SMOKE_VIEW).json()["data"]["id"]
        resp = client.put(
            f"/api/v1/datasources/{vds_id}",
            json={"password": "Dqa01Wrong!773"},
            headers=admin_headers,
        )
        assert resp.status_code == 200
        resp = client.get(
            f"/api/v1/datasources/{vds_id}/views/{vid}/columns", headers=admin_headers
        )
        assert resp.status_code == 504
        assert resp.json()["code"] == 50402
        # 恢复正确密码（模块后续用例与 teardown 依赖）
        resp = client.put(
            f"/api/v1/datasources/{vds_id}",
            json={"password": settings.erp_password},
            headers=admin_headers,
        )
        assert resp.status_code == 200
        resp = client.get(
            f"/api/v1/datasources/{vds_id}/views/{vid}/columns", headers=admin_headers
        )
        assert resp.status_code == 200, "恢复密码后列接口应正常（回归）"


class TestViewUnregister:
    """注销软删与重注册。"""

    def test_unregister_and_reregister(self, client, admin_headers, vds_id):
        ds_id = vds_id
        _unregister_all(client, admin_headers, ds_id, SMOKE_VIEW)
        vid = _register(client, admin_headers, ds_id, SMOKE_VIEW).json()["data"]["id"]

        # 注销
        resp = client.delete(f"/api/v1/datasources/{ds_id}/views/{vid}", headers=admin_headers)
        assert resp.status_code == 200

        # 默认列表不含；include_unregistered=1 含（status=unregistered + unregistered_at）
        resp = client.get(f"/api/v1/datasources/{ds_id}/views", headers=admin_headers)
        assert not any(i["id"] == vid for i in resp.json()["data"]["items"])
        resp = client.get(
            f"/api/v1/datasources/{ds_id}/views?include_unregistered=1", headers=admin_headers
        )
        gone = next(i for i in resp.json()["data"]["items"] if i["id"] == vid)
        assert gone["status"] == "unregistered"
        assert gone["unregistered_at"] is not None

        # 注销后列接口 40401
        resp = client.get(f"/api/v1/datasources/{ds_id}/views/{vid}/columns", headers=admin_headers)
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401

        # 过滤唯一索引下可重注册（同名 active 不再冲突）
        resp = _register(client, admin_headers, ds_id, SMOKE_VIEW)
        assert resp.status_code == 200, resp.text

    def test_unregister_twice_40401(self, client, admin_headers, vds_id):
        ds_id = vds_id
        _unregister_all(client, admin_headers, ds_id, SMOKE_VIEW)
        vid = _register(client, admin_headers, ds_id, SMOKE_VIEW).json()["data"]["id"]
        client.delete(f"/api/v1/datasources/{ds_id}/views/{vid}", headers=admin_headers)
        resp = client.delete(f"/api/v1/datasources/{ds_id}/views/{vid}", headers=admin_headers)
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401


class TestColumnsAndScan:
    """列实时读与从库扫描。"""

    def test_columns_realtime(self, client, admin_headers, vds_id):
        ds_id = vds_id
        _unregister_all(client, admin_headers, ds_id, SMOKE_VIEW)
        vid = _register(client, admin_headers, ds_id, SMOKE_VIEW).json()["data"]["id"]
        resp = client.get(f"/api/v1/datasources/{ds_id}/views/{vid}/columns", headers=admin_headers)
        assert resp.status_code == 200
        columns = resp.json()["data"]["columns"]
        assert [c["name"] for c in columns] == ["table_name", "schema_name", "created_at"]
        assert columns[0]["ordinal"] == 1

    def test_scan_views(self, client, admin_headers, vds_id):
        ds_id = vds_id
        resp = client.get(f"/api/v1/datasources/{ds_id}/scan-views", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert "scan_error" not in data
        assert SMOKE_VIEW in data["view_names"]


class TestViewAuditAndPerm:
    """审计留痕与权限拦截。"""

    def test_audit_register_unregister(self, client, admin_headers, vds_id):
        ds_id = vds_id
        _unregister_all(client, admin_headers, ds_id, SMOKE_VIEW)
        vid = _register(client, admin_headers, ds_id, SMOKE_VIEW).json()["data"]["id"]
        client.delete(f"/api/v1/datasources/{ds_id}/views/{vid}", headers=admin_headers)

        db = SessionLocal()
        try:
            rows = db.execute(
                text(
                    "SELECT action, detail_json FROM dbo.audit_log "
                    "WHERE action IN (N'datasource.view_register', N'datasource.view_unregister') "
                    "AND target = N'datasource:test-viewds'"
                )
            ).all()
        finally:
            db.close()
        actions = [row[0] for row in rows]
        assert "datasource.view_register" in actions
        assert "datasource.view_unregister" in actions
        for _, detail_json in rows:
            if settings.erp_password:
                assert settings.erp_password not in detail_json

    def test_views_40301(self, client, demo_headers, admin_headers, vds_id):
        ds_id = vds_id
        for method, path, payload in (
            ("GET", f"/api/v1/datasources/{ds_id}/views", None),
            ("POST", f"/api/v1/datasources/{ds_id}/views", {"view_name": SMOKE_VIEW, "display_name": "x"}),
            ("DELETE", f"/api/v1/datasources/{ds_id}/views/1", None),
            ("GET", f"/api/v1/datasources/{ds_id}/views/1/columns", None),
            ("GET", f"/api/v1/datasources/{ds_id}/scan-views", None),
        ):
            resp = client.request(method, path, json=payload, headers=demo_headers)
            assert resp.status_code == 403, f"{method} {path} 应 403"
            assert resp.json()["code"] == 40301
