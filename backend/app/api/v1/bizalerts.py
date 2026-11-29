"""业务预警端点（036）：列表/详情/新建/审核/关闭，全挂 bizalert:manage。

实现=alert_service；统一信封 + 复用既有错误码（40001/40301/40401/40901），零新增。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.schemas.biz_alert import AlertAuditIn, AlertCloseIn, AlertCreateIn
from app.schemas.common import ok
from app.services import alert_service

router = APIRouter(prefix="/bizalerts", tags=["bizalerts"])

_BizAlertPerm = require_perm("bizalert:manage")


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.get("", summary="业务预警分页列表（审核/关闭状态过滤 + keyword）")
def list_alerts(
    audit_status: Optional[str] = Query(default=None),
    close_status: Optional[str] = Query(default=None),
    keyword: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_BizAlertPerm),
) -> dict:
    return ok(alert_service.list_alerts(db, audit_status, close_status, keyword, page, size))


@router.get("/{alert_id}", summary="业务预警详情（表头+表体明细行）")
def get_alert(
    alert_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_BizAlertPerm),
) -> dict:
    return ok(alert_service.get_alert(db, alert_id))


@router.post("", summary="手工新建业务预警（source_type=manual；单号自动生成）")
def create_alert(
    payload: AlertCreateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_BizAlertPerm),
) -> dict:
    data = alert_service.create_alert_from_manual(
        db, payload.model_dump(), user.id, _ip(request)
    )
    db.commit()
    return ok(data)


@router.post("/{alert_id}/audit", summary="审核（未审核→已审核，一次性单向）")
def audit_alert(
    alert_id: int,
    payload: AlertAuditIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_BizAlertPerm),
) -> dict:
    data = alert_service.audit_alert(db, alert_id, user.id, payload.remark, _ip(request))
    db.commit()
    return ok(data)


@router.post("/{alert_id}/close", summary="关闭（须已审核；未关闭→已关闭）")
def close_alert(
    alert_id: int,
    payload: AlertCloseIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_BizAlertPerm),
) -> dict:
    data = alert_service.close_alert(db, alert_id, user.id, payload.remark, _ip(request))
    db.commit()
    return ok(data)
