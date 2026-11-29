"""专家中心端点（迭代 10 / T16，契约 §7.10；R10-16 管理半）。

管理端点（列表/新建/编辑/删除）全挂 require_perm("expert:manage")（无点 40301）；
GET /experts/options 为对话专家选择器，闸 agent:chat（附录 B 第 5 条：expert 不做
perm 可见性、不上应用目录，options 仅按 agent:chat 收口）。
审计 expert.create/expert.update/expert.delete 在 expert_service 内同事务落库；
expert.bind 属对话半（T11 串行链），本文件不涉及。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request, UploadFile
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.schemas.common import ok
from app.schemas.expert import ExpertCreateIn, ExpertUpdateIn
from app.services import expert_service, expert_suite

router = APIRouter(prefix="/experts", tags=["experts"])

_ExpertPerm = require_perm("expert:manage")
_ChatPerm = require_perm("agent:chat")


def _ip(request: Request) -> str:
    """客户端 IP（审计用）。"""
    return request.client.host if request.client else "unknown"


@router.get("", summary="专家列表（keyword 命中 code/name 模糊，全量无分页）")
def list_experts(
    keyword: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ExpertPerm),
) -> dict:
    return ok(expert_service.list_experts(db, keyword))


@router.get("/options", summary="对话专家选择器（仅 active；闸 agent:chat）")
def list_expert_options(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ChatPerm),
) -> dict:
    return ok(expert_service.list_options(db))


@router.post("", summary="新建专家（code 40901；persona 三段/skill/kb 校验 40001）")
def create_expert(
    payload: ExpertCreateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ExpertPerm),
) -> dict:
    return ok(expert_service.create_expert(db, payload, user.id, _ip(request)))


@router.post(
    "/suite/install",
    summary="安装专家套件（zip：expert.json + SKILL.md + skills/ 联动技能一步装齐）",
)
async def install_expert_suite(
    file: UploadFile,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ExpertPerm),
) -> dict:
    data = await file.read()
    return ok(
        expert_suite.install_suite(db, data, file.filename or "suite.zip", user.id, _ip(request))
    )


@router.put("/{expert_id}", summary="编辑专家（code 锁定 40001；skill_ids 整体替换）")
def update_expert(
    expert_id: int,
    payload: ExpertUpdateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ExpertPerm),
) -> dict:
    return ok(expert_service.update_expert(db, expert_id, payload, user.id, _ip(request)))


@router.delete("/{expert_id}", summary="删除专家（物理删除；expert_skill 先清）")
def delete_expert(
    expert_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ExpertPerm),
) -> dict:
    return ok(expert_service.delete_expert(db, expert_id, user.id, _ip(request)))
