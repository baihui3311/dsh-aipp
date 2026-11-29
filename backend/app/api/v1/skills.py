"""技能端点（迭代 10 / T05，契约 §7.4 全 9 端点；R10-03~06/R10-18）。

管理面挂 require_perm("skill:manage")（列表/上传/详情/审核/启停/删除/沉淀草稿）；
candidates 闸 agent:chat（D10-21① @唤起候选，非管理点，使用点逐技能过滤）。
路由顺序纪律：/candidates 与 /draft-from-message 必须先于 /{skill_id} 声明。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request, UploadFile
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.schemas.common import ok
from app.schemas.skill import SkillDraftFromMessageIn, SkillReviewIn
from app.services import skill_service

router = APIRouter(prefix="/skills", tags=["skills"])

_SkillPerm = require_perm("skill:manage")
_ChatPerm = require_perm("agent:chat")


def _ip(request: Request) -> str:
    """客户端 IP（审计用）。"""
    return request.client.host if request.client else "unknown"


@router.get("", summary="技能列表（?status=&source=&keyword= 分页）")
def list_skills(
    status: Optional[str] = Query(default=None),
    source: Optional[str] = Query(default=None),
    keyword: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_SkillPerm),
) -> dict:
    return ok(skill_service.list_skills(db, status, source, keyword, page, size))


@router.post("/upload", summary="上传技能包（解析→扫描→落库一步完成；对抗包 40001）")
async def upload_skill(
    file: UploadFile,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_SkillPerm),
) -> dict:
    data = await file.read()
    return ok(
        skill_service.upload_skill(db, data, file.filename or "skill.zip", user.id, _ip(request))
    )


@router.get("/candidates", summary="@唤起候选（enabled+approved+持 skill:{code}:use 使用点）")
def list_candidates(
    keyword: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ChatPerm),
) -> dict:
    return ok(skill_service.list_candidates(db, user.permissions, keyword))


@router.post("/draft-from-message", summary="对话沉淀 SKILL.md 草稿（frontmatter 预填）")
def draft_from_message(
    payload: SkillDraftFromMessageIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_SkillPerm),
) -> dict:
    return ok(
        skill_service.draft_from_message(
            db, payload.message_id, payload.name, payload.description, user.id, _ip(request)
        )
    )


@router.get("/{skill_id}", summary="技能详情（skill_md+scan_report+bindings+grants）")
def get_skill(
    skill_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_SkillPerm),
) -> dict:
    return ok(skill_service.get_skill_detail(db, skill_id))


@router.post("/{skill_id}/review", summary="审核（approve 前置扫描通过；reject 即停用）")
def review_skill(
    skill_id: int,
    payload: SkillReviewIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_SkillPerm),
) -> dict:
    return ok(
        skill_service.review_skill(
            db, skill_id, payload.action, payload.comment, user.id, _ip(request)
        )
    )


@router.post("/{skill_id}/enable", summary="启用（前置 review_status=approved，否则 40001）")
def enable_skill(
    skill_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_SkillPerm),
) -> dict:
    return ok(skill_service.set_skill_status(db, skill_id, "enable", user.id, _ip(request)))


@router.post("/{skill_id}/disable", summary="停用（停用即 @候选不可见）")
def disable_skill(
    skill_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_SkillPerm),
) -> dict:
    return ok(skill_service.set_skill_status(db, skill_id, "disable", user.id, _ip(request)))


@router.delete("/{skill_id}", summary="删除（有绑定 40902；同 code 末行连盘清理）")
def delete_skill(
    skill_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_SkillPerm),
) -> dict:
    return ok(skill_service.delete_skill(db, skill_id, user.id, _ip(request)))
