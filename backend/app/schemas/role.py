"""角色与权限点 schema（契约 7.5）：RoleIn / RoleUpdateIn / RoleOut / RolePermsIn / PermissionOut。

迭代 5 / D5-12（R5-13 收口）：RoleUpdateIn 单独 extra='forbid'——PUT /roles/{id} 带
permission_ids 等未定义字段不再静默忽略，pydantic extra_forbidden 经既有
validation_error_handler 统一映射 40001；RoleIn/RolePermsIn 不同步加 forbid
（收窄爆炸半径：permission_ids 本就是 RolePermsIn 定义字段，POST/PUT-permissions
静默忽略无混淆语义）。OpenAPI 文档补注随 schema 自动生效。
"""
from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field


class RoleIn(BaseModel):
    """创建角色请求。"""

    code: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=1, max_length=64)
    description: Optional[str] = Field(default=None, max_length=200)
    # 042 组织限定（NULL=不限定=全集团可见）
    group_id: Optional[int] = None
    company_id: Optional[int] = None


class RoleUpdateIn(BaseModel):
    """修改角色请求（code 不可改，故不出现在 schema 中；内置角色仅可改 description）。

    extra='forbid'（D5-12/R5-13）：body 仅接受 name/description；携带 permission_ids
    等未定义字段 → 40001（权限装配须走 PUT /roles/{id}/permissions 全量覆盖接口）。
    """

    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(default=None, min_length=1, max_length=64)
    description: Optional[str] = Field(default=None, max_length=200)
    # 042 组织限定（内置角色忽略该两列）
    group_id: Optional[int] = None
    company_id: Optional[int] = None


class RolePermsIn(BaseModel):
    """权限点装配请求（全量覆盖式）。"""

    permission_ids: List[int] = Field(default_factory=list)


class RoleOut(BaseModel):
    """角色对象（含用户计数与权限点 id 列表，契约 7.5）。"""

    id: int
    code: str
    name: str
    description: Optional[str]
    builtin: bool
    group_id: Optional[int] = None
    company_id: Optional[int] = None
    user_count: int
    permission_ids: List[int]


class PermissionOut(BaseModel):
    """权限点树节点（本期 8 点平铺，children 恒为空数组）。"""

    id: int
    code: str
    name: str
    type: str
    parent_id: Optional[int]
    description: Optional[str]
    children: List["PermissionOut"] = Field(default_factory=list)
