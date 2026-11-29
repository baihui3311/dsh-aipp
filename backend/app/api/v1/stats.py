"""用量统计与系统状态端点（迭代 5 / T03，契约 7.2/7.5，挂 stats:read）。

- GET /stats/usage：用量聚合（dim=day|user|model|agent，estimated 分列，UTC 日界）
- GET /system/status：简版监控快照（D5-10，复用 stats:read 不建新点）
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.schemas.common import ok
from app.services import stats_service

router = APIRouter(tags=["stats"])

_StatsPerm = require_perm("stats:read")


@router.get("/stats/usage", summary="用量统计聚合（5 维度，estimated 分列，UTC 日界，跨度 ≤90 天）")
def get_usage(
    dim: str = Query("day"),
    date_from: Optional[str] = Query(None, alias="from"),
    date_to: Optional[str] = Query(None, alias="to"),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_StatsPerm),
) -> dict:
    return ok(stats_service.usage(db, dim=dim, date_from=date_from, date_to=date_to))


@router.get("/system/status", summary="系统状态简版快照（版本/时长/db/redis/核心表行数）")
def get_system_status(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_StatsPerm),
) -> dict:
    return ok(stats_service.system_status(db))
