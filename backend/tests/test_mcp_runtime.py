"""MCP 真接入测试（ADK 对照收口 #127）。

覆盖：
- 工具名映射合法化（^[a-zA-Z0-9_-]{1,64}$）与稳定排序
- build_mcp_tools fail-closed 闸：仅 connected + 已拉清单 + readonly 注册；
  schema 缺失/超限回退空 schema；同名去重
- call_tool：MockTransport 模拟 tools/call（content 提取 / isError / JSON-RPC
  错误 / 传输失败四分类映射 / 超长截断 / 服务器不存在）
- describe_call MCP 分支：注册表命中透传、参数形状校验、未命中 40001
- execute MCP 分支：成功与 McpToolError 结构化回填（对话不中断）
- chat 全链路 E2E：管理面登记+拉清单+连通 → 对话中模型发起 MCP tool_call →
  tool_start/tool_end 闭环 + tool 行落库
"""
from __future__ import annotations

import asyncio
import hashlib
import json
from types import SimpleNamespace
from typing import List

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.dpapi import protect
from app.services import llm_gateway, mcp_probe, mcp_runtime, tool_service
from app.services.llm_gateway import StreamResult, LlmUsage, ToolCall

# ---------------------------------------------------------------------------
# 水位线清理（用例级：mcp_server 行 + 本文件产生的审计行）。
# 必须逐用例清理：pytest 按字母序本文件先于 test_task_executor/test_tool_loop/
# test_web_search 运行，残留的 connected+tools_json 行会被 build_mcp_tools
# 注入后续测试的 chat 工具菜单（测试数据不得跨文件泄漏）。
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def cleanup_mcp_runtime_data():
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
        # 审计仅删本文件产出的动作（mcp.* / tool.invoke / security.injection），
        # 不碰夹具期间其他动作（如登录审计），避免误删
        db.execute(
            text("DELETE FROM dbo.audit_log WHERE id > :mark AND action IN "
                 "(N'mcp.create', N'mcp.test', N'mcp.update', N'mcp.delete', "
                 "N'tool.invoke', N'security.injection')"),
            {"mark": mark_audit},
        )
        db.commit()
    finally:
        db.close()


def _mk_server(*, code: str, status: str = "connected", tools_json: object = None,
               endpoint: str = "http://mock-mcp.local/rpc", with_auth: bool = True) -> int:
    """直插 mcp_server 测试行（ORM；auth 走 DPAPI 真信封，与生产同构）。"""
    from app.models.mcp import McpServer

    db = SessionLocal()
    try:
        srv = McpServer(
            code=code,
            name=f"MCP 测试 {code}",
            endpoint=endpoint,
            auth_json_encrypted=(
                protect(json.dumps({"type": "bearer", "token": "tok-127"}).encode("utf-8"))
                if with_auth else None
            ),
            status=status,
            tools_json=json.dumps(tools_json, ensure_ascii=False) if tools_json is not None else None,
        )
        db.add(srv)
        db.commit()
        return srv.id
    finally:
        db.close()


def _registry() -> dict:
    return {"mcp_demo-srv_get_weather": {
        "server_id": 1, "server_code": "demo-srv", "tool_name": "get_weather"}}


# ---------------------------------------------------------------------------
# 1. 工具名映射（纯函数）
# ---------------------------------------------------------------------------


class TestSanitizeExternalName:
    def test_basic(self):
        assert mcp_runtime.sanitize_external_name("demo-srv", "get_weather") == \
            "mcp_demo-srv_get_weather"

    def test_illegal_chars_replaced(self):
        out = mcp_runtime.sanitize_external_name("服务器 1", "查 询.天气")
        assert out.startswith("mcp_")
        assert all(ch.isascii() for ch in out), "非法字符须全部替换"

    def test_length_capped_64(self):
        out = mcp_runtime.sanitize_external_name("s" * 40, "t" * 40)
        assert len(out) <= 64

    def test_empty_fallback(self):
        assert mcp_runtime.sanitize_external_name("", "").startswith("mcp_")


# ---------------------------------------------------------------------------
# 2. build_mcp_tools（fail-closed 闸 + 稳定排序）
# ---------------------------------------------------------------------------


