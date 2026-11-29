# -*- coding: utf-8 -*-
"""分类管理服务（039，分类管理批次）：业务分类 CRUD + Excel 导入 + 用户分类授权。

权限口径：全部端点 require_perm("catalog:manage")（路由层闸）；r_admin 运行期自动持有。
分类删除保护：分类下仍有 app_entry 条目时拒删（40902 HAS_RELATIONS），
需先在智能体发布处迁移条目——防止条目悬空。
Excel 导入语义：按「分类名称」精确匹配 upsert（同名=改分组/排序，异名=新增），
新增分类 code 自动生成（cat_ + 8 位随机 hex）。
"""
from __future__ import annotations

import io
import uuid
from typing import Any, Dict, List, Optional

from openpyxl import Workbook, load_workbook
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import BizCode, BizError
from app.models.catalog import AppCategory, AppEntry, AppUserCategory
from app.models.rbac import SysUser
from app.services.audit_service import write_audit

VALID_GROUPS = {None, "ai-brain"}
DEFAULT_ICON = '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18M9 21V9"/>'


def _norm_group(group_code: Optional[str]) -> Optional[str]:
    """分组归一：AI大脑 → 'ai-brain'，业务分类/空 → None；非法值报参数错。"""
    if group_code is None or group_code == "":
        return None
    if group_code == "ai-brain":
        return "ai-brain"
    raise BizError(BizCode.PARAM_INVALID, "分组仅支持 AI大脑 / 业务分类", 400)


def list_categories(db: Session, tenant_id: int) -> List[Dict[str, Any]]:
    """全量分类（含停用）+ 条目计数；AI大脑组在前、组内按 sort,id。"""
    cats = db.scalars(
        select(AppCategory).where(AppCategory.tenant_id == tenant_id).order_by(AppCategory.sort, AppCategory.id)
    ).all()
    counts: Dict[int, int] = dict(
        db.execute(
            select(AppEntry.category_id, func.count()).where(AppEntry.tenant_id == tenant_id).group_by(AppEntry.category_id)
        ).all()
    )
    items = [
        {
            "id": c.id,
            "code": c.code,
            "name": c.name,
            "icon_svg": c.icon_svg,
            "sort": c.sort,
            "group_code": c.group_code,
            "group_id": getattr(c, "group_id", None),
            "company_id": getattr(c, "company_id", None),
            "enabled": bool(c.enabled),
            "entry_count": counts.get(c.id, 0),
        }
        for c in cats
    ]
    # 042：组织限定列补显示名（一次批量取 dept 名）
    from app.models.org import SysDept

    org_ids = {c.group_id for c in cats if c.group_id} | {c.company_id for c in cats if c.company_id}
    org_names = {}
    if org_ids:
        org_names = {int(d.id): d.name for d in db.scalars(select(SysDept).where(SysDept.id.in_(org_ids))).all()}
    for it, c in zip(items, cats):
        it["group_name"] = org_names.get(c.group_id) if c.group_id else None
        it["company_name"] = org_names.get(c.company_id) if c.company_id else None
    items.sort(key=lambda x: (0 if x["group_code"] == "ai-brain" else 1, x["sort"], x["id"]))
    return items


def create_category(
    db: Session,
    tenant_id: int,
    *,
    name: str,
    group_code: Optional[str],
    sort: int,
    icon_svg: Optional[str],
    operator: str,
    ip: str,
    group_id: Optional[int] = None,
    company_id: Optional[int] = None,
) -> Dict[str, Any]:
    name = (name or "").strip()
    if not name:
        raise BizError(BizCode.PARAM_INVALID, "分类名称不能为空", 400)
    if len(name) > 50:
        raise BizError(BizCode.PARAM_INVALID, "分类名称不能超过 50 字", 400)
    group_code = _norm_group(group_code)
    if db.scalar(
        select(func.count()).select_from(AppCategory).where(AppCategory.tenant_id == tenant_id, AppCategory.name == name)
    ):
        raise BizError(BizCode.UNIQUE_CONFLICT, f"分类名称「{name}」已存在", 409)
    code = f"cat_{uuid.uuid4().hex[:8]}"
    while db.scalar(
        select(func.count()).select_from(AppCategory).where(AppCategory.tenant_id == tenant_id, AppCategory.code == code)
    ):
        code = f"cat_{uuid.uuid4().hex[:8]}"
    cat = AppCategory(
        tenant_id=tenant_id,
        code=code,
        name=name,
        icon_svg=icon_svg if icon_svg else DEFAULT_ICON,
        sort=sort,
        group_code=group_code,
        group_id=group_id,
        company_id=company_id,
        enabled=True,
    )
    db.add(cat)
    db.flush()
    write_audit(
        db,
        action="category.create",
        user_id=None,
        target=f"category:{cat.id}",
        detail={"name": name, "group_code": group_code, "operator": operator},
        ip=ip,
    )
    db.commit()
    return {"id": cat.id, "code": cat.code, "name": cat.name}


