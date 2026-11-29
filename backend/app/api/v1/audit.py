"""审计查看端点（迭代 5 / T03，契约 7.3，挂 audit:read）。

- GET /audit/logs：四维筛选分页（detail_json 全量原文，稳定序 created_at DESC+id DESC）
- GET /audit/logs/export：CSV 导出（BOM+表头+转义，一次性上限 10000 行，D5-14）
- GET /audit/operators：操作者下拉数据源（D5-15）
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.schemas.common import ok
from app.services import audit_query_service
from app.services.audit_query_service import AuditFilters

router = APIRouter(tags=["audit"])

_AuditPerm = require_perm("audit:read")


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _filters(
    user_id: Optional[int],
    action: Optional[str],
    date_from: Optional[str],
    date_to: Optional[str],
    keyword: Optional[str],
) -> AuditFilters:
    return AuditFilters(
        user_id=user_id, action=action, keyword=keyword,
        date_from=date_from, date_to=date_to,
    )


@router.get("/audit/logs", summary="审计日志四维筛选分页（audit:read）")
def list_audit_logs(
    user_id: Optional[int] = Query(None),
    action: Optional[str] = Query(None),
    date_from: Optional[str] = Query(None, alias="from"),
    date_to: Optional[str] = Query(None, alias="to"),
    keyword: Optional[str] = Query(None),
    page: int = Query(1),
    size: int = Query(20),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_AuditPerm),
) -> dict:
    return ok(
        audit_query_service.query_logs(
            db,
            filters=_filters(user_id, action, date_from, date_to, keyword),
            page=page,
            size=size,
        )
    )


@router.get("/audit/logs/export", summary="审计日志 CSV 导出（BOM，上限 10000 行，落 audit.export 审计）")
def export_audit_logs(
    request: Request,
    user_id: Optional[int] = Query(None),
    action: Optional[str] = Query(None),
    date_from: Optional[str] = Query(None, alias="from"),
    date_to: Optional[str] = Query(None, alias="to"),
    keyword: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_AuditPerm),
) -> Response:
    content, filename = audit_query_service.export_csv(
        db,
        filters=_filters(user_id, action, date_from, date_to, keyword),
        operator_id=user.id,
        operator=user.username,
        ip=_ip(request),
    )
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/audit/operators", summary="审计操作者下拉（DISTINCT user_id JOIN sys_user）")
def list_operators(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_AuditPerm),
) -> dict:
    return ok(audit_query_service.operators(db))
