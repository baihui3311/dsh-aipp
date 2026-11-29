"""权限点组端点（契约 7.5）：GET /permissions 权限点树（只读，需 role:manage）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.schemas.common import ok
from app.services import role_service

router = APIRouter(prefix="/permissions", tags=["permissions"])


@router.get("", summary="权限点树（本期 8 点平铺）")
def list_permissions(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(require_perm("role:manage")),
) -> dict:
    return ok(role_service.list_permissions(db))
