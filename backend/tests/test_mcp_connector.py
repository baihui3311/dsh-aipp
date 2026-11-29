"""腾讯文档扫码连接器测试（2026-09-18，OAuth2.0 授权码流）。

覆盖：
- start：未配置 40001 / 配置齐返回授权页 URL（client_id/redirect_uri/scope/state 全参）+ state 入 Redis；
- callback：全链成功（换 token MockTransport 实证参数 → DPAPI 信封落库含 refresh_token/expires_at
  → 自动探测 connected → tools_json 缓存 + tool_count）；
- callback 边界：state 过期/伪造 → 结果页「连接未完成」；换 token 失败 → 脱敏结果页；
- 零回显：结果页/响应不含 code/token 任何明文；
- try_refresh：临期刷新换新 token；test_connection auth_failed → 自动刷新重探 connected。

清理：水位线法（mcp_server / audit_log mcp.* / sys_config mcp_connector.% +
Redis mcp:connector:state:*），sys_config 直写后 reset_cache 强制读穿。
"""
from __future__ import annotations

import json
import time
from typing import List, Optional
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from sqlalchemy import text

from app.core.database import SessionLocal
from app.core.dpapi import unprotect
from app.core.redis_client import get_redis
from app.services import mcp_connector, mcp_probe, sys_config_service

CLIENT_ID = "test-td-client"
CLIENT_SECRET = "test-td-secret-do-not-commit"
REDIRECT_URI = "http://127.0.0.1:8100/api/v1/connectors/tencent-docs/callback"
ACCESS_TOKEN_1 = "oauth-access-token-1st"
ACCESS_TOKEN_2 = "oauth-access-token-2nd"
REFRESH_TOKEN = "oauth-refresh-token-xyz"
AUTH_CODE = "one-time-auth-code"


# ---------------------------------------------------------------------------
# 清理 / 配置种子
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session", autouse=True)
def cleanup_connector_test_data():
    db = SessionLocal()
    try:
        mark_srv = db.execute(text("SELECT ISNULL(MAX(id), 0) FROM dbo.mcp_server")).scalar()
        mark_audit = db.execute(text("SELECT ISNULL(MAX(id), 0) FROM dbo.audit_log")).scalar()
        mark_cfg = db.execute(text("SELECT ISNULL(MAX(id), 0) FROM dbo.sys_config")).scalar()
    finally:
        db.close()
    yield
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM dbo.mcp_server WHERE id > :m"), {"m": mark_srv})
        db.execute(
            text("DELETE FROM dbo.audit_log WHERE id > :m AND action LIKE N'mcp.%'"),
            {"m": mark_audit},
        )
        db.execute(
            text("DELETE FROM dbo.sys_config WHERE id > :m AND cfg_key LIKE N'mcp_connector.%'"),
            {"m": mark_cfg},
        )
        db.commit()
    finally:
        db.close()
    try:
        r = get_redis()
        for key in r.scan_iter("mcp:connector:state:*"):
            r.delete(key)
    except Exception:  # noqa: BLE001 —— Redis 不可用时无残留可清
        pass
    sys_config_service.reset_cache()


def _seed_config() -> None:
    db = SessionLocal()
    try:
        from app.models.config import SysConfig

        for key, value in (
            ("mcp_connector.tencent_docs.client_id", CLIENT_ID),
            ("mcp_connector.tencent_docs.client_secret", CLIENT_SECRET),
            ("mcp_connector.tencent_docs.redirect_uri", REDIRECT_URI),
        ):
            exists = (
                db.query(SysConfig)
                .filter(SysConfig.tenant_id == 1, SysConfig.cfg_key == key)
                .first()
            )
            if exists is None:
                db.add(
                    SysConfig(
                        tenant_id=1,
                        group_code="mcp_connector",
                        cfg_key=key,
                        cfg_value=value,
                        value_type="string",
                        description="腾讯文档扫码连接器（测试种子）",
                    )
                )
        db.commit()
    finally:
        db.close()
    sys_config_service.reset_cache()


def _clear_config() -> None:
    db = SessionLocal()
    try:
        db.execute(
            text("DELETE FROM dbo.sys_config WHERE cfg_key LIKE N'mcp_connector.%'")
        )
        db.commit()
    finally:
        db.close()
    sys_config_service.reset_cache()


