"""FastAPI 依赖（发布台版）：get_db / get_current_user / require_perm(code)。

单用户口径（功能设计报告最终版 §4.1）：
- 无登录：get_current_user 直返固定 admin 上下文（id=1/tenant_id=1/permissions=全集），
  与 MCP stdio 薄壳共用同一工厂；JWT / X-API-Key 双通道随认证域删除
- require_perm / require_any_perm：签名保留（调用点零改动），校验恒过
- 用户/角色/权限表已退场：角色/权限集合置空集，权限点不再有语义
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, List, Optional, Set

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.logging import user_id_ctx

__all__ = ["get_db", "get_current_user", "require_perm", "require_any_perm", "CurrentUser"]


@dataclass
class CurrentUser:
    """固定单用户上下文（原登录用户结构保留，字段带默认值不破坏调用方）。"""

    id: int
    username: str
    name: str
    tenant_id: int
    status: str
    must_change_pwd: bool
    token_version: int
    roles: List[str]           # 角色 code 列表（单用户恒空）
    role_names: List[str]      # 角色显示名列表（单用户恒空）
    permissions: Set[str]      # 权限点 code 集合（单用户恒空集=全放行）
    jti: str                   # 历史字段保留（恒空串）
    access_exp: int = field(default=0)
    web_search_enabled: bool = field(default=False)
    chat_input_enabled: bool = field(default=True)
    # 042 多组织：当前所属集团/公司（单用户=会话内组织切换上下文；None=全组织）
    group_id: Optional[int] = field(default=None)
    company_id: Optional[int] = field(default=None)


_ADMIN = CurrentUser(
    id=1,
    username="admin",
    name="admin",
    tenant_id=1,
    status="active",
    must_change_pwd=False,
    token_version=0,
    roles=[],
    role_names=[],
    permissions=set(),
    jti="",
)


def get_current_user(
    request: Request,
    db: Session = Depends(get_db),
) -> CurrentUser:
    """固定 admin 上下文工厂（发布台单用户口径；与 MCP stdio 薄壳共用）。"""
    current = _ADMIN
    user_id_ctx.set(str(current.id))
    request.state.user = current
    return current


def require_perm(code: str) -> Callable[[CurrentUser], CurrentUser]:
    """权限点依赖工厂（单用户恒过；签名保留避免改动调用点）。"""

    def checker(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        return user

    return checker


def require_any_perm(*codes: str) -> Callable[[CurrentUser], CurrentUser]:
    """任一权限点依赖工厂（单用户恒过）。"""

    def checker(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        return user

    return checker
