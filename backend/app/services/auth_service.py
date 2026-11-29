"""认证服务：登录校验+失败锁定、双 token 签发、refresh 旋转校验、注销吊销。

安全口径（7.1/7.2 + 迭代 5 / D5-3/D5-4）：
- 同账号连续失败 N 次锁定 M 秒——N/M 运行期读 security_policy 策略行（经
  security_service 缓存，默认 5 次/600s 与迭代 1-4 硬编码完全一致，行为零漂移）；
  Redis 计数键结构（fail:login:{username} / lock:login:{username}）与计数语义零变化
- 失败响应 40101 附剩余尝试次数；锁定响应 40103 附解锁剩余秒数，文案分钟数动态化
- 密码有效期：登录成功路径动态推导置旗（pwd_expire_days>0 且 pwd_changed_at 超期
  → must_change_pwd=1 落库，不拦截登录，前端复用迭代 2 强制改密守卫，D5-4 定稿）
- refresh 旋转签发：每次刷新换发新 refresh，旧 refresh jti 即刻入吊销列表
- 注销：吊销当前 access jti（+可选 refresh jti），落审计 auth.logout
- 审计 detail_json 禁记密码/token 原文（共享约定 3）
"""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any, Dict, Optional

import redis
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.deps import CurrentUser
from app.core.errors import BizCode, BizError
from app.core.redis_client import get_redis
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    is_jti_revoked,
    revoke_jti,
    verify_password,
)
from app.models.rbac import SysUser
from app.models.security import SecurityPolicy
from app.schemas.user import validate_username_whitelist
from app.services import security_service
from app.services.audit_service import write_audit

logger = logging.getLogger(__name__)

_FAIL_PREFIX = "fail:login:"
_LOCK_PREFIX = "lock:login:"


def _profile_payload(user: SysUser) -> Dict[str, Any]:
    """login 响应 user 字段与 GET /auth/me 的 data 同构（契约 7.2）。"""
    return {
        "id": user.id,
        "username": user.username,
        "name": user.name,
        "roles": [{"code": role.code, "name": role.name} for role in user.roles],
        "permissions": sorted({perm.code for role in user.roles for perm in role.permissions}),
        "must_change_pwd": bool(user.must_change_pwd),
    }


def _issue_token_pair(user: SysUser) -> Dict[str, Any]:
    """签发双 token 并组装登录响应 data。"""
    roles = [role.code for role in user.roles]
    perms = sorted({perm.code for role in user.roles for perm in role.permissions})
    access_token, expires_in = create_access_token(
        sub=user.id,
        username=user.username,
        tid=user.tenant_id,
        roles=roles,
        perms=perms,
        tv=user.token_version,
    )
    refresh_token, refresh_expires_in = create_refresh_token(sub=user.id, tv=user.token_version)
    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": expires_in,
        "refresh_expires_in": refresh_expires_in,
        "user": _profile_payload(user),
    }


def _lock_minutes_text(lock_seconds: int) -> str:
    """锁定时长 → 分钟文案（40103 message 动态化，D5-3；%g 整分钟去小数点）。"""
    return f"{lock_seconds / 60:g}"


def _record_failure(db: Session, username: str, user_id: Optional[int], ip: str) -> None:
    """记录一次登录失败：计数 +1；达到阈值则锁定并抛 40103，否则抛 40101（附剩余次数）。

    阈值/时长读 security_policy 策略行（D5-3；阈值收窄后已在计数中的用户按新阈值
    即时判定）；Redis 键结构与计数语义零变化；Redis 不可用 fail-open 口径顺延。
    """
    policy = security_service.get_policy(db)
    threshold = int(policy.login_fail_threshold)
    lock_seconds = int(policy.login_lock_seconds)
    remaining: Optional[int] = None
    unlock_seconds: Optional[int] = None
    try:
        client = get_redis()
        count = int(client.incr(f"{_FAIL_PREFIX}{username}"))
        client.expire(f"{_FAIL_PREFIX}{username}", lock_seconds)
        if count >= threshold:
            client.set(f"{_LOCK_PREFIX}{username}", "1", ex=lock_seconds)
            client.delete(f"{_FAIL_PREFIX}{username}")
            unlock_seconds = lock_seconds
        else:
            remaining = threshold - count
    except redis.RedisError:
        logger.warning("登录失败计数写入失败（Redis 不可用），按普通失败处理")

    write_audit(
        db,
        action="auth.login_failed",
        user_id=user_id,
        target=f"username:{username}",
        detail={"reason": "bad_credentials"},
        ip=ip,
    )
    db.commit()

    if unlock_seconds is not None:
        raise BizError(
            BizCode.ACCOUNT_LOCKED,
            f"连续失败次数过多，账号已锁定 {_lock_minutes_text(lock_seconds)} 分钟",
            401,
            {"unlock_seconds": unlock_seconds},
        )
    raise BizError(BizCode.BAD_CREDENTIALS, "用户名或密码错误", 401, {"remaining_attempts": remaining})