def _db_row(code: str) -> Optional[dict]:
    db = SessionLocal()
    try:
        row = db.execute(
            text(
                "SELECT id, code, endpoint, auth_json_encrypted, status, tools_json "
                "FROM dbo.mcp_server WHERE code = :c"
            ),
            {"c": code},
        ).first()
        if row is None:
            return None
        return {
            "id": row[0], "code": row[1], "endpoint": row[2], "encrypted": row[3],
            "status": row[4], "tools_json": row[5],
        }
    finally:
        db.close()


def _mcp_ok_handler(seen: List[httpx.Request], expect_token: str):
    """MCP 探测 mock：initialize/tools/list 正常返回；断言 bearer=expect_token。"""

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert request.headers.get("authorization") == f"Bearer {expect_token}"
        body = json.loads(request.content.decode("utf-8"))
        if body["method"] == "initialize":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0", "id": 1,
                    "result": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "td-mock", "version": "0.1"},
                    },
                },
            )
        if body["method"] == "tools/list":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0", "id": 1,
                    "result": {"tools": [
                        {"name": "search_docs", "description": "搜索文档"},
                        {"name": "get_doc_content", "description": "读取文档内容"},
                    ]},
                },
            )
        return httpx.Response(
            200, json={"jsonrpc": "2.0", "id": 1, "error": {"code": -32601, "message": "x"}}
        )

    return handler


def _token_handler(
    seen: List[httpx.Request],
    *,
    access_token: str = ACCESS_TOKEN_1,
    with_refresh: bool = True,
    fail: bool = False,
):
    """OAuth token 端点 mock（GET /oauth/v2/token）。"""

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if fail:
            return httpx.Response(400, json={"error": "invalid_code", "error_description": "x"})
        assert request.url.params["grant_type"] in ("authorization_code", "refresh_token")
        assert request.url.params["client_id"] == CLIENT_ID
        assert request.url.params["client_secret"] == CLIENT_SECRET
        assert request.url.params["redirect_uri"] == REDIRECT_URI
        body: dict = {"access_token": access_token, "token_type": "bearer", "expires_in": 7200}
        if with_refresh:
            body["refresh_token"] = REFRESH_TOKEN
        return httpx.Response(200, json=body)

    return handler


# ---------------------------------------------------------------------------
# start
# ---------------------------------------------------------------------------


def test_start_not_configured(client, admin_headers):
    _clear_config()
    resp = client.post("/api/v1/connectors/tencent-docs/start", headers=admin_headers)
    assert resp.status_code == 400 and resp.json()["code"] == 40001
    assert "未配置" in resp.json()["message"]


def test_start_returns_authorize_url(client, admin_headers):
    _seed_config()
    resp = client.post("/api/v1/connectors/tencent-docs/start", headers=admin_headers)
    assert resp.status_code == 200, resp.text
    url = resp.json()["data"]["authorize_url"]
    assert url.startswith(mcp_connector.AUTHORIZE_URL)
    qs = parse_qs(urlparse(url).query)
    assert qs["client_id"] == [CLIENT_ID]
    assert qs["redirect_uri"] == [REDIRECT_URI]
    assert qs["response_type"] == ["code"]
    assert qs["scope"] == ["all"]
    assert qs["new_login"] == ["1"]
    state = qs["state"][0]
    raw = get_redis().get(f"mcp:connector:state:{state}")
    assert raw is not None
    payload = json.loads(raw)
    assert payload["user_id"] >= 1


def test_start_permission_denied(client, noperm_headers):
    resp = client.post("/api/v1/connectors/tencent-docs/start", headers=noperm_headers)
    assert resp.status_code == 403 and resp.json()["code"] == 40301


# ---------------------------------------------------------------------------
# callback 全链
# ---------------------------------------------------------------------------


