"""迭代 4 工具链测试共享辅助（非测试文件，pytest 不收集）。

内容：
- ToolGateway：支持 tool_calls 脚本回放的 mock 网关（替代 llm_gateway.stream_chat_completion）
- ensure_erp_smoke_view：ERP 侧 v_agent_smoke 幂等代建（同 test_views_preview 口径）
- register_tool_datasource：测试数据源 + 注册 smoke 视图（API 全链路，快照齐全）
- parse_sse / post_sse / scalar / rows：SSE 解析与库查询辅助
"""
from __future__ import annotations

import json
from typing import List, Optional

import pyodbc
from sqlalchemy import text

from app.core.config import settings
from app.core.database import SessionLocal
from app.services.llm_gateway import LlmUsage, StreamResult, ToolCall

CHAT_URL = "/api/v1/chat/completions"
SMOKE_VIEW = "dbo.v_agent_smoke"
MANY_VIEW = "dbo.v_agent_many"


def _erp_admin_conn() -> pyodbc.Connection:
    connect_str = (
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={settings.erp_server};"
        f"DATABASE={settings.erp_database};"
        f"UID={settings.app_db_user};"
        f"PWD={settings.app_db_password};"
        "Encrypt=no;TrustServerCertificate=yes;"
    )
    return pyodbc.connect(connect_str, autocommit=True, timeout=15)


def erp_reachable() -> bool:
    """ERP 数据源可达性探测（本机化口径：不可达时 ERP 依赖用例整体 SKIP）。"""
    try:
        conn = _erp_admin_conn()
    except Exception:
        return False
    conn.close()
    return True


def ensure_erp_smoke_view() -> None:
    """ERP 侧 v_agent_smoke（100 行小视图）幂等代建（同 test_views_preview 口径）。

    本机化口径：ERP 不可达时 SKIP 整组用例（fixture 内 skip），MSSQL 环境照旧连。
    """
    if not erp_reachable():
        import pytest
        pytest.skip("ERP 数据源不可达（本机化环境），ERP 依赖用例跳过")
    conn = _erp_admin_conn()
    try:
        conn.cursor().execute(
            "IF OBJECT_ID(N'dbo.v_agent_smoke', N'V') IS NULL "
            "EXEC(N'CREATE VIEW dbo.v_agent_smoke AS "
            "SELECT TOP (100) t.name AS table_name, SCHEMA_NAME(t.schema_id) AS schema_name, "
            "t.create_date AS created_at FROM sys.tables t')"
        )
    finally:
        conn.close()


def ensure_erp_many_view() -> None:
    """ERP 侧 v_agent_many（5000 行）幂等代建（D-BE-01 数据驱动截断实证素材）。"""
    if not erp_reachable():
        import pytest
        pytest.skip("ERP 数据源不可达（本机化环境），ERP 依赖用例跳过")
    conn = _erp_admin_conn()
    try:
        conn.cursor().execute(
            "IF OBJECT_ID(N'dbo.v_agent_many', N'V') IS NULL "
            "EXEC(N'CREATE VIEW dbo.v_agent_many AS "
            "SELECT TOP (5000) c.name AS column_name, o.name AS object_name "
            "FROM sys.all_columns c CROSS JOIN sys.all_objects o')"
        )
    finally:
        conn.close()


