"""智能体管理端点（迭代 6 / T02，契约 §7.2）。

管理端点全部挂 require_perm("agent:manage")（无点 → 40301，demo 对管理面零可见双重之一）；
读接口（列表/版本历史）同挂——A2① 直调矩阵口径（目录读走 /app-catalog，登录+可见性）。
GET /agents/options 为对话智能体选择器（输入区「选择智能体」浮层），闸 agent:chat，
仅 published 出候选——同 /experts/options、/skills/candidates 口径（非管理点）。
路由顺序纪律：/options、/import 先于 /{agent_id} 类动态路由声明。
红线：不做 DELETE（智能体仅下线）；general-agent offline → 40303。
"""
from __future__ import annotations

import json
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.schemas.agent import AgentCreateIn, AgentManifestIn, AgentUpdateIn
from app.schemas.common import ok
from app.services import agent_manifest, agent_service, kb_service

router = APIRouter(prefix="/agents", tags=["agents"])

_AgentPerm = require_perm("agent:manage")
# 对话智能体选择器（agent:chat；同 /experts/options 口径）
_ChatPerm = require_perm("agent:chat")
# 迭代 7：智能体视角绑定库只读接口挂 kb:manage（非 agent:manage，契约 §7.5 独立挂点）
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


@router.get("/options", summary="对话智能体选择器（仅 published；闸 agent:chat）")
def list_agent_options(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ChatPerm),
) -> dict:
    return ok(agent_service.list_options(db))


@router.post("", summary="新建智能体（code 40901；标记段自动注入；version=1 + v1 快照）")
def create_agent(
    payload: AgentCreateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_AgentPerm),
) -> dict:
    return ok(agent_service.create_agent(db, payload, user.id, _ip(request)))


@router.post(
    "/import",
    summary="导入智能体定义包（manifest v1；走 create/update 原语义装配，ADK 对照 #129）",
)
def import_agent_manifest(
    payload: AgentManifestIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_AgentPerm),
) -> dict:
    return ok(agent_manifest.import_manifest(db, payload, user.id, _ip(request)))


@router.get(
    "/{agent_id}/export",
    summary="导出智能体定义包（manifest v1 JSON 附件下载；落 agent.export 审计）",
)
def export_agent_manifest(
    agent_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_AgentPerm),
) -> Response:
    manifest, filename = agent_manifest.export_manifest(db, agent_id, user.id, _ip(request))
    ascii_fallback = filename.encode("ascii", "ignore").decode() or "agent"
    return Response(
        content=json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"),
        media_type="application/json",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{ascii_fallback}"; '
                f"filename*=UTF-8''{quote(filename)}"
            )
        },
    )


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
    summary="智能体视角只读绑定库列表（迭代 7 / §7.5；挂 kb:manage 非 agent:manage）",
)
def list_agent_knowledge_bases(
    code: str,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_KbPerm),
) -> dict:
    return ok(kb_service.agent_bases(db, code))
