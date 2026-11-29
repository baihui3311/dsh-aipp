"""同步端点（迭代 15 / 029 DDL + 030 方案改版 + 032 数据权限方案制）：用户同步方案与数据权限派生。

全部挂 require_perm("sync:manage")（无点 → 40301）。
红线：新建用户随机密码明文不落地（服务层生成即哈希）；星空凭据零接触（复用 api_mgmt）；
数据源取数复用 execute_table_query 管线（白名单+实名复核+超时），零自拼 SQL；
数据权限同步（dataperm）：按方案（032）派生每用户可查表/字段，生成用户数据源复用
datasource_service.create_datasource（内置 code=k3perm-<星空内码>，datasource 型
code=k3perm-<方案编码>-<内码>）；032 前扁平端点保留，等价内置 k3cloud 方案。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.schemas.common import ok
from app.schemas.sync import (
    DataPermSchemeCreate,
    DataPermSchemeUpdate,
    SyncSchemeCreate,
    SyncSchemeRun,
    SyncSchemeUpdate,
)
from app.services import k3_user_sync, sync_dataperm_service, sync_scheme_service

router = APIRouter(prefix="/sync", tags=["sync"])

_SyncPerm = require_perm("sync:manage")


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


# ---------------------------------------------------------------------------
# 方案（030 改版）：列表 / CRUD / 两步流
# ---------------------------------------------------------------------------


@router.get("/schemes", summary="同步方案列表（含各方案已同步人数）")
def list_schemes(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_SyncPerm),
) -> dict:
    return ok(sync_scheme_service.list_schemes(db))


@router.post("/schemes", summary="新建同步方案（k3cloud 内置或数据源方案）")
async def create_scheme(
    payload: SyncSchemeCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_SyncPerm),
) -> dict:
    return ok(sync_scheme_service.create_scheme(db, payload, user.id, user.username, _ip(request)))


@router.put("/schemes/{scheme_id}", summary="编辑同步方案（编码不可改；内置方案不可删）")
async def update_scheme(
    scheme_id: int,
    payload: SyncSchemeUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_SyncPerm),
) -> dict:
    return ok(sync_scheme_service.update_scheme(db, scheme_id, payload, user.id, user.username, _ip(request)))


@router.delete("/schemes/{scheme_id}", summary="删除同步方案（内置方案 40001 拒绝）")
def delete_scheme(
    scheme_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_SyncPerm),
) -> dict:
    sync_scheme_service.delete_scheme(db, scheme_id, user.id, user.username, _ip(request))
    return ok({"deleted": scheme_id})


@router.get("/schemes/{scheme_id}/preview", summary="第一步：按方案拉源用户（标注 exists/skip）")
async def preview_scheme(
    scheme_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_SyncPerm),
) -> dict:
    return ok(await sync_scheme_service.preview_scheme(db, scheme_id))


@router.post("/schemes/{scheme_id}/sync", summary="第二步：同步所选账号（source=方案编码）")
async def run_scheme_sync(
    scheme_id: int,
    payload: SyncSchemeRun,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_SyncPerm),
) -> dict:
    return ok(await sync_scheme_service.run_scheme_sync(
        db, scheme_id, payload.usernames, user.id, user.username, _ip(request)
    ))


@router.get("/schemes/{scheme_id}/users", summary="方案已同步名单（source=方案编码）")
def list_scheme_users(
    scheme_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_SyncPerm),
) -> dict:
    return ok(sync_scheme_service.list_scheme_users(db, scheme_id))


# ---------------------------------------------------------------------------
# 029 兼容端点：k3cloud 全量同步（内置方案等价全选）
# ---------------------------------------------------------------------------


@router.post("/k3/users", summary="执行星空用户同步（SEC_User → sys_user 单向 upsert；审计 k3user.sync）")
def run_k3_users(
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_SyncPerm),
) -> dict:
    return ok(k3_user_sync.run_k3_user_sync(db, user.id, user.username, _ip(request)))


@router.get("/k3/users", summary="同步名单（source=k3cloud 的平台用户，含星空 ext_id/状态）")
def list_k3_users(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_SyncPerm),
) -> dict:
    return ok(k3_user_sync.list_synced_users(db))


# ---------------------------------------------------------------------------
# 数据权限同步（032 方案制）：方案 CRUD + 按方案派生 + 生成用户数据源
# ---------------------------------------------------------------------------


@router.get("/dataperm/schemes", summary="数据权限同步方案列表（含用户数/已生成数据源数）")
def list_dataperm_schemes(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_SyncPerm),
) -> dict:
    return ok(sync_dataperm_service.list_dataperm_schemes(db))


@router.post("/dataperm/schemes", summary="新建数据权限同步方案（datasource 型须先有同编码用户同步方案）")
async def create_dataperm_scheme(
    payload: DataPermSchemeCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_SyncPerm),
) -> dict:
    return ok(sync_dataperm_service.create_dataperm_scheme(db, payload, user.id, user.username, _ip(request)))


@router.put("/dataperm/schemes/{scheme_id}", summary="编辑数据权限同步方案（编码不可改；内置方案不可删）")
async def update_dataperm_scheme(
    scheme_id: int,
    payload: DataPermSchemeUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_SyncPerm),
) -> dict:
    return ok(sync_dataperm_service.update_dataperm_scheme(
        db, scheme_id, payload, user.id, user.username, _ip(request)
    ))


@router.delete("/dataperm/schemes/{scheme_id}", summary="删除数据权限同步方案（内置方案 40001 拒绝）")
def delete_dataperm_scheme(
    scheme_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_SyncPerm),
) -> dict:
    sync_dataperm_service.delete_dataperm_scheme(db, scheme_id, user.id, user.username, _ip(request))
    return ok({"deleted": scheme_id})


@router.get("/dataperm/schemes/{scheme_id}/preview", summary="按方案派生授权明细（datasource 型缺安全表=尚未分析接入）")
def preview_dataperm_scheme(
    scheme_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_SyncPerm),
) -> dict:
    return ok(sync_dataperm_service.preview_dataperm_scheme(db, scheme_id))


@router.post(
    "/dataperm/schemes/{scheme_id}/generate/{username}",
    summary="按方案生成用户数据源（code=k3perm-<方案编码>-<内码>；内置=k3perm-<内码>）",
)
async def generate_dataperm_for_scheme(
    scheme_id: int,
    username: str,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_SyncPerm),
) -> dict:
    return ok(sync_dataperm_service.generate_for_scheme(
        db, scheme_id, username, user.id, user.username, _ip(request)
    ))


# ---------------------------------------------------------------------------
# 数据权限同步（032 前兼容端点）：等价内置 k3cloud 方案
# ---------------------------------------------------------------------------


@router.get("/dataperm", summary="数据权限同步主数据（星空同步用户 × 授权派生：角色/表单/可查表/字段/规则）")
def dataperm_users(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_SyncPerm),
) -> dict:
    return ok(sync_dataperm_service.list_dataperm_users(db))


@router.post("/dataperm/{username}/generate", summary="生成用户数据源（每星空用户一个，code=k3perm-<星空内码>）")
def dataperm_generate(
    username: str,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_SyncPerm),
) -> dict:
    return ok(sync_dataperm_service.generate_user_datasource(
        db, username, user.id, user.username, _ip(request)
    ))
