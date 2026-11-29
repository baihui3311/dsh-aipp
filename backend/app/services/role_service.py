"""角色服务：角色 CRUD / 权限点装配（内置角色保护，写操作落审计，契约 7.5）。

- builtin=True：禁删（40303）、仅可改 description（40303）、r_admin 固定持有全部权限点（40303）
- 删除前校验角色下仍有用户 → 40902
"""
from __future__ import annotations

from typing import Any, Dict, List

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.errors import BizCode, BizError
from app.models.rbac import SysPermission, SysRole, SysRolePermission
from app.schemas.role import RoleIn, RoleUpdateIn
from app.services.audit_service import write_audit

_R_ADMIN = "r_admin"


def role_out(role: SysRole) -> Dict[str, Any]:
    """角色对象输出（含 user_count / permission_ids，契约 7.5）。"""
    return {
        "id": role.id,
        "code": role.code,
        "name": role.name,
        "description": role.description,
        "builtin": bool(role.builtin),
        "group_id": getattr(role, "group_id", None),
        "company_id": getattr(role, "company_id", None),
        "user_count": len(role.users),
        "permission_ids": sorted(perm.id for perm in role.permissions),
    }


def list_roles(db: Session) -> Dict[str, Any]:
    """全部角色（含用户计数与权限点 id 列表；042 补组织显示名）。"""
    roles = list(
        db.scalars(select(SysRole).where(SysRole.tenant_id == 1).order_by(SysRole.id)).all()
    )
    from app.models.org import SysDept

    org_ids = {r.group_id for r in roles if r.group_id} | {r.company_id for r in roles if r.company_id}
    org_names: Dict[int, str] = {}
    if org_ids:
        org_names = {
            int(d.id): d.name
            for d in db.scalars(select(SysDept).where(SysDept.id.in_(org_ids))).all()
        }
    items = []
    for role in roles:
        item = role_out(role)
        item["group_name"] = org_names.get(role.group_id) if role.group_id else None
        item["company_name"] = org_names.get(role.company_id) if role.company_id else None
        items.append(item)
    return {"items": items}


def create_role(db: Session, payload: RoleIn, operator_id: int, operator: str, ip: str) -> Dict[str, Any]:
    """创建角色：code 重复 → 40901。"""
    exists = db.scalar(
        select(SysRole).where(SysRole.tenant_id == 1, SysRole.code == payload.code)
    )
    if exists is not None:
        raise BizError(BizCode.UNIQUE_CONFLICT, "角色 code 已存在", 409)
    role = SysRole(
        code=payload.code,
        name=payload.name,
        description=payload.description,
        builtin=False,
        group_id=getattr(payload, "group_id", None),
        company_id=getattr(payload, "company_id", None),
    )
    db.add(role)
    db.flush()
    write_audit(
        db,
        action="role.create",
        user_id=operator_id,
        target=f"role:{role.code}",
        detail={"code": role.code, "name": role.name, "operator": operator},
        ip=ip,
    )
    db.commit()
    return role_out(role)


def _get_role_or_404(db: Session, role_id: int) -> SysRole:
    role = db.get(SysRole, role_id)
    if role is None or role.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "角色不存在", 404)
    return role


def get_role(db: Session, role_id: int) -> Dict[str, Any]:
    """角色详情（含 permission_ids）。"""
    return role_out(_get_role_or_404(db, role_id))


def update_role(
    db: Session, role_id: int, payload: RoleUpdateIn, operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    """修改角色 name+description（code 不可改）。内置角色仅可改 description（40303）。

    042：组织限定列（group_id/company_id）内置角色不落地（超级用户不受组织约束）。
    """
    role = _get_role_or_404(db, role_id)
    data = payload.model_dump(exclude_unset=True)

    if role.builtin and "name" in data and data["name"] != role.name:
        raise BizError(BizCode.BUILTIN_PROTECTED, "内置角色仅可修改描述", 403)

    for field_name in ("name", "description", "group_id", "company_id"):
        if field_name in data and not role.builtin:
            setattr(role, field_name, data[field_name])
    role.updated_at = utcnow()
    write_audit(
        db,
        action="role.update",
        user_id=operator_id,
        target=f"role:{role.code}",
        detail={"changes": data, "operator": operator},
        ip=ip,
    )
    db.commit()
    return role_out(role)


def delete_role(db: Session, role_id: int, operator_id: int, operator: str, ip: str) -> None:
    """删除角色：内置 → 40303；角色下仍有用户 → 40902。"""
    role = _get_role_or_404(db, role_id)
    if role.builtin:
        raise BizError(BizCode.BUILTIN_PROTECTED, "内置角色禁止删除", 403)
    if len(role.users) > 0:
        raise BizError(BizCode.HAS_RELATIONS, "角色下仍有用户，请先移出", 409)
    code = role.code
    # 先清角色-权限关联（FK 无级联，NO ACTION），再删角色
    db.execute(delete(SysRolePermission).where(SysRolePermission.role_id == role.id))
    db.delete(role)
    write_audit(
        db,
        action="role.delete",
        user_id=operator_id,
        target=f"role:{code}",
        detail={"code": code, "operator": operator},
        ip=ip,
    )
    db.commit()


def assign_permissions(
    db: Session, role_id: int, permission_ids: List[int], operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    """全量覆盖式权限点装配。r_admin 固定持有全部权限点 → 40303；权限点不存在 → 40401。"""
    role = _get_role_or_404(db, role_id)
    if role.code == _R_ADMIN:
        raise BizError(BizCode.BUILTIN_PROTECTED, "内置角色 r_admin 固定持有全部权限点", 403)

    unique_ids = sorted(set(permission_ids))
    perms: List[SysPermission] = []
    if unique_ids:
        perms = list(db.scalars(select(SysPermission).where(SysPermission.id.in_(unique_ids))).all())
        if len(perms) != len(unique_ids):
            raise BizError(BizCode.NOT_FOUND, "权限点不存在", 404)

    role.permissions = perms
    role.updated_at = utcnow()
    write_audit(
        db,
        action="role.assign_perms",
        user_id=operator_id,
        target=f"role:{role.code}",
        detail={"permission_ids": unique_ids, "operator": operator},
        ip=ip,
    )
    db.commit()
    return role_out(role)


def list_permissions(db: Session) -> Dict[str, Any]:
    """权限点树（按 parent_id 组装；本期 8 点平铺，children 恒为空数组）。"""
    perms = list(db.scalars(select(SysPermission).order_by(SysPermission.id)).all())
    items = [
        {
            "id": perm.id,
            "code": perm.code,
            "name": perm.name,
            "type": perm.type,
            "parent_id": perm.parent_id,
            "description": perm.description,
            "children": [],
        }
        for perm in perms
    ]
    return {"items": items}