class TestBuildMcpTools:
    def test_readonly_only_registered_with_schema(self):
        srv_id = _mk_server(code="mcp-t127-a", tools_json=[
            {"name": "get_weather", "description": "查询天气", "readonly": True,
             "input_schema": {"type": "object", "properties": {
                 "city": {"type": "string"}}, "required": ["city"]}},
            {"name": "delete_record", "description": "删除记录", "readonly": True and False},
        ])
        db = SessionLocal()
        try:
            tools, registry = mcp_runtime.build_mcp_tools(db)
        finally:
            db.close()
        names = [t["function"]["name"] for t in tools]
        assert f"mcp_mcp-t127-a_get_weather" in names
        assert all("delete_record" not in n for n in names), "写类工具不得注册"
        entry = registry[f"mcp_mcp-t127-a_get_weather"]
        assert entry["server_id"] == srv_id
        assert entry["tool_name"] == "get_weather"
        schema = [t for t in tools if t["function"]["name"].endswith("get_weather")][0]["function"]["parameters"]
        assert schema["required"] == ["city"]

    def test_unconnected_or_no_cache_skipped(self):
        _mk_server(code="mcp-t127-b", status="unconfigured", tools_json=[
            {"name": "get_x", "readonly": True}])
        _mk_server(code="mcp-t127-c", status="connected", tools_json=None)
        db = SessionLocal()
        try:
            tools, registry = mcp_runtime.build_mcp_tools(db)
        finally:
            db.close()
        assert all("t127-b" not in n and "t127-c" not in n
                   for n in [t["function"]["name"] for t in (tools or [])])

    def test_schema_missing_or_oversize_fallback(self):
        _mk_server(code="mcp-t127-d", tools_json=[
            {"name": "get_a", "readonly": True},                       # 无 input_schema
            {"name": "get_b", "readonly": True, "input_schema": {"type": "object", "properties": {
                f"{'x' * 30}{i}": {"type": "string"} for i in range(80)}}},  # 序列化超 2000
        ])
        db = SessionLocal()
        try:
            tools, _ = mcp_runtime.build_mcp_tools(db)
        finally:
            db.close()
        by_name = {t["function"]["name"]: t for t in tools}
        assert by_name["mcp_mcp-t127-d_get_a"]["function"]["parameters"] == {
            "type": "object", "properties": {}, "required": []}
        assert by_name["mcp_mcp-t127-d_get_b"]["function"]["parameters"]["properties"] == {}

    def test_stable_sort_and_dedup(self):
        _mk_server(code="mcp-t127-e", tools_json=[
            {"name": "get_z", "readonly": True},
            {"name": "get_a", "readonly": True},
            {"name": "get_a", "readonly": True},   # 同名重复 → 去重
        ])
        db = SessionLocal()
        try:
            tools, registry = mcp_runtime.build_mcp_tools(db)
        finally:
            db.close()
        names = [t["function"]["name"] for t in tools if "t127-e" in t["function"]["name"]]
        assert names == sorted(names)
        assert names.count("mcp_mcp-t127-e_get_a") == 1
        assert len([k for k in registry if k.startswith("mcp_mcp-t127-e_")]) == 2

    def test_cross_server_collision_resolved_with_suffix(self):
        # 下划线歧义碰撞构造：srv1 code="a_b" tool="c" 与 srv2 code="a" tool="b_c"
        # 均清洗为 mcp_a_b_c → 后到者带 sha1 后缀，两者都注册、路由各自正确
        srv1_id = _mk_server(code="a_b", tools_json=[
            {"name": "c", "description": "srv1 工具", "readonly": True}])
        srv2_id = _mk_server(code="a", tools_json=[
            {"name": "b_c", "description": "srv2 工具", "readonly": True}])
        db = SessionLocal()
        try:
            tools, registry = mcp_runtime.build_mcp_tools(db)
        finally:
            db.close()
        assert tools is not None
        names = [t["function"]["name"] for t in tools]
        assert "mcp_a_b_c" in names, "先到者保留原名"
        expected_suffix = "mcp_a_b_c"[:55] + "_" + hashlib.sha1(b"a:b_c").hexdigest()[:8]
        assert expected_suffix in names, "后到者带 sha1 后缀注册（不再丢弃）"
        assert len(expected_suffix) <= 64
        assert registry["mcp_a_b_c"] == {
            "server_id": srv1_id, "server_code": "a_b", "tool_name": "c"}
        assert registry[expected_suffix] == {
            "server_id": srv2_id, "server_code": "a", "tool_name": "b_c"}

    def test_empty_cache_and_all_writeonly_yield_nothing(self):
        _mk_server(code="mcp-t127-f", tools_json=[])
        _mk_server(code="mcp-t127-g", tools_json=[
            {"name": "delete_all", "description": "删除", "readonly": False}])
        db = SessionLocal()
        try:
            tools, registry = mcp_runtime.build_mcp_tools(db)
        finally:
            db.close()
        assert all("t127-f" not in n and "t127-g" not in n
                   for n in [t["function"]["name"] for t in (tools or [])])
        assert all(not k.startswith(("mcp_mcp-t127-f_", "mcp_mcp-t127-g_")) for k in registry)


