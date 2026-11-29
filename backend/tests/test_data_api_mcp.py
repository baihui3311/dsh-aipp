"""043 数据 API + MCP 连接测试（设计稿 20261002 §8）。

口径：
- 不打真实目标库：invoke 只测闸前分支（总开关/pending/停用/未授权/限流不在此测——
  限流为中间件面）；MCP 数据面只测信封与闸（initialize/tools/list/归属/停用）；
- 测试数据统一 test. 前缀，按精确 id 清理（严禁宽前缀删共享库）。
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.datasource import Datasource, DatasourceView
from app.models.rbac import SysUser
from app.services import data_api_service, mcp_conn_service

TEST_DS_CODE = "test-ds-043"
TEST_VIEW = "dbo.v_test_043"
TEST_API_CODE = "test-api-043"
TEST_CONN_CODE = "test-conn-043"


@pytest.fixture()
def test_ds():
    """测试数据源 + 视图（幂等：先清上次运行残留；按精确 code 清理）。"""
    db = SessionLocal()
    old = db.query(Datasource).filter(
        Datasource.tenant_id == 1, Datasource.code == TEST_DS_CODE).first()
    if old is not None:
        db.query(data_api_service.DataApi).filter(
            data_api_service.DataApi.datasource_id == old.id).delete()
        db.query(DatasourceView).filter(
            DatasourceView.datasource_id == old.id).delete()
        db.delete(old)
        db.commit()
    old_api = db.query(data_api_service.DataApi).filter(
        data_api_service.DataApi.tenant_id == 1,
        data_api_service.DataApi.code == TEST_API_CODE).first()
    if old_api is not None:
        db.delete(old_api)
        db.commit()
    ds = Datasource(
        tenant_id=1, name="测试数据源043", code=TEST_DS_CODE, type="mssql",
        host="127.0.0.1", port=1433, database_name="M10AIAgent", auth_type="sql",
        username="sa", conn_json_encrypted="AA==", readonly=True, status="untested",
    )
    db.add(ds)
    db.flush()
    view = DatasourceView(
        tenant_id=1, datasource_id=ds.id, view_name=TEST_VIEW,
        display_name="测试视图043", columns_json=json.dumps(
            [{"name": "FStockId", "data_type": "nvarchar"}, {"name": "FQty", "data_type": "decimal"}]),
        scope_column_json=json.dumps({"stock": "FStockId"}),
        status="active",
    )
    db.add(view)
    db.commit()
    yield {"ds_id": int(ds.id), "view_id": int(view.id)}
    db.query(data_api_service.DataApi).filter(
        data_api_service.DataApi.datasource_id == ds.id).delete()
    db.delete(view)
    db.delete(ds)
    db.commit()
    db.close()


@pytest.fixture()
def test_api(test_ds):
    db = SessionLocal()
    admin = db.query(SysUser).filter(SysUser.username == "admin").first()
    row = data_api_service.DataApi(  # noqa: SLF001  测试直建行，走 ORM
        tenant_id=1, code=TEST_API_CODE, name="测试接口043",
        source_type="view", datasource_id=test_ds["ds_id"], view_id=test_ds["view_id"],
        params_json="[]", method="GET", max_rows=100, status="pending",
        created_source="manual", created_by=admin.id,
    )
    db.add(row)
    db.commit()
    yield row
    db.delete(row)
    db.commit()
    db.close()


@pytest.fixture()
def test_conn():
    """demo 归属的测试连接（scope 指向不存在的视图 → 生效集为空，fail-closed）。"""
    db = SessionLocal()
    admin = db.query(SysUser).filter(SysUser.username == "admin").first()
    demo = db.query(SysUser).filter(SysUser.username == "demo").first()
    row = mcp_conn_service.McpConnection(
        tenant_id=1, code=TEST_CONN_CODE, name="测试连接043",
        owner_user_id=demo.id, scope_json=json.dumps({"view_ids": [99999901]}),
        max_rows=100, status="active", created_source="manual", created_by=admin.id,
    )
    db.add(row)
    db.commit()
    yield row
    db.delete(row)
    db.commit()
    db.close()
    mcp_conn_service.invalidate_scope_cache()


# ---------------------------------------------------------------------------
# 数据 API
# ---------------------------------------------------------------------------


def test_data_api_create_requires_pending(client, admin_headers, test_ds):
    resp = client.post("/api/v1/data-apis", headers=admin_headers, json={
        "name": "测试接口043b", "code": "test-api-043b", "source_type": "view",
        "datasource_id": test_ds["ds_id"], "view_id": test_ds["view_id"],
    })
    assert resp.status_code == 200
    body = resp.json()["data"]
    assert body["status"] == "pending"
    assert body["endpoint"] == "/api/v1/open/data/test-api-043b"


def test_data_api_review_state_machine(client, admin_headers, test_api):
    resp = client.post(f"/api/v1/data-apis/{test_api.id}/review", headers=admin_headers,
                       json={"action": "approve"})
    assert resp.status_code == 200
    assert resp.json()["data"]["status"] == "active"
    resp = client.post(f"/api/v1/data-apis/{test_api.id}/disable", headers=admin_headers)
    assert resp.json()["data"]["status"] == "disabled"
    resp = client.post(f"/api/v1/data-apis/{test_api.id}/enable", headers=admin_headers)
    assert resp.json()["data"]["status"] == "active"


def test_data_api_invoke_pending_rejected(client, admin_headers, test_api):
    resp = client.get(f"/api/v1/open/data/{TEST_API_CODE}", headers=admin_headers)
    assert resp.status_code == 400
    assert resp.json()["code"] == 40001
    assert "未审核" in resp.json()["message"]


def test_data_api_invoke_disabled_404(client, admin_headers, test_api):
    db = SessionLocal()
    row = db.query(data_api_service.DataApi).filter(
        data_api_service.DataApi.code == TEST_API_CODE).first()
    row.status = "disabled"
    db.commit()
    db.close()
    resp = client.get(f"/api/v1/open/data/{TEST_API_CODE}", headers=admin_headers)
    assert resp.status_code == 404


def test_data_api_invoke_requires_grant(client, demo_headers, test_api):
    """非 manage 用户无 invoke 权限点 → 40301（demo 角色无 dataapi:invoke）。"""
    db = SessionLocal()
    row = db.query(data_api_service.DataApi).filter(
        data_api_service.DataApi.code == TEST_API_CODE).first()
    row.status = "active"
    db.commit()
    db.close()
    resp = client.get(f"/api/v1/open/data/{TEST_API_CODE}", headers=demo_headers)
    assert resp.status_code == 403


def test_data_api_manage_exempts_grant_gate(client, admin_headers, test_api):
    """manage 豁免第二道闸——但 view 查询会打目标库，此处只断言不因授权 403（错误码≠40301 即视为过闸）。"""
    db = SessionLocal()
    row = db.query(data_api_service.DataApi).filter(
        data_api_service.DataApi.code == TEST_API_CODE).first()
    row.status = "active"
    db.commit()
    db.close()
    resp = client.get(f"/api/v1/open/data/{TEST_API_CODE}", headers=admin_headers)
    # 目标库不可达/超时/内部错误均可（测试环境无真实 ERP）；唯独不能是 40301/40001 审核闸
    assert resp.json()["code"] not in (40301, 40001)


def test_data_api_view_unregistered_auto_disabled(client, admin_headers, test_ds, test_api):
    db = SessionLocal()
    row = db.query(data_api_service.DataApi).filter(
        data_api_service.DataApi.code == TEST_API_CODE).first()
    row.status = "active"
    view = db.get(DatasourceView, test_ds["view_id"])
    view.status = "unregistered"
    db.commit()
    db.close()
    resp = client.get(f"/api/v1/open/data/{TEST_API_CODE}", headers=admin_headers)
    body = resp.json()
    assert body["code"] == 40401
    db = SessionLocal()
    row = db.query(data_api_service.DataApi).filter(
        data_api_service.DataApi.code == TEST_API_CODE).first()
    assert row.status == "disabled"
    row.status = "pending"  # 还原供 fixture 清理语义一致
    view = db.get(DatasourceView, test_ds["view_id"])
    view.status = "active"
    db.commit()
    db.close()


def test_data_api_code_conflict(client, admin_headers, test_ds, test_api):
    resp = client.post("/api/v1/data-apis", headers=admin_headers, json={
        "name": "重名043", "code": TEST_API_CODE, "source_type": "view",
        "datasource_id": test_ds["ds_id"], "view_id": test_ds["view_id"],
    })
    assert resp.status_code == 409


def test_data_api_requires_manage(client, demo_headers):
    resp = client.get("/api/v1/data-apis", headers=demo_headers)
    assert resp.status_code == 403


def test_data_api_grants_overwrite(client, admin_headers, test_api):
    db = SessionLocal()
    demo = db.query(SysUser).filter(SysUser.username == "demo").first()
    db.close()
    resp = client.put(f"/api/v1/data-apis/{test_api.id}/grants", headers=admin_headers,
                      json={"user_ids": [demo.id]})
    assert resp.json()["data"]["granted"] == 1
    resp = client.get(f"/api/v1/data-apis/{test_api.id}/grants", headers=admin_headers)
    assert resp.json()["data"]["items"][0]["username"] == "demo"
    resp = client.put(f"/api/v1/data-apis/{test_api.id}/grants", headers=admin_headers,
                      json={"user_ids": []})
    assert resp.json()["data"]["granted"] == 0


# ---------------------------------------------------------------------------
# MCP 连接
# ---------------------------------------------------------------------------


def test_mcp_conn_list_requires_manage(client, demo_headers):
    resp = client.get("/api/v1/mcp-connections", headers=demo_headers)
    assert resp.status_code == 403


def test_mcp_conn_effective_scope_fail_closed(test_conn):
    """作用域指向不存在视图 → 生效集为空（不放全量）。"""
    db = SessionLocal()
    eff = mcp_conn_service.effective_scope(db, test_conn)
    db.close()
    assert eff["views"] == [] and eff["templates"] == []


def test_admin_delegated_conn_for_business_user(client, admin_headers, test_ds):
    """核心口径（2026-10-02 需求）：admin 为无数据源权限的业务用户开连接——
    生效集锚定创建者（admin）可见集，业务用户 owner 也能拿到工具。"""
    from app.core.database import SessionLocal as SL
    from app.models.rbac import SysUser as SU
    from app.services import mcp_conn_service as M
    from app.services.user_service import build_current_user

    db = SL()
    demo = db.query(SU).filter(SU.username == "demo").first()
    admin = db.query(SU).filter(SU.username == "admin").first()
    demo_cu = build_current_user(db, demo, jti="t")
    admin_cu = build_current_user(db, admin, jti="t")
    # demo 无数据源权限 → 自身可见集为空
    from app.services.datasource_service import granted_ds_ids
    assert granted_ds_ids(db, demo_cu) == set()
    out, plaintext, removed = M.create_conn(
        db, name="FT 代开", code="ft-deleg-043", owner_user_id=demo.id,
        scope={"datasource_ids": [test_ds["ds_id"]], "view_ids": [test_ds["view_id"]],
               "template_codes": [], "allow_table_direct": False},
        operator=admin_cu, ip="t", expire_days=7, created_source="manual",
    )
    row = M._get_or_404(db, out["id"])
    eff = M.effective_scope(db, row)
    assert len(eff["views"]) == 1  # admin 圈定的视图对业务用户 owner 生效
    assert removed == []
    db.delete(row)
    db.commit()
    db.close()
    M.invalidate_scope_cache()


def test_mcp_conn_self_service_gate(client, demo_headers):
    """自助开连接（sys_config 默认 1）→ 成功且 owner=self；明文 Key 仅本次。"""
    resp = client.post("/api/v1/me/mcp-connections", headers=demo_headers, json={})
    assert resp.status_code == 200
    body = resp.json()["data"]
    assert body["api_key_once"]
    assert body["has_key"] is True
    assert body["created_source"] == "self"
    # 吊销
    resp = client.post(f"/api/v1/me/mcp-connections/{body['id']}/revoke", headers=demo_headers)
    assert resp.json()["data"]["status"] == "disabled"


def test_mcp_server_no_auth_401(client, test_conn):
    resp = client.post(f"/api/v1/mcp/srv/{TEST_CONN_CODE}", json={
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {}},
    })
    assert resp.status_code == 401
    assert resp.json()["code"] == 40102


def test_mcp_server_initialize(client, demo_headers, test_conn):
    resp = client.post(f"/api/v1/mcp/srv/{TEST_CONN_CODE}", headers=demo_headers, json={
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {}},
    })
    assert resp.status_code == 200
    result = resp.json()["result"]
    assert result["protocolVersion"] == "2025-03-26"
    assert result["serverInfo"]["name"] == "m10-agent"
    assert "tools" in result["capabilities"]


def test_mcp_server_unknown_method(client, demo_headers, test_conn):
    resp = client.post(f"/api/v1/mcp/srv/{TEST_CONN_CODE}", headers=demo_headers, json={
        "jsonrpc": "2.0", "id": 2, "method": "resources/list",
    })
    assert resp.json()["error"]["code"] == -32601


def test_mcp_server_wrong_owner_rejected(client, demo_headers):
    """非 owner 且无 mcpconn:manage → -32001（demo 调 admin 归属的连接）。"""
    db = SessionLocal()
    admin = db.query(SysUser).filter(SysUser.username == "admin").first()
    row = mcp_conn_service.McpConnection(
        tenant_id=1, code="test-conn-admin-043", name="管理员连接",
        owner_user_id=admin.id, scope_json="{}", max_rows=100,
        status="active", created_source="manual", created_by=admin.id,
    )
    db.add(row)
    db.commit()
    try:
        resp = client.post("/api/v1/mcp/srv/test-conn-admin-043", headers=demo_headers, json={
            "jsonrpc": "2.0", "id": 3, "method": "tools/list",
        })
        assert resp.json()["error"]["code"] == -32001
    finally:
        db.delete(row)
        db.commit()
        db.close()


def test_mcp_server_tools_list_empty_scope(client, demo_headers, test_conn):
    resp = client.post(f"/api/v1/mcp/srv/{TEST_CONN_CODE}", headers=demo_headers, json={
        "jsonrpc": "2.0", "id": 4, "method": "tools/list",
    })
    result = resp.json()["result"]
    assert result["tools"] == []


def test_mcp_server_tools_call_out_of_scope(client, demo_headers, test_conn):
    resp = client.post(f"/api/v1/mcp/srv/{TEST_CONN_CODE}", headers=demo_headers, json={
        "jsonrpc": "2.0", "id": 5, "method": "tools/call",
        "params": {"name": "query_view", "arguments": {"view_id": 99999901}},
    })
    result = resp.json()["result"]
    assert result["isError"] is True


# ---------------------------------------------------------------------------
# 对话工具闸
# ---------------------------------------------------------------------------


def test_readonly_guard_strips_new_write_tools():
    from app.services import chat_service, tool_service

    tools = [
        tool_service.build_data_api_tool_schema(),
        tool_service.build_mcp_conn_tool_schema(),
        tool_service.build_read_skill_tool_schema(),
    ]
    stripped, scene = chat_service._apply_readonly_guard(tools, None)
    names = {t["function"]["name"] for t in (stripped or [])}
    assert tool_service.DATA_API_TOOL_NAME not in names
    assert tool_service.MCP_CONN_TOOL_NAME not in names
    assert "read_skill" in names


def test_agent_flag_roundtrip(client, admin_headers):
    """api_write_enabled / mcp_write_enabled 经 PUT /agents 落库并回读。"""
    from app.models.agent import Agent

    db = SessionLocal()
    from app.models.agent import AgentVersion

    for stale in db.query(Agent).filter(Agent.tenant_id == 1, Agent.code == "test-agent-043").all():
        db.query(AgentVersion).filter(AgentVersion.agent_id == stale.id).delete()
        db.delete(stale)
    db.commit()
    db.close()
    resp = client.post("/api/v1/agents", headers=admin_headers, json={
        "code": "test-agent-043", "name": "测试智能体043",
        "system_prompt": "你是测试助手",
    })
    assert resp.status_code == 200, resp.text
    agent = resp.json()["data"]
    agent_id = agent["id"]
    try:
        resp = client.put(f"/api/v1/agents/{agent_id}", headers=admin_headers, json={
            "api_write_enabled": True, "mcp_write_enabled": True,
        })
        assert resp.status_code == 200, resp.text
        body = resp.json()["data"]
        assert body["api_write_enabled"] is True
        assert body["mcp_write_enabled"] is True
    finally:
        db = SessionLocal()
        db.query(AgentVersion).filter(AgentVersion.agent_id == agent_id).delete()
        stale = db.get(Agent, agent_id)
        if stale is not None:
            db.delete(stale)
        db.commit()
        db.close()


def test_tool_schema_shapes():
    from app.services import tool_service

    schema = tool_service.build_data_api_tool_schema()["function"]
    assert schema["name"] == "save_data_api"
    assert schema["parameters"]["required"] == ["name", "code", "source_type", "datasource_id"]
    schema = tool_service.build_mcp_conn_tool_schema()["function"]
    assert schema["name"] == "save_mcp_connection"
