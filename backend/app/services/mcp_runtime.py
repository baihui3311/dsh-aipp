"""MCP 工具运行时（ADK 对照收口 #127：MCP 从「只登记不执行」到对话链路真生效）。

对照 ADK mcp_toolset.py/mcp_session_manager.py 的收窄裁决（本仓库口径）：
- 会话池（McpSessionManager 长连接 idle TTL 复用）→ 无状态单请求：现有
  mcp_probe.fetch_tools 即无 initialize 前置的独立 POST（Streamable HTTP
  无状态模式实证），tools/call 同通道单请求即可，省握手 RTT 且零长连接
  泄漏面；工具执行硬超时由 chat 循环 #123 心跳机制统一兜底；
- 工具列表缓存 → tools_json 持久缓存列（管理页「拉取清单」写入，含
  input_schema）+ 注册名稳定排序（external_name 升序，同库态同菜单）；
- 确认闸 fail-closed → 注册面即闸面：仅 readonly 启发工具注册（R10-19
  口径），写类工具根本不下发，模型没有机会产生 tool_call；
- 工具名映射 mcp_{server_code}_{tool_name}（LLM function name 合法化
  ^[a-zA-Z0-9_-]{1,64}$），注册表 external→{server_id, server_code,
  tool_name} 精确查找，不反解字符串（server_code 可能含下划线）；
- 命名碰撞消解（codex 对照 B-3）：跨服务器清洗后同名不再「跳后者」丢工具，
  改追加 sha1(f"{server_code}:{tool_name}") 前 8 位十六进制后缀（≤64 合法、
  稳定可复现），同名工具均注册、路由各自正确；同服务器完全同名重复条目
  仍按去重跳过。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.errors import BizCode
from app.models.mcp import McpServer
from app.services import mcp_probe

logger = logging.getLogger(__name__)

# 工具描述注入 LLM 菜单的截断（防上下文挤占，R6 同口径）
_DESCRIPTION_MAX_CHARS = 500
# inputSchema 序列化超限 → 回退空 schema（防异常服务器把菜单撑爆）
_SCHEMA_MAX_CHARS = 2000
_DEFAULT_SCHEMA: Dict[str, Any] = {"type": "object", "properties": {}, "required": []}

_NAME_ILLEGAL_RE = re.compile(r"[^A-Za-z0-9_-]")


class McpToolError(Exception):
    """tools/call 失败（结构化：code=BizCode、message=面向 LLM 的脱敏文案）。"""

    def __init__(self, code: int, message: str, retryable: bool) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


def sanitize_external_name(server_code: str, tool_name: str) -> str:
    """server_code+tool_name → LLM function name（^[a-zA-Z0-9_-]{1,64}$）。"""
    code_part = _NAME_ILLEGAL_RE.sub("_", (server_code or "").strip()).strip("_-") or "srv"
    tool_part = _NAME_ILLEGAL_RE.sub("_", (tool_name or "").strip()).strip("_-") or "tool"
    return f"mcp_{code_part}_{tool_part}"[:64]


def build_mcp_tools(
    db: Session, user_id: Optional[int] = None
) -> Tuple[Optional[List[dict]], Dict[str, Dict[str, Any]]]:
    """组装 MCP 工具菜单与注册表（prepare_chat 消费）。

    fail-closed 闸：仅 status='connected' 且 tools_json 非空（管理员已拉取
    清单）的服务器；仅 readonly 启发工具（写类不注册，R10-19）。无服务器/
    全部不可注册 → (None, {})，对话链路零差异。
    P1 定向下发（2026-10-05 / 046）：visibility_json 非 None 时，仅
    user_ids 名单内用户的会话装配该服务器（None=全量，现行为零漂移）。
    """
    servers = list(
        db.scalars(
            select(McpServer)
            .where(McpServer.tenant_id == 1, McpServer.status == "connected")
            .order_by(McpServer.id)
        ).all()
    )
    if user_id is not None:
        def _visible(srv: McpServer) -> bool:
            if not srv.visibility_json:
                return True
            try:
                vis = json.loads(srv.visibility_json)
            except (json.JSONDecodeError, TypeError):
                return True
            ids = vis.get("user_ids") if isinstance(vis, dict) else None
            return not isinstance(ids, list) or user_id in ids
        servers = [s for s in servers if _visible(s)]
    registry: Dict[str, Dict[str, Any]] = {}
    tools: List[dict] = []
    for srv in servers:
        if not srv.tools_json:
            continue
        try:
            cached = json.loads(srv.tools_json)
        except (json.JSONDecodeError, TypeError):
            logger.warning("MCP 服务器 %s tools_json 解析失败，跳过注册", srv.code)
            continue
        if not isinstance(cached, list):
            continue
        for tool in sorted(cached, key=lambda t: str(t.get("name", "")) if isinstance(t, dict) else ""):
            if not isinstance(tool, dict) or not tool.get("readonly"):
                continue
            name = str(tool.get("name") or "").strip()
            if not name:
                continue
            external = sanitize_external_name(srv.code, name)
            if external in registry:
                prev = registry[external]
                if prev["server_code"] == srv.code and prev["tool_name"] == name:
                    continue  # 同服务器同名重复条目 → 去重跳过（旧口径保留）
                # 跨服务器碰撞消解（B-3）：sha1(code:name) 前 8 位后缀，保 ≤64 合法字符
                digest = hashlib.sha1(f"{srv.code}:{name}".encode("utf-8")).hexdigest()[:8]
                external = f"{external[:55]}_{digest}"[:64]
                if external in registry:
                    logger.warning("MCP 工具名后缀消解后仍冲突（%s），跳后者", external)
                    continue
                logger.warning(
                    "MCP 工具名碰撞消解：server=%s tool=%s → %s", srv.code, name, external
                )
            description = str(tool.get("description") or "")[:_DESCRIPTION_MAX_CHARS]
            schema = tool.get("input_schema")
            if not isinstance(schema, dict) or len(json.dumps(schema)) > _SCHEMA_MAX_CHARS:
                schema = dict(_DEFAULT_SCHEMA)
            registry[external] = {
                "server_id": srv.id,
                "server_code": srv.code,
                "tool_name": name,
            }
            tools.append({
                "type": "function",
                "function": {
                    "name": external,
                    "description": (
                        f"MCP 工具（服务器 {srv.name}）：{description}"
                        if description else f"MCP 工具（服务器 {srv.name}）"
                    ),
                    "parameters": schema,
                },
            })
    tools.sort(key=lambda t: t["function"]["name"])
    return (tools or None), registry


def _extract_tool_text(result: Dict[str, Any]) -> Tuple[str, int]:
    """tools/call result → (回填文本, 内容条数)。content 取 text 项拼接；
    structuredContent 存在时附 JSON 序列化；两者皆无 → 占位文案。"""
    parts: List[str] = []
    count = 0
    content = result.get("content")
    if isinstance(content, list):
        for item in content:
            if not isinstance(item, dict):
                continue
            count += 1
            if item.get("type") == "text" and isinstance(item.get("text"), str):
                parts.append(item["text"])
    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        count += 1
        parts.append(json.dumps(structured, ensure_ascii=False))
    text = "\n".join(p for p in parts if p.strip()).strip()
    if not text:
        text = "（工具返回空内容）"
    # P1（2026-10-05）：数据类工具 row_count 语义修正——structuredContent 携带
    # row_count（query_view/list_views 等）时优先采用，否则回落内容条数
    if isinstance(structured, dict) and isinstance(structured.get("row_count"), int):
        return text, structured["row_count"]
    return text, max(count, 1)


def _map_call_failure(exc: mcp_probe.ProbeFailure, timeout: float) -> McpToolError:
    """ProbeFailure 四分类 → McpToolError（超时/不可达 retryable=True；文案全脱敏）。"""
    if exc.reason_code == mcp_probe.REASON_TIMEOUT:
        return McpToolError(
            BizCode.PREVIEW_TIMEOUT, f"MCP 工具响应超时（{int(timeout)}s 护栏）", True
        )
    if exc.reason_code == mcp_probe.REASON_UNREACHABLE:
        return McpToolError(BizCode.PREVIEW_TIMEOUT, "无法连接 MCP 服务器", True)
    if exc.reason_code == mcp_probe.REASON_AUTH_FAILED:
        return McpToolError(
            BizCode.INTERNAL_ERROR, "MCP 认证失败，请管理员重新保存凭证", False
        )
    return McpToolError(BizCode.INTERNAL_ERROR, "MCP 协议错误：工具调用响应无效", False)


def _finish_call(result: Dict[str, Any], server_code: str, tool_name: str) -> Tuple[str, int]:
    """tools/call result → 回填文本（isError/截断口径同旧实现）。"""
    if result.get("isError") is True:
        text, _ = _extract_tool_text(result)
        logger.warning("MCP 工具执行失败（isError）：server=%s tool=%s detail=%s",
                       server_code, tool_name, text[:200])
        raise McpToolError(BizCode.INTERNAL_ERROR, f"工具执行失败：{text[:200]}", False)
    text, count = _extract_tool_text(result)
    limit = settings.tool_result_max_chars - 500
    if len(text) > limit:
        text = text[:limit] + "…[MCP 结果过长已截断]"
    return text, count


def call_tool(
    server_id: int, tool_name: str, args: Dict[str, Any], timeout_seconds: float
) -> Tuple[str, int]:
    """执行一次 tools/call（to_thread 中运行：自开 SessionLocal，不跨线程共享）。

    成功返回 (文本, 内容条数)；失败抛 McpToolError（ProbeFailure 四分类映射，
    超时/不可达 retryable=True；原文仅进服务端日志，透出文案全脱敏）。
    OAuth 连接器通道：auth_failed 时先试 refresh_token 自动刷新再重试一次。
    """
    db = SessionLocal()
    try:
        srv = db.get(McpServer, server_id)
        if srv is None or srv.tenant_id != 1:
            raise McpToolError(BizCode.NOT_FOUND, "MCP 服务器不存在", False)
        from app.services.mcp_service import _decrypt_auth  # 凭证解密单点复用

        try:
            auth = _decrypt_auth(srv)
        except Exception:  # noqa: BLE001 —— DpapiError 兜底，按认证失败不显性崩溃
            logger.error("MCP 服务器 %s 凭据解密失败（须以服务同账户重置）", srv.code)
            raise McpToolError(BizCode.INTERNAL_ERROR, "MCP 认证失败，请管理员重新保存凭证", False) from None
        endpoint = srv.endpoint
        server_code = srv.code
    finally:
        db.close()

    headers = mcp_probe.build_auth_headers(auth)
    timeout = float(timeout_seconds)
    try:
        result, _latency = mcp_probe._rpc_call(
            endpoint, "tools/call", {"name": tool_name, "arguments": args},
            headers, timeout,
        )
    except mcp_probe.ProbeFailure as exc:
        # OAuth 凭证过期自动刷新（连接器通道）：auth_failed 时刷新后重试一次
        auth2: Optional[Dict[str, Any]] = None
        if exc.reason_code == mcp_probe.REASON_AUTH_FAILED:
            from app.services import mcp_connector

            db2 = SessionLocal()
            try:
                srv2 = db2.get(McpServer, server_id)
                if (
                    srv2 is not None
                    and srv2.tenant_id == 1
                    and mcp_connector.try_refresh(db2, srv2)
                ):
                    from app.services.mcp_service import _decrypt_auth

                    try:
                        auth2 = _decrypt_auth(srv2)
                    except Exception:  # noqa: BLE001
                        auth2 = None
            finally:
                db2.close()
        if auth2:
            try:
                result, _latency = mcp_probe._rpc_call(
                    endpoint, "tools/call", {"name": tool_name, "arguments": args},
                    mcp_probe.build_auth_headers(auth2), timeout,
                )
            except mcp_probe.ProbeFailure as exc2:
                raise _map_call_failure(exc2, timeout) from exc2
            return _finish_call(result, server_code, tool_name)
        raise _map_call_failure(exc, timeout) from exc

    return _finish_call(result, server_code, tool_name)