# ---------------------------------------------------------------------------
# 3. call_tool（MockTransport 模拟 tools/call）
# ---------------------------------------------------------------------------


def _tool_call_result(content: list, *, is_error: bool = False,
                      structured: dict = None) -> dict:
    result: dict = {"content": content, "isError": is_error}
    if structured is not None:
        result["structuredContent"] = structured
    return result


class TestCallTool:
    def test_ok_extracts_text(self, monkeypatch):
        srv_id = _mk_server(code="mcp-t127-cta")

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8"))
            assert body["method"] == "tools/call"
            assert body["params"]["name"] == "get_weather"
            assert body["params"]["arguments"] == {"city": "宁波"}
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result":
                _tool_call_result([{"type": "text", "text": "晴 25°C"},
                                   {"type": "text", "text": "湿度 60%"}])})

        monkeypatch.setattr(mcp_probe, "transport_override", httpx.MockTransport(handler))
        text_out, count = mcp_runtime.call_tool(srv_id, "get_weather", {"city": "宁波"}, 60.0)
        assert text_out == "晴 25°C\n湿度 60%"
        assert count == 2

    def test_structured_content_appended(self, monkeypatch):
        srv_id = _mk_server(code="mcp-t127-ctb")
        monkeypatch.setattr(mcp_probe, "transport_override", httpx.MockTransport(
            lambda req: httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result":
                _tool_call_result([], structured={"temp": 25})})))
        text_out, count = mcp_runtime.call_tool(srv_id, "get_weather", {}, 60.0)
        assert '"temp"' in text_out and "25" in text_out
        assert count >= 1

    def test_is_error_mapped(self, monkeypatch):
        srv_id = _mk_server(code="mcp-t127-ctc")
        monkeypatch.setattr(mcp_probe, "transport_override", httpx.MockTransport(
            lambda req: httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result":
                _tool_call_result([{"type": "text", "text": "缺少参数 city"}], is_error=True)})))
        with pytest.raises(mcp_runtime.McpToolError) as ei:
            mcp_runtime.call_tool(srv_id, "get_weather", {}, 60.0)
        assert ei.value.code == 50000 and not ei.value.retryable
        assert "缺少参数" in ei.value.message

    def test_jsonrpc_error_protocol(self, monkeypatch):
        srv_id = _mk_server(code="mcp-t127-ctd")
        monkeypatch.setattr(mcp_probe, "transport_override", httpx.MockTransport(
            lambda req: httpx.Response(200, json={"jsonrpc": "2.0", "id": 1,
                                                  "error": {"code": -32602, "message": "bad"}})))
        with pytest.raises(mcp_runtime.McpToolError) as ei:
            mcp_runtime.call_tool(srv_id, "get_weather", {}, 60.0)
        assert ei.value.code == 50000 and not ei.value.retryable

    def test_unreachable_retryable(self, monkeypatch):
        srv_id = _mk_server(code="mcp-t127-cte")

        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused")

        monkeypatch.setattr(mcp_probe, "transport_override", httpx.MockTransport(handler))
        with pytest.raises(mcp_runtime.McpToolError) as ei:
            mcp_runtime.call_tool(srv_id, "get_weather", {}, 60.0)
        assert ei.value.code == 50401 and ei.value.retryable is True

    def test_long_text_truncated(self, monkeypatch):
        srv_id = _mk_server(code="mcp-t127-ctf")
        big = "字" * (settings.tool_result_max_chars + 1000)
        monkeypatch.setattr(mcp_probe, "transport_override", httpx.MockTransport(
            lambda req: httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result":
                _tool_call_result([{"type": "text", "text": big}])})))
        text_out, _ = mcp_runtime.call_tool(srv_id, "get_weather", {}, 60.0)
        assert len(text_out) <= settings.tool_result_max_chars
        assert "已截断" in text_out

    def test_server_missing(self):
        with pytest.raises(mcp_runtime.McpToolError) as ei:
            mcp_runtime.call_tool(99999999, "get_weather", {}, 60.0)
        assert ei.value.code == 40401


