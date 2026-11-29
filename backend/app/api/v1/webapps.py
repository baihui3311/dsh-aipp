"""网页小程序端点（迭代 11 起）。

管理面挂 require_perm("webapp:manage")（列表/发布/更新/删除）；
详情/数据文件/版本/options 挂 agent:chat（登录即可看——全屏页 /webapp/{id} 由
会话内打开，非管理闸；options 限定本人发布，采集任务绑定面用）。
路由顺序纪律：/options、/{webapp_id}/latest、/{webapp_id}/files/{name} 均先于
或独立于 /{webapp_id} 动态段注册，无前缀重叠陷阱。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.schemas.common import ok
from app.schemas.webapp import WebAppPublishIn, WebAppUpdateIn
from app.services import webapp_service

router = APIRouter(prefix="/webapps", tags=["webapps"])

_ManagePerm = require_perm("webapp:manage")
_ChatPerm = require_perm("agent:chat")


def _ip(request: Request) -> str:
    """客户端 IP（审计用）。"""
    return request.client.host if request.client else "unknown"


@router.get("", summary="网页小程序列表（?keyword=&agent_code= 分页，摘要不含 html）")
def list_webapps(
    keyword: Optional[str] = Query(default=None),
    agent_code: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ManagePerm),
) -> dict:
    return ok(webapp_service.list_webapps(db, keyword, agent_code, page, size))


@router.post("", summary="发布网页小程序（来源=报告产物 kind='report'，快照落库）")
def publish_webapp(
    payload: WebAppPublishIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ManagePerm),
) -> dict:
    return ok(
        webapp_service.publish_webapp(
            db, artifact_id=payload.artifact_id, title=payload.title,
            description=payload.description, user=user, ip=_ip(request),
        )
    )


@router.get("/options", summary="本人发布的小程序候选（采集任务绑定面；created_by 收窄）")
def webapp_options(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ChatPerm),
) -> dict:
    return ok({"items": webapp_service.webapp_options(db, user.id)})


@router.get("/{webapp_id}/latest", summary="轻量版本端点（版本水位 + 文件时间戳映射，全屏页轮询用）")
def get_webapp_latest(
    webapp_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ChatPerm),
) -> dict:
    return ok(webapp_service.latest(db, webapp_id))


@router.get("/{webapp_id}/files/{name}", summary="单数据文件全文（JSONP 形态 .js，全屏页内联注入用）")
def get_webapp_file(
    webapp_id: int,
    name: str,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ChatPerm),
) -> dict:
    return ok(webapp_service.get_webapp_file(db, webapp_id, name))


@router.get("/{webapp_id}", summary="网页小程序详情（含 html 全文 + 数据文件摘要，挂 agent:chat）")
def get_webapp(
    webapp_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ChatPerm),
) -> dict:
    return ok(webapp_service.get_webapp(db, webapp_id))


@router.put("/{webapp_id}", summary="更新网页小程序（重命名/改描述）")
def update_webapp(
    webapp_id: int,
    payload: WebAppUpdateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ManagePerm),
) -> dict:
    return ok(
        webapp_service.update_webapp(
            db, webapp_id, title=payload.title, description=payload.description,
            user=user, ip=_ip(request),
        )
    )


@router.delete("/{webapp_id}", summary="删除网页小程序（硬删快照）")
def delete_webapp(
    webapp_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ManagePerm),
) -> dict:
    return ok(webapp_service.delete_webapp(db, webapp_id, user=user, ip=_ip(request)))
