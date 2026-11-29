"""MCP 后端测试（迭代 10 / T08，契约 §7.7，D10-16）。

覆盖：
- CRUD 全链 + code 冲突 40901 + 40401 + 无点 40301；
- 凭证落库加密核验（库面 AQAAANCM 头 + 不含明文 + DPAPI 往返一致）+ 接口零回显；
- 连通测试：mock endpoint（httpx MockTransport 注入 mcp_probe.transport_override）
  initialize 握手成功 → connected；四分类失败文案（timeout/unreachable/auth_failed/
  protocol_error）+ 懒心跳回写；
- 工具清单 tools/list 拉取缓存（readonly 启发）；
- 审计 mcp.create/update/delete/test。
清理：水位线法（mcp_server / audit_log mcp.* 水位后行随会话结束删除，不污染种子）。
"""
from __future__ import annotations

import json
from typing import List

import httpx
import pytest
from sqlalchemy import text

from app.core.database import SessionLocal
from app.core.dpapi import unprotect
from app.services import mcp_probe

TOKEN_VALUE = "test-mcp-secret-token-7f3a9c"
ENDPOINT = "http://mock-mcp.local/rpc"


# ---------------------------------------------------------------------------
# 水位线清理（会话级）
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session", autouse=True)
def cleanup_mcp_test_data():
    db = SessionLocal()
    try:
        mark_srv = db.execute(text("SELECT ISNULL(MAX(id), 0) FROM dbo.mcp_server")).scalar()
        mark_audit = db.execute(text("SELECT ISNULL(MAX(id), 0) FROM dbo.audit_log")).scalar()
    finally:
        db.close()
    yield
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM dbo.mcp_server WHERE id > :mark"), {"mark": mark_srv})
        db.execute(
            text("DELETE FROM dbo.audit_log WHERE id > :mark AND action LIKE N'mcp.%'"),
            {"mark": mark_audit},
        )
        db.commit()
    finally:
        db.close()


def _db_row(srv_id: int) -> dict:
    db = SessionLocal()
    try:
        row = db.execute(
            text(
                "SELECT code, name, endpoint, auth_json_encrypted, status, last_test_at, "
                "last_error, tools_json FROM dbo.mcp_server WHERE id = :id"
            ),
            {"id": srv_id},
        ).first()
        assert row is not None
        return {
            "code": row[0], "name": row[1], "endpoint": row[2], "encrypted": row[3],
            "status": row[4], "last_test_at": row[5], "last_error": row[6], "tools_json": row[7],
        }
    finally:
        db.close()


def _audit_actions(target: str) -> List[str]:
    db = SessionLocal()
    try:
        return [
            r[0]
            for r in db.execute(
                text("SELECT action FROM dbo.audit_log WHERE target = :t ORDER BY id"),
                {"t": target},
            ).all()
        ]
    finally:
        db.close()


def _create(client, admin_headers, code="mcp-t08-a", with_auth=True, endpoint=ENDPOINT):
    payload = {"code": code, "name": "T08 测试服务器", "endpoint": endpoint}
    if with_auth:
        payload["auth"] = {"type": "bearer", "token": TOKEN_VALUE}
    resp = client.post("/api/v1/mcp-servers", json=payload, headers=admin_headers)
    assert resp.status_code == 200, resp.text
    return resp


# ---------------------------------------------------------------------------
# mock endpoint 处理器（MockTransport）
# ---------------------------------------------------------------------------


def _initialize_result() -> dict:
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {
            "protocolVersion": "2025-03-26",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "mock-mcp", "version": "0.1"},
        },
    }


def _ok_handler(seen: List[httpx.Request]):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = json.loads(request.content.decode("utf-8"))
        if body["method"] == "initialize":
            return httpx.Response(200, json=_initialize_result())
        if body["method"] == "tools/list":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "result": {
                        "tools": [
                            {"name": "get_weather", "description": "查询天气"},
                            {"name": "delete_record", "description": "删除记录"},
                        ]
                    },
                },
            )
        return httpx.Response(
            200, json={"jsonrpc": "2.0", "id": 1, "error": {"code": -32601, "message": "x"}}
        )

    return handler


# ---------------------------------------------------------------------------
# CRUD + 凭证加密 + 零回显
# ---------------------------------------------------------------------------


