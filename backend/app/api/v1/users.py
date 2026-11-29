"""用户组端点（契约 7.4，均需 user:manage 权限；/me/preferences 例外=仅本人登录态）。"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_current_user, get_db, require_perm
from app.schemas.common import ok
from app.schemas.user import (
    PwdResetIn,
    UserCategoryGrantsIn,
    UserCreateIn,
    UserPrefsIn,
    UserRolesIn,
    UserUpdateIn,
)
from app.services import category_admin_service, user_profile_service, user_service

router = APIRouter(prefix="/users", tags=["users"])

_UserPerm = require_perm("user:manage")


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.get("/me/preferences", summary="本人偏好列表（ADK 对照 get_user_state）")
def get_my_preferences(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    return ok({"items": user_profile_service.list_preferences(db, user.tenant_id, user.id)})


@router.put("/me/preferences", summary="本人偏好合并更新（upsert，未提及键保留）")
def put_my_preferences(
    payload: UserPrefsIn,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    items = user_profile_service.merge_preferences(db, user.tenant_id, user.id, payload.prefs)
    return ok({"items": items})


@router.get("", summary="用户分页列表")
def list_users(
    request: Request,
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    keyword: Optional[str] = Query(default=None, max_length=64),
    status: Optional[str] = Query(default=None, pattern="^(active|disabled|pending)$"),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_UserPerm),
) -> dict:
    return ok(user_service.list_users(db, page, size, keyword, status))


@router.post("", summary="创建用户")
def create_user(
    payload: UserCreateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_UserPerm),
) -> dict:
    return ok(user_service.create_user(db, payload, user.username, _ip(request)))


@router.get("/{user_id}", summary="单用户详情（含 role_ids）")
def get_user(
    user_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_UserPerm),
) -> dict:
    return ok(user_service.get_user_detail(db, user_id))


@router.put("/{user_id}", summary="修改用户")
def update_user(
    user_id: int,
    payload: UserUpdateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_UserPerm),
) -> dict:
    return ok(user_service.update_user(db, user_id, payload, user.id, user.username, _ip(request)))


@router.put("/{user_id}/roles", summary="角色分配（全量覆盖式）")
def assign_roles(
    user_id: int,
    payload: UserRolesIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_UserPerm),
) -> dict:
    return ok(user_service.assign_roles(db, user_id, payload.role_ids, user.id, user.username, _ip(request)))


@router.put("/{user_id}/password", summary="管理员重置密码（must_change_pwd=1 且 token_version+1）")
def reset_password(
    user_id: int,
    payload: PwdResetIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_UserPerm),
) -> dict:
    return ok(user_service.reset_password(db, user_id, payload.new_password, user.id, user.username, _ip(request)))


@router.get("/{user_id}/category-grants", summary="用户企业应用分类授权列表（039，允许名单口径）")
def get_category_grants(
    user_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_UserPerm),
) -> dict:
    return ok(category_admin_service.list_grants(db, user.tenant_id, user_id))


@router.put("/{user_id}/category-grants", summary="用户企业应用分类授权全量覆盖（039；空列表=清空=可见全部）")
def put_category_grants(
    user_id: int,
    payload: UserCategoryGrantsIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_UserPerm),
) -> dict:
    return ok(
        category_admin_service.set_grants(
            db, user.tenant_id, user_id, payload.category_codes,
            operator=user.username, ip=_ip(request),
        )
    )


@router.post("/{user_id}/approve", summary="审核通过自注册用户（pending→active）")
def approve_user(
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_UserPerm),
) -> dict:
    return ok(user_service.approve_user(db, user_id, user.id, user.username, _ip(request)))


@router.delete("/{user_id}", summary="拒绝自注册用户（删 pending 行）")
def reject_user(
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_UserPerm),
) -> dict:
    return ok(user_service.reject_user(db, user_id, user.id, user.username, _ip(request)))
