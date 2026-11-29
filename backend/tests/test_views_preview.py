"""迭代 3 / T03：数据预览执行器 + 护栏用例（契约 §7.3 preview，D3-5/D3-6）。

覆盖：
- 预览基线（20 行/列序对齐/truncated=false）与 TOP 裁剪（limit=99999 → 100 行 + truncated=true）
- limit 边界（0/非整数 40001）
- 自由 SQL 注入（构造 sql 入参 → 40001，extra=forbid，A2③ 永久红线）
- 白名单 40401（未注册 vid）；IsView 复核 40401（注册后 DBA 删库，临时视图现场建/注册/删）
- 30s 熔断（v_agent_slow → 50401 + 审计 result=timeout）
- 限流第 11 次 42901（rl:ds 独立桶）；全局并发第 4 个 42901（非阻塞不排队）
- 审计七要素齐全、不含凭据不含行内容

前置：测试自建数据源 test-previewds（DPAPI 上下文自洽，同 T02 口径）；
ERP 侧 v_agent_smoke / v_agent_slow 由本文件 module 夹具幂等代建（v_agent_slow=
all_objects×all_columns 大排序，确定性 >15s，R2 spike 同款）。
"""
from __future__ import annotations

import threading
import time

import pyodbc
import pytest
from sqlalchemy import text

from app.core.config import settings
from app.core.database import SessionLocal

SMOKE_VIEW = "dbo.v_agent_smoke"
SLOW_VIEW = "dbo.v_agent_slow"


def _sa_erp_conn() -> pyodbc.Connection:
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
    return pyodbc.connect(connect_str, autocommit=True, timeout=15)


@pytest.fixture(scope="module", autouse=True)
def ensure_erp_views():
    """幂等建 v_agent_smoke（100 行小视图）与 v_agent_slow（大排序慢视图）。"""
    conn = _sa_erp_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "IF OBJECT_ID(N'dbo.v_agent_smoke', N'V') IS NULL "
            "EXEC(N'CREATE VIEW dbo.v_agent_smoke AS "
            "SELECT TOP (100) t.name AS table_name, SCHEMA_NAME(t.schema_id) AS schema_name, "
            "t.create_date AS created_at FROM sys.tables t')"
        )
        cur.execute(
            "IF OBJECT_ID(N'dbo.v_agent_slow', N'V') IS NULL "
            "EXEC(N'CREATE VIEW dbo.v_agent_slow AS "
            "SELECT TOP (2000000000) o.name AS object_name, c.name AS column_name "
            "FROM sys.all_objects o CROSS JOIN sys.all_columns c ORDER BY o.name, c.name')"
        )
    finally:
        conn.close()
    yield


@pytest.fixture(scope="module")
def pds(client, admin_token) -> dict:
    """测试数据源 + 注册 smoke/slow 两视图。返回 {ds_id, smoke_vid, slow_vid}。"""
    headers = {"Authorization": f"Bearer {admin_token}"}
    resp = client.post(
        "/api/v1/datasources",
        json={
            "name": "预览测试数据源",
            "code": "test-previewds",
            "type": "mssql",
            "host": settings.erp_server.split(",")[0].strip() or "localhost",
            "port": 1433,
            "database": settings.erp_database,
            "auth_type": "sql",
            "username": settings.erp_user,
            "password": settings.erp_password,
            "remark": "pytest 预览用例专用，模块末删除",
        },
        headers=headers,
    )
    assert resp.status_code == 200, f"创建预览测试数据源失败：{resp.text}"
    ds_id = resp.json()["data"]["id"]
    vids = {}
    for view_name, display in ((SMOKE_VIEW, "烟测视图"), (SLOW_VIEW, "慢视图")):
        resp = client.post(
            f"/api/v1/datasources/{ds_id}/views",
            json={"view_name": view_name, "display_name": display},
            headers=headers,
        )
        assert resp.status_code == 200, f"注册 {view_name} 失败：{resp.text}"
        vids[view_name] = resp.json()["data"]["id"]
    yield {"ds_id": ds_id, "smoke_vid": vids[SMOKE_VIEW], "slow_vid": vids[SLOW_VIEW]}
    client.delete(f"/api/v1/datasources/{ds_id}", headers=headers)