def update_category(
    db: Session,
    tenant_id: int,
    category_id: int,
    *,
    name: Optional[str],
    group_code: Optional[str],
    sort: Optional[int],
    icon_svg: Optional[str],
    enabled: Optional[bool],
    operator: str,
    ip: str,
    group_id: Optional[int] = None,
    company_id: Optional[int] = None,
    org_set: bool = False,
) -> Dict[str, Any]:
    cat = db.scalar(
        select(AppCategory).where(AppCategory.tenant_id == tenant_id, AppCategory.id == category_id)
    )
    if cat is None:
        raise BizError(BizCode.NOT_FOUND, "分类不存在", 404)
    if name is not None:
        name = name.strip()
        if not name:
            raise BizError(BizCode.PARAM_INVALID, "分类名称不能为空", 400)
        if name != cat.name and db.scalar(
            select(func.count()).select_from(AppCategory).where(AppCategory.tenant_id == tenant_id, AppCategory.name == name)
        ):
            raise BizError(BizCode.UNIQUE_CONFLICT, f"分类名称「{name}」已存在", 409)
        cat.name = name
    if group_code is not None:
        cat.group_code = _norm_group(group_code)
    if sort is not None:
        cat.sort = sort
    if icon_svg is not None:
        cat.icon_svg = icon_svg if icon_svg else DEFAULT_ICON
    if enabled is not None:
        cat.enabled = bool(enabled)
    if org_set:  # 042 组织限定：显式提交才覆盖（含清空=NULL=不限定）
        cat.group_id = group_id
        cat.company_id = company_id
    write_audit(
        db,
        action="category.update",
        user_id=None,
        target=f"category:{cat.id}",
        detail={"name": cat.name, "operator": operator},
        ip=ip,
    )
    db.commit()
    return {
        "id": cat.id,
        "code": cat.code,
        "name": cat.name,
        "group_code": cat.group_code,
        "group_id": getattr(cat, "group_id", None),
        "company_id": getattr(cat, "company_id", None),
        "sort": cat.sort,
        "enabled": bool(cat.enabled),
    }


def delete_category(db: Session, tenant_id: int, category_id: int, *, operator: str, ip: str) -> dict:
    cat = db.scalar(
        select(AppCategory).where(AppCategory.tenant_id == tenant_id, AppCategory.id == category_id)
    )
    if cat is None:
        raise BizError(BizCode.NOT_FOUND, "分类不存在", 404)
    entry_count = db.scalar(
        select(func.count()).select_from(AppEntry).where(AppEntry.tenant_id == tenant_id, AppEntry.category_id == category_id)
    )
    if entry_count:
        raise BizError(
            BizCode.HAS_RELATIONS,
            f"分类「{cat.name}」下仍有 {entry_count} 个应用条目，请先迁移条目再删除",
            409,
        )
    # 级联清理该分类的用户授权行（弱关联无 FK，服务层负责）
    for row in db.scalars(
        select(AppUserCategory).where(AppUserCategory.tenant_id == tenant_id, AppUserCategory.category_code == cat.code)
    ).all():
        db.delete(row)
    db.delete(cat)
    write_audit(
        db,
        action="category.delete",
        user_id=None,
        target=f"category:{category_id}",
        detail={"name": cat.name, "operator": operator},
        ip=ip,
    )
    db.commit()
    return {"deleted": True, "code": cat.code}


# ---------------------------------------------------------------------------
# Excel 导入（.xlsx；按「分类名称」upsert）
# ---------------------------------------------------------------------------

IMPORT_HEADERS = ("分组", "分类名称", "排序")


