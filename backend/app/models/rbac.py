"""RBAC ORM 模型（5 张表，5.1 节）：sys_user / sys_role / sys_user_role / sys_permission / sys_role_permission。

SQLAlchemy 2.0 风格（共享约定 4）；表结构对应 scripts/ddl/001_core_ddl.sql，ORM 不建表。
"""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from sqlalchemy import Boolean, ForeignKey, NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, utcnow


class SysUserRole(Base):
    """用户-角色关联（联合主键）。"""

    __tablename__ = "sys_user_role"

    user_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"), primary_key=True)
    role_id: Mapped[int] = mapped_column(ForeignKey("sys_role.id"), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)


class SysRolePermission(Base):
    """角色-权限关联（联合主键）。"""

    __tablename__ = "sys_role_permission"

    role_id: Mapped[int] = mapped_column(ForeignKey("sys_role.id"), primary_key=True)
    permission_id: Mapped[int] = mapped_column(ForeignKey("sys_permission.id"), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)


class SysUser(Base):
    """用户。status: active/disabled；token_version 改密/全端注销 +1。"""

    __tablename__ = "sys_user"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    username: Mapped[str] = mapped_column(NVARCHAR(64))
    pwd_hash: Mapped[str] = mapped_column(NVARCHAR(128))
    name: Mapped[str] = mapped_column(NVARCHAR(64))
    dept_id: Mapped[Optional[int]] = mapped_column(default=None)
    status: Mapped[str] = mapped_column(NVARCHAR(20), default="active")
    must_change_pwd: Mapped[bool] = mapped_column(Boolean, default=True)
    token_version: Mapped[int] = mapped_column(default=0)
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    # 迭代 5 / D5-4：密码有效期判定锚（005 扩列，存量回填 created_at；
    # 三处写入点=建用户/管理员重置/改密，T02 接入）；ORM default 保证经 ORM 建行不为 NULL
    pwd_changed_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=utcnow)
    # 迭代 11（010 扩列）：每用户外网联网搜索开关（三闸之一：chat:web-search 权限点
    # ∧ 本开关 ∧ sys_config websearch.provider 可用；默认关，用户管理页逐人切换）
    web_search_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    # 迭代 15（037 扩列）：用户维度对话框显示闸（用户管理页逐人切换；与企业应用
    # 条目闸双闸相交——两闸均开才渲染输入卡；默认开，存量零漂移）
    chat_input_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # 迭代 15（029 扩列）：星空同步来源标记——NULL=本地创建；'k3cloud'=星空 SEC_User 同步行
    source: Mapped[Optional[str]] = mapped_column(NVARCHAR(20), default=None)
    # 星空 FUserID 内码（仅同步行有值；重跑同步按 username 对账）
    ext_id: Mapped[Optional[int]] = mapped_column(default=None)
    # 042 多组织冗余列（由 dept_id 向上推导写死：group=祖先 level1，company=祖先 level2；
    # 展示/过滤高效路径；保存用户时服务端统一重算，不信任前端传值）
    group_id: Mapped[Optional[int]] = mapped_column(default=None)
    company_id: Mapped[Optional[int]] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)

    roles: Mapped[List["SysRole"]] = relationship(
        secondary="sys_user_role", back_populates="users", lazy="selectin"
    )


class SysRole(Base):
    """角色。builtin=True 内置角色禁删、仅可改描述（契约 7.5）。"""

    __tablename__ = "sys_role"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    code: Mapped[str] = mapped_column(NVARCHAR(64))
    name: Mapped[str] = mapped_column(NVARCHAR(64))
    description: Mapped[Optional[str]] = mapped_column(NVARCHAR(200), default=None)
    builtin: Mapped[bool] = mapped_column(Boolean, default=False)
    # 042 组织限定（NULL=不限定=全集团可见；超级用户 builtin 行不受约束）
    group_id: Mapped[Optional[int]] = mapped_column(default=None)
    company_id: Mapped[Optional[int]] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)

    users: Mapped[List[SysUser]] = relationship(
        secondary="sys_user_role", back_populates="roles", lazy="selectin"
    )
    permissions: Mapped[List["SysPermission"]] = relationship(
        secondary="sys_role_permission", back_populates="roles", lazy="selectin"
    )


class SysPermission(Base):
    """权限点。type: menu/agent/skill/datasource/write；parent_id 组权限树。"""

    __tablename__ = "sys_permission"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(NVARCHAR(100))
    name: Mapped[str] = mapped_column(NVARCHAR(64))
    type: Mapped[str] = mapped_column(NVARCHAR(20))
    parent_id: Mapped[Optional[int]] = mapped_column(ForeignKey("sys_permission.id"), default=None)
    description: Mapped[Optional[str]] = mapped_column(NVARCHAR(200), default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)

    roles: Mapped[List[SysRole]] = relationship(
        secondary="sys_role_permission", back_populates="permissions", lazy="selectin"
    )