def _preview(client, admin_headers, pds: dict, vid: int, payload: dict):
    return client.post(
        f"/api/v1/datasources/{pds['ds_id']}/views/{vid}/preview",
        json=payload,
        headers=admin_headers,
    )


class TestPreviewBasic:
    """基线与裁剪。"""

    def test_preview_default_20(self, client, admin_headers, pds):
        resp = _preview(client, admin_headers, pds, pds["smoke_vid"], {"limit": 20})
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["row_count"] == 20
        assert data["truncated"] is False
        assert data["latency_ms"] >= 0
        assert [c["name"] for c in data["columns"]] == ["table_name", "schema_name", "created_at"]
        # rows 二维数组，列序与 columns 对齐；datetime ISO 8601 UTC；无 NULL 变体
        assert len(data["rows"]) == 20 and all(len(r) == 3 for r in data["rows"])
        assert data["rows"][0][2].endswith("Z")

    def test_preview_clamp_99999_to_100(self, client, admin_headers, pds):
        resp = _preview(client, admin_headers, pds, pds["smoke_vid"], {"limit": 99999})
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["row_count"] == 100
        assert data["truncated"] is True

    def test_preview_limit_edge(self, client, admin_headers, pds):
        resp = _preview(client, admin_headers, pds, pds["smoke_vid"], {"limit": 1})
        assert resp.json()["data"]["row_count"] == 1
        resp = _preview(client, admin_headers, pds, pds["smoke_vid"], {"limit": 100})
        assert resp.json()["data"]["truncated"] is False
        for bad in ({"limit": 0}, {"limit": -5}, {"limit": "abc"}, {"limit": 20.5}):
            resp = _preview(client, admin_headers, pds, pds["smoke_vid"], bad)
            assert resp.status_code == 400, f"payload={bad} 应 400"
            assert resp.json()["code"] == 40001

    def test_preview_omitted_limit_defaults_20(self, client, admin_headers, pds):
        resp = _preview(client, admin_headers, pds, pds["smoke_vid"], {})
        assert resp.status_code == 200
        assert resp.json()["data"]["row_count"] == 20


class TestPreviewGuards:
    """红线与防线。"""

    def test_free_sql_injection_40001(self, client, admin_headers, pds):
        """构造 sql 入参注入 → 40001（extra=forbid；API 永无自由 SQL 入口，A2③）。"""
        for payload in (
            {"limit": 20, "sql": "DROP TABLE sys.tables"},
            {"limit": 20, "query": "SELECT 1"},
            {"limit": 20, "where": "1=1"},
        ):
            resp = _preview(client, admin_headers, pds, pds["smoke_vid"], payload)
            assert resp.status_code == 400, f"payload keys={list(payload)} 应 400"
            assert resp.json()["code"] == 40001

    def test_unregistered_view_40401(self, client, admin_headers, pds):
        resp = _preview(client, admin_headers, pds, 999999, {"limit": 20})
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401

    def test_view_dropped_in_db_40401(self, client, admin_headers, pds):
        """注册后 DBA 删库 → IsView 复核拦截 40401（防线②）。"""
        tmp_view = "dbo.v_agent_tmpdrop"
        conn = _sa_erp_conn()
        try:
            conn.cursor().execute(
                "IF OBJECT_ID(N'dbo.v_agent_tmpdrop', N'V') IS NOT NULL DROP VIEW dbo.v_agent_tmpdrop"
            )
            conn.cursor().execute(
                "EXEC(N'CREATE VIEW dbo.v_agent_tmpdrop AS SELECT 1 AS x')"
            )
        finally:
            conn.close()
        resp = client.post(
            f"/api/v1/datasources/{pds['ds_id']}/views",
            json={"view_name": tmp_view, "display_name": "临时视图"},
            headers=admin_headers,
        )
        assert resp.status_code == 200, resp.text
        vid = resp.json()["data"]["id"]
        conn = _sa_erp_conn()
        try:
            conn.cursor().execute("DROP VIEW dbo.v_agent_tmpdrop")
        finally:
            conn.close()
        resp = _preview(client, admin_headers, pds, vid, {"limit": 20})
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401


