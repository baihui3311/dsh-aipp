"""多语言端点（042）：bundle 查询 + 条目管理（i18n:manage 闸）+ 种子同步 + Excel 导入。

- GET /i18n/bundle 免鉴权（登录页切换语言需在持 token 前取包；内容仅界面文案，
  无敏感数据——与 /client-setup 免鉴权同口径）
- 其余端点全挂 i18n:manage（r_admin 运行期自动持有）
"""
from __future__ import annotations

import io
from typing import Optional

from fastapi import APIRouter, Depends, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.schemas.common import ok
from app.services import i18n_service

router = APIRouter(prefix="/i18n", tags=["i18n"])

_Perm = require_perm("i18n:manage")


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.get("/bundle", summary="翻译包（免鉴权；{ns:{key:text}}，bundle 空时自动同步菜单种子）")
def get_bundle(
    locale: str = "zh-CN",
    db: Session = Depends(get_db),
) -> dict:
    return ok(i18n_service.bundle(db, 1, locale))


@router.get("/namespaces", summary="命名空间清单（含条目数）")
def list_namespaces(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_Perm),
) -> dict:
    return ok({"items": i18n_service.list_namespaces(db, user.tenant_id)})


@router.get("/entries", summary="条目列表（ns/关键字/缺译过滤 + 分页）")
def list_entries(
    ns: Optional[str] = None,
    q: Optional[str] = None,
    missing_locale: Optional[str] = None,
    page: int = 1,
    size: int = 50,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_Perm),
) -> dict:
    return ok(
        i18n_service.list_entries(
            db, user.tenant_id, ns=ns, q=q, missing_locale=missing_locale,
            page=page, size=size,
        )
    )


class I18nEntryIn(BaseModel):
    """单条 upsert 入参。"""

    ns: str = Field(min_length=1, max_length=50)
    key: str = Field(min_length=1, max_length=200)
    locale: str = Field(pattern="^(zh-CN|en-US)$")
    text: str = Field(min_length=1, max_length=500)


@router.put("/entry", summary="单条编辑（source 置 manual，写审计）")
def upsert_entry(
    payload: I18nEntryIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_Perm),
) -> dict:
    return ok(
        i18n_service.upsert_entry(
            db, user.tenant_id, ns=payload.ns, key=payload.key,
            locale=payload.locale, text=payload.text,
            operator=user.username, ip=_ip(request),
        )
    )


@router.post("/seed", summary="菜单/分类名称种子同步（幂等）")
def seed_entries(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_Perm),
) -> dict:
    added = i18n_service.ensure_menu_seed(db, user.tenant_id)
    return ok({"added": added})


@router.post("/import", summary="Excel 批量导入（列：ns/key/locale/text）")
async def import_entries(
    request: Request,
    file: UploadFile,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_Perm),
) -> dict:
    content = await file.read()
    try:
        from openpyxl import load_workbook

        wb = load_workbook(io.BytesIO(content), read_only=True)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
    except Exception as exc:  # noqa: BLE001
        from app.core.errors import BizCode, BizError

        raise BizError(BizCode.PARAM_INVALID, f"Excel 解析失败：{exc}", 400)
    if not rows:
        from app.core.errors import BizCode, BizError

        raise BizError(BizCode.PARAM_INVALID, "Excel 为空", 400)

    ok_count = 0
    fail: list[dict] = []
    for idx, row in enumerate(rows[1:], start=2):  # 首行表头
        if row is None or len(row) < 4:
            continue
        ns, key, locale, text = (str(row[0] or "").strip(), str(row[1] or "").strip(),
                                 str(row[2] or "").strip(), str(row[3] or "").strip())
        if not ns or not key or not text:
            fail.append({"row": idx, "error": "ns/key/text 为空"})
            continue
        try:
            i18n_service.upsert_entry(
                db, user.tenant_id, ns=ns, key=key, locale=locale, text=text,
                operator=user.username, ip=_ip(request),
            )
            ok_count += 1
        except Exception as exc:  # noqa: BLE001
            fail.append({"row": idx, "error": str(exc)[:120]})
    return ok({"imported": ok_count, "failed": fail})