# ---------------------------------------------------------------------------
# 4. describe_call MCP 分支
# ---------------------------------------------------------------------------


class TestDescribeCallMcp:
    def test_hit_passthrough(self):
        tc = ToolCall(id="call_1", name="mcp_demo-srv_get_weather",
                      arguments_raw='{"city": "宁波"}')
        preview = tool_service.describe_call(None, tc, _registry())
        assert preview.mcp == _registry()["mcp_demo-srv_get_weather"]
        assert preview.args == {"city": "宁波"}
        assert "MCP 工具" in preview.display and "get_weather" in preview.display
        assert preview.pre_error is None

    def test_bad_args_json(self):
        tc = ToolCall(id="call_1", name="mcp_demo-srv_get_weather", arguments_raw="{bad")
        preview = tool_service.describe_call(None, tc, _registry())
        assert preview.pre_error and preview.pre_error["code"] == 40001
        assert preview.mcp is None

    def test_args_non_dict(self):
        tc = ToolCall(id="call_1", name="mcp_demo-srv_get_weather", arguments_raw="[1,2]")
        preview = tool_service.describe_call(None, tc, _registry())
        assert preview.pre_error and preview.pre_error["code"] == 40001

    def test_miss_falls_to_unknown(self):
        tc = ToolCall(id="call_1", name="mcp_other_srv_tool", arguments_raw="{}")
        preview = tool_service.describe_call(None, tc, _registry())
        assert preview.pre_error and preview.pre_error["message"] == "工具不存在"


# ---------------------------------------------------------------------------
# 5. execute MCP 分支（真实 db + 审计落库）
# ---------------------------------------------------------------------------


class TestExecuteMcp:
    def test_execute_ok_and_error(self, monkeypatch):
        srv_id = _mk_server(code="mcp-t127-exa")
        entry = {"server_id": srv_id, "server_code": "mcp-t127-exa", "tool_name": "get_weather"}
        user = SimpleNamespace(id=1, tenant_id=1, username="admin", permissions={"agent:chat"})

        def ok_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result":
                _tool_call_result([{"type": "text", "text": "宁波 晴 25°C"}])})

        monkeypatch.setattr(mcp_probe, "transport_override", httpx.MockTransport(ok_handler))
        preview = tool_service.CallPreview(
            name="mcp_mcp-t127-exa_get_weather", args={"city": "宁波"},
            display="正在调用 MCP 工具 get_weather…", args_public={"city": "宁波"}, mcp=entry,
        )
        db = SessionLocal()
        try:
            outcome = asyncio.run(tool_service.execute(db, user, 999902, preview))
        finally:
            db.close()
        assert outcome.status == "ok"
        assert "宁波 晴 25°C" in outcome.content_for_llm
        assert outcome.row_count == 1

        def fail_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused")

        monkeypatch.setattr(mcp_probe, "transport_override", httpx.MockTransport(fail_handler))
        db = SessionLocal()
        try:
            outcome_err = asyncio.run(tool_service.execute(db, user, 999902, preview))
        finally:
            db.close()
        assert outcome_err.status == "error"
        assert outcome_err.error["code"] == 50401
        assert json.loads(outcome_err.content_for_llm)["error"]["retryable"] is True


# ---------------------------------------------------------------------------
# 6. chat 全链路 E2E（管理面登记 → 拉清单 → 对话中 MCP tool_call 闭环）
# ---------------------------------------------------------------------------


