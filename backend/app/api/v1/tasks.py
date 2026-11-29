"""定时任务端点（迭代 6 / T03，契约 §7.4）。

全部挂 require_perm("task:manage"）（无点 → 40301；D6-10 本期恰 2 新点之一）。
数据范围=本人（admin 亦然；他人 id 40401 不暴露存在性，约定 43）。
路由：GET/POST /tasks、GET /tasks/runs（运行记录中心，须在 /{task_id} 前声明）、
GET/PUT/{id}、POST/{id}/toggle、DELETE/{id}、POST/{id}/run、GET/{id}/runs。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Literal, Optional, Set

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.schemas.common import ok
from app.schemas.task import TaskCreateIn, TaskToggleIn, TaskUpdateIn
from app.services import task_executor, task_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/tasks", tags=["tasks"])

_TaskPerm = require_perm("task:manage")

# fire-and-forget 执行任务句柄集合（防 GC 提前回收 task，同 main.py 先例）
_background_runs: Set[asyncio.Task] = set()


def _ip(request: Request) -> str:
    """客户端 IP（审计用）。"""
    return request.client.host if request.client else "unknown"


@router.get("", summary="任务列表（本人范围；enabled_count/max_enabled 说明行）")
def list_tasks(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_TaskPerm),
) -> dict:
    return ok(task_service.list_tasks(db, user))


@router.post("", summary="新建任务（schedule 三模式校验；enabled=false=草稿）")
def create_task(
    payload: TaskCreateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_TaskPerm),
) -> dict:
    return ok(task_service.create_task(db, user, payload, _ip(request)))


@router.get("/runs", summary="运行记录中心（跨任务分页；本人范围 join owner；status/trigger/q/order 过滤）")
def list_all_runs(
    status: Optional[Literal["running", "success", "error", "timeout", "missed"]] = Query(default=None),
    trigger: Optional[Literal["schedule", "manual"]] = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    q: Optional[str] = Query(default=None, max_length=100),
    order: Literal["started_desc", "started_asc"] = Query(default="started_desc"),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_TaskPerm),
) -> dict:
    """任务中心页数据源：本人全部任务的运行记录（含任务名）。

    须先于 GET /{task_id} 声明（路由顺序：/runs 否则被 {task_id} 吞掉，BUG-1 同款）。
    """
    return ok(task_service.list_all_runs(db, user, status, trigger, page, size, q, order))


@router.get("/runs/{run_id}", summary="单条运行详情（B4；非本人/悬挂 40401）")
def get_run(
    run_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_TaskPerm),
) -> dict:
    """运行详情页数据源：列表按分页取，深链/刷新时那一行不一定在当前页，故给单读。"""
    return ok(task_service.get_run(db, user, run_id))


@router.get("/{task_id}", summary="单任务全量（40401 他人）")
def get_task(
    task_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_TaskPerm),
) -> dict:
    return ok(task_service.get_task(db, user, task_id))


@router.put("/{task_id}", summary="修改任务（全字段替换；schedule 变更重算 next_run_at）")
def update_task(
    task_id: int,
    payload: TaskUpdateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_TaskPerm),
) -> dict:
    return ok(task_service.update_task(db, user, task_id, payload, _ip(request)))


@router.post("/{task_id}/toggle", summary="启停任务（启用过 ≤20 闸口与 owner 校验）")
def toggle_task(
    task_id: int,
    payload: TaskToggleIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_TaskPerm),
) -> dict:
    return ok(task_service.toggle_task(db, user, task_id, payload.enabled, _ip(request)))


@router.delete("/{task_id}", summary="删除任务（硬删定义；task_run 历史保留 D6-16）")
def delete_task(
    task_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_TaskPerm),
) -> dict:
    return ok(task_service.delete_task(db, user, task_id, _ip(request)))


@router.post("/{task_id}/run", summary="手动立即运行（双闸防重 40903；当前实例直接执行）")
async def run_task(
    task_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_TaskPerm),
) -> dict:
    """手动运行（D6-7）：begin_manual_run 双闸 + 插 running 行后立即响应
    {run_id, status:'running'}；执行 fire-and-forget 走调度同管线（trigger='manual'），
    前端行内 loading 轮询 runs 首行至终态。

    async def 端点：asyncio.create_task 须绑定请求所在事件循环（同步 def 端点跑在
    线程池无运行中循环）。
    """
    result = task_service.begin_manual_run(db, user, task_id, _ip(request))
    run_task_handle = asyncio.create_task(
        task_executor.execute_task(task_id, "manual", run_id=result["run_id"])
    )
    _background_runs.add(run_task_handle)
    run_task_handle.add_done_callback(_background_runs.discard)
    return ok(result)


@router.get("/{task_id}/runs", summary="运行历史分页（missed 行 tokens/产物=NULL）")
def list_runs(
    task_id: int,
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_TaskPerm),
) -> dict:
    return ok(task_service.list_runs(db, user, task_id, page, size))
