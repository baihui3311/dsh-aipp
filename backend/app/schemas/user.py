"""用户管理 schema（契约 7.4）：UserCreateIn / UserUpdateIn / UserOut / UserDetailOut / UserRolesIn / PwdResetIn。

迭代 5 / D5-2（策略校验从 schema 层下移到 service 层，T02 定稿）：
- UserCreateIn.password / PwdResetIn.new_password 不做 pydantic 策略校验
  （pydantic 层拿不到 DB，无法读 security_policy；保留 min/max_length 边界），
  策略校验由 user_service.create_user / reset_password 在哈希前显式调用
  security_service.validate_password(db, pwd)（读策略表动态文案）
- 旧硬编码 validate_password_policy 函数已删除（策略单点真值=security_policy 表，
  默认值与旧硬编码口径完全一致，回归零漂移）
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional

from pydantic import BaseModel, Field, field_validator


# username 白名单（R2-13①）：字母/数字/._-/中文，2~64 位（空白字符天然被正则拒绝，
# 覆盖 trim 语义）。2026-10-03 放宽 \w Unicode：星空/M10 同步用户与手建用户均含
# 中文用户名（刘凯/黄博/Demo2 等），登录与建用户同一口径放行
USERNAME_WHITELIST = re.compile(r"^[\w.\-]{2,64}$", re.UNICODE)


def validate_username_whitelist(value: str) -> str:
    """用户名白名单共用校验器（R2-13①，LoginIn × UserCreateIn 同一口径）。

    - 建用户侧：作为 pydantic 校验器使用，不合规 → 40001
    - 登录侧：由 auth_service.login 调用并捕获 ValueError → 按 40101 处理（不泄露存在性，
      如 "admin " 尾空格同形用户名一律拒绝）
    """
    if not USERNAME_WHITELIST.match(value):
        raise ValueError("用户名仅允许 2~64 位的中文、字母、数字、点、下划线、连字符")
    return value


class UserCreateIn(BaseModel):
    """创建用户请求。role_ids 全量分配；dept_id 预留（迭代 4 组织架构）。

    D5-2：password 策略校验不在 schema 层（pydantic 无 DB），由 user_service.create_user
    在哈希前显式执行（security_service.validate_password 读 security_policy 动态文案）。
    """

    username: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)
    role_ids: List[int] = Field(default_factory=list)
    dept_id: Optional[int] = None

    @field_validator("username")
    @classmethod
    def _username_whitelist(cls, value: str) -> str:
        # R2-13①：白名单不合规 → 40001（建用户侧明确报错，与登录侧 40101 口径区分）
        return validate_username_whitelist(value)


class UserUpdateIn(BaseModel):
    """修改用户请求（部分更新；status 枚举外 → 40001）。"""

    name: Optional[str] = Field(default=None, min_length=1, max_length=64)
    dept_id: Optional[int] = None
    status: Optional[str] = Field(default=None, pattern="^(active|disabled)$")
    web_search_enabled: Optional[bool] = None  # 迭代 11：每用户联网搜索开关
    chat_input_enabled: Optional[bool] = None  # 迭代 15（037）：每用户对话框显示开关


class UserRolesIn(BaseModel):
    """角色分配请求（全量覆盖式）。"""

    role_ids: List[int] = Field(default_factory=list)


class UserCategoryGrantsIn(BaseModel):
    """用户企业应用分类授权请求（039，全量覆盖式；空列表=清空授权=可见全部分类）。"""

    category_codes: List[str] = Field(default_factory=list)


class PwdResetIn(BaseModel):
    """管理员重置密码请求。

    D5-2：new_password 策略校验不在 schema 层，由 user_service.reset_password
    在哈希前显式执行（security_service.validate_password 读 security_policy）。
    """

    new_password: str = Field(min_length=1, max_length=128)


class UserRoleOut(BaseModel):
    """用户对象中的角色（契约 7.4：{id,code,name}）。"""

    id: int
    code: str
    name: str


class UserOut(BaseModel):
    """用户列表/详情元素（时间字段为 ISO 8601 带 Z 字符串）。"""

    id: int
    username: str
    name: str
    dept_id: Optional[int]
    status: str
    roles: List[UserRoleOut]
    last_login_at: Optional[str]
    created_at: Optional[str]
    must_change_pwd: bool
    web_search_enabled: bool = False
    chat_input_enabled: bool = True  # 迭代 15（037）：对话框显示（默认开，存量零漂移）


class UserDetailOut(UserOut):
    """单用户详情（额外含 role_ids，契约 7.4）。"""

    role_ids: List[int]


class UserPrefsIn(BaseModel):
    """本人偏好合并更新（ADK 对照 get_user_state / 024；upsert 语义，未提及键保留）。

    key/value 细校在 service 层（user_profile_service，与 save_user_pref 工具同一口径）。
    """

    prefs: Dict[str, str] = Field(default_factory=dict)