def _derive_pwd_expired(user: SysUser, policy: SecurityPolicy) -> None:
    """密码有效期推导置旗（D5-4③，抉择定稿=动态推导「置位落库」）。

    pwd_expire_days>0 且 pwd_changed_at+有效期 < now → must_change_pwd=True
    （随 last_login_at 同事务 commit）。否决「登录拦截（拒绝签发）」：超期用户被直接
    拒之门外与 US-8「不被突然锁在门外」相悖；置旗后正常签发双 token，前端复用
    迭代 2 must_change_pwd 路由守卫引导强制改密。不落库的纯响应推导被否：
    /auth/me、SSE 守卫等全链路口径须一致，落库为单点真值。
    """
    if policy.pwd_expire_days <= 0:
        return
    if user.pwd_changed_at is None:  # 005 回填保证非 NULL，防御分支
        return
    if user.pwd_changed_at + timedelta(days=int(policy.pwd_expire_days)) < utcnow():
        user.must_change_pwd = True


def login(db: Session, username: str, password: str, ip: str) -> Dict[str, Any]:
    """登录：锁定检查 → 凭证校验（失败计数/锁定）→ 状态检查 → 有效期推导置旗 → 双 token 签发 → 审计。"""
    try:
        lock_key = f"{_LOCK_PREFIX}{username}"
        if get_redis().exists(lock_key):
            ttl = max(int(get_redis().ttl(lock_key)), 1)
            raise BizError(BizCode.ACCOUNT_LOCKED, "账号已锁定，请稍后再试", 401, {"unlock_seconds": ttl})
    except redis.RedisError:
        logger.warning("登录锁定状态读取失败（Redis 不可用），按未锁定处理")

    # R2-13①：username 白名单（登录侧）——不合规（含 "admin " 尾空格同形）按 40101 处理，
    # 与"用户不存在/密码错误"同口径，不泄露存在性
    try:
        validate_username_whitelist(username)
    except ValueError:
        _record_failure(db, username, None, ip)

    user = db.scalar(
        select(SysUser).where(SysUser.tenant_id == 1, SysUser.username == username)
    )
    if user is None or not verify_password(password, user.pwd_hash):
        # 用户不存在与密码错误同口径 40101，不泄露用户是否存在
        _record_failure(db, username, user.id if user else None, ip)

    assert user is not None  # 上一分支未抛出即用户存在且密码正确
    if user.status == "pending":
        raise BizError(BizCode.ACCOUNT_PENDING, "账号待管理员审核通过后才能登录", 403)
    if user.status != "active":
        raise BizError(BizCode.ACCOUNT_DISABLED, "账号已停用", 403)

    try:
        get_redis().delete(f"{_FAIL_PREFIX}{username}")
    except redis.RedisError:
        pass

    # D5-4：凭证校验通过后、签发 token 前做密码有效期推导置旗（同事务随
    # last_login_at 一并 commit；响应 user.must_change_pwd=1，前端守卫引导改密）
    _derive_pwd_expired(user, security_service.get_policy(db))

    user.last_login_at = utcnow()
    write_audit(
        db,
        action="auth.login",
        user_id=user.id,
        target=f"user:{user.id}",
        detail={"username": username},
        ip=ip,
    )
    db.commit()
    return _issue_token_pair(user)


def register(db: Session, username: str, name: str, password: str, ip: str) -> Dict[str, Any]:
    """自注册（2026-10-07）：建 status='pending' 零角色账号，admin 审核通过后方可登录。

    - 用户名白名单（R2-13①，与 UserCreateIn 同口径）不合规 → 40001
    - 重名 → 40901（注册侧必须明示，与登录 40101 不泄露存在性的口径相反）
    - 密码策略：security_service.validate_password（读策略表动态文案，D5-2）
    - 审计 auth.register（detail 禁记密码，共享约定 3）
    """
    try:
        validate_username_whitelist(username)
    except ValueError as exc:
        raise BizError(BizCode.PARAM_INVALID, str(exc), 400) from exc

    exists = db.scalar(select(SysUser).where(SysUser.tenant_id == 1, SysUser.username == username))
    if exists is not None:
        raise BizError(BizCode.UNIQUE_CONFLICT, "用户名已存在", 409)

    security_service.validate_password(db, password)

    user = SysUser(
        username=username,
        name=name,
        pwd_hash=hash_password(password),
        dept_id=None,
        group_id=None,
        company_id=None,
        status="pending",
        must_change_pwd=False,  # 密码为本人注册时自设，无需强制改密
        token_version=0,
        pwd_changed_at=utcnow(),
        source="register",
    )
    db.add(user)
    db.flush()
    write_audit(
        db,
        action="auth.register",
        user_id=None,
        target=f"user:{user.id}",
        detail={"username": username, "name": name, "source": "register"},
        ip=ip,
    )
    db.commit()
    return {"id": user.id, "username": user.username, "status": user.status}


