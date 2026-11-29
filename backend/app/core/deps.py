"""FastAPI 依赖：get_db / get_current_user / require_perm(code)。

认证口径（契约 7.1/7.2）：
- Authorization: Bearer <access_token>，缺失/无效/过期/已吊销/类型错误 → 40102
- access token 校验 tv == sys_user.token_version（改密/重置后全端强制重登，7.4）
- 权限点实时取自库内用户-角色-权限关联（改库即生效，无需重新登录）
- 账号停用 → 40302；无权限点 → 40301
- 迭代 10 / D10-19：X-API-Key 前置分支（Bearer 缺省时走 Key 通道，并存 JWT 优先）；
  Key 吊销/过期/无效 → 40102，scope 外接口 → 40301
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, List, Optional, Set

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import BizCode, BizError
from app.core.logging import user_id_ctx
from app.core.security import decode_token, is_jti_revoked
from app.models.rbac import SysUser
from app.services.apikey_service import authenticate_api_key
from app.services.user_service import build_current_user

__all__ = ["get_db", "get_current_user", "require_perm", "require_any_perm", "CurrentUser"]


@dataclass
class CurrentUser:
    """当前登录用户上下文（由 get_current_user 构造）。"""

    id: int
    username: str
    name: str
    tenant_id: int
    status: str
    must_change_pwd: bool
    token_version: int
    roles: List[str]           # 角色 code 列表
    role_names: List[str]      # 角色显示名列表
    permissions: Set[str]      # 权限点 code 集合
    jti: str                   # 当前 access token 的 jti（注销吊销用）
    access_exp: int = field(default=0)  # 当前 access token 的 exp（epoch 秒）
    # 迭代 11：每用户外网联网搜索开关（build_current_user 实时装配，切开关即时生效；
    # 与 chat:web-search 权限点、websearch.provider 组成三闸）
    web_search_enabled: bool = field(default=False)
    # 迭代 15（037）：用户维度对话框显示闸（build_current_user 实时装配；
    # 与应用条目闸双闸相交——两闸均开才渲染输入卡）
    chat_input_enabled: bool = field(default=True)
    # 042 多组织：用户所属集团/公司（冗余列实时装配；企业目录按公司过滤用；
    # None=未挂组织=不限定，存量零漂移）
    group_id: Optional[int] = field(default=None)
    company_id: Optional[int] = field(default=None)


def get_current_user(
    request: Request,
    db: Session = Depends(get_db),
) -> CurrentUser:
    """双通道认证：Bearer JWT（默认）或 X-API-Key（迭代 10 / D10-19 前置分支）。

    JWT 优先口径：Authorization Bearer 存在即走 JWT 通道（两头并存时以 JWT 为准，
    防混淆——JWT 校验失败直接 40102，不回退 Key 通道）；否则 X-API-Key 存在时走
    Key 通道（apikey_service.authenticate_api_key：SHA-256 比对/吊销过期 40102/
    计量/限流）。两头皆无 → 40102。
    """
    authorization = request.headers.get("authorization", "")
    if not authorization.startswith("Bearer "):
        api_key = request.headers.get("x-api-key", "").strip()
        if api_key:
            current = authenticate_api_key(
                db,
                api_key,
                path=request.url.path,
                ip=request.client.host if request.client else "unknown",
            )
            user_id_ctx.set(str(current.id))
            request.state.user = current
            return current
        raise BizError(BizCode.TOKEN_INVALID, "未提供访问令牌", 401)
    payload = decode_token(authorization[7:].strip(), expected_type="access")

    jti = str(payload.get("jti", ""))
    if is_jti_revoked(jti):
        raise BizError(BizCode.TOKEN_INVALID, "令牌已吊销，请重新登录", 401)

    user = db.get(SysUser, int(payload["sub"]))
    if user is None:
        raise BizError(BizCode.TOKEN_INVALID, "令牌对应的用户不存在", 401)
    if user.status != "active":
        raise BizError(BizCode.ACCOUNT_DISABLED, "账号已停用", 403)
    if user.token_version != int(payload.get("tv", -1)):
        # 改密/管理员重置后 token_version+1，旧 token 全端失效（7.4）
        raise BizError(BizCode.TOKEN_INVALID, "令牌已失效，请重新登录", 401)

    # 装配逻辑归口 user_service.build_current_user（D6-6①：deps 与 task_executor
    # 共享同一函数，零口径分叉；行为零变化——每请求实时 JOIN 装配，撤点即时性 D6-15）
    current = build_current_user(db, user, jti, access_exp=int(payload.get("exp", 0)))
    # 写入日志上下文（JSON 日志携带 user_id）
    user_id_ctx.set(str(user.id))
    request.state.user = current
    return current


def require_perm(code: str) -> Callable[[CurrentUser], CurrentUser]:
    """权限点校验依赖工厂：持有指定权限点方可访问，否则 40301。"""

    def checker(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if code not in user.permissions:
            raise BizError(BizCode.PERMISSION_DENIED, "无该操作权限", 403)
        return user

    return checker


def require_any_perm(*codes: str) -> Callable[[CurrentUser], CurrentUser]:
    """任一权限点校验依赖工厂（052：kb 读路径 kb:read / kb:manage 双轨）。"""

    def checker(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if not (set(codes) & user.permissions):
            raise BizError(BizCode.PERMISSION_DENIED, "无该操作权限", 403)
        return user

    return checker
