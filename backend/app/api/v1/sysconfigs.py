"""系统设置端点（迭代 10 / T04，契约 §7.6）：sys_config KV CRUD。

全模块挂 require_perm("config:manage")（R10-09，无点 → 40301）；
实现=sys_config_service（D10-18 热生效缓存：写后即失效，读取方经 get_config 取用）；
统一信封 + 复用既有错误码（40001/40301/40401/40901），零新增。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.schemas.common import ok
from app.schemas.sysconfig import ConfigCreateIn, ConfigUpdateIn
from app.services import sys_config_service

router = APIRouter(prefix="/configs", tags=["configs"])

_ConfigPerm = require_perm("config:manage")


def _ip(request: Request) -> str:
    """客户端 IP（审计用）。"""
    return request.client.host if request.client else "unknown"


@router.get("", summary="系统设置分组列表（group_code 分组，全量 KV）")
def list_configs(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ConfigPerm),
) -> dict:
    return ok(sys_config_service.list_configs(db))


@router.post("", summary="新建配置键（UQ 冲突 40901；类型校验 40001）")
def create_config(
    payload: ConfigCreateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ConfigPerm),
) -> dict:
    return ok(
        sys_config_service.create_config(
            db,
            group_code=payload.group_code,
            cfg_key=payload.cfg_key,
            cfg_value=payload.cfg_value,
            value_type=payload.value_type,
            description=payload.description,
            user_id=user.id,
            ip=_ip(request),
        )
    )


@router.put("/{group_code}/{cfg_key}", summary="更新配置值（类型校验 40001；写后缓存即失效）")
def update_config(
    group_code: str,
    cfg_key: str,
    payload: ConfigUpdateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ConfigPerm),
) -> dict:
    return ok(
        sys_config_service.update_config(
            db, group_code, cfg_key, payload.cfg_value, user.id, _ip(request)
        )
    )


@router.delete("/{group_code}/{cfg_key}", summary="删除配置键（种子管控 4 键禁删 40001）")
def delete_config(
    group_code: str,
    cfg_key: str,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ConfigPerm),
) -> dict:
    return ok(sys_config_service.delete_config(db, group_code, cfg_key, user.id, _ip(request)))
