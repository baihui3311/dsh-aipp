"""用户服务：用户 CRUD / 角色分配 / 重置密码（写操作落审计，契约 7.4）。

- 时间输出 ISO 8601 带 Z（共享约定 2，经 iso_z 转换）
- 全部查询带 tenant_id 过滤（本期恒 1，共享约定 4）
- 审计 detail_json 禁记密码原文（共享约定 3）
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.errors import BizCode, BizError
from app.core.security import hash_password
from app.models.org import SysDept
from app.models.rbac import SysRole, SysUser
from app.schemas.user import UserCreateIn, UserUpdateIn
from app.services import org_service, security_service
from app.services.audit_service import write_audit


def user_out(user: SysUser) -> Dict[str, Any]:
    """用户对象输出（契约 7.4 items 元素结构）。"""
    return {
        "id": user.id,
        "username": user.username,
        "name": user.name,
        "dept_id": user.dept_id,
        "group_id": getattr(user, "group_id", None),
        "company_id": getattr(user, "company_id", None),
        "status": user.status,
        "roles": [
            {"id": role.id, "code": role.code, "name": role.name} for role in user.roles
        ],
        "last_login_at": _iso_z(user.last_login_at),
        "created_at": _iso_z(user.created_at),
        "must_change_pwd": bool(user.must_change_pwd),
        "web_search_enabled": bool(getattr(user, "web_search_enabled", False)),
        "chat_input_enabled": bool(getattr(user, "chat_input_enabled", True)),
    }


def _iso_z(dt) -> Optional[str]:
    """局部转发，避免上层循环依赖 schemas（schemas.common.iso_z 的薄封装）。"""
    from app.schemas.common import iso_z

    return iso_z(dt)


def build_current_user(db: Session, user: SysUser, jti: str, access_exp: int = 0):
    """CurrentUser 共享装配（迭代 6 / D6-6①）。

    roles/role_names/permissions 实时 JOIN 装配（无权限缓存、无 TTL，撤点即时性
    D6-15 的结构前提）；deps.get_current_user 与 task_executor（owner 实时身份，
    jti 为合成值 f"task:{task_id}" 无 token）调**同一函数**，零口径分叉。
    db 形参为口径明示（roles 懒加载依附 user 所在会话）。
    """
    from app.core.deps import CurrentUser  # 局部导入避免循环（deps 顶层导入本模块）

    return CurrentUser(
        id=user.id,
        username=user.username,
        name=user.name,
        tenant_id=user.tenant_id,
        status=user.status,
        must_change_pwd=bool(user.must_change_pwd),
        token_version=user.token_version,
        roles=[role.code for role in user.roles],
        role_names=[role.name for role in user.roles],
        permissions={perm.code for role in user.roles for perm in role.permissions},
        jti=jti,
        access_exp=access_exp,
        web_search_enabled=bool(getattr(user, "web_search_enabled", False)),
        chat_input_enabled=bool(getattr(user, "chat_input_enabled", True)),
        group_id=getattr(user, "group_id", None),
        company_id=getattr(user, "company_id", None),
    )


def list_users(
    db: Session,
    page: int,
    size: int,
    keyword: Optional[str],
    status: Optional[str],
) -> Dict[str, Any]:
    """分页查询用户（keyword 命中 username/name 模糊）。"""
    stmt = select(SysUser).where(SysUser.tenant_id == 1)
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(or_(SysUser.username.like(like), SysUser.name.like(like)))
    if status:
        stmt = stmt.where(SysUser.status == status)

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = db.scalars(
        stmt.order_by(SysUser.id).offset((page - 1) * size).limit(size)
    ).all()
    # 042：组织冗余列补显示名（一次批量取 dept 名，避免逐行查询）
    from app.models.org import SysDept as _SysDept

    dept_ids = {u.dept_id for u in rows if u.dept_id is not None}
    dept_names: Dict[int, str] = {}
    if dept_ids:
        dept_names = {
            int(d.id): d.name
            for d in db.scalars(select(_SysDept).where(_SysDept.id.in_(dept_ids))).all()
        }
    items = []
    for u in rows:
        item = user_out(u)
        for fld in ("group_id", "company_id"):
            oid = item.get(fld)
            item[f"{fld.split('_')[0]}_name"] = dept_names.get(oid) if oid else None
        item["dept_name"] = dept_names.get(u.dept_id) if u.dept_id else None
        items.append(item)
    return {
        "items": items,
        "total": total,
        "page": page,
        "size": size,
    }


def _load_roles_or_404(db: Session, role_ids: List[int]) -> List[SysRole]:
    """按 id 批量加载角色；任一不存在 → 40401。"""
    unique_ids = sorted(set(role_ids))
    if not unique_ids:
        return []
    roles = list(
        db.scalars(select(SysRole).where(SysRole.tenant_id == 1, SysRole.id.in_(unique_ids))).all()
    )
    if len(roles) != len(unique_ids):
        raise BizError(BizCode.NOT_FOUND, "角色不存在", 404)
    return roles


def _validate_dept_or_40001(db: Session, dept_id: Optional[int]) -> None:
    """dept_id 校验（迭代 10 / T03，契约 §7.2）：None=不挂部门放行；
    非 None 须存在于 sys_dept 且未禁用（active），否则 40001。"""
    if dept_id is None:
        return
    dept = db.get(SysDept, dept_id)
    if dept is None or dept.tenant_id != 1:
        raise BizError(BizCode.PARAM_INVALID, "所属部门不存在", 400)
    if dept.status != "active":
        raise BizError(BizCode.PARAM_INVALID, "所属部门已停用，不能挂接用户", 400)


def create_user(db: Session, payload: UserCreateIn, operator: str, ip: str) -> Dict[str, Any]:
    """创建用户：40901 用户名冲突；40401 角色不存在；bcrypt 哈希，must_change_pwd=1。"""
    exists = db.scalar(
        select(SysUser).where(SysUser.tenant_id == 1, SysUser.username == payload.username)
    )
    if exists is not None:
        raise BizError(BizCode.UNIQUE_CONFLICT, "用户名已存在", 409)

    _validate_dept_or_40001(db, payload.dept_id)
    roles = _load_roles_or_404(db, payload.role_ids)
    security_service.validate_password(db, payload.password)  # D5-2：策略校验在哈希前（service 层）
    group_id, company_id = org_service.derive_chain(db, payload.dept_id)  # 042 组织冗余列推导
    user = SysUser(
        username=payload.username,
        name=payload.name,
        pwd_hash=hash_password(payload.password),
        dept_id=payload.dept_id,
        group_id=group_id,
        company_id=company_id,
        status="active",
        must_change_pwd=True,
        token_version=0,
        pwd_changed_at=utcnow(),  # D5-4② 三处写入点之一（有效期判定锚）
    )
    user.roles = roles
    db.add(user)
    db.flush()  # 取得自增 id，供审计 target 使用
    write_audit(
        db,
        action="user.create",
        user_id=None,
        target=f"user:{user.id}",
        detail={"username": payload.username, "operator": operator},
        ip=ip,
    )
    db.commit()
    return user_out(user)


def get_user_detail(db: Session, user_id: int) -> Dict[str, Any]:
    """单用户详情（含 role_ids）；不存在 → 40401。"""
    user = db.get(SysUser, user_id)
    if user is None or user.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "用户不存在", 404)
    data = user_out(user)
    data["role_ids"] = [role.id for role in user.roles]
    return data


def update_user(
    db: Session, user_id: int, payload: UserUpdateIn, operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    """修改用户（部分更新）。禁用自己账号 → 40001（契约 7.4）。"""
    user = db.get(SysUser, user_id)
    if user is None or user.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "用户不存在", 404)

    data = payload.model_dump(exclude_unset=True)
    if data.get("status") == "disabled" and user_id == operator_id:
        raise BizError(BizCode.PARAM_INVALID, "不能停用当前登录账号", 400)
    if "dept_id" in data:
        _validate_dept_or_40001(db, data["dept_id"])

    for field_name in ("name", "dept_id", "status", "web_search_enabled", "chat_input_enabled"):
        if field_name in data:
            setattr(user, field_name, data[field_name])
    if "dept_id" in data:  # 042：部门变更 → 组织冗余列同步重算
        user.group_id, user.company_id = org_service.derive_chain(db, data["dept_id"])
    user.updated_at = utcnow()
    write_audit(
        db,
        action="user.update",
        user_id=operator_id,
        target=f"user:{user_id}",
        detail={"changes": data, "operator": operator},
        ip=ip,
    )
    db.commit()
    return user_out(user)


def assign_roles(
    db: Session, user_id: int, role_ids: List[int], operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    """全量覆盖式角色分配；用户或角色不存在 → 40401。"""
    user = db.get(SysUser, user_id)
    if user is None or user.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "用户不存在", 404)
    user.roles = _load_roles_or_404(db, role_ids)
    user.updated_at = utcnow()
    write_audit(
        db,
        action="user.assign_roles",
        user_id=operator_id,
        target=f"user:{user_id}",
        detail={"role_ids": sorted(set(role_ids)), "operator": operator},
        ip=ip,
    )
    db.commit()
    return user_out(user)


def reset_password(
    db: Session, user_id: int, new_password: str, operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    """管理员重置密码：must_change_pwd=1 且 token_version+1（全端强制重登，契约 7.4）。"""
    user = db.get(SysUser, user_id)
    if user is None or user.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "用户不存在", 404)
    security_service.validate_password(db, new_password)  # D5-2：策略校验在哈希前（service 层）
    user.pwd_hash = hash_password(new_password)
    user.must_change_pwd = True
    user.token_version += 1
    user.pwd_changed_at = utcnow()  # D5-4② 三处写入点之一（有效期判定锚）
    user.updated_at = utcnow()
    # detail_json 禁记密码原文（共享约定 3）
    write_audit(
        db,
        action="user.reset_pwd",
        user_id=operator_id,
        target=f"user:{user_id}",
        detail={"operator": operator},
        ip=ip,
    )
    db.commit()
    return {"id": user_id, "must_change_pwd": True}


def approve_user(db: Session, user_id: int, operator_id: int, operator: str, ip: str) -> Dict[str, Any]:
    """审核通过自注册用户（2026-10-07）：pending → active；非 pending → 40001。"""
    user = db.get(SysUser, user_id)
    if user is None or user.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "用户不存在", 404)
    if user.status != "pending":
        raise BizError(BizCode.PARAM_INVALID, "仅待审核账号可执行审核通过", 400)
    user.status = "active"
    user.updated_at = utcnow()
    write_audit(
        db,
        action="user.approve",
        user_id=operator_id,
        target=f"user:{user_id}",
        detail={"username": user.username, "operator": operator},
        ip=ip,
    )
    db.commit()
    return {"id": user_id, "status": "active"}


def reject_user(db: Session, user_id: int, operator_id: int, operator: str, ip: str) -> Dict[str, Any]:
    """拒绝自注册用户（2026-10-07）：删除 pending 行（未登录过零关联数据，物理删）；
    非 pending → 40001；审计 user.reject 记 username（行删后 target 仍可追溯）。"""
    user = db.get(SysUser, user_id)
    if user is None or user.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "用户不存在", 404)
    if user.status != "pending":
        raise BizError(BizCode.PARAM_INVALID, "仅待审核账号可执行拒绝", 400)
    username = user.username
    db.delete(user)
    write_audit(
        db,
        action="user.reject",
        user_id=operator_id,
        target=f"user:{user_id}",
        detail={"username": username, "operator": operator},
        ip=ip,
    )
    db.commit()
    return {"id": user_id, "status": "rejected"}
