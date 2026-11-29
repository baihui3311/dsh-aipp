"""同会话写锁单测（ADK 对照收口 #124，范式镜像 test_chat_inflight）。

覆盖：同会话临界区互斥（不允许交错）、异会话并行不阻塞、异常必释放可重入。
"""
from __future__ import annotations

import threading
import time

import pytest

from app.services.session_write_gate import LocalSessionWriteGate


class TestLocalSessionWriteGate:
    def test_same_session_serialized(self):
        """同会话两线程抢写权：临界区段（in→out）不允许交错。"""
        gate = LocalSessionWriteGate()
        order: list = []

        def worker(tag: str) -> None:
            with gate.guard(1):
                order.append(f"{tag}-in")
                time.sleep(0.05)
                order.append(f"{tag}-out")

        t1 = threading.Thread(target=worker, args=("a",))
        t2 = threading.Thread(target=worker, args=("b",))
        t1.start()
        t2.start()
        t1.join(2)
        t2.join(2)
        assert order in (
            ["a-in", "a-out", "b-in", "b-out"],
            ["b-in", "b-out", "a-in", "a-out"],
        )

    def test_cross_session_parallel(self):
        """异会话不互斥：会话 1 持锁期间会话 2 可立即进入。"""
        gate = LocalSessionWriteGate()
        entered = threading.Event()
        release = threading.Event()
        done = threading.Event()

        def holder() -> None:
            with gate.guard(1):
                entered.set()
                release.wait(2)
            done.set()

        t = threading.Thread(target=holder)
        t.start()
        assert entered.wait(2)
        with gate.guard(2):
            pass  # 不阻塞即通过
        release.set()
        t.join(2)
        assert done.is_set()

    def test_release_on_exception(self):
        """临界区内抛异常 → with 释放，同会话可立即重入（不死锁）。"""
        gate = LocalSessionWriteGate()
        with pytest.raises(RuntimeError):
            with gate.guard(1):
                raise RuntimeError("boom")
        with gate.guard(1):
            pass
