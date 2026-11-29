"""MCP 服务器端点（迭代 10 / 契约 §7.7，R10-10，D10-16）。

全部挂 require_perm("mcp:manage")（无点 → 40301）。
红线：任何响应永不输出 auth / auth_json_encrypted（服务层序列化白名单保证，
仅 has_auth 布尔）；连通测试=协议级 initialize 探测（mcp_probe，5s 护栏，
失败四分类脱敏文案）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.schemas.common import ok
from app.schemas.mcp import McpServerIn, McpServerUpdateIn
from app.services import mcp_service

router = APIRouter(prefix="/mcp-servers", tags=["mcp"])

_McpPerm = require_perm("mcp:manage")


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.get("", summary="MCP 服务器列表（凭证零回显，仅 has_auth 布尔）")
def list_servers(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_McpPerm),
) -> dict:
    return ok(mcp_service.list_servers(db))


@router.post("", summary="新建 MCP 服务器（auth → DPAPI 信封落库；code 冲突 40901）")
def create_server(
    payload: McpServerIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_McpPerm),
) -> dict:
    return ok(mcp_service.create_server(db, payload, user.id, user.username, _ip(request)))


@router.put("/{srv_id}", summary="编辑 MCP 服务器（auth 缺省=保持/null=清除/对象=重置；连接变更复位 unconfigured）")
def update_server(
    srv_id: int,
    payload: McpServerUpdateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_McpPerm),
) -> dict:
    return ok(mcp_service.update_server(db, srv_id, payload, user.id, user.username, _ip(request)))


@router.delete("/{srv_id}", summary="删除 MCP 服务器（物理删除）")
def delete_server(
    srv_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_McpPerm),
) -> dict:
    mcp_service.delete_server(db, srv_id, user.id, user.username, _ip(request))
    return ok({"deleted": True})


@router.post("/{srv_id}/test", summary="连通测试（协议级 initialize 探测，5s 护栏，四分类脱敏文案，D10-16）")
def test_server(
    srv_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_McpPerm),
) -> dict:
    return ok(mcp_service.test_connection(db, srv_id, user.id, user.username, _ip(request)))


@router.get("/{srv_id}/tools", summary="工具清单（tools/list 实时拉取并缓存 tools_json，R10-19）")
def list_tools(
    srv_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_McpPerm),
) -> dict:
    return ok(mcp_service.list_tools(db, srv_id))
