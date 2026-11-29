"""M10 Agent 内建 MCP Server（043，设计稿 20261002 §5）。

无状态 Streamable HTTP：单 POST 单 JSON 响应，不开 SSE、不维持长连接——与
mcp_probe.py（客户端探测）协议对称，同 protocolVersion 常量，互为对侧可自测。
零新依赖（严禁引 mcp SDK，与 mcp_probe 同口径）：手写 JSON-RPC 2.0 信封。

方法：initialize / notifications/initialized（202 空）/ tools/list / tools/call / ping。
工具集 = 连接生效作用域内的只读数据工具（与对话侧同一执行核心，见 _TOOL_SPECS）；
交集为空 → tools 返回空数组 + instructions 说明（不放全量、不报 500）。
业务错误 → result.isError=true + 结构化文案（非 JSON-RPC error，客户端 LLM 才可读）。
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.core.config import settings
from app.services import mcp_conn_service, preview_executor
from app.services.data_scope_service import resolve_scope

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = "2025-03-26"
SERVER_NAME = "m10-agent"
SERVER_VERSION = settings.app_version
_PAYLOAD_MAX_CHARS = 20000  # tools/call 回填文本上限（超出截断，structuredContent 完整）

# JSON-RPC / MCP 错误码
ERR_PARSE = -32700
ERR_INVALID_REQUEST = -32600
ERR_METHOD_NOT_FOUND = -32601
ERR_INVALID_PARAMS = -32602
ERR_CONN_UNAVAILABLE = -32001


# ---------------------------------------------------------------------------
# 工具清单（作用域内的只读数据工具；与对话侧同名同语义同闸）
# ---------------------------------------------------------------------------


def _tool_schema(name: str, description: str, properties: Dict[str, Any], required: List[str]) -> Dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "inputSchema": {"type": "object", "properties": properties, "required": required},
    }


def build_tools(db: Session, conn, eff: Dict[str, Any]) -> List[Dict[str, Any]]:
    """生效作用域 → MCP tools/list 条目（fail-closed：空作用域 → 空清单）。"""
    views = eff["views"]
    templates = eff["templates"]
    if not views and not templates:
        return []
    ds_seen: Dict[int, str] = {}
    for v in views:
        ds_seen[v["datasource_id"]] = f"{v['datasource_name']}（{v['datasource_code']}）"
    for t in templates:
        ds_seen.setdefault(t["datasource_id"], t["datasource_code"])
    ds_lines = "\n".join(f"- id={k}: {v}" for k, v in sorted(ds_seen.items())) or "（无可见数据源）"
    view_lines = "\n".join(
        f"- view_id={v['view_id']}: {v['display_name']}（{v['view_name']}，数据源 {v['datasource_name']}）"
        f"{('：' + v['description'][:80]) if v.get('description') else ''}"
        for v in views[:200]
    ) or "（无可见视图）"
    template_lines = "\n".join(
        f"- {t['template_code']}: {t['name']}（数据源 {t['datasource_code']}）" for t in templates[:100]
    ) or "（无可见模板）"

    tools: List[Dict[str, Any]] = [
        _tool_schema(
            "list_datasources",
            "列出该连接可见的数据源清单（id 与名称）。查询前先用本工具确定数据来源。",
            {}, [],
        ),
        _tool_schema(
            "list_views",
            "列出可见的已注册数据视图（view_id、中文名、说明、所属数据源）。"
            "不确定用哪个视图时先调用本工具。\n当前可见视图：\n" + view_lines,
            {"datasource_id": {"type": "integer", "description": "可选，按数据源过滤"}},
            [],
        ),
        _tool_schema(
            "get_view_schema",
            "查看视图列结构（列名/数据类型）。调用 query_view 前如不了解结构先调用本工具。",
            {"view_id": {"type": "integer", "description": "list_views 返回的视图标识"}},
            ["view_id"],
        ),
        _tool_schema(
            "query_view",
            "查询视图数据（只读，按你的数据权限行级过滤）。单次最多 100 行；"
            "响应含 truncated=true 时把 next_offset 传入 offset 续查。",
            {"view_id": {"type": "integer"}, "limit": {"type": "integer", "description": "1-100，默认 20"},
             "offset": {"type": "integer", "description": "翻页续查起点"}},
            ["view_id"],
        ),
        _tool_schema(
            "list_templates",
            "列出可见的 SQL 模板（口径固化的参数化查询）。\n当前可见模板：\n" + template_lines,
            {}, [],
        ),
        _tool_schema(
            "run_template",
            "执行 SQL 模板（按声明参数）。行级过滤自动生效。\n可用模板：\n" + template_lines,
            {"template_code": {"type": "string"},
             "params": {"type": "object", "description": "参数键值对"}},
            ["template_code"],
        ),
    ]
    if eff.get("allow_table_direct"):
        tools.extend([
            _tool_schema(
                "list_tables",
                "列出数据源中的基础表清单（表名 + 模块分布；免注册直查）。\n当前可用数据源：\n" + ds_lines,
                {"datasource_id": {"type": "integer"}, "keyword": {"type": "string", "description": "表名子串过滤"}},
                ["datasource_id"],
            ),
            _tool_schema(
                "query_table",
                "直读某张表的数据（只读）。响应含 truncated=true 时把 next_offset 传入 offset 续查。",
                {"datasource_id": {"type": "integer"}, "table": {"type": "string"},
                 "limit": {"type": "integer", "description": "1-100，默认 20"},
                 "offset": {"type": "integer"}},
                ["datasource_id", "table"],
            ),
        ])
    return tools


# ---------------------------------------------------------------------------
# tools/call 执行（复用既有执行核心；行级过滤经 scope 自动生效）
# ---------------------------------------------------------------------------


def _view_in_scope(eff: Dict[str, Any], view_id: int) -> Optional[Dict[str, Any]]:
    for v in eff["views"]:
        if v["view_id"] == int(view_id):
            return v
    return None


def _template_in_scope(eff: Dict[str, Any], code: str) -> Optional[Dict[str, Any]]:
    for t in eff["templates"]:
        if t["template_code"] == str(code):
            return t
    return None


async def call_tool(db: Session, conn, eff: Dict[str, Any], name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    """返回 MCP tool result（content + structuredContent；业务失败 isError=true）。"""
    try:
        if name == "list_datasources":
            ds_seen: Dict[int, str] = {}
            for v in eff["views"]:
                ds_seen.setdefault(v["datasource_id"], v["datasource_name"])
            for t in eff["templates"]:
                ds_seen.setdefault(t["datasource_id"], t["datasource_code"])
            payload = {"datasources": [{"id": k, "name": val} for k, val in sorted(ds_seen.items())]}
        elif name == "list_views":
            ds_filter = args.get("datasource_id")
            views = eff["views"]
            if ds_filter is not None:
                views = [v for v in views if v["datasource_id"] == int(ds_filter)]
            payload = {"views": views, "total": len(views)}
        elif name == "get_view_schema":
            meta = _view_in_scope(eff, int(args["view_id"]))
            if meta is None:
                raise PermissionError("该视图不在本连接作用域内")
            from app.services.view_service import get_columns

            cols = get_columns(db, meta["datasource_id"], meta["view_id"])
            payload = {"view": meta["view_name"], "columns": cols.get("columns", [])}
        elif name == "query_view":
            meta = _view_in_scope(eff, int(args["view_id"]))
            if meta is None:
                raise PermissionError("该视图不在本连接作用域内")
            limit = min(int(args.get("limit") or 20), 100, int(conn.max_rows))
            # 行级范围按连接 owner 的 user_data_scope 绑定过滤（K3/星空用户权限口径）
            from app.services.data_api_service import query_view_scoped

            data, _applied = await query_view_scoped(
                db, meta["datasource_id"], meta["view_id"], conn.owner_user_id,
                limit, int(args.get("offset") or 0),
            )
            overflow = bool(data.get("truncated"))
            payload = {
                **data,
                "truncated": overflow,
                "next_offset": (int(args.get("offset") or 0) + int(data.get("row_count") or 0)) if overflow else None,
            }
        elif name == "list_templates":
            payload = {"templates": eff["templates"], "total": len(eff["templates"])}
        elif name == "run_template":
            meta = _template_in_scope(eff, str(args.get("template_code") or ""))
            if meta is None:
                raise PermissionError("该模板不在本连接作用域内")
            scope_ctx = resolve_scope(db, conn.owner_user_id, meta["datasource_id"])
            from app.services.template_executor import execute_template

            data = await execute_template(
                db, meta["datasource_id"], meta["template_id"],
                dict(args.get("params") or {}), scope_ctx=scope_ctx,
            )
            payload = {**data, "scope_applied": scope_ctx is not None}
        elif name == "list_tables":
            if not eff.get("allow_table_direct"):
                raise PermissionError("本连接未开启表直查")
            data = await preview_executor.list_tables(db, int(args["datasource_id"]), args.get("keyword"))
            payload = data
        elif name == "query_table":
            if not eff.get("allow_table_direct"):
                raise PermissionError("本连接未开启表直查")
            limit = min(int(args.get("limit") or 20), 100, int(conn.max_rows))
            data = await preview_executor.execute_table_query(
                db, int(args["datasource_id"]), str(args.get("table") or ""),
                limit=limit, offset=int(args.get("offset") or 0),
            )
            payload = data
        else:
            return _tool_error(f"未知工具：{name}")
        text = json.dumps(payload, ensure_ascii=False)[:_PAYLOAD_MAX_CHARS]
        return {"content": [{"type": "text", "text": text}], "structuredContent": payload, "isError": False}
    except PermissionError as exc:
        return _tool_error(str(exc))
    except Exception as exc:  # BizError 等 → 结构化脱敏文案（原始堆栈仅进日志）
        logger.warning("MCP tools/call 失败 conn=%s tool=%s：%s", conn.code, name, exc)
        from app.core.errors import BizError

        if isinstance(exc, BizError):
            return _tool_error(f"[{exc.code}] {exc.message}")
        return _tool_error("工具执行失败，请稍后重试或缩小查询范围")


def _tool_error(message: str) -> Dict[str, Any]:
    return {"content": [{"type": "text", "text": message}], "isError": True}


# ---------------------------------------------------------------------------
# JSON-RPC 信封
# ---------------------------------------------------------------------------


def _rpc_result(req_id: Any, result: Dict[str, Any]) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _rpc_error(req_id: Any, code: int, message: str) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


_INSTRUCTIONS = (
    "M10 Agent 数据连接：工具集按你的数据权限动态收敛（行级过滤自动生效）。"
    "先 list_views/list_templates 发现数据，再 query_view/run_template 取数；"
    "单次最多 100 行，truncated=true 时用 offset 续查。全部只读。"
)


async def handle_jsonrpc(
    db: Session, conn, eff: Dict[str, Any], body: Dict[str, Any]
) -> Tuple[Optional[Dict[str, Any]], int]:
    """单请求处理。返回 (响应体或 None, http 状态)。"""
    if not isinstance(body, dict) or body.get("jsonrpc") != "2.0" or "method" not in body:
        return _rpc_error(None, ERR_INVALID_REQUEST, "非有效 JSON-RPC 2.0 请求"), 400
    method = str(body.get("method") or "")
    req_id = body.get("id")
    is_notification = "id" not in body
    params = body.get("params") if isinstance(body.get("params"), dict) else {}

    if method == "initialize":
        client_pv = str(params.get("protocolVersion") or "")
        if client_pv and not client_pv.startswith(("2024-11-05", "2025-03-26", "2025-06-18")):
            return _rpc_error(req_id, ERR_INVALID_PARAMS, f"不支持的 protocolVersion：{client_pv}"), 400
        result = {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            "instructions": _INSTRUCTIONS,
        }
        return _rpc_result(req_id, result), 200

    if method == "notifications/initialized":
        return None, 202

    if method == "ping":
        return _rpc_result(req_id, {}), 200

    if method == "tools/list":
        tools = build_tools(db, conn, eff)
        return _rpc_result(req_id, {"tools": tools}), 200

    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        if not name:
            return _rpc_error(req_id, ERR_INVALID_PARAMS, "缺少工具名 name"), 400
        result = await call_tool(db, conn, eff, name, args)
        mcp_conn_service.touch_usage(db, conn)
        return _rpc_result(req_id, result), 200

    if is_notification:
        return None, 202
    return _rpc_error(req_id, ERR_METHOD_NOT_FOUND, f"未知方法：{method}"), 400


def parse_body(raw: bytes) -> Dict[str, Any]:
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise ValueError("invalid json")
    if not isinstance(parsed, dict):
        raise ValueError("invalid json")
    return parsed