class _ScriptedGateway:
    """与 model 无关的脚本网关（E2E 用；行为队列逐次弹出）。"""

    def __init__(self) -> None:
        self.behaviors: list = []

    def set(self, behaviors: list) -> None:
        self.behaviors = list(behaviors)

    async def call(self, *, model, messages, on_delta, **kwargs) -> StreamResult:
        behavior = self.behaviors.pop(0) if self.behaviors else ("默认回复", 10, 5)
        if isinstance(behavior, StreamResult):
            return behavior
        if isinstance(behavior, Exception):
            raise behavior
        text_out, t_in, t_out = behavior
        for piece in text_out:
            await on_delta(piece)
        return StreamResult(text=text_out, usage=LlmUsage(prompt_tokens=t_in,
                                                          completion_tokens=t_out),
                            latency_ms=7)


def _tools_list_handler(seen: List[httpx.Request]):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = json.loads(request.content.decode("utf-8"))
        if body["method"] == "initialize":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {
                "protocolVersion": "2025-03-26", "capabilities": {},
                "serverInfo": {"name": "mock", "version": "0.1"}}})
        if body["method"] == "tools/list":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {"tools": [
                {"name": "get_weather", "description": "查询城市天气",
                 "inputSchema": {"type": "object", "properties": {
                     "city": {"type": "string"}}, "required": ["city"]}},
            ]}})
        if body["method"] == "tools/call":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result":
                _tool_call_result([{"type": "text", "text": "宁波今日晴，25°C，东南风 3 级"}])})
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1,
                                         "error": {"code": -32601, "message": "x"}})

    return handler


def test_chat_e2e_mcp_tool_roundtrip(client: TestClient, admin_headers, demo_headers,
                                     monkeypatch):
    from tests.test_chat import parse_sse

    seen: List[httpx.Request] = []
    monkeypatch.setattr(mcp_probe, "transport_override", httpx.MockTransport(_tools_list_handler(seen)))

    # 管理面：登记 → 连通测试（status→connected）→ 拉清单（tools_json 缓存含 schema）
    resp = client.post("/api/v1/mcp-servers", json={
        "code": "mcp-t127-e2e", "name": "E2E MCP", "endpoint": "http://mock-mcp.local/rpc",
        "auth": {"type": "bearer", "token": "tok-127"}}, headers=admin_headers)
    assert resp.status_code == 200, resp.text
    srv_id = resp.json()["data"]["id"]
    assert client.post(f"/api/v1/mcp-servers/{srv_id}/test", headers=admin_headers).json()["data"]["ok"] is True
    tools_resp = client.get(f"/api/v1/mcp-servers/{srv_id}/tools", headers=admin_headers)
    assert tools_resp.status_code == 200
    cached = json.loads(SessionLocal().execute(
        text("SELECT tools_json FROM dbo.mcp_server WHERE id = :id"), {"id": srv_id}
    ).scalar())
    assert cached[0]["input_schema"]["required"] == ["city"]

    # 对话链路：mock 网关第一轮发起 MCP tool_call，第二轮基于结果作答
    fake = _ScriptedGateway()
    fake.set([
        StreamResult(text="", usage=LlmUsage(10, 0), latency_ms=5, tool_calls=[
            ToolCall(id="call_mcp_1", name="mcp_mcp-t127-e2e_get_weather",
                     arguments_raw='{"city": "宁波"}'),
        ]),
        ("根据查询：宁波今日晴，25°C。", 100, 20),
    ])
    monkeypatch.setattr(llm_gateway, "stream_chat_completion", fake.call)

    resp = client.post("/api/v1/chat/completions",
                       json={"agent_code": "general-agent", "input": "宁波天气如何"},
                       headers=demo_headers)
    assert resp.status_code == 200, resp.text
    events = parse_sse(resp.text.splitlines())

    starts = [e for e in events if e["event"] == "tool_start"]
    ends = [e for e in events if e["event"] == "tool_end"]
    assert starts and starts[0]["data"]["tool"] == "mcp_mcp-t127-e2e_get_weather"
    assert "MCP 工具" in starts[0]["data"]["display"]
    assert ends and ends[0]["data"]["status"] == "ok"
    assert ends[0]["data"]["row_count"] == 1
    deltas = [e for e in events if e["event"] == "delta"]
    full_text = "".join(d["data"]["content"] for d in deltas)
    assert "宁波今日晴" in full_text, "模型须基于 MCP 结果作答"
    assert any(e["event"] == "done" for e in events)
    rpc_methods = [json.loads(r.content.decode("utf-8")).get("method") for r in seen]
    assert "tools/call" in rpc_methods, "须真实发起 tools/call"
