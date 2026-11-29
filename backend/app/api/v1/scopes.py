"""数据范围端点（迭代 10 / T15，契约 §7.3，R10-22，D10-4/D10-14/D10-15）。

绑定 CRUD 挂 scope:manage，路径跨 /users/{user_id}/data-scopes 与
/datasources/{id}/scope-options 两前缀（scope-options 在 datasources.py），
故本路由不设统一 prefix。

口径：覆盖式绑定（同 ds+type 唯一，UQ_user_scope）；空数组=解绑等价 DELETE；
解绑即恢复不过滤（D10-4）；审计 scope.bind（新旧值集）/scope.unbind。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.schemas.common import ok
from app.schemas.scope import ScopeBindIn
from app.services import data_scope_service

router = APIRouter(tags=["scopes"])

_ScopePerm = require_perm("scope:manage")


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.get(
    "/users/{user_id}/data-scopes",
    summary="用户数据范围绑定列表（用户编辑页「数据范围」Tab 数据源）",
)
def list_data_scopes(
    user_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ScopePerm),
) -> dict:
    return ok(data_scope_service.list_scopes(db, user_id))


@router.put(
    "/users/{user_id}/data-scopes",
    summary="覆盖式绑定数据范围（值集校验；空数组=解绑；审计 scope.bind 新旧值集）",
)
def bind_data_scope(
    user_id: int,
    payload: ScopeBindIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ScopePerm),
) -> dict:
    return ok(
        data_scope_service.bind_scope(db, user_id, payload, user.id, user.username, _ip(request))
    )


@router.delete(
    "/users/{user_id}/data-scopes/{scope_id}",
    summary="解绑数据范围（解绑即恢复不过滤，D10-4；审计 scope.unbind）",
)
def unbind_data_scope(
    user_id: int,
    scope_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ScopePerm),
) -> dict:
    data_scope_service.unbind_scope(db, user_id, scope_id, user.id, user.username, _ip(request))
    return ok({"deleted": True})
