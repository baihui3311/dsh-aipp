"""公共滑动窗口限流计数器（迭代 4 / D4-5：自 middleware/rate_limit.py 原样抽取）。

消费方：
- middleware/rate_limit.py：HTTP 路径命中（login/chat/ds/api 四桶），行为零变化
- tool_service（T02）：query_view/run_template 工具执行发生在 chat SSE 请求内部、
  无独立 HTTP 路径，须应用层计数 rl:ds:{sub}（与预览共享同一 ERP 压力闸门，D9）

实现：ZSET 滑动窗口（ZREMRANGEBYSCORE 清窗 + ZADD + ZCARD），键 TTL=窗口+1 秒自动回收。
fail-open 口径顺延：Redis 不可用放行（可用性优先，/health 已暴露降级）。
"""
from __future__ import annotations

import logging
import time
import uuid
from typing import Tuple

import redis

from app.core.redis_client import get_redis

logger = logging.getLogger(__name__)

WINDOW_SECONDS = 60


def sliding_allow(key: str, limit: int, window: int = WINDOW_SECONDS) -> Tuple[bool, int]:
    """滑动窗口计数。返回 (是否放行, Retry-After 秒)。Redis 异常时 fail-open。"""
    try:
        now = time.time()
        pipe = get_redis().pipeline()
        pipe.zremrangebyscore(key, 0, now - window)
        pipe.zadd(key, {f"{now:.3f}:{uuid.uuid4().hex[:8]}": now})
        pipe.zcard(key)
        pipe.expire(key, window + 1)
        results = pipe.execute()
        count = int(results[2])
        return count <= limit, window
    except redis.RedisError:
        logger.warning("限流计数失败（Redis 不可用），fail-open 放行：%s", key)
        return True, 0