def refresh(db: Session, refresh_token: str, ip: str) -> Dict[str, Any]:
    """刷新：校验 refresh（类型/吊销/tv）→ 旧 refresh 旋转作废 → 签发新对（契约仅返 4 字段）。"""
    payload = decode_token(refresh_token, expected_type="refresh")
    if is_jti_revoked(str(payload.get("jti", ""))):
        raise BizError(BizCode.TOKEN_INVALID, "刷新令牌已吊销，请重新登录", 401)

    user = db.get(SysUser, int(payload["sub"]))
    if user is None or user.token_version != int(payload.get("tv", -1)):
        raise BizError(BizCode.TOKEN_INVALID, "令牌已失效，请重新登录", 401)
    if user.status == "pending":
        raise BizError(BizCode.ACCOUNT_PENDING, "账号待管理员审核通过后才能登录", 403)
    if user.status != "active":
        raise BizError(BizCode.ACCOUNT_DISABLED, "账号已停用", 403)

    # 旋转：旧 refresh 即刻作废（TTL=剩余有效期）
    revoke_jti(str(payload["jti"]), int(payload.get("exp", 0)))

    pair = _issue_token_pair(user)
    return {
        "access_token": pair["access_token"],
        "refresh_token": pair["refresh_token"],
        "token_type": "bearer",
        "expires_in": pair["expires_in"],
    }


def logout(db: Session, user_id: int, access_jti: str, access_exp: int, refresh_token: Optional[str], ip: str) -> None:
    """注销：吊销当前 access jti +（可选）refresh jti，落审计 auth.logout。"""
    revoke_jti(access_jti, access_exp)
    if refresh_token:
        try:
            payload = decode_token(refresh_token, expected_type="refresh")
            revoke_jti(str(payload["jti"]), int(payload.get("exp", 0)))
        except BizError:
            # refresh 已失效也允许注销成功（access 已吊销，幂等）
            pass
    write_audit(
        db,
        action="auth.logout",
        user_id=user_id,
        target=f"user:{user_id}",
        detail=None,
        ip=ip,
    )
    db.commit()


def profile(current: CurrentUser) -> Dict[str, Any]:
    """GET /auth/me 响应 data（与 login 的 user 同构，契约 7.2）。"""
    return {
        "id": current.id,
        "username": current.username,
        "name": current.name,
        "roles": [
            {"code": code, "name": name}
            for code, name in zip(current.roles, current.role_names)
        ],
        "permissions": sorted(current.permissions),
        "must_change_pwd": current.must_change_pwd,
    }


def change_password(db: Session, user_id: int, old_password: str, new_password: str, ip: str) -> None:
    """改密（迭代 2 / R2-10，PRD 5.6；迭代 5 / D5-2/D5-4 接入策略表）。

    处理序列（契约 7.2）：旧密码校验（错 → 40101"旧密码不正确"）→ 新密码策略校验
    （security_service.validate_password 读 security_policy 动态文案，不合 → 40001；
    schema 层不再做策略校验——pydantic 无 DB，D5-2）→ pwd_hash 更新 + must_change_pwd=0 +
    pwd_changed_at=now（D5-4② 三处写入点之一）+
    token_version+1（既有 deps/refresh 的 tv 校验使旧 access/refresh 全部 40102，
    无需改认证链路）→ 审计 auth.change_pwd → 返回（不签发新 token，前端清双 token 跳登录）。
    当前请求在入口已通过 tv 校验，本次 tv+1 不误伤当前响应（风险 R6）。
    """
    user = db.get(SysUser, user_id)
    if user is None or not verify_password(old_password, user.pwd_hash):
        raise BizError(BizCode.BAD_CREDENTIALS, "旧密码不正确", 401)
    security_service.validate_password(db, new_password)  # D5-2：策略单点真值

    user.pwd_hash = hash_password(new_password)
    user.must_change_pwd = False
    user.token_version = int(user.token_version) + 1
    user.pwd_changed_at = utcnow()  # D5-4②：有效期判定锚刷新
    user.updated_at = utcnow()
    write_audit(
        db,
        action="auth.change_pwd",
        user_id=user.id,
        target=f"user:{user.id}",
        detail=None,  # 共享约定 3：禁记密码原文
        ip=ip,
    )
    db.commit()
