"""P2-1 在飞互斥注册表（迭代 3 / D3-7）。

契约（§7.4）：
- prepare_chat 在会话归属校验通过、user 消息落库**之前** acquire(session_id)；
  已占用 → 40903「上一条回复生成中，请稍候」（流前 JSON 信封，非 SSE error 事件）；
- prepare_chat 后续步骤异常即 release；stream_chat finally 统一 release
  （done/error/客户端断开/未捕获异常全分支）；
- 防呆：条目带 monotonic 过期（settings.chat_inflight_ttl_seconds=180s），崩溃残留自动失效；
- 互斥键=session_id（同用户不同会话可并行）；改密不掐断在飞流（入口校验已过）。

选型：NSSM 单 worker（uvicorn 单进程）下进程内 dict 即真值源，零依赖零时延；
迭代 4 ARR 多 worker 部署形态下以 Redis `SET NX PX` 实现同一接口替换
（本模块抽象已隔离，调用方零改动）。
"""
from __future__ import annotations

import threading
import time
from typing import Dict, Protocol

from app.core.config import settings

__all__ = ["InFlightRegistry", "LocalInFlightRegistry", "inflight_registry"]


class InFlightRegistry(Protocol):
    """在飞互斥抽象（迭代 4 Redis 实现替换点）。"""

    def acquire(self, session_id: int) -> bool:
        """尝试占用会话在飞位。成功 True；已被占用（未过期）False。"""
        ...

    def release(self, session_id: int) -> None:
        """释放会话在飞位（幂等）。"""
        ...


class LocalInFlightRegistry:
    """进程内实现（单 worker 即真值源）。

    acquire/release 经线程池调用（prepare_chat 由 run_in_threadpool 卸载执行），
    check-then-set 不再局限于单事件循环线程 → threading.Lock 保护。

    2.1.73 起附带影子落库（chat_inflight_shadow，尽力而为）：acquire 成功写行、
    release 删行——进程重启时由 runtime_state.report_interrupted_inflight 逐会话
    审计上报中断。互斥判定仍以本 dict 为真值源，影子行不参与判定。
    """

    def __init__(self, ttl_seconds: float) -> None:
        self._ttl = float(ttl_seconds)
        self._items: Dict[int, float] = {}
        self._lock = threading.Lock()

    def acquire(self, session_id: int) -> bool:
        now = time.monotonic()
        with self._lock:
            taken_at = self._items.get(session_id)
            if taken_at is not None and now - taken_at < self._ttl:
                return False
            # 未占用或已过期（崩溃残留自动失效）
            self._items[session_id] = now
        from app.services.runtime_state import shadow_upsert

        shadow_upsert(session_id)
        return True

    def release(self, session_id: int) -> None:
        with self._lock:
            self._items.pop(session_id, None)
        from app.services.runtime_state import shadow_delete

        shadow_delete(session_id)


# 模块级单例（TTL=180s=llm_total_timeout 120 + 60 防呆，D3-7）
inflight_registry: InFlightRegistry = LocalInFlightRegistry(settings.chat_inflight_ttl_seconds)
