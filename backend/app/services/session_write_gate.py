"""同会话写锁（ADK 对照收口 #124，范式镜像 chat_inflight / D3-7）。

契约：
- 临界区=消息落库的「SELECT max(seq)+1 → flush → commit」（_insert_message，
  全部消息路径 user/partial/tool/confirm/final 的单一收口点）：同会话串行、
  异会话并行——消除在飞互斥 TTL 过期后双流并发写同一会话的 seq 竞态窗口；
- 无 TTL 依赖（with 语句作用域，异常必释放）；UQ(session_id,seq) 冲突重试
  （D2-9）保留作多 worker 部署形态下的纵深防御；
- 选型：NSSM 单 worker（uvicorn 单进程）下进程内 dict 即真值源，零依赖零时延；
  迭代 4 ARR 多 worker 部署形态下以 Redis 分布式锁替换（本模块抽象已隔离，
  调用方零改动）。
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Dict, Iterator, Protocol

__all__ = ["SessionWriteGate", "LocalSessionWriteGate", "session_write_gate"]


class SessionWriteGate(Protocol):
    """同会话写锁抽象（多 worker 部署形态替换点）。"""

    @contextmanager
    def guard(self, session_id: int) -> Iterator[None]:
        """同会话临界区：进入阻塞直至拿到该会话写权，退出即释放（幂等）。"""
        ...


class LocalSessionWriteGate:
    """进程内实现（单 worker 即真值源）。

    每会话一把 threading.Lock（注册表本身受锁保护；条目随会话增长，
    单把 Lock 开销常数级，与 chat_session 行同量级，不设回收）。
    """

    def __init__(self) -> None:
        self._locks: Dict[int, threading.Lock] = {}
        self._registry_lock = threading.Lock()

    @contextmanager
    def guard(self, session_id: int) -> Iterator[None]:
        with self._registry_lock:
            lock = self._locks.get(session_id)
            if lock is None:
                lock = threading.Lock()
                self._locks[session_id] = lock
        with lock:
            yield


# 模块级单例（chat_service._insert_message 唯一消费点）
session_write_gate: SessionWriteGate = LocalSessionWriteGate()
