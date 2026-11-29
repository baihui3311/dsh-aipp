"""数据 API 对外数据面（043）：GET|POST /open/data/{code}。

认证=双通道既有 get_current_user（Bearer JWT 或 X-API-Key）；四道闸与执行核心
全部在 data_api_service.invoke_data_api（单一收敛点）。限流 rl:open 桶由中间件
按路径命中（与 login/chat/ds 桶并存互不挤占）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_current_user, get_db
from app.schemas.common import ok
from app.services import data_api_service

router = APIRouter(prefix="/open", tags=["open-data"])


async def _invoke(code: str, request: Request, db: Session, user: CurrentUser) -> dict:
    ip = request.client.host if request.client else "unknown"
    if request.method == "GET":
        supplied = {k: v for k, v in request.query_params.items() if k not in ("limit", "offset")}
        limit = request.query_params.get("limit")
        offset = request.query_params.get("offset")
    else:
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}
        supplied = dict(body.get("params") or {k: v for k, v in body.items() if k not in ("limit", "offset", "params")})
        limit = body.get("limit")
        offset = body.get("offset")
    data = await data_api_service.invoke_data_api(
        db, code, user, supplied,
        int(limit) if limit not in (None, "") else None,
        int(offset) if offset not in (None, "") else 0,
        ip,
    )
    return ok(data)


@router.get("/data/{code}", summary="调用数据 API（只读；行级过滤按调用者身份生效）")
async def invoke_get(
    code: str,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    return await _invoke(code, request, db, user)


@router.post("/data/{code}", summary="调用数据 API（JSON body 传参：{params:{…}, limit, offset}）")
async def invoke_post(
    code: str,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    return await _invoke(code, request, db, user)
