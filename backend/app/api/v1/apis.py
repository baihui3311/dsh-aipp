"""API 管理端点（迭代 13 / 020 DDL）。

权限口径：
- 管理面（接入程序/接口定义/授权/候选用户）：require_perm("api:manage")；
- 执行入口：require_perm("api:invoke") + 服务层第二道闸（api_endpoint_grant
  接口级授权行；持 api:manage 豁免第二道）。
红线：任何响应永不输出 password_enc（服务层序列化白名单保证）。
"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.schemas.api_mgmt import (
    ConnectorIn,
    ConnectorUpdateIn,
    EndpointIn,
    EndpointUpdateIn,
    ExecuteIn,
    GrantIn,
)
from app.schemas.common import ok
from app.services import api_mgmt_service

router = APIRouter(prefix="/apis", tags=["apis"])

_ApiManage = require_perm("api:manage")
_ApiInvoke = require_perm("api:invoke")


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


# ---------------------------------------------------------------------------
# 接入程序组
# ---------------------------------------------------------------------------


@router.get("/connectors", summary="接入程序列表（含接口计数）")
def list_connectors(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ApiManage),
) -> dict:
    return ok(api_mgmt_service.list_connectors(db))


@router.post("/connectors", summary="新建接入程序（password DPAPI 加密入库；code 冲突 40901）")
def create_connector(
    payload: ConnectorIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ApiManage),
) -> dict:
    return ok(api_mgmt_service.create_connector(db, payload, user.id, user.username, _ip(request)))


@router.put("/connectors/{connector_id}", summary="编辑接入程序（password 留空保持/非空重置）")
def update_connector(
    connector_id: int,
    payload: ConnectorUpdateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ApiManage),
) -> dict:
    return ok(
        api_mgmt_service.update_connector(db, connector_id, payload, user.id, user.username, _ip(request))
    )


@router.delete("/connectors/{connector_id}", summary="删除接入程序（级联删除其下接口定义与授权行）")
def delete_connector(
    connector_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ApiManage),
) -> dict:
    api_mgmt_service.delete_connector(db, connector_id, user.id, user.username, _ip(request))
    return ok(None)


@router.post("/connectors/{connector_id}/test", summary="连接测试（按 auth_mode 真实登录探针，结果如实回报）")
def test_connector(
    connector_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ApiManage),
) -> dict:
    return ok(api_mgmt_service.test_connector(db, connector_id))


# ---------------------------------------------------------------------------
# 接口定义组
# ---------------------------------------------------------------------------


@router.get("/endpoints", summary="接口定义列表（?connector_id= 过滤；含授权计数）")
def list_endpoints(
    connector_id: int = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ApiManage),
) -> dict:
    return ok(api_mgmt_service.list_endpoints(db, connector_id))


@router.post("/endpoints", summary="新建接口定义（path 必须 kdsvc 全路径；params_json 合法 JSON 数组）")
def create_endpoint(
    payload: EndpointIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ApiManage),
) -> dict:
    return ok(api_mgmt_service.create_endpoint(db, payload, user.id, user.username, _ip(request)))


@router.put("/endpoints/{endpoint_id}", summary="编辑接口定义")
def update_endpoint(
    endpoint_id: int,
    payload: EndpointUpdateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ApiManage),
) -> dict:
    return ok(
        api_mgmt_service.update_endpoint(db, endpoint_id, payload, user.id, user.username, _ip(request))
    )


@router.delete("/endpoints/{endpoint_id}", summary="删除接口定义（级联删除授权行）")
def delete_endpoint(
    endpoint_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ApiManage),
) -> dict:
    api_mgmt_service.delete_endpoint(db, endpoint_id, user.id, user.username, _ip(request))
    return ok(None)


# ---------------------------------------------------------------------------
# 授权组
# ---------------------------------------------------------------------------


@router.get("/grant-users", summary="授权候选用户清单（启用状态）")
def list_grant_users(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ApiManage),
) -> dict:
    return ok(api_mgmt_service.list_grant_users(db))


@router.get("/endpoints/{endpoint_id}/grants", summary="接口授权清单（用户维度）")
def list_grants(
    endpoint_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ApiManage),
) -> dict:
    return ok(api_mgmt_service.list_grants(db, endpoint_id))


@router.post("/grants", summary="授权用户使用接口（重复绑定 40901）")
def bind_grant(
    payload: GrantIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ApiManage),
) -> dict:
    return ok(api_mgmt_service.bind_grant(db, payload, user.id, user.username, _ip(request)))


@router.delete("/grants/{grant_id}", summary="解除用户-接口授权")
def unbind_grant(
    grant_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ApiManage),
) -> dict:
    api_mgmt_service.unbind_grant(db, grant_id, user.id, user.username, _ip(request))
    return ok(None)


# ---------------------------------------------------------------------------
# 数据记录组（028：每次执行一行日志，成功含对方系统回写的表序号 ID）
# ---------------------------------------------------------------------------


@router.get("/data-records", summary="API 数据记录分页列表（?endpoint_id=&status=ok|error&order= 过滤）")
def list_data_records(
    page: int = 1,
    size: int = 20,
    endpoint_id: int = None,
    status: str = None,
    order: Literal["id_desc", "id_asc"] = Query(default="id_desc"),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ApiManage),
) -> dict:
    return ok(api_mgmt_service.list_data_records(db, page, size, endpoint_id, status, order))


@router.get("/data-records/{record_id}", summary="单条调用留痕详情（B5；不存在 40401）")
def get_data_record(
    record_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ApiManage),
) -> dict:
    """详情页数据源：列表按分页取，深链/刷新时那一行不一定在当前页，故给单读。"""
    return ok(api_mgmt_service.get_data_record(db, record_id))


# ---------------------------------------------------------------------------
# 执行入口（api:invoke + 接口级授权双闸）
# ---------------------------------------------------------------------------


@router.post("/endpoints/{endpoint_id}/execute", summary="执行接口（星空 kdsvc 代理；未授权 40301）")
def execute_endpoint(
    endpoint_id: int,
    payload: ExecuteIn = None,
    request: Request = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_ApiInvoke),
) -> dict:
    return ok(
        api_mgmt_service.execute_endpoint(
            db, endpoint_id, payload or ExecuteIn(), user, user.username, _ip(request)
        )
    )
