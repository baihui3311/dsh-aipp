"""分类管理端点（契约：仅 catalog:manage 权限；企业应用态分类 CRUD + xlsx 导入 + 模板下载）。
菜单维护仅 admin 可用由 permission_code=catalog:manage 驱动（r_admin 自动持有全部权限点）。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.schemas.common import ok
from app.services import category_admin_service

router = APIRouter(prefix="/sys/categories", tags=["sys-catalog"])

_Perm = require_perm("catalog:manage")


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


class CategoryCreateIn(BaseModel):
    """新建分类入参（icon_svg 缺省走服务端默认图标）。"""

    name: str = Field(min_length=1, max_length=50)
    group_code: Optional[str] = Field(default=None, pattern="^(ai-brain)$")
    sort: int = Field(default=0, ge=0, le=9999)
    icon_svg: Optional[str] = Field(default=None, max_length=2000)
    # 042 组织限定（NULL=全集团可见）
    group_id: Optional[int] = None
    company_id: Optional[int] = None


class CategoryUpdateIn(BaseModel):
    """修改分类入参（全字段可选=部分更新）。"""

    name: Optional[str] = Field(default=None, min_length=1, max_length=50)
    group_code: Optional[str] = Field(default=None, pattern="^(ai-brain)$")
    sort: Optional[int] = Field(default=None, ge=0, le=9999)
    icon_svg: Optional[str] = Field(default=None, max_length=2000)
    enabled: Optional[bool] = None
    # 042 组织限定：org_set=前端显式提交本批字段（覆盖语义，含清空=NULL）
    group_id: Optional[int] = None
    company_id: Optional[int] = None
    org_set: bool = False


@router.get("", summary="分类列表（含停用 + 条目计数，AI大脑组在前）")
def list_categories(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_Perm),
) -> dict:
    return ok({"items": category_admin_service.list_categories(db, user.tenant_id)})


@router.post("", summary="新增分类（手工）")
def create_category(
    payload: CategoryCreateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_Perm),
) -> dict:
    return ok(
        category_admin_service.create_category(
            db,
            user.tenant_id,
            name=payload.name.strip(),
            group_code=payload.group_code,
            sort=payload.sort,
            icon_svg=payload.icon_svg,
            operator=user.username,
            ip=_ip(request),
            group_id=payload.group_id,
            company_id=payload.company_id,
        )
    )


@router.put("/{category_id}", summary="修改分类（部分更新）")
def update_category(
    category_id: int,
    payload: CategoryUpdateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_Perm),
) -> dict:
    return ok(
        category_admin_service.update_category(
            db,
            user.tenant_id,
            category_id,
            name=payload.name.strip() if payload.name is not None else None,
            group_code=payload.group_code,
            sort=payload.sort,
            icon_svg=payload.icon_svg,
            enabled=payload.enabled,
            operator=user.username,
            ip=_ip(request),
            group_id=payload.group_id,
            company_id=payload.company_id,
            org_set=payload.org_set,
        )
    )


@router.delete("/{category_id}", summary="删除分类（有条目阻断 40902；级联清授权行）")
def delete_category(
    category_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_Perm),
) -> dict:
    return ok(
        category_admin_service.delete_category(
            db, user.tenant_id, category_id, operator=user.username, ip=_ip(request)
        )
    )


@router.post("/import", summary="Excel 批量导入分类（按名称 upsert）")
async def import_categories(
    request: Request,
    file: UploadFile,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_Perm),
) -> dict:
    content = await file.read()
    return ok(
        category_admin_service.import_categories(
            db,
            user.tenant_id,
            content,
            operator=user.username,
            ip=_ip(request),
        )
    )


@router.get("/import-template", summary="下载导入模板（.xlsx）")
def download_import_template(
    user: CurrentUser = Depends(_Perm),
) -> StreamingResponse:
    data = category_admin_service.import_template_bytes()
    return StreamingResponse(
        iter([data]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=category-import-template.xlsx"},
    )