def test_callback_full_chain(client, admin_headers, monkeypatch):
    _seed_config()
    token_seen: List[httpx.Request] = []
    probe_seen: List[httpx.Request] = []
    monkeypatch.setattr(
        mcp_connector, "http_transport_override", httpx.MockTransport(_token_handler(token_seen))
    )
    monkeypatch.setattr(
        mcp_probe, "transport_override",
        httpx.MockTransport(_mcp_ok_handler(probe_seen, ACCESS_TOKEN_1)),
    )

    start = client.post("/api/v1/connectors/tencent-docs/start", headers=admin_headers)
    state = parse_qs(urlparse(start.json()["data"]["authorize_url"]).query)["state"][0]

    resp = client.get(
        "/api/v1/connectors/tencent-docs/callback", params={"code": AUTH_CODE, "state": state}
    )
    assert resp.status_code == 200
    assert "腾讯文档已连接" in resp.text
    assert "2 个可用工具" in resp.text
    # 零回显：code / token 明文不出现
    assert AUTH_CODE not in resp.text
    assert ACCESS_TOKEN_1 not in resp.text and REFRESH_TOKEN not in resp.text

    # token 交换实证：授权码参数齐
    assert len(token_seen) == 1
    assert token_seen[0].url.params["grant_type"] == "authorization_code"
    assert token_seen[0].url.params["code"] == AUTH_CODE
    # 探测实证：initialize + tools/list 均带新 access_token
    assert {json.loads(r.content)["method"] for r in probe_seen} == {"initialize", "tools/list"}

    # 库面：实体 + 信封（含 refresh_token/expires_at）+ connected + 工具缓存
    row = _db_row(mcp_connector.SERVER_CODE)
    assert row is not None and row["status"] == "connected"
    assert row["endpoint"] == mcp_connector.SERVER_ENDPOINT
    assert row["encrypted"].startswith("AQAAANCM")
    plain = json.loads(unprotect(row["encrypted"]).decode("utf-8"))
    assert plain["type"] == "bearer" and plain["token"] == ACCESS_TOKEN_1
    assert plain["refresh_token"] == REFRESH_TOKEN
    assert plain["expires_at"] > int(time.time())
    tools = json.loads(row["tools_json"])
    assert {t["name"] for t in tools} == {"search_docs", "get_doc_content"}
    assert all(t["readonly"] for t in tools)

    # state 单次消费：重放同 state → 连接未完成
    replay = client.get(
        "/api/v1/connectors/tencent-docs/callback", params={"code": AUTH_CODE, "state": state}
    )
    assert replay.status_code == 200
    assert "连接未完成" in replay.text


def test_callback_bad_state(client):
    resp = client.get(
        "/api/v1/connectors/tencent-docs/callback",
        params={"code": AUTH_CODE, "state": "forged-state"},
    )
    assert resp.status_code == 200
    assert "连接未完成" in resp.text


def test_callback_token_exchange_failure(client, admin_headers, monkeypatch):
    _seed_config()
    _delete_srv()
    token_seen: List[httpx.Request] = []
    monkeypatch.setattr(
        mcp_connector,
        "http_transport_override",
        httpx.MockTransport(_token_handler(token_seen, fail=True)),
    )
    start = client.post("/api/v1/connectors/tencent-docs/start", headers=admin_headers)
    state = parse_qs(urlparse(start.json()["data"]["authorize_url"]).query)["state"][0]
    resp = client.get(
        "/api/v1/connectors/tencent-docs/callback", params={"code": AUTH_CODE, "state": state}
    )
    assert resp.status_code == 200
    assert "授权失败" in resp.text
    assert "invalid_code" not in resp.text, "上游错误详情不得透出"
    assert _db_row(mcp_connector.SERVER_CODE) is None, "换 token 失败不得落库"


# ---------------------------------------------------------------------------
# try_refresh 自动刷新
# ---------------------------------------------------------------------------


def _delete_srv() -> None:
    """删除 tencent-docs 实体行（失败路径用例前置清场用）。"""
    db = SessionLocal()
    try:
        db.execute(
            text("DELETE FROM dbo.mcp_server WHERE code = :c"),
            {"c": mcp_connector.SERVER_CODE},
        )
        db.commit()
    finally:
        db.close()


def _install_srv_with_auth(auth: dict) -> int:
    """直接造一行 tencent-docs 实体（信封 DPAPI 加密），返回 id。"""
    from app.core.dpapi import protect
    from app.models.mcp import McpServer

    db = SessionLocal()
    try:
        srv = db.query(McpServer).filter(
            McpServer.tenant_id == 1, McpServer.code == mcp_connector.SERVER_CODE
        ).first()
        if srv is None:
            srv = McpServer(
                code=mcp_connector.SERVER_CODE,
                name=mcp_connector.SERVER_NAME,
                endpoint=mcp_connector.SERVER_ENDPOINT,
            )
            db.add(srv)
            db.flush()
        srv.auth_json_encrypted = protect(json.dumps(auth, ensure_ascii=False).encode("utf-8"))
        srv.status = "unconfigured"
        db.commit()
        return int(srv.id)
    finally:
        db.close()


