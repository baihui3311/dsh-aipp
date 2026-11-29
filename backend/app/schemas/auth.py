"""认证相关 schema（契约 7.2）：LoginIn / TokenOut / RefreshIn / RefreshOut / LogoutIn / ProfileOut
/ ChangePasswordIn（迭代 2 / R2-10）。

username 白名单（R2-13①）：LoginIn 不在 schema 层拦截（登录侧须按 40101 不泄露存在性），
共用校验器 validate_username_whitelist 由 auth_service.login 调用；UserCreateIn 侧 40001。
"""
from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field, field_validator


class LoginIn(BaseModel):
    """登录请求。"""

    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class RegisterIn(BaseModel):
    """自注册请求（2026-10-07）：成功建 status='pending' 账号，admin 审核通过后方可登录。

    密码策略不在 schema 层（pydantic 无 DB），由 auth_service.register 显式调用
    security_service.validate_password（读 security_policy 动态文案）。
    """

    username: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)

    @field_validator("username")
    @classmethod
    def _username_whitelist(cls, value: str) -> str:
        from app.schemas.user import validate_username_whitelist

        return validate_username_whitelist(value)


class RefreshIn(BaseModel):
    """刷新请求（D-8：refresh token 走请求体）。"""

    refresh_token: str = Field(min_length=10)


class LogoutIn(BaseModel):
    """注销请求（可选携带 refresh_token 一并吊销）。"""

    refresh_token: Optional[str] = None


class ChangePasswordIn(BaseModel):
    """改密请求（迭代 2 / R2-10，PRD 5.6）。

    旧密码错误 → 40101"旧密码不正确"；新密码不合策略 → 40001。
    迭代 5 / D5-2：策略校验不在 schema 层（pydantic 无 DB），由
    auth_service.change_password 显式调用 security_service.validate_password
    （读 security_policy 动态文案）；此处仅保留长度边界。
    """

    old_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=128)


class RoleBrief(BaseModel):
    """登录/Profile 中的角色简表（契约 7.2：{code,name}）。"""

    code: str
    name: str


class ProfileOut(BaseModel):
    """当前用户信息（login 响应 user 字段与 GET /auth/me 的 data 同构）。"""

    id: int
    username: str
    name: str
    roles: List[RoleBrief]
    permissions: List[str]
    must_change_pwd: bool


class TokenOut(BaseModel):
    """登录成功响应 data。"""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    refresh_expires_in: int
    user: ProfileOut


class RefreshOut(BaseModel):
    """刷新成功响应 data（契约 7.2：仅 4 字段）。"""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
