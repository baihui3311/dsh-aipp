"""数据 API 管理端点（043，全挂 dataapi:manage）。

审核动作字段名=action（与技能审核同口径）；授权全量覆盖；就地调试=以当前
登录用户身份走同一 invoke 核心（open 数据面唯一入口，双闸/RLS/留痕同源）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.schemas.common import ok
from app.schemas.data_api import DataApiGrantsIn, DataApiIn, DataApiReviewIn, DataApiUpdateIn
from app.services import data_api_service

router = APIRouter(prefix="/data-apis", tags=["data-api"])

_ApiManage = require_perm("dataapi:manage")


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.get("", summary="数据 API 列表（?status=&keyword=）")
def list_apis(
    status: str | None = None,
    keyword: str | None = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ApiManage),
) -> dict:
    return ok(data_api_service.list_apis(db, status=status, keyword=keyword))


@router.post("", summary="新建数据 API（手工入口；与 save_data_api 工具同一服务函数，落库即 pending）")
def create_api(
    payload: DataApiIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ApiManage),
) -> dict:
    return ok(
        data_api_service.create_api(
            db,
            name=payload.name,
            code=payload.code,
            source_type=payload.source_type,
            datasource_id=payload.datasource_id,
            user=user,
            ip=_ip(request),
            description=payload.description,
            view_id=payload.view_id,
            template_id=payload.template_id,
            template_code=payload.template_code,
            params=[p.model_dump() for p in payload.params],
            method=payload.method,
            max_rows=payload.max_rows,
            expire_at=payload.expire_at,
            created_source="manual",
        )
    )


@router.put("/{api_id}", summary="编辑数据 API（code/绑定对象不可改；参数契约变更回 pending）")
def update_api(
    api_id: int,
    payload: DataApiUpdateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ApiManage),
) -> dict:
    return ok(
        data_api_service.update_api(
            db, api_id, payload, user, _ip(request),
        )
    )


@router.post("/{api_id}/review", summary="审核（{\"action\":\"approve\"|\"reject\",\"note\":\"…\"}）")
def review_api(
    api_id: int,
    payload: DataApiReviewIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ApiManage),
) -> dict:
    return ok(data_api_service.review_api(db, api_id, payload.action, payload.note, user, _ip(request)))


@router.post("/{api_id}/enable", summary="启用")
def enable_api(
    api_id: int, request: Request, db: Session = Depends(get_db), user: CurrentUser = Depends(_ApiManage)
) -> dict:
    return ok(data_api_service.set_status(db, api_id, True, user, _ip(request)))


@router.post("/{api_id}/disable", summary="停用")
def disable_api(
    api_id: int, request: Request, db: Session = Depends(get_db), user: CurrentUser = Depends(_ApiManage)
) -> dict:
    return ok(data_api_service.set_status(db, api_id, False, user, _ip(request)))


@router.get("/{api_id}/grants", summary="授权用户清单")
def list_grants(
    api_id: int, db: Session = Depends(get_db), user: CurrentUser = Depends(_ApiManage)
) -> dict:
    return ok({"items": data_api_service.list_grants(db, api_id)})


@router.put("/{api_id}/grants", summary="授权用户全量覆盖（空数组=清空）")
def set_grants(
    api_id: int,
    payload: DataApiGrantsIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ApiManage),
) -> dict:
    return ok(data_api_service.set_grants(db, api_id, payload.user_ids, user, _ip(request)))


@router.post("/{api_id}/debug", summary="就地调试（以当前登录用户身份真实调用，验证按人收敛）")
async def debug_api(
    api_id: int,
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ApiManage),
) -> dict:
    row = data_api_service._get_or_404(db, api_id)
    supplied = dict(payload.get("params") or {})
    limit = payload.get("limit")
    data = await data_api_service.invoke_data_api(
        db, row.code, user, supplied, limit, int(payload.get("offset") or 0), _ip(request)
    )
    return ok(data)
