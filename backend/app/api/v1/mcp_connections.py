"""MCP 连接端点（043，两个面）。

- 管理面 /mcp-connections：全挂 mcpconn:manage（列表/代开/编辑/启停/轮换密钥/
  删除/配置片段）；
- 自助面 /me/mcp-connections：登录态即可（owner 强制=self，scope=本人可见集，
  服务端计算不受前端影响），受 sys_config mcpconn.self_service_enabled 总闸。
红线：明文 Key 仅签发/轮换响应出现一次；config 端点只回占位片段。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_current_user, get_db, require_perm
from app.schemas.common import ok
from app.schemas.mcp_conn import McpConnIn, McpConnSelfIn, McpConnUpdateIn
from app.services import mcp_conn_service
from app.services.mcp_conn_service import _get_or_404, config_snippet

router = APIRouter(tags=["mcp-conn"])

_McpConnManage = require_perm("mcpconn:manage")


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _base_url(request: Request) -> str:
    return str(request.base_url).rstrip("/")


# ---------------- 管理面 ----------------

manage = APIRouter(prefix="/mcp-connections", tags=["mcp-conn"])


@manage.get("", summary="MCP 连接列表（?owner_user_id=&status=；作用域为生效交集计数）")
def list_conns(
    owner_user_id: int | None = None,
    status: str | None = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_McpConnManage),
) -> dict:
    return ok(mcp_conn_service.list_conns(db, owner_user_id=owner_user_id, status=status))


@manage.post("", summary="代开连接（scope 强制 ⊆ 归属用户可见集，越界项剔除并在响应点名）")
def create_conn(
    payload: McpConnIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_McpConnManage),
) -> dict:
    out, plaintext, removed = mcp_conn_service.create_conn(
        db,
        name=payload.name,
        code=payload.code,
        owner_user_id=payload.owner_user_id,
        scope=payload.scope.model_dump(),
        operator=user,
        ip=_ip(request),
        max_rows=payload.max_rows,
        allow_table_direct=payload.scope.allow_table_direct,
        expire_days=payload.expire_days,
        created_source="manual",
        note=payload.note,
    )
    return ok({**out, "api_key_once": plaintext, "removed_scope": removed})


@manage.put("/{conn_id}", summary="编辑连接（作用域越界项剔除）")
def update_conn(
    conn_id: int,
    payload: McpConnUpdateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_McpConnManage),
) -> dict:
    return ok(
        mcp_conn_service.update_conn(
            db, conn_id,
            name=payload.name,
            scope=payload.scope.model_dump() if payload.scope is not None else None,
            max_rows=payload.max_rows,
            expire_days=payload.expire_days,
            note=payload.note,
            user=user, ip=_ip(request),
        )
    )


@manage.post("/{conn_id}/enable", summary="启用")
def enable_conn(
    conn_id: int, request: Request, db: Session = Depends(get_db), user: CurrentUser = Depends(_McpConnManage)
) -> dict:
    return ok(mcp_conn_service.set_status(db, conn_id, True, user, _ip(request)))


@manage.post("/{conn_id}/disable", summary="停用（tools/call 即时失败）")
def disable_conn(
    conn_id: int, request: Request, db: Session = Depends(get_db), user: CurrentUser = Depends(_McpConnManage)
) -> dict:
    return ok(mcp_conn_service.set_status(db, conn_id, False, user, _ip(request)))


@manage.delete("/{conn_id}", summary="删除连接（级联吊销绑定 Key）")
def delete_conn(
    conn_id: int, request: Request, db: Session = Depends(get_db), user: CurrentUser = Depends(_McpConnManage)
) -> dict:
    return ok(mcp_conn_service.delete_conn(db, conn_id, user, _ip(request)))


@manage.post("/{conn_id}/rotate-key", summary="轮换密钥（作废旧 Key；明文仅本次返回）")
def rotate_key(
    conn_id: int, request: Request, db: Session = Depends(get_db), user: CurrentUser = Depends(_McpConnManage)
) -> dict:
    return ok(mcp_conn_service.rotate_key(db, conn_id, user, _ip(request)))


@manage.get("/{conn_id}/config", summary="配置片段（?client=qoder|claude|codebuddy|cursor；不含明文 Key）")
def get_config(
    conn_id: int,
    request: Request,
    client: str = "qoder",
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_McpConnManage),
) -> dict:
    row = _get_or_404(db, conn_id)
    return ok(config_snippet(row, _base_url(request), client))


router.include_router(manage)


# ---------------- 自助面（登录态；owner 强制=self） ----------------

me = APIRouter(prefix="/me/mcp-connections", tags=["mcp-conn"])


@me.get("", summary="我的 MCP 连接")
def my_conns(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(mcp_conn_service.list_my_conns(db, user))


@me.post("", summary="一键开默认连接（scope=本人全部可见集；明文 Key 仅本次）")
def create_my_conn(
    payload: McpConnSelfIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    out, plaintext = mcp_conn_service.create_self_conn(
        db, user, _ip(request), name=payload.name, code=payload.code, expire_days=payload.expire_days
    )
    return ok({**out, "api_key_once": plaintext})


@me.post("/{conn_id}/revoke", summary="吊销我的连接（Key 即时失效）")
def revoke_my_conn(
    conn_id: int, request: Request, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)
) -> dict:
    return ok(mcp_conn_service.revoke_my_conn(db, conn_id, user, _ip(request)))


router.include_router(me)