def test_crud_credential_and_zero_echo(client, admin_headers):
    # 新建（含凭证）
    resp = _create(client, admin_headers)
    assert TOKEN_VALUE not in resp.text, "创建响应泄露凭证明文"
    data = resp.json()["data"]
    srv_id = data["id"]
    for field in ("code", "name", "endpoint", "status", "last_test_at", "last_error", "has_auth"):
        assert field in data
    assert data["has_auth"] is True
    assert data["status"] == "unconfigured"
    assert "auth" not in data and "auth_json_encrypted" not in data

    # 库面核验：DPAPI 信封（AQAAANCM 头）+ 不含明文 + 往返一致
    row = _db_row(srv_id)
    assert row["encrypted"] and row["encrypted"].startswith("AQAAANCM")
    assert TOKEN_VALUE not in row["encrypted"]
    plain = json.loads(unprotect(row["encrypted"]).decode("utf-8"))
    assert plain == {"type": "bearer", "token": TOKEN_VALUE}

    # code 冲突 → 40901
    dup = client.post(
        "/api/v1/mcp-servers",
        json={"code": "mcp-t08-a", "name": "重复编码", "endpoint": ENDPOINT},
        headers=admin_headers,
    )
    assert dup.status_code == 409
    assert dup.json()["code"] == 40901

    # 列表：零回显 + 字段口径
    lst = client.get("/api/v1/mcp-servers", headers=admin_headers)
    assert lst.status_code == 200
    assert TOKEN_VALUE not in lst.text, "列表响应泄露凭证明文"
    item = [x for x in lst.json()["data"] if x["id"] == srv_id][0]
    assert item["has_auth"] is True

    # 编辑名称：状态保持，密文不变
    before = _db_row(srv_id)["encrypted"]
    upd = client.put(
        f"/api/v1/mcp-servers/{srv_id}", json={"name": "T08 改名"}, headers=admin_headers
    )
    assert upd.status_code == 200
    assert upd.json()["data"]["name"] == "T08 改名"
    assert _db_row(srv_id)["encrypted"] == before

    # 编辑 endpoint：状态复位 + 懒心跳列清空（本行未测过，均为初态）
    upd2 = client.put(
        f"/api/v1/mcp-servers/{srv_id}",
        json={"endpoint": "http://mock-mcp.local/rpc2"},
        headers=admin_headers,
    )
    assert upd2.status_code == 200
    row2 = _db_row(srv_id)
    assert row2["status"] == "unconfigured" and row2["endpoint"].endswith("rpc2")

    # 显式 auth=null → 清除凭证
    upd3 = client.put(
        f"/api/v1/mcp-servers/{srv_id}", json={"auth": None}, headers=admin_headers
    )
    assert upd3.status_code == 200
    assert upd3.json()["data"]["has_auth"] is False
    assert _db_row(srv_id)["encrypted"] is None

    # 删除
    dele = client.delete(f"/api/v1/mcp-servers/{srv_id}", headers=admin_headers)
    assert dele.status_code == 200 and dele.json()["data"]["deleted"] is True

    # 审计 mcp.create/update/delete（mcp.test 在连通用例核验）
    actions = _audit_actions("mcp_server:mcp-t08-a")
    assert actions.count("mcp.create") == 1
    assert actions.count("mcp.update") == 3
    assert actions.count("mcp.delete") == 1


def test_create_without_auth(client, admin_headers):
    resp = _create(client, admin_headers, code="mcp-t08-b", with_auth=False)
    assert resp.json()["data"]["has_auth"] is False
    assert _db_row(resp.json()["data"]["id"])["encrypted"] is None


