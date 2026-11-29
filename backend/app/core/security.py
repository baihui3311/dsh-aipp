"""JWT 签发/校验与密码哈希（D-3 PyJWT 2.10；D-4 passlib 1.7.4 + bcrypt 4.0.1 锁死）。

- access token（2h）：claims {sub,username,tid,roles[],perms[],tv,type:"access",iat,exp,jti}
- refresh token（7d，旋转签发）：claims {sub,tv,type:"refresh",iat,exp,jti}
- 吊销：jti 入 Redis 吊销列表（key=revoke:jti:{jti}，TTL=剩余有效期）
"""
from __future__ import annotations

import logging
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import List, Tuple

import jwt
import redis
from jwt import ExpiredSignatureError, InvalidTokenError
from passlib.context import CryptContext

from app.core.config import settings
from app.core.errors import BizCode, BizError
from app.core.redis_client import get_redis

logger = logging.getLogger(__name__)

# D-4：passlib 1.7.4 读 bcrypt.__version__，bcrypt 必须锁 4.0.1（requirements.txt 已锁）
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

_REVOKE_PREFIX = "revoke:jti:"


# ==================== 密码哈希 ====================

def hash_password(plain: str) -> str:
    """bcrypt 哈希（60 字符，$2b$ 前缀）。"""
    return pwd_context.hash(plain)


def verify_password(plain: str, pwd_hash: str) -> bool:
    """校验密码；任何异常（含哈希格式损坏）一律按不匹配处理，不抛出。"""
    try:
        return bool(pwd_context.verify(plain, pwd_hash))
    except Exception:
        logger.warning("密码校验异常（哈希格式可能损坏）", exc_info=True)
        return False


# ==================== JWT 签发 ====================

def create_access_token(
    *,
    sub: int,
    username: str,
    tid: int,
    roles: List[str],
    perms: List[str],
    tv: int,
) -> Tuple[str, int]:
    """签发 access token，返回 (token, expires_in 秒)。claims 口径见契约 7.1。"""
    now = datetime.now(timezone.utc)
    expires_in = settings.access_token_expire_seconds
    payload = {
        "sub": str(sub),  # PyJWT 2.10 要求 sub 为字符串
        "username": username,
        "tid": tid,
        "roles": roles,
        "perms": perms,
        "tv": tv,
        "type": "access",
        "iat": now,
        "exp": now + timedelta(seconds=expires_in),
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm), expires_in


def create_refresh_token(*, sub: int, tv: int) -> Tuple[str, int]:
    """签发 refresh token（7d，旋转签发），返回 (token, expires_in 秒)。"""
    now = datetime.now(timezone.utc)
    expires_in = settings.refresh_token_expire_seconds
    payload = {
        "sub": str(sub),
        "tv": tv,
        "type": "refresh",
        "iat": now,
        "exp": now + timedelta(seconds=expires_in),
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm), expires_in


# ==================== JWT 校验 ====================

def decode_token(token: str, expected_type: str) -> dict:
    """校验签名/有效期/类型，返回 payload。任何问题统一 40102（契约 7.1）。"""
    try:
        payload = jwt.decode(
            token, settings.jwt_secret, algorithms=[settings.jwt_algorithm]
        )
    except ExpiredSignatureError:
        raise BizError(BizCode.TOKEN_INVALID, "令牌已过期，请重新登录", 401)
    except InvalidTokenError:
        raise BizError(BizCode.TOKEN_INVALID, "令牌无效", 401)
    if payload.get("type") != expected_type:
        raise BizError(BizCode.TOKEN_INVALID, "令牌类型错误", 401)
    return payload


# ==================== jti 吊销列表（Redis，TTL=剩余有效期） ====================

def revoke_jti(jti: str, exp_epoch: "int | float") -> None:
    """将 jti 写入吊销列表，TTL=token 剩余有效期；已过期则无需写入。"""
    ttl = int(exp_epoch - time.time())
    if ttl <= 0:
        return
    try:
        get_redis().set(f"{_REVOKE_PREFIX}{jti}", "1", ex=ttl)
    except redis.RedisError:
        logger.warning("写入 jti 吊销列表失败（Redis 不可用），jti=%s", jti)


def is_jti_revoked(jti: str) -> bool:
    """jti 是否已吊销。Redis 不可用时按已吊销拒绝（fail-closed，P0-4 2026-09-04：
    原 fail-open 会在 Redis 故障期放行已吊销 token——登出/改密后的旧 token 继续可用）。
    Redis 降级状态由 /health 暴露供运维定位。"""
    try:
        return bool(get_redis().exists(f"{_REVOKE_PREFIX}{jti}"))
    except redis.RedisError:
        logger.warning("读取 jti 吊销列表失败（Redis 不可用），按已吊销拒绝（fail-closed）")
        return True
