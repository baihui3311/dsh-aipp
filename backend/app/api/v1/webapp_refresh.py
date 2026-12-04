"""产物页定时采集任务端点（自动化任务，2026-12-04）。

webapp/app/board 的产物页数据自动刷新：绑定（数据源+SELECT SQL+间隔），
后台线程到点采集写 webapp_file[data]，页面经 /latest 感知自动刷新。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_current_user, get_db
from app.schemas.common import ok
from app.services import webapp_refresh_service

router = APIRouter(prefix="/webapp-refresh-tasks", tags=["webapp-refresh"])


class RefreshTaskIn(BaseModel):
    webapp_id: int
    datasource_id: int
    sql: str = Field(..., description="SELECT/WITH 开头的只读查询")
    interval_minutes: int = Field(60, description="采集间隔（分钟，≥1）")
    row_limit: int = Field(500, description="单次采集行数上限（≤500）")


class RefreshTaskUpdateIn(BaseModel):
    datasource_id: Optional[int] = None
    sql: Optional[str] = None
    interval_minutes: Optional[int] = None
    enabled: Optional[bool] = None


@router.get("", summary="某产物的采集任务列表")
def list_tasks(webapp_id: int = Query(...), db: Session = Depends(get_db),
               user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok({"items": webapp_refresh_service.list_tasks(db, webapp_id)})


@router.post("", summary="新建采集任务（SELECT-only）")
def create_task(payload: RefreshTaskIn, db: Session = Depends(get_db),
                user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(webapp_refresh_service.create_task(
        db, webapp_id=payload.webapp_id, datasource_id=payload.datasource_id,
        sql=payload.sql, interval_minutes=payload.interval_minutes,
        row_limit=payload.row_limit))


@router.put("/{task_id}", summary="编辑采集任务（间隔/启停/SQL/数据源）")
def update_task(task_id: int, payload: RefreshTaskUpdateIn, db: Session = Depends(get_db),
                user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(webapp_refresh_service.update_task(
        db, task_id, interval_minutes=payload.interval_minutes, enabled=payload.enabled,
        sql=payload.sql, datasource_id=payload.datasource_id))


@router.delete("/{task_id}", summary="删除采集任务")
def delete_task(task_id: int, db: Session = Depends(get_db),
                user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(webapp_refresh_service.delete_task(db, task_id))


@router.post("/{task_id}/run", summary="立即采集一次")
def run_task(task_id: int, db: Session = Depends(get_db),
             user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(webapp_refresh_service.run_task(db, webapp_refresh_service._load(db, task_id)))