def test_endpoint_scheme_validation(client, admin_headers):
    resp = client.post(
        "/api/v1/mcp-servers",
        json={"code": "mcp-t08-bad", "name": "x", "endpoint": "file:///etc/passwd"},
        headers=admin_headers,
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == 40001


def test_permission_denied(client, noperm_headers):
    resp = client.get("/api/v1/mcp-servers", headers=noperm_headers)
    assert resp.status_code == 403 and resp.json()["code"] == 40301
    resp2 = client.post(
        "/api/v1/mcp-servers",
        json={"code": "mcp-t08-c", "name": "x", "endpoint": ENDPOINT},
        headers=noperm_headers,
    )
    assert resp2.status_code == 403 and resp2.json()["code"] == 40301


def test_not_found(client, admin_headers):
    for method, path in (
        ("put", "/api/v1/mcp-servers/999999"),
        ("delete", "/api/v1/mcp-servers/999999"),
        ("post", "/api/v1/mcp-servers/999999/test"),
        ("get", "/api/v1/mcp-servers/999999/tools"),
    ):
        kwargs = {"json": {}} if method == "put" else {}
        resp = getattr(client, method)(path, headers=admin_headers, **kwargs)
        assert resp.status_code == 404 and resp.json()["code"] == 40401, (method, path, resp.text)


# ---------------------------------------------------------------------------
# 连通测试（mock endpoint）
# ---------------------------------------------------------------------------


def test_test_connection_success(client, admin_headers, monkeypatch):
    seen: List[httpx.Request] = []
    monkeypatch.setattr(mcp_probe, "transport_override", httpx.MockTransport(_ok_handler(seen)))

    srv_id = _create(client, admin_headers, code="mcp-t08-t1").json()["data"]["id"]
    resp = client.post(f"/api/v1/mcp-servers/{srv_id}/test", headers=admin_headers)
    assert resp.status_code == 200
    body = resp.json()["data"]
    assert body == {"ok": True}

    # 握手实证：initialize 请求体 + bearer 头注入
    assert len(seen) == 1
    sent = json.loads(seen[0].content.decode("utf-8"))
    assert sent["method"] == "initialize"
    assert sent["params"]["protocolVersion"] == "2025-03-26"
    assert seen[0].headers.get("authorization") == f"Bearer {TOKEN_VALUE}"

    # 懒心跳回写
    row = _db_row(srv_id)
    assert row["status"] == "connected"
    assert row["last_test_at"] is not None
    assert row["last_error"] is None
    assert "mcp.test" in _audit_actions("mcp_server:mcp-t08-t1")


@pytest.mark.parametrize(
    "case,expected_reason",
    [
        ("timeout", "连接超时"),
        ("unreachable", "无法连接"),
        ("auth_failed", "认证失败"),
        ("protocol_error", "协议错误"),
    ],
)
def test_test_connection_failure_classification(
    client, admin_headers, monkeypatch, case, expected_reason
):
    def handler(request: httpx.Request) -> httpx.Response:
        if case == "timeout":
            raise httpx.ConnectTimeout("simulated raw timeout detail")
        if case == "unreachable":
            raise httpx.ConnectError("simulated raw connect refused detail")
        if case == "auth_failed":
            return httpx.Response(401, json={"detail": "raw unauthorized detail"})
        return httpx.Response(
            200, json={"jsonrpc": "2.0", "id": 1, "error": {"code": -32601, "message": "raw"}}
        )

    monkeypatch.setattr(mcp_probe, "transport_override", httpx.MockTransport(handler))
    code = f"mcp-t08-f-{case.replace('_', '')}"
    srv_id = _create(client, admin_headers, code=code, with_auth=False).json()["data"]["id"]
    resp = client.post(f"/api/v1/mcp-servers/{srv_id}/test", headers=admin_headers)
    assert resp.status_code == 200
    body = resp.json()["data"]
    assert body["ok"] is False
    assert expected_reason in body["reason"]
    assert "simulated raw" not in resp.text and "raw unauthorized" not in resp.text, "原始错误透出"

    row = _db_row(srv_id)
    assert row["status"] == "error"
    assert row["last_test_at"] is not None
    assert expected_reason in row["last_error"]


def test_tools_endpoint(client, admin_headers, monkeypatch):
    seen: List[httpx.Request] = []
    monkeypatch.setattr(mcp_probe, "transport_override", httpx.MockTransport(_ok_handler(seen)))

    srv_id = _create(client, admin_headers, code="mcp-t08-tools").json()["data"]["id"]
    resp = client.get(f"/api/v1/mcp-servers/{srv_id}/tools", headers=admin_headers)
    assert resp.status_code == 200
    tools = resp.json()["data"]["tools"]
    by_name = {t["name"]: t for t in tools}
    assert by_name["get_weather"]["readonly"] is True
    assert by_name["delete_record"]["readonly"] is False

    # tools_json 缓存落库（合法 JSON）
    cached = json.loads(_db_row(srv_id)["tools_json"])
    assert {t["name"] for t in cached} == {"get_weather", "delete_record"}


def test_tools_endpoint_probe_failure(client, admin_headers, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(mcp_probe, "transport_override", httpx.MockTransport(handler))
    srv_id = _create(client, admin_headers, code="mcp-t08-tools-f", with_auth=False).json()["data"]["id"]
    resp = client.get(f"/api/v1/mcp-servers/{srv_id}/tools", headers=admin_headers)
    assert resp.status_code == 400 and resp.json()["code"] == 40001
