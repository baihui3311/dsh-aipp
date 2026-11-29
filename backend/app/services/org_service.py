"""组织架构服务（迭代 10 / T03，契约 §7.2 / PRD R10-01）。

- 全树一次返回（部门量级 ≤500 不分页）；节点含 user_count 与 children 递归
- 移动成环检测：目标父级=自身或自身子树 → 40001
- 删除保护：有子部门或有在职（active）用户挂接 → 40001，detail 含数量
  （PRD R10-01 原文「有子部门或有在职用户挂接时拒删」；停用用户不阻断删除）
- 全部查询带 tenant_id 过滤（本期恒 1，共享约定 4）；写操作落审计 org.*
- leader_user_id 为弱引用（DDL 不加 FK 防循环，PRD T1），服务端不做存在性强校验
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.errors import BizCode, BizError
from app.models.org import SysDept
from app.models.rbac import SysUser
from app.schemas.common import iso_z
from app.schemas.org import DeptCreateIn, DeptUpdateIn
from app.services.audit_service import write_audit


def dept_out(dept: SysDept, user_count: int = 0) -> Dict[str, Any]:
    """部门行输出（契约 §7.2 部门行元素结构；042 增 level）。"""
    return {
        "id": dept.id,
        "parent_id": dept.parent_id,
        "code": dept.code,
        "name": dept.name,
        "sort": dept.sort,
        "status": dept.status,
        "leader_user_id": dept.leader_user_id,
        "level": int(dept.level or 3),
        "user_count": user_count,
        "created_at": iso_z(dept.created_at),
        "updated_at": iso_z(dept.updated_at),
    }


def _get_dept_or_404(db: Session, dept_id: int) -> SysDept:
    dept = db.get(SysDept, dept_id)
    if dept is None or dept.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "部门不存在", 404)
    return dept


def _user_counts(db: Session) -> Dict[int, int]:
    """各部门挂接用户数（全状态，树节点展示用）。"""
    rows = db.execute(
        select(SysUser.dept_id, func.count())
        .where(SysUser.tenant_id == 1, SysUser.dept_id.isnot(None))
        .group_by(SysUser.dept_id)
    ).all()
    return {int(dept_id): int(cnt) for dept_id, cnt in rows}


def derive_chain(db: Session, dept_id: Optional[int]) -> tuple[Optional[int], Optional[int]]:
    """由部门向上推导（group_id, company_id）：group=祖先-or-自身 level1，
    company=祖先-or-自身 level2。用户保存时统一调用重算冗余列，不信任前端传值；
    dept_id 为 None（用户未挂部门）返回 (None, None)=不限定。"""
    if dept_id is None:
        return (None, None)
    levels = {
        int(r[0]): int(r[1] or 3)
        for r in db.execute(select(SysDept.id, SysDept.level).where(SysDept.tenant_id == 1)).all()
    }
    parents = {
        int(r[0]): r[1]
        for r in db.execute(select(SysDept.id, SysDept.parent_id).where(SysDept.tenant_id == 1)).all()
    }
    group_id: Optional[int] = None
    company_id: Optional[int] = None
    cursor: Optional[int] = dept_id
    seen: set[int] = set()
    while cursor is not None and cursor not in seen:
        seen.add(cursor)
        lvl = levels.get(cursor, 3)
        if lvl == 1 and group_id is None:
            group_id = cursor
        elif lvl == 2 and company_id is None:
            company_id = cursor
        cursor = parents.get(cursor)
    # 用户直接挂集团节点下：company 取其 level2 子代没意义 → 保持 None（不限定）
    return (group_id, company_id)


def _relevel_subtree(db: Session, root: SysDept) -> None:
    """从 root 起重算子树 level（root.level 已定；children 逐层 +1）。"""
    stack = [(root, int(root.level or 1))]
    while stack:
        node, lvl = stack.pop()
        node.level = lvl
        node.updated_at = utcnow()
        children = db.scalars(
            select(SysDept).where(SysDept.tenant_id == 1, SysDept.parent_id == node.id)
        ).all()
        for ch in children:
            stack.append((ch, lvl + 1))


def get_tree(db: Session) -> List[Dict[str, Any]]:
    """全树一次返回：按 sort/id 排序，children 递归嵌套。"""
    rows = list(
        db.scalars(
            select(SysDept).where(SysDept.tenant_id == 1).order_by(SysDept.sort, SysDept.id)
        ).all()
    )
    counts = _user_counts(db)
    nodes: Dict[int, Dict[str, Any]] = {}
    for dept in rows:
        node = dept_out(dept, counts.get(dept.id, 0))
        node["children"] = []
        nodes[dept.id] = node
    roots: List[Dict[str, Any]] = []
    for dept in rows:
        node = nodes[dept.id]
        if dept.parent_id is not None and dept.parent_id in nodes:
            nodes[dept.parent_id]["children"].append(node)
        else:
            roots.append(node)
    return roots


def create_dept(
    db: Session, payload: DeptCreateIn, operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    """新建部门：code 同租户唯一 40901；parent 不存在 40401。审计 org.create。

    042 层级约束：parent=None → level=1（集团）；否则 child.level=parent.level+1，
    超过 3（部门下再建）→ 40001（集团→公司→部门三级封顶）。
    """
    child_level = 1
    if payload.parent_id is not None:
        parent = _get_dept_or_404(db, payload.parent_id)
        child_level = int(parent.level or 1) + 1
        if child_level > 3:
            raise BizError(BizCode.PARAM_INVALID, "组织层级最深为三级（集团→公司→部门）", 400)
    exists = db.scalar(
        select(SysDept).where(SysDept.tenant_id == 1, SysDept.code == payload.code)
    )
    if exists is not None:
        raise BizError(BizCode.UNIQUE_CONFLICT, "部门编码已存在", 409)

    dept = SysDept(
        parent_id=payload.parent_id,
        code=payload.code,
        name=payload.name,
        sort=payload.sort,
        leader_user_id=payload.leader_user_id,
        status="active",
        level=child_level,
    )
    db.add(dept)
    db.flush()
    write_audit(
        db,
        action="org.create",
        user_id=operator_id,
        target=f"dept:{dept.id}",
        detail={
            "code": dept.code,
            "name": dept.name,
            "parent_id": dept.parent_id,
            "operator": operator,
        },
        ip=ip,
    )
    db.commit()
    return dept_out(dept)


def update_dept(
    db: Session, dept_id: int, payload: DeptUpdateIn, operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    """修改部门（部分更新；code 可改，唯一冲突 40901）。审计 org.update。"""
    dept = _get_dept_or_404(db, dept_id)
    data = payload.model_dump(exclude_unset=True)

    if "code" in data and data["code"] != dept.code:
        exists = db.scalar(
            select(SysDept).where(
                SysDept.tenant_id == 1, SysDept.code == data["code"], SysDept.id != dept_id
            )
        )
        if exists is not None:
            raise BizError(BizCode.UNIQUE_CONFLICT, "部门编码已存在", 409)

    for field_name in ("name", "sort", "leader_user_id", "code"):
        if field_name in data:
            setattr(dept, field_name, data[field_name])
    dept.updated_at = utcnow()
    write_audit(
        db,
        action="org.update",
        user_id=operator_id,
        target=f"dept:{dept_id}",
        detail={"changes": data, "operator": operator},
        ip=ip,
    )
    db.commit()
    return dept_out(dept, _user_counts(db).get(dept_id, 0))


def _assert_move_not_cycle(db: Session, dept_id: int, new_parent_id: Optional[int]) -> None:
    """成环检测：沿 new_parent 祖先链上溯，命中自身 → 40001；visited 集合防脏数据死循环。"""
    if new_parent_id is None:
        return
    if new_parent_id == dept_id:
        raise BizError(BizCode.PARAM_INVALID, "不能将部门移动到自身或其子部门下", 400)
    seen = {dept_id}
    cursor: Optional[int] = new_parent_id
    while cursor is not None:
        if cursor in seen:
            raise BizError(BizCode.PARAM_INVALID, "不能将部门移动到自身或其子部门下", 400)
        seen.add(cursor)
        cursor = db.scalar(
            select(SysDept.parent_id).where(SysDept.tenant_id == 1, SysDept.id == cursor)
        )


def move_dept(
    db: Session, dept_id: int, new_parent_id: Optional[int], operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    """移动部门：目标父级不存在 40401；成环 40001；null=移到根。审计 org.move。

    042：集团（level=1）不可移动到非根；移动后整棵子树 level 重算
    （新 level = 新父.level+1；集团下不可超过三级，违者 40001）。
    """
    dept = _get_dept_or_404(db, dept_id)
    new_level = 1
    if new_parent_id is not None:
        parent = _get_dept_or_404(db, new_parent_id)
        new_level = int(parent.level or 1) + 1
    if int(dept.level or 1) == 1 and new_parent_id is not None:
        raise BizError(BizCode.PARAM_INVALID, "集团节点只能位于根级，不能移动到集团/公司下", 400)
    # 子树最大深度检查：max_descendant_depth - 1 + new_level > 3 → 拒绝
    max_depth = int(dept.level or 1)
    stack = [dept]
    while stack:
        node = stack.pop()
        max_depth = max(max_depth, int(node.level or 1))
        stack.extend(db.scalars(
            select(SysDept).where(SysDept.tenant_id == 1, SysDept.parent_id == node.id)
        ).all())
    subtree_height = max_depth - int(dept.level or 1) + 1
    if new_level + subtree_height - 1 > 3:
        raise BizError(BizCode.PARAM_INVALID, "组织层级最深为三级（集团→公司→部门），该移动会产生更深层级", 400)
    _assert_move_not_cycle(db, dept_id, new_parent_id)

    old_parent_id = dept.parent_id
    dept.parent_id = new_parent_id
    _relevel_subtree(db, dept)
    dept.updated_at = utcnow()
    write_audit(
        db,
        action="org.move",
        user_id=operator_id,
        target=f"dept:{dept_id}",
        detail={
            "old_parent_id": old_parent_id,
            "new_parent_id": new_parent_id,
            "operator": operator,
        },
        ip=ip,
    )
    db.commit()
    return dept_out(dept, _user_counts(db).get(dept_id, 0))


def set_status(
    db: Session, dept_id: int, status: str, operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    """停用/启用部门（停用仅灰显不删数据）。审计 org.disable / org.enable。"""
    dept = _get_dept_or_404(db, dept_id)
    old_status = dept.status
    if status != old_status:
        dept.status = status
        dept.updated_at = utcnow()
        write_audit(
            db,
            action="org.disable" if status == "disabled" else "org.enable",
            user_id=operator_id,
            target=f"dept:{dept_id}",
            detail={"old_status": old_status, "new_status": status, "operator": operator},
            ip=ip,
        )
        db.commit()
    return dept_out(dept, _user_counts(db).get(dept_id, 0))


def delete_dept(db: Session, dept_id: int, operator_id: int, operator: str, ip: str) -> Dict[str, Any]:
    """删除部门：有子部门或有在职用户挂接 → 40001（detail 含数量）。审计 org.delete。"""
    dept = _get_dept_or_404(db, dept_id)

    children_count = int(
        db.scalar(
            select(func.count())
            .select_from(SysDept)
            .where(SysDept.tenant_id == 1, SysDept.parent_id == dept_id)
        )
        or 0
    )
    if children_count > 0:
        raise BizError(
            BizCode.PARAM_INVALID,
            f"该部门下存在 {children_count} 个子部门，请先移除子部门后再删除",
            400,
            data={"children_count": children_count},
        )

    user_count = int(
        db.scalar(
            select(func.count())
            .select_from(SysUser)
            .where(
                SysUser.tenant_id == 1,
                SysUser.dept_id == dept_id,
                SysUser.status == "active",
            )
        )
        or 0
    )
    if user_count > 0:
        raise BizError(
            BizCode.PARAM_INVALID,
            f"该部门下存在 {user_count} 个在职用户，请先调整用户归属后再删除",
            400,
            data={"user_count": user_count},
        )

    write_audit(
        db,
        action="org.delete",
        user_id=operator_id,
        target=f"dept:{dept_id}",
        detail={"code": dept.code, "name": dept.name, "operator": operator},
        ip=ip,
    )
    db.delete(dept)
    db.commit()
    return {"deleted": True}


def list_dept_users(db: Session, dept_id: int) -> List[Dict[str, Any]]:
    """选中部门用户列（§7.1 PRD UI 契约：姓名/账号/状态）。"""
    _get_dept_or_404(db, dept_id)
    rows = db.scalars(
        select(SysUser)
        .where(SysUser.tenant_id == 1, SysUser.dept_id == dept_id)
        .order_by(SysUser.id)
    ).all()
    return [
        {"id": u.id, "username": u.username, "name": u.name, "status": u.status} for u in rows
    ]


def list_options(db: Session) -> List[Dict[str, Any]]:
    """用户编辑页组织下拉素材（树形选择器；仅 active 部门可选；042 带 level 供三级联动）。"""
    rows = db.scalars(
        select(SysDept)
        .where(SysDept.tenant_id == 1, SysDept.status == "active")
        .order_by(SysDept.sort, SysDept.id)
    ).all()
    return [
        {"id": d.id, "name": d.name, "parent_id": d.parent_id, "level": int(d.level or 3)}
        for d in rows
    ]
