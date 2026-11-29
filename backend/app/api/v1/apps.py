"""应用发布端点（迭代 6 / T02，契约 §7.3）。

全部挂 require_perm("agent:manage")（D6-10：不新增 app:manage，发布接口挂 agent:manage；
无点 → 40301）。定义（agent)/分发（app_entry）两层分离（PRD D1）；不做 DELETE（仅下线）。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.schemas.app import AppCreateIn, AppUpdateIn
from app.schemas.common import ok
from app.services import app_publish_service, catalog_service

router = APIRouter(prefix="/apps", tags=["apps"])

_AgentPerm = require_perm("agent:manage")


def _ip(request: Request) -> str:
    """客户端 IP（审计用）。"""
    return request.client.host if request.client else "unknown"


@router.get("", summary="应用条目列表（agent_code/publish_status 过滤 + 分页）")
def list_apps(
    agent_code: Optional[str] = Query(default=None),
    publish_status: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_AgentPerm),
) -> dict:
    return ok(app_publish_service.list_apps(db, agent_code, publish_status, page, size))


@router.get("/categories", summary="应用分类选项（发布向导「上架分类」下拉；启用分类按 sort 升序）")
def list_app_categories(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_AgentPerm),
) -> dict:
    """R10-fix（2026-09-04）：真实模式 AgentManageView/AppPublishDrawer 挂载即调，
    原仅有 PUT /apps/{entry_id} 吞路径 → 405。返回 {items:[{id,code,name}]}。"""
    return ok({"items": catalog_service.list_category_options(db, user.tenant_id)})


@router.post("", summary="发布为应用（role_ids→role_codes 翻译；创建即 draft）")
def create_app(
    payload: AppCreateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_AgentPerm),
) -> dict:
    return ok(app_publish_service.create_app(db, payload, user.id, _ip(request)))


@router.put("/{entry_id}", summary="编辑应用条目（全量替换，draft/published 均可编辑）")
def update_app(
    entry_id: int,
    payload: AppUpdateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_AgentPerm),
) -> dict:
    return ok(app_publish_service.update_app(db, entry_id, payload, user.id, _ip(request)))


@router.post("/{entry_id}/publish", summary="上架应用（前置：agent 已 published，否则 40001）")
def publish_app(
    entry_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_AgentPerm),
) -> dict:
    return ok(app_publish_service.publish_app(db, entry_id, user.id, _ip(request)))


@router.post("/{entry_id}/offline", summary="下架应用（目录即消失；新会话双表校验 40304）")
def offline_app(
    entry_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_AgentPerm),
) -> dict:
    return ok(app_publish_service.offline_app(db, entry_id, user.id, _ip(request)))
