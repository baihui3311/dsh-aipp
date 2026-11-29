"""Redis 客户端单例（decode_responses=True）+ 进程内兜底（本机化拍板①）。

用途：限流计数（ZSET 滑窗）、登录失败锁定、token 吊销（jti TTL）。
APP_DB_KIND=sqlite（默认）且未显式 REDIS_ENABLED 时走进程内内存后端
（app.core.memory_kv.InMemoryRedis，接口子集同真实 Redis）；装 Memurai 且
REDIS_ENABLED=true 即切回真实连接。懒加载：首次 get_redis() 才建。
"""
from __future__ import annotations

import redis

from app.core.config import settings

_client: "redis.Redis | None" = None
_memory: "InMemoryRedis | None" = None


def _memory_client():
    global _memory
    if _memory is None:
        from app.core.memory_kv import InMemoryRedis
        _memory = InMemoryRedis()
    return _memory


def redis_active() -> bool:
    """是否使用真实 Redis（None=按方言自动：sqlite→False；mssql→True）。"""
    return settings.redis_enabled if settings.redis_enabled is not None else not settings.is_sqlite


def get_redis():
    """获取全局客户端：真 Redis 或进程内兜底（接口子集，调用方零改动）。"""
    global _client
    if not redis_active():
        return _memory_client()
    if _client is None:
        _client = redis.Redis.from_url(
            settings.redis_url,
            decode_responses=True,
            socket_connect_timeout=3,
            socket_timeout=3,
        )
    return _client


def redis_ping() -> bool:
    """健康检查用：PING 通返回 True，任何异常返回 False（不抛出，保证 /health 可降级）。"""
    if not redis_active():
        return True
    try:
        return bool(get_redis().ping())
    except redis.RedisError:
        return False