class ToolGateway:
    """按调用序回放行为的 mock 网关。行为元素：
    - {"type": "text", "text": str, ...} → 逐字 delta 后成功返回（无 tool_calls）
    - {"type": "tools", "tool_calls": [{"name":.., "args":{..}} 或
      {"name":.., "arguments_raw": "..."}], "preamble": str} → 前言 delta + tool_calls 返回
    - LlmCallError 实例 → 抛错
    calls 记录每次调用的 {model, tools, messages, kwargs}
    （kwargs=total_timeout/content_idle_timeout/read_timeout/thinking_disabled 透传断言用）。
    """

    def __init__(self) -> None:
        self.behaviors: list = []
        self.calls: List[dict] = []

    def set(self, behaviors: list) -> None:
        self.behaviors = list(behaviors)

    async def call(self, *, model, messages, on_delta, tools=None, **kwargs) -> StreamResult:
        self.calls.append({"model": model, "tools": tools, "messages": messages, "kwargs": kwargs})
        behavior = self.behaviors.pop(0) if self.behaviors else {"type": "text", "text": "默认回答"}
        if isinstance(behavior, Exception):
            raise behavior
        if behavior.get("type") == "tools":
            preamble = behavior.get("preamble", "")
            if preamble:
                await on_delta(preamble)
            tool_calls = []
            for index, item in enumerate(behavior["tool_calls"]):
                arguments_raw = item.get("arguments_raw")
                if arguments_raw is None:
                    arguments_raw = json.dumps(item.get("args", {}), ensure_ascii=False)
                tool_calls.append(ToolCall(
                    id=item.get("id", f"call_0_mock{index}"),
                    name=item["name"],
                    arguments_raw=arguments_raw,
                ))
            return StreamResult(
                text=preamble,
                usage=LlmUsage(
                    prompt_tokens=behavior.get("t_in", 10),
                    completion_tokens=behavior.get("t_out", 5),
                ),
                latency_ms=behavior.get("latency_ms", 7),
                tool_calls=tool_calls,
            )
        text_out = behavior.get("text", "默认回答")
        for piece in text_out:
            await on_delta(piece)
        return StreamResult(
            text=text_out,
            usage=LlmUsage(
                prompt_tokens=behavior.get("t_in", 10),
                completion_tokens=behavior.get("t_out", 5),
            ),
            latency_ms=behavior.get("latency_ms", 7),
        )


def register_tool_datasource(client, admin_token: str, code: str, name: str) -> dict:
    """测试数据源 + 注册 v_agent_smoke（API 全链路，columns_json 快照齐全）。
    返回 {ds_id, smoke_vid, headers}；调用方负责模块末 client.delete 数据源。"""
    if not erp_reachable():
        import pytest
        pytest.skip("ERP 数据源不可达（本机化环境），ERP 依赖用例跳过")
    headers = {"Authorization": "Bearer " + admin_token}
    resp = client.post(
        "/api/v1/datasources",
        json={
            "name": name,
            "code": code,
            "type": "mssql",
            "host": settings.erp_server.split(",")[0].strip() or "localhost",
            "port": 1433,
            "database": settings.erp_database,
            "auth_type": "sql",
            "username": settings.erp_user,
            "password": settings.erp_password,
            "remark": "pytest 工具链用例专用，模块末删除",
        },
        headers=headers,
    )
    assert resp.status_code == 200, f"创建工具链测试数据源失败：{resp.text}"
    ds_id = resp.json()["data"]["id"]
    resp = client.post(
        f"/api/v1/datasources/{ds_id}/views",
        json={"view_name": SMOKE_VIEW, "display_name": "烟测视图", "description": "工具链用例视图"},
        headers=headers,
    )
    assert resp.status_code == 200, f"注册 {SMOKE_VIEW} 失败：{resp.text}"
    return {"ds_id": ds_id, "smoke_vid": resp.json()["data"]["id"], "headers": headers}


def parse_sse(lines) -> List[dict]:
    """把 iter_lines/文本行解析为 [{event, data}] 序列（忽略心跳注释帧与空行）。"""
    events: List[dict] = []
    current_event: Optional[str] = None
    for line in lines:
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            current_event = line[len("event:"):].strip()
        elif line.startswith("data:") and current_event:
            events.append({"event": current_event, "data": json.loads(line[len("data:"):].strip())})
            current_event = None
    return events


def post_sse(client, headers: dict, payload: dict) -> tuple:
    """POST SSE 并收集全部事件。返回 (status_code, events, raw_text)。"""
    with client.stream("POST", CHAT_URL, json=payload, headers=headers) as resp:
        raw = "".join(resp.iter_text())
    return resp.status_code, parse_sse(raw.splitlines()), raw


def scalar(sql: str, **params):
    db = SessionLocal()
    try:
        return db.execute(text(sql), params).scalar()
    finally:
        db.close()


def rows(sql: str, **params) -> list:
    db = SessionLocal()
    try:
        return db.execute(text(sql), params).mappings().all()
    finally:
        db.close()
