"""模型通道端点（迭代 10 / T09，契约 §7.11，R10-23 P1，D10-20）。

全部挂 require_perm("model:manage")（无点 → 40301）。
红线：任何响应永不输出 api_key / key_encrypted（服务层序列化白名单保证，
仅 has_key 布尔）；set_default 事务内清旧置新（默认唯一）；删除双保护
（默认通道 40001 / 被 agent 引用 40902）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.schemas.channel import ChannelCreateIn, ChannelUpdateIn
from app.schemas.common import ok
from app.services import model_channel_service

router = APIRouter(prefix="/model-channels", tags=["channels"])

_ModelPerm = require_perm("model:manage")


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.get("", summary="模型通道列表（密钥零回显，仅 has_key 布尔）")
def list_channels(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ModelPerm),
) -> dict:
    return ok(model_channel_service.list_channels(db))


@router.get("/options", summary="通道选项（用户级：新建对话通道选择器；仅 active，零 base_url/密钥回显）")
def list_channel_options(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(require_perm("agent:chat")),
) -> dict:
    return ok(model_channel_service.list_channel_options(db))


@router.post("", summary="新建模型通道（api_key → DPAPI 信封落库；code 冲突 40901）")
def create_channel(
    payload: ChannelCreateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ModelPerm),
) -> dict:
    return ok(model_channel_service.create_channel(db, payload, user.id, user.username, _ip(request)))


@router.put("/{channel_id}", summary="编辑模型通道（api_key 缺省=不变；status 仅 active/disabled）")
def update_channel(
    channel_id: int,
    payload: ChannelUpdateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ModelPerm),
) -> dict:
    return ok(
        model_channel_service.update_channel(db, channel_id, payload, user.id, user.username, _ip(request))
    )


@router.post("/{channel_id}/test", summary="连通测试（models 列表轻量探测，10s 护栏，脱敏失败原因）")
def test_channel(
    channel_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ModelPerm),
) -> dict:
    return ok(model_channel_service.test_connection(db, channel_id, user.id, user.username, _ip(request)))


@router.post("/{channel_id}/set-default", summary="设为默认通道（事务内清旧置新，默认唯一）")
def set_default_channel(
    channel_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ModelPerm),
) -> dict:
    return ok(model_channel_service.set_default(db, channel_id, user.id, user.username, _ip(request)))


@router.delete("/{channel_id}", summary="删除模型通道（默认禁删 40001；被引用 40902）")
def delete_channel(
    channel_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ModelPerm),
) -> dict:
    model_channel_service.delete_channel(db, channel_id, user.id, user.username, _ip(request))
    return ok({"deleted": True})
