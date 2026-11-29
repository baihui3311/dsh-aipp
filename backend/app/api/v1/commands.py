"""受控命令端点（迭代 10 / T07，契约 §7.5；R10-07/R10-08；codex 对照 C-3 扩）。

四端点全挂 command:confirm（D10-23 单点口径：见点即见，确认操作同点）：
- GET    /commands                分页列表（draft_json 不回显，D10-17 防护）
- GET    /commands/{id}           详情（draft 服务端剥离 confirm_token 后返回）
- POST   /commands/{id}/confirm   头 X-Confirm-Token（D10-17 一次性票据；
                                  CSRF 语义等价+越权确认双防；幂等重放直返首次结果）；
                                  Query remember=session 批准固化（C-3：本会话内
                                  同类命令后续自动执行）
- POST   /commands/{id}/cancel    头 X-Confirm-Token（仅发起人）

确认策略管理（C-3，同挂 command:confirm；无新增端点权限点）：
- GET    /commands/policy-rules        规则分页列表（只读）
- DELETE /commands/policy-rules/{id}   删规则（仅收窄自动化，安全方向）；
   规则只经种子/批准固化产生，不提供手工新增端点

起草无公开 API（§7.5：内部工具 submit_write_command，T10 经 command_service
.create_draft 落库 + SSE 确认卡片下发 token）。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Header, Query, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.schemas.common import ok
from app.services import command_policy, command_service

router = APIRouter(prefix="/commands", tags=["commands"])

_ConfirmPerm = require_perm("command:confirm")


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.get("", summary="命令中心分页列表（draft_json 不回显）")
def list_commands(
    status: Optional[str] = Query(default=None, pattern="^(draft|confirmed|executed|failed|cancelled)$"),
    scene_code: Optional[str] = Query(default=None, max_length=50),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ConfirmPerm),
) -> dict:
    return ok(command_service.list_commands(
        db, status=status, scene_code=scene_code, page=page, size=size))


@router.get("/policy-rules", summary="确认策略规则分页列表（C-3）")
def list_policy_rules(
    scene_code: Optional[str] = Query(default=None, max_length=50),
    scope: Optional[str] = Query(default=None, pattern="^(global|session)$"),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ConfirmPerm),
) -> dict:
    return ok(command_policy.list_rules(
        db, scene_code=scene_code, scope=scope, page=page, size=size))


@router.delete("/policy-rules/{rule_pk}", summary="删除确认策略规则（仅收窄自动化）")
def delete_policy_rule(
    rule_pk: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ConfirmPerm),
) -> dict:
    command_policy.delete_rule(db, rule_pk, user_id=user.id, ip=_ip(request))
    return ok({"deleted": True})


@router.get("/{command_pk}", summary="命令详情（confirm_token 服务端剥离）")
def get_command(
    command_pk: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ConfirmPerm),
) -> dict:
    return ok(command_service.get_command_detail(db, command_pk))


@router.post("/{command_pk}/confirm", summary="确认并执行（X-Confirm-Token 头校验，幂等；remember=session 批准固化）")
def confirm_command(
    command_pk: int,
    request: Request,
    x_confirm_token: Optional[str] = Header(default=None),
    remember: Optional[str] = Query(default=None, pattern="^session$"),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ConfirmPerm),
) -> dict:
    return ok(command_service.confirm_command(
        db, command_pk, token=x_confirm_token, user_id=user.id, ip=_ip(request),
        remember_session=(remember == "session")))


@router.post("/{command_pk}/cancel", summary="取消命令（X-Confirm-Token 头校验，仅发起人）")
def cancel_command(
    command_pk: int,
    request: Request,
    x_confirm_token: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ConfirmPerm),
) -> dict:
    return ok(command_service.cancel_command(
        db, command_pk, token=x_confirm_token, user_id=user.id, ip=_ip(request)))
