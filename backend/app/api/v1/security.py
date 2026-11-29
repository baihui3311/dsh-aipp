"""安全策略与会话清理端点（迭代 5，契约 7.4）。

- GET/PUT /security/policy（policy:manage）：策略读取/全字段替换（保存即生效，D5-1）
- POST /sessions/purge（session:purge）：会话清理 dry-run 预览/执行（D5-7/D5-8）
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.schemas.common import iso_z, ok
from app.schemas.security import PolicyIn, PurgeIn
from app.services import cleanup_service, security_service

router = APIRouter(tags=["security"])

_PolicyPerm = require_perm("policy:manage")
_PurgePerm = require_perm("session:purge")


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.get("/security/policy", summary="读取安全策略（单行）")
def get_security_policy(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_PolicyPerm),
) -> dict:
    return ok(security_service.get_policy_out(db))


@router.put("/security/policy", summary="全字段替换安全策略（保存即生效，审计 policy.update）")
def put_security_policy(
    payload: PolicyIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_PolicyPerm),
) -> dict:
    return ok(security_service.update_policy(db, payload, user.id, user.username, _ip(request)))


@router.post("/sessions/purge", summary="会话清理（dry_run 缺省 true；执行互斥 40903）")
def purge_sessions(
    payload: PurgeIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_PurgePerm),
) -> dict:
    result = cleanup_service.purge(
        db,
        dry_run=payload.dry_run,
        trigger="manual",
        operator=user.username,
        user_id=user.id,
        ip=_ip(request),
    )
    return ok(
        {
            "dry_run": result.dry_run,
            "retention_days": result.retention_days,
            "sessions": result.sessions,
            "messages": result.messages,
            "artifacts": result.artifacts,
            "executed_at": iso_z(result.executed_at),
        }
    )
