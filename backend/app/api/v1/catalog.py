"""动态目录接口（契约 7.3）：GET /app-catalog —— 前端唯一数据源。

仅需认证（任意登录用户），目录内容按当前用户角色实时组装：
无 menu:dev / menu:sys 权限点的用户不会收到对应面板菜单。
"""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import CurrentUser, get_current_user
from app.schemas.catalog import CatalogOut
from app.schemas.common import Res, ok
from app.services import catalog_service

router = APIRouter(tags=["catalog"])


@router.get("/app-catalog", response_model=Res[CatalogOut])
def get_app_catalog(
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """获取当前用户可见的应用目录（分类/条目/菜单/快捷操作/角标统计）。"""
    return ok(catalog_service.get_catalog(db, user))
