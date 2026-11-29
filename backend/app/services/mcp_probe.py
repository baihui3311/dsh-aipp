"""MCP 协议级连通探测（迭代 10 / D10-16：协议级轻实现，零新依赖，严禁引 mcp SDK）。

- 传输=Streamable HTTP：httpx POST {endpoint} JSON-RPC 2.0 `initialize`
  （protocolVersion=2025-03-26），`tools/list` 同通道顺发（R10-19 复用）；
- 5s 总超时护栏（connect/read 各 5s + 单次请求总耗超 5s 同样判超时）；
- 失败四分类脱敏文案：timeout / unreachable / protocol_error / auth_failed；
- 原始异常与响应原文只进服务端日志，透出客户端的仅有脱敏 reason；
- 凭证注入=Authorization: Bearer 头（auth dict 由服务层解密后传入，本模块不落盘）。

测试注入点：模块级 `transport_override`（httpx.MockTransport），生产恒为 None。
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import httpx

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = "2025-03-26"
DEFAULT_TIMEOUT = 5.0

# 失败四分类 reason_code（脱敏文案见 REASON_TEXT，原始错误仅进服务端日志）
REASON_TIMEOUT = "timeout"
REASON_UNREACHABLE = "unreachable"
REASON_PROTOCOL_ERROR = "protocol_error"
REASON_AUTH_FAILED = "auth_failed"

REASON_TEXT = {
    REASON_TIMEOUT: "连接超时（5s 内未完成握手）",
    REASON_UNREACHABLE: "无法连接到 MCP 服务器",
    REASON_PROTOCOL_ERROR: "协议错误：非有效 MCP 响应",
    REASON_AUTH_FAILED: "认证失败，请检查凭证",
}

# 测试注入点：非 None 时 httpx.Client 走该 transport（tests 内 MockTransport）
transport_override: Optional[httpx.BaseTransport] = None


@dataclass
class ProbeResult:
    """探测结果（透出客户端的安全口径；server_info/tools 仅成功时有值）。"""

    ok: bool
    reason_code: Optional[str] = None
    reason: Optional[str] = None
    latency_ms: int = 0
    result: Dict[str, Any] = field(default_factory=dict)
    tools: List[Dict[str, Any]] = field(default_factory=list)


class ProbeFailure(Exception):
    """已分类的探测失败（仅携带 reason_code，绝不含原始错误文本）。"""

    def __init__(self, reason_code: str) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code


def build_auth_headers(auth: Optional[Dict[str, Any]]) -> Dict[str, str]:
    """auth dict（服务层解密产物）→ 请求头（D10-16：bearer token 头注入）。"""
    if not auth:
        return {}
    if auth.get("type") == "bearer" and auth.get("token"):
        return {"Authorization": f"Bearer {auth['token']}"}
    return {}


def _new_client(timeout: float) -> httpx.Client:
    kwargs: Dict[str, Any] = {"timeout": httpx.Timeout(timeout), "follow_redirects": False}
    if transport_override is not None:
        kwargs["transport"] = transport_override
    return httpx.Client(**kwargs)


def _extract_message(resp: httpx.Response) -> Dict[str, Any]:
    """从响应提取 JSON-RPC 消息：application/json 直取；text/event-stream 取首个 data 帧。"""
    content_type = resp.headers.get("content-type", "")
    if "text/event-stream" in content_type:
        for line in resp.text.splitlines():
            line = line.strip()
            if line.startswith("data:"):
                payload = line[5:].strip()
                if payload:
                    msg = json.loads(payload)
                    if isinstance(msg, dict):
                        return msg
        raise ValueError("SSE 帧中无 JSON-RPC 消息")
    msg = resp.json()
    if not isinstance(msg, dict):
        raise ValueError("响应非 JSON 对象")
    return msg


def _rpc_call(
    endpoint: str,
    method: str,
    params: Dict[str, Any],
    headers: Dict[str, str],
    timeout: float,
) -> "tuple[Dict[str, Any], int]":
    """单次 JSON-RPC 调用。成功返回 (result, latency_ms)；失败抛 ProbeFailure（四分类）。"""
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    started = time.monotonic()
    try:
        with _new_client(timeout) as client:
            resp = client.post(
                endpoint,
                json=body,
                headers={**headers, "Accept": "application/json, text/event-stream"},
            )
    except httpx.TimeoutException as exc:
        logger.warning("MCP %s 探测超时：%s（%s）", method, endpoint, type(exc).__name__)
        raise ProbeFailure(REASON_TIMEOUT) from exc
    except httpx.TransportError as exc:
        # ConnectError（连接拒绝）/ReadError/NetworkError 等传输层失败
        logger.warning("MCP %s 探测传输失败：%s（%s）", method, endpoint, type(exc).__name__)
        raise ProbeFailure(REASON_UNREACHABLE) from exc
    except Exception:
        logger.exception("MCP %s 探测出现非预期异常：%s", method, endpoint)
        raise ProbeFailure(REASON_UNREACHABLE) from None

    latency_ms = int((time.monotonic() - started) * 1000)
    if latency_ms > int(timeout * 1000):
        logger.warning("MCP %s 探测总耗超护栏：%s（%dms）", method, endpoint, latency_ms)
        raise ProbeFailure(REASON_TIMEOUT)

    if resp.status_code in (401, 403):
        logger.warning("MCP %s 探测认证失败：%s（HTTP %d）", method, endpoint, resp.status_code)
        raise ProbeFailure(REASON_AUTH_FAILED)
    if resp.status_code != 200:
        logger.warning(
            "MCP %s 探测非 200：%s（HTTP %d，响应前 200 字符：%s）",
            method, endpoint, resp.status_code, resp.text[:200],
        )
        raise ProbeFailure(REASON_PROTOCOL_ERROR)

    try:
        msg = _extract_message(resp)
    except Exception:
        logger.warning(
            "MCP %s 响应体解析失败：%s（响应前 200 字符：%s）",
            method, endpoint, resp.text[:200],
        )
        raise ProbeFailure(REASON_PROTOCOL_ERROR) from None

    if msg.get("error"):
        logger.warning("MCP %s 返回 JSON-RPC 错误：%s（%s）", method, endpoint, msg.get("error"))
        raise ProbeFailure(REASON_PROTOCOL_ERROR)
    result = msg.get("result")
    if not isinstance(result, dict) or not result:
        logger.warning("MCP %s 响应 result 为空/非对象：%s", method, endpoint)
        raise ProbeFailure(REASON_PROTOCOL_ERROR)
    return result, latency_ms


def probe_initialize(
    endpoint: str,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> ProbeResult:
    """initialize 握手探测：200 且 JSON-RPC result 非空 = connected（D10-16）。"""
    try:
        result, latency_ms = _rpc_call(
            endpoint,
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "m10-agent", "version": "1.0"},
            },
            headers or {},
            timeout,
        )
        return ProbeResult(ok=True, latency_ms=latency_ms, result=result)
    except ProbeFailure as exc:
        return ProbeResult(
            ok=False,
            reason_code=exc.reason_code,
            reason=REASON_TEXT[exc.reason_code],
        )


def fetch_tools(
    endpoint: str,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> ProbeResult:
    """tools/list 拉取（R10-19 同通道顺发）。result.tools 必须是 list，否则 protocol_error。"""
    try:
        result, latency_ms = _rpc_call(endpoint, "tools/list", {}, headers or {}, timeout)
        tools = result.get("tools")
        if not isinstance(tools, list):
            logger.warning("MCP tools/list 响应 tools 非数组：%s", endpoint)
            raise ProbeFailure(REASON_PROTOCOL_ERROR)
        return ProbeResult(ok=True, latency_ms=latency_ms, result=result, tools=tools)
    except ProbeFailure as exc:
        return ProbeResult(
            ok=False,
            reason_code=exc.reason_code,
            reason=REASON_TEXT[exc.reason_code],
        )


_READONLY_PREFIXES = ("get", "list", "search", "query", "read", "fetch", "describe", "find", "show")


def is_readonly_tool(name: str, description: Optional[str]) -> bool:
    """只读启发（R10-19 口径：名称/描述启发；写类工具一律不注册，人工白名单归 T27）。"""
    lowered = (name or "").lower()
    if lowered.startswith(_READONLY_PREFIXES):
        return True
    text = (description or "").lower()
    return "只读" in text or "readonly" in text or "read-only" in text
