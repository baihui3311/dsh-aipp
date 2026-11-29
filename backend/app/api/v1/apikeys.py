"""API 密钥端点（迭代 10，契约 §7.8；R10-14，全模块挂 apikey:manage）。

D10-19 红线：明文仅签发响应返回一次（响应字段 api_key，仅本次展示）；
列表/吊销接口哈希与明文零回显；scope=权限点子集（越权勾选 40001）；
吊销即失效（此后 Key 调用 40102）。鉴权通道见 deps.get_current_user X-API-Key 分支。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.schemas.apikey import ApiKeyIn
from app.schemas.common import ok
from app.services import apikey_service

router = APIRouter(prefix="/api-keys", tags=["apikeys"])

_ApikeyPerm = require_perm("apikey:manage")


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.get("", summary="API 密钥列表（哈希/明文零回显）")
def list_api_keys(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ApikeyPerm),
) -> dict:
    return ok(apikey_service.list_api_keys(db))


@router.post("", summary="签发 API 密钥（明文仅本次返回；scope 越权勾选 40001）")
def create_api_key(
    payload: ApiKeyIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ApikeyPerm),
) -> dict:
    return ok(apikey_service.create_api_key(db, payload, user, _ip(request)))


@router.post("/{key_id}/revoke", summary="吊销 API 密钥（即失效 40102）")
def revoke_api_key(
    key_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ApikeyPerm),
) -> dict:
    return ok(apikey_service.revoke_api_key(db, key_id, user, _ip(request)))