def _parse_group_cell(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    if not text or "业务" in text:
        return None
    if "AI" in text.upper() or "大脑" in text:
        return "ai-brain"
    return None


def _next_sort(db: Session, tenant_id: int, group_code: Optional[str]) -> int:
    current = db.scalar(
        select(func.max(AppCategory.sort)).where(AppCategory.tenant_id == tenant_id)
    )
    return (current or 0) + 1


def import_categories(
    db: Session,
    tenant_id: int,
    file_bytes: bytes,
    *,
    operator: str,
    ip: str,
) -> Dict[str, Any]:
    """xlsx 导入：表头行须含「分类名称」（分组/排序列可缺省）。按名称 upsert。"""
    try:
        wb = load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
    except Exception:
        raise BizError(BizCode.PARAM_INVALID, "无法解析 Excel 文件，请上传 .xlsx 格式（另存为 xlsx 后重试）", 400)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    wb.close()
    if not rows:
        raise BizError(BizCode.PARAM_INVALID, "Excel 内容为空", 400)
    header = [str(c or "").strip() for c in rows[0]]
    if "分类名称" not in header:
        raise BizError(BizCode.PARAM_INVALID, "表头须包含「分类名称」列（模板列：分组 / 分类名称 / 排序）", 400)
    col_group = header.index("分组") if "分组" in header else None
    col_name = header.index("分类名称")
    col_sort = header.index("排序") if "排序" in header else None

    created = updated = 0
    skipped: List[str] = []
    for line_no, row in enumerate(rows[1:], start=2):
        raw_name = row[col_name] if col_name < len(row) else None
        name = str(raw_name or "").strip()
        if not name:
            skipped.append(f"第{line_no}行：名称为空")
            continue
        group_code = _parse_group_cell(row[col_group]) if col_group is not None else None
        sort_val: Optional[int] = None
        if col_sort is not None and col_sort < len(row) and row[col_sort] is not None:
            try:
                sort_val = int(row[col_sort])
            except (TypeError, ValueError):
                sort_val = None
        existing = db.scalar(
            select(AppCategory).where(AppCategory.tenant_id == tenant_id, AppCategory.name == name)
        )
        if existing is not None:
            existing.group_code = group_code
            if sort_val is not None:
                existing.sort = sort_val
            updated += 1
        else:
            db.add(
                AppCategory(
                    tenant_id=tenant_id,
                    code=f"cat_{uuid.uuid4().hex[:8]}",
                    name=name,
                    icon_svg=DEFAULT_ICON,
                    sort=sort_val if sort_val is not None else _next_sort(db, tenant_id, group_code),
                    group_code=group_code,
                    enabled=True,
                )
            )
            created += 1
    if created or updated:
        write_audit(
            db,
            action="category.import",
            user_id=None,
            target="category:import",
            detail={"created": created, "updated": updated, "operator": operator},
            ip=ip,
        )
        db.commit()
    else:
        db.rollback()
    return {"created": created, "updated": updated, "skipped": skipped[:20]}


def import_template_bytes() -> bytes:
    """生成导入模板（表头 + 3 行示例）。"""
    wb = Workbook()
    ws = wb.active
    ws.title = "分类导入"
    ws.append(list(IMPORT_HEADERS))
    ws.append(["AI大脑", "示例大脑分类", 1])
    ws.append(["业务分类", "示例业务分类", 2])
    ws.append(["", "留空默认为业务分类", 3])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 用户分类授权（allow-list：有行=只见所列，无行=见全部）
# ---------------------------------------------------------------------------

def list_grants(db: Session, tenant_id: int, user_id: int) -> Dict[str, Any]:
    if db.scalar(select(func.count()).select_from(SysUser).where(SysUser.tenant_id == tenant_id, SysUser.id == user_id), 0) == 0:
        raise BizError(BizCode.NOT_FOUND, "用户不存在", 404)
    codes = list(
        db.scalars(
            select(AppUserCategory.category_code)
            .where(AppUserCategory.tenant_id == tenant_id, AppUserCategory.user_id == user_id)
            .order_by(AppUserCategory.id)
        ).all()
    )
    return {"items": codes}


def set_grants(
    db: Session,
    tenant_id: int,
    user_id: int,
    category_codes: List[str],
    *,
    operator: str,
    ip: str,
) -> Dict[str, Any]:
    if db.scalar(select(func.count()).select_from(SysUser).where(SysUser.tenant_id == tenant_id, SysUser.id == user_id), 0) == 0:
        raise BizError(BizCode.NOT_FOUND, "用户不存在", 404)
    codes = [str(c).strip() for c in category_codes if str(c).strip()]
    if codes:
        known = set(
            db.scalars(
                select(AppCategory.code).where(AppCategory.tenant_id == tenant_id, AppCategory.code.in_(codes))
            ).all()
        )
        unknown = [c for c in codes if c not in known]
        if unknown:
            raise BizError(BizCode.PARAM_INVALID, f"未知分类编码：{','.join(unknown[:5])}", 400)
    for row in db.scalars(
        select(AppUserCategory).where(AppUserCategory.tenant_id == tenant_id, AppUserCategory.user_id == user_id)
    ).all():
        db.delete(row)
    for c in dict.fromkeys(codes):  # 去重保序
        db.add(AppUserCategory(tenant_id=tenant_id, user_id=user_id, category_code=c))
    write_audit(
        db,
        action="user.category_grants",
        user_id=None,
        target=f"user:{user_id}",
        detail={"codes": codes, "operator": operator},
        ip=ip,
    )
    db.commit()
    return {"items": codes}