class TestPreviewTimeout:
    """30s 熔断（真实慢视图，R2 spike 同款）。"""

    def test_slow_view_50401(self, client, admin_headers, pds):
        started = time.monotonic()
        resp = _preview(client, admin_headers, pds, pds["slow_vid"], {"limit": 20})
        elapsed = time.monotonic() - started
        assert resp.status_code == 504
        assert resp.json()["code"] == 50401
        assert resp.json()["message"] == (
            f"视图 test-previewds · {SLOW_VIEW} 查询超过 "
            f"{settings.ds_preview_timeout_seconds} 秒已自动中止，"
            "请减小 limit 或用 offset 分页后重试"
        )
        detail = resp.json()["data"]
        assert detail["target"] == f"test-previewds · {SLOW_VIEW}"
        assert detail["statement"] == f"SELECT TOP (20) * FROM [dbo].[v_agent_slow]"
        assert 28.0 <= elapsed <= 36.0, f"熔断耗时应约 30s，实际 {elapsed:.1f}s"

        db = SessionLocal()
        try:
            row = db.execute(
                text(
                    "SELECT TOP 1 detail_json FROM dbo.audit_log "
                    "WHERE action = N'datasource.preview' AND target = N'datasource:test-previewds' "
                    "ORDER BY id DESC"
                )
            ).scalar()
        finally:
            db.close()
        assert row is not None and '"result": "timeout"' in row


class TestPreviewRateLimitAndConcurrency:
    """限流与全局并发（D3-6）。"""

    def test_rate_limit_11th_42901(self, client, admin_headers, pds, monkeypatch):
        """rl:ds 独立桶（阈值 10，monkeypatch 与配置解耦）：第 11 次 42901。"""
        monkeypatch.setattr(settings, "ds_rate_limit_per_minute", 10)
        last = None
        for i in range(11):
            last = _preview(client, admin_headers, pds, pds["smoke_vid"], {"limit": 1})
            if i < 10:
                assert last.status_code == 200, f"第 {i+1} 次应放行，实际 {last.status_code}"
        assert last.status_code == 429
        assert last.json()["code"] == 42901
        assert last.json()["message"] == "查询太频繁了，休息一下再试"

    def test_concurrency_4th_42901(self, client, admin_headers, pds):
        """全局并发 3 非阻塞获取：4 个并发慢预览，3 个熔断 50401、第 4 个直接 42901。"""
        outcomes: list = []
        lock = threading.Lock()

        def fire():
            resp = _preview(client, admin_headers, pds, pds["slow_vid"], {"limit": 20})
            with lock:
                outcomes.append(resp.status_code)

        threads = [threading.Thread(target=fire) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        assert sorted(outcomes) == [429, 504, 504, 504], f"并发结果异常：{outcomes}"


class TestPreviewAudit:
    """审计七要素与红线。"""

    def test_audit_fields_no_credential_no_rows(self, client, admin_headers, pds):
        resp = _preview(client, admin_headers, pds, pds["smoke_vid"], {"limit": 5})
        assert resp.status_code == 200
        first_row_value = resp.json()["data"]["rows"][0][0]

        db = SessionLocal()
        try:
            rows_found = db.execute(
                text(
                    "SELECT detail_json FROM dbo.audit_log "
                    "WHERE action = N'datasource.preview' AND target = N'datasource:test-previewds'"
                )
            ).all()
        finally:
            db.close()
        assert rows_found, "preview 审计未落库"
        import json as _json

        detail = _json.loads(rows_found[-1][0])
        for key in ("ds_id", "view_name", "limit", "row_count", "truncated", "latency_ms", "result"):
            assert key in detail, f"审计缺要素 {key}"
        assert detail["result"] == "ok"
        for (detail_json,) in rows_found:
            if settings.erp_password:
                assert settings.erp_password not in detail_json, "审计含凭据（红线）"
            assert first_row_value not in detail_json, "审计含预览行内容（红线）"
            assert '"rows"' not in detail_json

    def test_preview_40301(self, client, demo_headers, pds):
        resp = _preview(client, demo_headers, pds, pds["smoke_vid"], {"limit": 20})
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301
