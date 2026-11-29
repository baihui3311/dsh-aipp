"""插件端点（迭代 10 / T14，契约 §7.9 全 5 端点；R10-15 P1，D10-1 案 A）。

全模块挂 require_perm("plugin:manage")（列表/上传/启停/卸载）；
生命周期语义（install=注册内含技能包/enable-disable=联动技能启停/uninstall=
状态+联动停用）归 plugin_service，技能注册复用 skill_service 同一安装流。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request, UploadFile
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.schemas.common import ok
from app.services import plugin_service

router = APIRouter(prefix="/plugins", tags=["plugins"])

_PluginPerm = require_perm("plugin:manage")


def _ip(request: Request) -> str:
    """客户端 IP（审计用）。"""
    return request.client.host if request.client else "unknown"


@router.get("", summary="插件列表（manifest 摘要 contains.skills）")
def list_plugins(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_PluginPerm),
) -> dict:
    return ok(plugin_service.list_plugins(db))


@router.post("/upload", summary="上传插件（manifest 校验+内含技能包同口径注册）")
async def upload_plugin(
    file: UploadFile,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_PluginPerm),
) -> dict:
    data = await file.read()
    return ok(
        plugin_service.upload_plugin(db, data, file.filename or "plugin.zip", user.id, _ip(request))
    )


@router.post("/{plugin_id}/enable", summary="启用（内含技能前置 approved，联动启用）")
def enable_plugin(
    plugin_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_PluginPerm),
) -> dict:
    return ok(plugin_service.set_plugin_status(db, plugin_id, "enable", user.id, _ip(request)))


@router.post("/{plugin_id}/disable", summary="停用（联动内含技能停用）")
def disable_plugin(
    plugin_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_PluginPerm),
) -> dict:
    return ok(plugin_service.set_plugin_status(db, plugin_id, "disable", user.id, _ip(request)))


@router.delete("/{plugin_id}", summary="卸载（状态 uninstalled+联动停用，留痕不删行）")
def uninstall_plugin(
    plugin_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_PluginPerm),
) -> dict:
    return ok(plugin_service.uninstall_plugin(db, plugin_id, user.id, _ip(request)))
