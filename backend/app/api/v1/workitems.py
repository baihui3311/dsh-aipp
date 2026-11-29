"""工作项与准入端点（2.1.74，dsh 对照 P1）。

全部挂 require_perm("task:manage")（复用既有权限点，不扩 selfcheck 清单）。
路由：
- GET  /work-items                工单清单（kind/status 过滤，id 倒序 ≤200）
- GET  /work-items/{id}           工单详情
- GET  /admission/rules           准入规则清单（?kind= 过滤）
- PUT  /admission/rules/{id}/mode 切换规则 mode（observe/auto/off；observe→auto
                                   为显式开闸动作，落审计 admission.rule_mode）
- GET  /admission/log             判定留痕（observe 影子决策观测面；?kind=&limit=）
"""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.core.errors import BizCode, BizError
from app.schemas.common import ok
from app.services import admission_service, work_item_service
from app.services.audit_service import write_audit

logger = logging.getLogger(__name__)

router = APIRouter(tags=["workitems"])

_WiPerm = require_perm("task:manage")


class RuleModeIn(BaseModel):
    mode: str


@router.get("/work-items", summary="工单清单")
def list_work_items(
    kind: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    user: CurrentUser = Depends(_WiPerm),
):
    return ok(work_item_service.list_items(kind=kind, status=status, limit=limit))


@router.get("/work-items/{item_id}", summary="工单详情")
def get_work_item(
    item_id: int,
    user: CurrentUser = Depends(_WiPerm),
):
    item = work_item_service.get_item(item_id)
    if item is None:
        raise BizError(BizCode.NOT_FOUND, "工单不存在", 404)
    return ok(item)


@router.get("/admission/rules", summary="准入规则清单")
def list_admission_rules(
    kind: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_WiPerm),
):
    rules = admission_service.list_rules(db, kind=kind)
    return ok([
        {
            "id": int(r.id), "kind": r.kind, "name": r.name,
            "match_json": r.match_json, "mode": r.mode,
            "priority": int(r.priority), "enabled": bool(r.enabled),
        }
        for r in rules
    ])


@router.get("/admission/log", summary="准入判定留痕（observe 影子决策观测面）")
def list_admission_log(
    kind: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_WiPerm),
):
    from app.models.workitem import AdmissionLog

    q = db.query(AdmissionLog).filter(AdmissionLog.tenant_id == 1)
    if kind:
        q = q.filter(AdmissionLog.kind == kind)
    rows = q.order_by(AdmissionLog.id.desc()).limit(limit).all()
    return ok([
        {
            "id": int(r.id), "kind": r.kind, "source_ref": int(r.source_ref),
            "decision": r.decision, "would_accept": bool(r.would_accept),
            "rule_id": r.rule_id, "reason": r.reason,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ])


@router.put("/admission/rules/{rule_id}/mode", summary="切换规则模式（observe→auto=显式开闸）")
def set_rule_mode(
    rule_id: int,
    body: RuleModeIn,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_WiPerm),
):
    try:
        rule = admission_service.set_rule_mode(db, rule_id, body.mode)
    except ValueError as exc:
        raise BizError(BizCode.PARAM_INVALID, str(exc), 400)
    except LookupError:
        raise BizError(BizCode.NOT_FOUND, "规则不存在", 404)
    write_audit(
        db, action="admission.rule_mode", user_id=user.id, target=str(rule_id),
        detail={"mode": body.mode, "kind": rule.kind, "name": rule.name},
    )
    db.commit()
    return ok({"id": int(rule.id), "mode": rule.mode})
