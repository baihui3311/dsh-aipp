"""认证组端点（契约 7.2）：login / refresh / logout / me / change-password（迭代 2 / R2-10）。"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_current_user, get_db
from app.schemas.auth import ChangePasswordIn, LoginIn, LogoutIn, RefreshIn, RegisterIn
from app.schemas.common import ok
from app.services import auth_service

router = APIRouter(prefix="/auth", tags=["auth"])


def _ip(request: Request) -> str:
    """客户端 IP（审计/锁定用）。"""
    return request.client.host if request.client else "unknown"


@router.post("/login", summary="登录（双 token 签发）")
def login(payload: LoginIn, request: Request, db: Session = Depends(get_db)) -> dict:
    return ok(auth_service.login(db, payload.username, payload.password, _ip(request)))


@router.post("/register", summary="自注册（建待审核账号，admin 审核通过后方可登录）")
def register(payload: RegisterIn, request: Request, db: Session = Depends(get_db)) -> dict:
    return ok(auth_service.register(db, payload.username, payload.name, payload.password, _ip(request)))


@router.post("/refresh", summary="刷新（旋转签发，旧 refresh 即废）")
def refresh(payload: RefreshIn, request: Request, db: Session = Depends(get_db)) -> dict:
    return ok(auth_service.refresh(db, payload.refresh_token, _ip(request)))


@router.post("/logout", summary="注销（吊销当前 access jti + 可选 refresh jti）")
def logout(
    request: Request,
    payload: Optional[LogoutIn] = None,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    auth_service.logout(
        db,
        user_id=user.id,
        access_jti=user.jti,
        access_exp=user.access_exp,
        refresh_token=payload.refresh_token if payload else None,
        ip=_ip(request),
    )
    return ok(None)


@router.get("/me", summary="当前用户信息（刷新页面后恢复登录态）")
def me(user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(auth_service.profile(user))


@router.post("/change-password", summary="修改密码（成功后旧 token 全端失效，需重新登录）")
def change_password(
    payload: ChangePasswordIn,
    request: Request,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """改密（R2-10）：成功后 token_version+1，旧 access/refresh 全部 40102（不签发新 token）。"""
    auth_service.change_password(
        db,
        user_id=user.id,
        old_password=payload.old_password,
        new_password=payload.new_password,
        ip=_ip(request),
    )
    return ok(None)
