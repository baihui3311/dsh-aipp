"""MCP Server 数据面（043）：POST /mcp/srv/{conn_code}（无状态 JSON-RPC 2.0）。

认证：X-API-Key（首选）或 Bearer，复用 get_current_user 双通道；未带凭据 →
HTTP 401 + {code:40102}（不返回 JSON-RPC 500）。连接归属校验 fail-closed：
调用者身份必须 = 连接 owner（或持 mcpconn:manage）。
notifications/initialized → HTTP 202 空 body（无 id 的通知不回信封）。
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_current_user, get_db
from app.core.errors import BizCode, BizError
from app.services import mcp_conn_service, mcp_server

logger = logging.getLogger(__name__)

router = APIRouter(tags=["mcp-server"])


async def get_current_user_or_mcp_key(
    request: Request,
    db: Session = Depends(get_db),
) -> CurrentUser:
    """MCP 数据面专用双通道：X-API-Key 之外，`Authorization: Bearer m10ak_…`
    （外部 MCP 客户端/mcp_probe 以 Bearer 头携带密钥的既有惯例）同样按 API Key
    通道认证；其余沿用 get_current_user 原口径（JWT 优先，JWT 恒不回退）。"""
    authorization = request.headers.get("authorization", "")
    api_key = request.headers.get("x-api-key", "").strip()
    if not api_key and authorization.startswith("Bearer m10ak_"):
        api_key = authorization[len("Bearer "):]
    if api_key:
        from app.services.apikey_service import authenticate_api_key

        return authenticate_api_key(db, api_key, request.url.path,
                                    request.client.host if request.client else "unknown")
    return get_current_user(request, db)


@router.post("/mcp/srv/{conn_code}", summary="MCP Server 数据面（JSON-RPC 2.0：initialize/tools/list/tools/call/ping）")
async def mcp_data_plane(
    conn_code: str,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user_or_mcp_key),
) -> Response:
    ip = request.client.host if request.client else "unknown"
    try:
        raw = await request.body()
        body = mcp_server.parse_body(raw)
    except ValueError:
        return _json(mcp_server._rpc_error(None, mcp_server.ERR_PARSE, "非有效 JSON"), 400)

    try:
        conn, eff = mcp_conn_service.resolve_for_data_plane(db, conn_code)
    except BizError as exc:
        return _json(mcp_server._rpc_error(None, mcp_server.ERR_CONN_UNAVAILABLE, exc.message), 200)

    # 归属校验：身份必须 = 连接 owner（fail-closed；管理员经管理面治理而非数据面直调）
    if user.id != conn.owner_user_id and "mcpconn:manage" not in (user.permissions or set()):
        return _json(mcp_server._rpc_error(None, mcp_server.ERR_CONN_UNAVAILABLE, "无权使用该连接"), 200)

    try:
        payload, status = await mcp_server.handle_jsonrpc(db, conn, eff, body)
    except BizError as exc:
        payload, status = mcp_server._rpc_error(None, mcp_server.ERR_CONN_UNAVAILABLE, exc.message), 200
    if payload is None:
        return Response(status_code=202)
    return _json(payload, status)


def _json(payload: dict, status: int) -> Response:
    import json

    return Response(
        content=json.dumps(payload, ensure_ascii=False),
        status_code=status,
        media_type="application/json",
    )
