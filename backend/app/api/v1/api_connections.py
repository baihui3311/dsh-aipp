"""API 连接与同步作业端点（2026-12-05 API 连接与数据落库）。

路由顺序铁律：静态段（/tables /data /jobs /dry-run /warehouse）必须注册在
动态段 /{ds_id} 之前——否则被 int 解析拦成 422。

鉴权沿用 datasource:manage（单用户 admin 上下文恒过），凭据只进不出。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_current_user, get_db
from app.schemas.api_connection import (
    ConnIn,
    ConnUpdateIn,
    DryRunIn,
    JobIn,
    JobUpdateIn,
    SnapshotIn,
    ToggleIn,
)
from app.schemas.common import ok
from app.services import api_sync_service

router = APIRouter(prefix="/api-connections", tags=["api-connection"])


def _client_ip(request: Request) -> str:
    return request.client.host if request and request.client else ""


# ---------------------------------------------------------------------------
# 静态段在前
# ---------------------------------------------------------------------------


@router.get("/tables", summary="warehouse 落库表概览（多连接共库）")
def list_tables(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(api_sync_service.tables(db))


@router.get("/data", summary="落库表数据浏览（只读分页）")
def browse_data(
    table: str = Query(...),
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    keyword: str = Query("", max_length=120),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    return ok(api_sync_service.browse_table(table, page=page, size=size, keyword=keyword))


@router.get("/data/detail", summary="落库表列定义与最近样本")
def data_detail(
    table: str = Query(...),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    return ok(api_sync_service.table_detail(table))


@router.post("/warehouse", summary="把 warehouse 注册为 sqlite 数据源（幂等）")
def ensure_warehouse(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(api_sync_service.ensure_warehouse_datasource(db, operator_id=user.id))


@router.post("/dry-run", summary="未保存作业的试运行（只拉不落）")
def dry_run_unsaved(payload: DryRunIn, db: Session = Depends(get_db),
                    user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(api_sync_service.dry_run(db, None, payload=payload.model_dump(exclude_none=True),
                                       max_preview=payload.max_preview))


@router.get("/jobs", summary="同步作业列表（可按连接过滤 / 只看已到点）")
def list_jobs(
    datasource_id: Optional[int] = Query(None),
    status: Optional[str] = Query(None, pattern="^(due|all)$"),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    return ok(api_sync_service.list_jobs(db, datasource_id=datasource_id, status=status))


@router.post("/jobs", summary="新建同步作业")
def create_job(payload: JobIn, request: Request, db: Session = Depends(get_db),
               user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(api_sync_service.create_job(
        db, datasource_id=payload.datasource_id, code=payload.code, name=payload.name,
        path=payload.path, description=payload.description, query=payload.query,
        method=payload.method, body=payload.body,
        rows_path=payload.rows_path, page_mode=payload.page_mode, page_param=payload.page_param,
        target_table=payload.target_table, columns=payload.columns, write_mode=payload.write_mode,
        pk_columns=payload.pk_columns, watermark_column=payload.watermark_column,
        empty_protect=payload.empty_protect, max_rows=payload.max_rows,
        interval_minutes=payload.interval_minutes, enabled=payload.enabled,
        operator_id=user.id, operator=user.username, ip=_client_ip(request)))


@router.put("/jobs/{job_id}", summary="编辑同步作业（code 不可改）")
def update_job(job_id: int, payload: JobUpdateIn, db: Session = Depends(get_db),
               user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(api_sync_service.update_job(db, job_id, **payload.model_dump(exclude_unset=True)))


@router.delete("/jobs/{job_id}", summary="删除同步作业（可选连带删表）")
def delete_job(job_id: int, drop_table: bool = Query(False), db: Session = Depends(get_db),
               user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(api_sync_service.delete_job(db, job_id, drop_table=drop_table))


@router.post("/jobs/{job_id}/run", summary="立即同步一次（在飞互斥返回 ok=false）")
def run_job(job_id: int, db: Session = Depends(get_db),
            user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(api_sync_service.run_job(db, job_id, trigger="manual"))


@router.post("/jobs/{job_id}/dry-run", summary="试运行（只拉不落，返回推断列与预览）")
def dry_run_job(job_id: int, max_preview: int = Query(20, ge=1, le=200),
                db: Session = Depends(get_db),
                user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(api_sync_service.dry_run(db, job_id, max_preview=max_preview))


@router.get("/jobs/{job_id}/runs", summary="运行历史（默认 50 条，滚动保留 200）")
def list_runs(job_id: int, limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db),
              user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(api_sync_service.list_runs(db, job_id, limit=limit))


@router.put("/jobs/{job_id}/toggle", summary="启用/停用作业")
def toggle_job(job_id: int, payload: ToggleIn, db: Session = Depends(get_db),
               user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(api_sync_service.toggle_job(db, job_id, payload.enabled))


@router.post("/jobs/{job_id}/snapshot", summary="落库表 → 网页小程序数据快照（一键联动）")
def make_snapshot(job_id: int, payload: SnapshotIn, db: Session = Depends(get_db),
                  user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(api_sync_service.make_snapshot(db, job_id, webapp_id=payload.webapp_id,
                                            row_limit=payload.row_limit))


# ---------------------------------------------------------------------------
# 连接（动态段在后）
# ---------------------------------------------------------------------------


@router.get("", summary="API 连接列表（含作业概要、落库行数与 warehouse 占用）")
def list_connections(
    keyword: Optional[str] = Query(None, max_length=64),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    return ok(api_sync_service.list_connections(db, keyword or ""))


@router.post("", summary="新建 API 连接（内部即 datasource type=api，凭证 DPAPI 加密）")
def create_connection(payload: ConnIn, request: Request, db: Session = Depends(get_db),
                      user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(api_sync_service.create_connection(
        db, name=payload.name, code=payload.code, base_url=payload.base_url,
        auth_type=payload.auth_type, username=payload.username, password=payload.password,
        remark=payload.remark, headers=payload.headers, insecure=payload.insecure,
        table_prefix=payload.table_prefix, write_mode=payload.write_mode,
        empty_protect=payload.empty_protect,
        operator_id=user.id, operator=user.username, ip=_client_ip(request)))


@router.get("/{ds_id}", summary="连接详情（含其下作业）")
def get_connection(ds_id: int, db: Session = Depends(get_db),
                   user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(api_sync_service.get_connection(db, ds_id))


@router.put("/{ds_id}", summary="编辑连接（password 留空=保持）")
def update_connection(ds_id: int, payload: ConnUpdateIn, request: Request,
                      db: Session = Depends(get_db),
                      user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(api_sync_service.update_connection(
        db, ds_id, name=payload.name, base_url=payload.base_url, auth_type=payload.auth_type,
        username=payload.username, password=payload.password, remark=payload.remark,
        headers=payload.headers, insecure=payload.insecure, table_prefix=payload.table_prefix,
        write_mode=payload.write_mode, empty_protect=payload.empty_protect,
        operator_id=user.id, operator=user.username, ip=_client_ip(request)))


@router.delete("/{ds_id}", summary="删除连接（有作业默认阻断，force 连带删表）")
def delete_connection(ds_id: int, request: Request, force: bool = Query(False),
                      db: Session = Depends(get_db),
                      user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(api_sync_service.delete_connection(
        db, ds_id, force=force, operator_id=user.id, operator=user.username, ip=_client_ip(request)))


@router.post("/{ds_id}/test", summary="探活（恒 200 + success/reason_code 三分类）")
def test_connection(ds_id: int, db: Session = Depends(get_db),
                    user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(api_sync_service.test_connection(db, ds_id))
