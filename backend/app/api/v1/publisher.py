"""发布台路由（FE-01/04/05/11/12）：画廊 / 发布管理 / 发布日志 / 系统信息。"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_current_user, get_db
from app.models.publish import PublishLog
from app.schemas.common import ok, iso_z
from app.schemas.publish import PublishIn, PublishUpdateIn
from app.services import publish_service

router = APIRouter(tags=["publisher"])


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _actor(user: CurrentUser) -> str:
    return "ui"


@router.get("/gallery", summary="发布画廊聚合（分类计数 + 卡片列表）")
def gallery(
    category: Optional[str] = Query(default=None),
    kind: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    return ok(publish_service.gallery(db, category=category, kind=kind, q=q))


@router.get("/publish-entries/{entry_id}", summary="发布条目详情")
def get_entry(entry_id: int, db: Session = Depends(get_db),
              user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(publish_service.get_entry(db, entry_id))


@router.get("/publish-entries", summary="发布条目列表（管理页）")
def list_entries(
    kind: Optional[str] = Query(default=None),
    category: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    return ok(publish_service.list_entries(db, kind=kind, category=category, status=status,
                                           q=q, page=page, size=size))


@router.post("/publish-entries", summary="发布（人工兜底入口；常规发布走 DSH 会话）")
def create_entry(
    payload: PublishIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    out = publish_service.publish(
        db, kind=payload.kind, title=payload.title, description=payload.description,
        category_code=payload.category_code, html=payload.html,
        prompt_preset=payload.prompt_preset, welcome_prompt=payload.welcome_prompt,
        icon_svg=payload.icon_svg, data=payload.data, actor="ui",
        confirm=True,  # 界面人工点击即确认（守闸 prompt 档只拦无人确认的会话写）
    )
    return ok(out)


@router.put("/publish-entries/{entry_id}", summary="编辑发布物（元数据/内容/状态）")
def update_entry(
    entry_id: int,
    payload: PublishUpdateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    return ok(publish_service.update_entry(
        db, entry_id,
        title=payload.title, description=payload.description,
        kind=payload.kind,
        category_code=payload.category_code, icon_svg=payload.icon_svg,
        sort=payload.sort, html=payload.html, data=payload.data,
        status=payload.status, actor="ui",
        confirm=True,  # 界面人工点击即确认
    ))


@router.post("/publish-entries/{entry_id}/unpublish", summary="下架（可恢复）")
def unpublish_entry(entry_id: int, db: Session = Depends(get_db),
                    user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(publish_service.unpublish(db, entry_id, actor="ui", confirm=True))


@router.post("/publish-entries/{entry_id}/republish", summary="恢复发布")
def republish_entry(entry_id: int, db: Session = Depends(get_db),
                    user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(publish_service.republish(db, entry_id, actor="ui"))


@router.delete("/publish-entries/{entry_id}", summary="删除条目（快照按血缘保留）")
def delete_entry(entry_id: int, db: Session = Depends(get_db),
                 user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(publish_service.delete_entry(db, entry_id, actor="ui"))


@router.get("/stats/dashboard", summary="统计大屏聚合（发布/调用/知识）")
def stats_dashboard(days: int = Query(default=14, ge=1, le=60),
                    db: Session = Depends(get_db),
                    user: CurrentUser = Depends(get_current_user)) -> dict:
    from app.services import stats_service
    return ok(stats_service.dashboard(db, days=days))


@router.get("/system-info", summary="系统信息（只读）")
def system_info(db: Session = Depends(get_db),
                user: CurrentUser = Depends(get_current_user)) -> dict:
    from app.services import stats_service
    return ok(stats_service.system_info(db))


@router.get("/publish-logs", summary="发布日志（时间倒序）")
def publish_logs(
    action: Optional[str] = Query(default=None),
    actor: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    from sqlalchemy import func
    conds = []
    if action:
        conds.append(PublishLog.action == action)
    if actor:
        conds.append(PublishLog.actor == actor)
    total = int(db.scalar(select(func.count()).select_from(PublishLog).where(*conds)) or 0)
    rows = db.scalars(
        select(PublishLog).where(*conds).order_by(PublishLog.id.desc())
        .offset((page - 1) * size).limit(size)
    ).all()
    return ok({
        "total": total,
        "items": [
            {"id": int(r.id), "entry_id": int(r.entry_id) if r.entry_id else None,
             "action": r.action, "actor": r.actor,
             "detail": r.detail_json, "created_at": iso_z(r.created_at)}
            for r in rows
        ],
    })


