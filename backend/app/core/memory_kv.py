# -*- coding: utf-8 -*-
"""进程内 Redis 兼容后端（本机化 2026-11-28，拍板①）。

覆盖本仓实际用到的 Redis 面：字符串（get/set/setex/incr/expire/ttl/exists/delete/
scan_iter/keys）与 ZSET 滑动窗口（zadd/zremrangebyscore/zcard/zscore/zrangebyscore），
外加 pipeline() 缓冲执行。仅进程内生命周期——重启即清（限流本就 fail-open；
登录锁定/jti 列已知限制，拍板口径见修改意见 §06①）。装 Memurai 时
REDIS_ENABLED=true 即切回真实 Redis，本模块不参与。
"""
from __future__ import annotations

import fnmatch
import threading
import time
from typing import Any, Dict, List, Optional, Tuple


class _Pipeline:
    """缓冲式 pipeline：方法同 InMemoryRedis，execute() 顺序应用并返回结果列表。"""

    def __init__(self, backend: "InMemoryRedis"):
        self._backend = backend
        self._ops: List[Tuple[str, Tuple, Dict[str, Any]]] = []

    def __getattr__(self, name: str):  # noqa: ANN001
        def _enqueue(*args, **kwargs):
            self._ops.append((name, args, kwargs))
            return self
        return _enqueue

    def execute(self) -> List[Any]:
        results: List[Any] = []
        for name, args, kwargs in self._ops:
            results.append(getattr(self._backend, name)(*args, **kwargs))
        self._ops.clear()
        return results


class InMemoryRedis:
    """线程安全的进程内 Redis 子集实现（decode_responses=True 语义：值均为 str）。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._strs: Dict[str, str] = {}
        self._exp: Dict[str, float] = {}
        self._zsets: Dict[str, Dict[str, float]] = {}

    # ---- 过期 ----
    def _alive(self, name: str) -> bool:
        exp = self._exp.get(name)
        if exp is not None and exp <= time.time():
            self._strs.pop(name, None)
            self._zsets.pop(name, None)
            self._exp.pop(name, None)
            return False
        return name in self._strs or name in self._zsets

    # ---- 连接 ----
    def ping(self) -> bool:
        return True

    def pipeline(self) -> _Pipeline:
        return _Pipeline(self)

    # ---- 字符串 ----
    def get(self, name: str) -> Optional[str]:
        with self._lock:
            return self._strs.get(name) if self._alive(name) else None

    def set(self, name: str, value: Any, ex: Optional[int] = None,
            nx: bool = False) -> bool:
        with self._lock:
            if nx:
                if self._alive(name):
                    return False
                self._strs[name] = str(value)
                if ex:
                    self._exp[name] = time.time() + int(ex)
                return True
            self._strs[name] = str(value)
            if ex:
                self._exp[name] = time.time() + int(ex)
            else:
                self._exp.pop(name, None)
            return True

    def setex(self, name: str, time_s: int, value: Any) -> bool:
        return self.set(name, value, ex=int(time_s))

    def incr(self, name: str, amount: int = 1) -> int:
        with self._lock:
            cur = int(self.get(name) or 0) + int(amount)
            self._strs[name] = str(cur)
            self._exp.setdefault(name, time.time() + 86400 * 365)
            return cur

    def exists(self, *names: str) -> int:
        with self._lock:
            return sum(1 for n in names if self._alive(n))

    def delete(self, *names: str) -> int:
        with self._lock:
            n = 0
            for name in names:
                if self._strs.pop(name, None) is not None or self._zsets.pop(name, None) is not None:
                    self._exp.pop(name, None)
                    n += 1
            return n

    def expire(self, name: str, seconds: int) -> bool:
        with self._lock:
            if not self._alive(name):
                return False
            self._exp[name] = time.time() + int(seconds)
            return True

    def ttl(self, name: str) -> int:
        with self._lock:
            if not self._alive(name):
                return -2
            exp = self._exp.get(name)
            return -1 if exp is None else max(1, int(exp - time.time()))

    def keys(self, pattern: str = "*") -> List[str]:
        with self._lock:
            for name in list(self._strs) + list(self._zsets):
                self._alive(name)
            all_names = list(dict.fromkeys(list(self._strs) + list(self._zsets)))
            return [n for n in all_names if fnmatch.fnmatch(n, pattern)]

    def scan_iter(self, pattern: str = "*"):
        return iter(self.keys(pattern))

    # ---- ZSET（滑动窗口限流用） ----
    def zadd(self, name: str, mapping: Dict[str, float]) -> int:
        with self._lock:
            self._alive(name)
            z = self._zsets.setdefault(name, {})
            for member, score in mapping.items():
                z[member] = float(score)
            self._exp[name] = max(self._exp.get(name, time.time() + 86400 * 365),
                                  time.time() + 86400 * 365)
            return len(mapping)

    def zremrangebyscore(self, name: str, lo: Any, hi: Any) -> int:
        with self._lock:
            z = self._zsets.get(name)
            if z is None:
                return 0
            lo = "-inf" if lo == "-inf" else float(lo)
            hi = "+inf" if hi == "+inf" else float(hi)
            victims = [m for m, s in z.items() if lo <= s <= hi]
            for m in victims:
                del z[m]
            return len(victims)

    def zcard(self, name: str) -> int:
        with self._lock:
            self._alive(name)
            return len(self._zsets.get(name, {}))

    def zscore(self, name: str, member: str) -> Optional[float]:
        with self._lock:
            self._alive(name)
            return self._zsets.get(name, {}).get(member)

    def zrangebyscore(self, name: str, lo: Any, hi: Any) -> List[str]:
        with self._lock:
            z = self._zsets.get(name, {})
            lo = "-inf" if lo == "-inf" else float(lo)
            hi = "+inf" if hi == "+inf" else float(hi)
            return sorted([m for m, s in z.items() if lo <= s <= hi], key=lambda m: z[m])
