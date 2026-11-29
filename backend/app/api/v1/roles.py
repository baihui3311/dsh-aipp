"""角色组端点（契约 7.5，均需 role:manage 权限）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.schemas.common import ok
from app.schemas.role import RoleIn, RolePermsIn, RoleUpdateIn
from app.services import role_service

router = APIRouter(prefix="/roles", tags=["roles"])

_RolePerm = require_perm("role:manage")


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.get("", summary="角色列表（含 user_count / permission_ids）")
def list_roles(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_RolePerm),
) -> dict:
    return ok(role_service.list_roles(db))


@router.post("", summary="创建角色")
def create_role(
    payload: RoleIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_RolePerm),
) -> dict:
    return ok(role_service.create_role(db, payload, user.id, user.username, _ip(request)))


@router.get("/{role_id}", summary="角色详情")
def get_role(
    role_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_RolePerm),
) -> dict:
    return ok(role_service.get_role(db, role_id))


@router.put("/{role_id}", summary="修改角色（code 不可改；内置仅可改描述）")
def update_role(
    role_id: int,
    payload: RoleUpdateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_RolePerm),
) -> dict:
    return ok(role_service.update_role(db, role_id, payload, user.id, user.username, _ip(request)))


@router.delete("/{role_id}", summary="删除角色（内置 40303；有用户 40902）")
def delete_role(
    role_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_RolePerm),
) -> dict:
    role_service.delete_role(db, role_id, user.id, user.username, _ip(request))
    return ok(None)


@router.put("/{role_id}/permissions", summary="权限点装配（全量覆盖式；r_admin 40303）")
def assign_permissions(
    role_id: int,
    payload: RolePermsIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_RolePerm),
) -> dict:
    return ok(role_service.assign_permissions(db, role_id, payload.permission_ids, user.id, user.username, _ip(request)))