def test_try_refresh_exchanges_token(monkeypatch):
    _seed_config()
    srv_id = _install_srv_with_auth(
        {
            "type": "bearer",
            "token": ACCESS_TOKEN_1,
            "refresh_token": REFRESH_TOKEN,
            "expires_at": int(time.time()) - 10,  # 已过期
        }
    )
    token_seen: List[httpx.Request] = []
    monkeypatch.setattr(
        mcp_connector,
        "http_transport_override",
        httpx.MockTransport(_token_handler(token_seen, access_token=ACCESS_TOKEN_2)),
    )
    from app.models.mcp import McpServer

    db = SessionLocal()
    try:
        srv = db.get(McpServer, srv_id)
        assert mcp_connector.try_refresh(db, srv) is True
    finally:
        db.close()
    assert token_seen[0].url.params["grant_type"] == "refresh_token"
    assert token_seen[0].url.params["refresh_token"] == REFRESH_TOKEN
    row = _db_row(mcp_connector.SERVER_CODE)
    plain = json.loads(unprotect(row["encrypted"]).decode("utf-8"))
    assert plain["token"] == ACCESS_TOKEN_2
    assert plain["expires_at"] > int(time.time())


def test_try_refresh_skips_when_fresh(monkeypatch):
    _seed_config()
    srv_id = _install_srv_with_auth(
        {
            "type": "bearer",
            "token": ACCESS_TOKEN_1,
            "refresh_token": REFRESH_TOKEN,
            "expires_at": int(time.time()) + 3600,  # 远未过期
        }
    )
    token_seen: List[httpx.Request] = []
    monkeypatch.setattr(
        mcp_connector, "http_transport_override", httpx.MockTransport(_token_handler(token_seen))
    )
    from app.models.mcp import McpServer

    db = SessionLocal()
    try:
        srv = db.get(McpServer, srv_id)
        assert mcp_connector.try_refresh(db, srv) is False
    finally:
        db.close()
    assert token_seen == []


def test_test_connection_auto_refresh_then_connected(client, admin_headers, monkeypatch):
    """探测 401 → 自动 refresh 换新 token → 重探 connected（test_connection 内建重试）。"""
    _seed_config()
    _install_srv_with_auth(
        {
            "type": "bearer",
            "token": ACCESS_TOKEN_1,
            "refresh_token": REFRESH_TOKEN,
            "expires_at": int(time.time()) - 10,
        }
    )
    token_seen: List[httpx.Request] = []
    probe_seen: List[httpx.Request] = []

    # 首次 initialize 携旧 token → 401；重探携新 token → 200（handler 闭包按 token 判别）
    def probe_handler(request: httpx.Request) -> httpx.Response:
        probe_seen.append(request)
        if request.headers.get("authorization") == f"Bearer {ACCESS_TOKEN_1}":
            return httpx.Response(401, json={"error": "invalid_token"})
        return _mcp_ok_handler([], ACCESS_TOKEN_2)(request)

    monkeypatch.setattr(
        mcp_connector,
        "http_transport_override",
        httpx.MockTransport(_token_handler(token_seen, access_token=ACCESS_TOKEN_2)),
    )
    monkeypatch.setattr(mcp_probe, "transport_override", httpx.MockTransport(probe_handler))

    resp = client.post(
        f"/api/v1/mcp-servers/{_db_row(mcp_connector.SERVER_CODE)['id']}/test",
        headers=admin_headers,
    )
    assert resp.status_code == 200 and resp.json()["data"] == {"ok": True}
    assert token_seen and token_seen[0].url.params["grant_type"] == "refresh_token"
    row = _db_row(mcp_connector.SERVER_CODE)
    assert row["status"] == "connected"
    plain = json.loads(unprotect(row["encrypted"]).decode("utf-8"))
    assert plain["token"] == ACCESS_TOKEN_2
