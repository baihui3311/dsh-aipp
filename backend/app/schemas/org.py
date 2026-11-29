"""组织架构 schema（迭代 10 / T03，契约 §7.2）。

入参仅含契约列明字段；出参由 org_service 组 dict（树节点含 children 递归，
与既有服务层组 dict 口径一致，不强制 pydantic 出参模型）。
"""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


class DeptCreateIn(BaseModel):
    """新建部门。parent_id 缺省=根节点；code 同租户唯一（冲突 40901）。"""

    parent_id: Optional[int] = None
    code: str = Field(min_length=1, max_length=50)
    name: str = Field(min_length=1, max_length=100)
    sort: int = Field(default=0, ge=0)
    leader_user_id: Optional[int] = None


class DeptUpdateIn(BaseModel):
    """修改部门（部分更新；code 可改，唯一冲突 40901）。"""

    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    sort: Optional[int] = Field(default=None, ge=0)
    leader_user_id: Optional[int] = None
    code: Optional[str] = Field(default=None, min_length=1, max_length=50)


class DeptMoveIn(BaseModel):
    """移动部门。new_parent_id=null 表示移到根；目标为自身或自身子树 → 40001。"""

    new_parent_id: Optional[int] = None


class DeptStatusIn(BaseModel):
    """停用/启用部门（停用仅灰显不删数据）。"""

    status: str = Field(pattern="^(active|disabled)$")
