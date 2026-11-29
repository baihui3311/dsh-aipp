"""智能体管理端点（发布台版）。

管理端点全部挂 require_perm("agent:manage")（单用户恒过，签名保留）；
读接口（列表/版本历史）同挂。GET /agents/options 为宿主侧选择器（恒可用）。
路由顺序纪律：/options 先于 /{agent_id} 类动态路由声明。
红线沿用：不做 DELETE（智能体仅下线）；general-agent offline → 40303。
manifest 导入/导出随 agent_manifest 域下线移除。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.schemas.agent import AgentCreateIn, AgentUpdateIn
from app.schemas.common import ok
from app.services import agent_service, kb_service

router = APIRouter(prefix="/agents", tags=["agents"])

_AgentPerm = require_perm("agent:manage")
_ChatPerm = require_perm("agent:chat")
_KbPerm = require_perm("kb:manage")


def _ip(request: Request) -> str:
    """客户端 IP（审计用）。"""
    return request.client.host if request.client else "unknown"


@router.get("", summary="智能体列表（keyword/status 过滤 + 分页 + entry_count）")
def list_agents(
    keyword: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_AgentPerm),
) -> dict:
    return ok(agent_service.list_agents(db, keyword, status, page, size))


@router.get("/options", summary="对话智能体选择器（仅 published）")
def list_agent_options(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ChatPerm),
) -> dict:
    return ok(agent_service.list_options(db))


@router.post("", summary="新建智能体（code 40901；version=1 + v1 快照）")
def create_agent(
    payload: AgentCreateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_AgentPerm),
) -> dict:
    return ok(agent_service.create_agent(db, payload, user.id, _ip(request)))


@router.put("/{agent_id}", summary="编辑智能体（code 锁定 40001；内容变更 version+1 快照）")
def update_agent(
    agent_id: int,
    payload: AgentUpdateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_AgentPerm),
) -> dict:
    return ok(agent_service.update_agent(db, agent_id, payload, user.id, _ip(request)))


@router.post("/{agent_id}/publish", summary="上架智能体（幂等；状态流转不产快照）")
def publish_agent(
    agent_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_AgentPerm),
) -> dict:
    return ok(agent_service.publish_agent(db, agent_id, user.id, _ip(request)))


@router.post("/{agent_id}/offline", summary="下线智能体（general-agent → 40303）")
def offline_agent(
    agent_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_AgentPerm),
) -> dict:
    return ok(agent_service.offline_agent(db, agent_id, user.id, _ip(request)))


@router.get("/{agent_id}/versions", summary="版本历史（倒序；definition_json 全量快照）")
def list_agent_versions(
    agent_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_AgentPerm),
) -> dict:
    return ok(agent_service.list_versions(db, agent_id))


@router.get(
    "/{code}/knowledge-bases",
    summary="智能体视角只读绑定库列表（挂 kb:manage）",
)
def list_agent_knowledge_bases(
    code: str,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_KbPerm),
) -> dict:
    return ok(kb_service.agent_bases(db, code))
