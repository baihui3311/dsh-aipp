"""组织架构端点（迭代 10 / T03，契约 §7.2；R10-01）。

除 /orgs/options 闸=user:manage（用户编辑页部门下拉）外，全模块挂 org:manage。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.schemas.common import ok
from app.schemas.org import DeptCreateIn, DeptMoveIn, DeptStatusIn, DeptUpdateIn
from app.services import org_service

router = APIRouter(prefix="/orgs", tags=["orgs"])

_OrgPerm = require_perm("org:manage")
_UserPerm = require_perm("user:manage")


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.get("/tree", summary="组织树全量（含 user_count，children 递归）")
def get_tree(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_OrgPerm),
) -> dict:
    return ok(org_service.get_tree(db))


@router.get("/options", summary="部门下拉素材（用户编辑页；闸=user:manage）")
def list_options(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_UserPerm),
) -> dict:
    return ok(org_service.list_options(db))


@router.post("", summary="新建部门（code 唯一 40901；parent 不存在 40401）")
def create_dept(
    payload: DeptCreateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_OrgPerm),
) -> dict:
    return ok(org_service.create_dept(db, payload, user.id, user.username, _ip(request)))


@router.put("/{dept_id}", summary="修改部门（name/sort/leader/code）")
def update_dept(
    dept_id: int,
    payload: DeptUpdateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_OrgPerm),
) -> dict:
    return ok(org_service.update_dept(db, dept_id, payload, user.id, user.username, _ip(request)))


@router.put("/{dept_id}/move", summary="移动部门（成环 40001）")
def move_dept(
    dept_id: int,
    payload: DeptMoveIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_OrgPerm),
) -> dict:
    return ok(
        org_service.move_dept(db, dept_id, payload.new_parent_id, user.id, user.username, _ip(request))
    )


@router.put("/{dept_id}/status", summary="停用/启用部门（停用仅灰显）")
def set_status(
    dept_id: int,
    payload: DeptStatusIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_OrgPerm),
) -> dict:
    return ok(org_service.set_status(db, dept_id, payload.status, user.id, user.username, _ip(request)))


@router.delete("/{dept_id}", summary="删除部门（有子部门/在职用户 40001）")
def delete_dept(
    dept_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_OrgPerm),
) -> dict:
    return ok(org_service.delete_dept(db, dept_id, user.id, user.username, _ip(request)))


@router.get("/{dept_id}/users", summary="选中部门用户列")
def list_dept_users(
    dept_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_OrgPerm),
) -> dict:
    return ok(org_service.list_dept_users(db, dept_id))
