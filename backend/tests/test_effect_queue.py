"""效果队（sys_effect）行为测试（2.1.73，dsh-superagent 对照 P0）。

覆盖：入队合并（pending 更新 / running 忽略）、run_once 认领执行与终态、
失败退避重试与超限终态、later 暂缓不计 attempts、遗留 running 崩溃恢复、
未注册 kind 诚实失败。测试数据 kind 统一 'test.' 前缀 + 用例级 dedup key，
结束清理。
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta

import pytest

from app.core.database import SessionLocal, utcnow
from app.models.runtime import SysEffect
from app.services import effect_queue
from app.services.runtime_state import RUN_TOKEN

KIND_PREFIX = "test.fx"


def _cleanup(dedup_keys: list) -> None:
    db = SessionLocal()
    try:
        db.query(SysEffect).filter(
            SysEffect.kind.like(f"{KIND_PREFIX}%"),
            SysEffect.dedup_key.in_(dedup_keys),
        ).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def _get(key: str) -> SysEffect:
    db = SessionLocal()
    try:
        return (
            db.query(SysEffect)
            .filter(SysEffect.kind.like(f"{KIND_PREFIX}%"), SysEffect.dedup_key == key)
            .one()
        )
    finally:
        db.close()


def _force_ready(key: str, status: str = "pending") -> None:
    """把行改为立即可认领（next_run_at 拨回过去）。"""
    db = SessionLocal()
    try:
        row = (
            db.query(SysEffect)
            .filter(SysEffect.kind.like(f"{KIND_PREFIX}%"), SysEffect.dedup_key == key)
            .one()
        )
        row.status = status
        row.next_run_at = utcnow() - timedelta(seconds=1)
        db.commit()
    finally:
        db.close()


@pytest.fixture()
def fx_key():
    key = f"u{uuid.uuid4().hex[:12]}"
    yield key
    _cleanup([key])


def test_enqueue_merge_updates_pending(fx_key):
    s1 = effect_queue.enqueue(f"{KIND_PREFIX}.a", fx_key, {"v": 1})
    s2 = effect_queue.enqueue(f"{KIND_PREFIX}.a", fx_key, {"v": 2})
    assert s1 == "pending" and s2 == "pending"
    row = _get(fx_key)
    assert row.status == "pending"
    assert '"v": 2' in (row.payload_json or "") or '"v":2' in (row.payload_json or "")


def test_enqueue_running_ignored(fx_key):
    effect_queue.enqueue(f"{KIND_PREFIX}.b", fx_key, {"v": 1})
    db = SessionLocal()
    try:
        row = (
            db.query(SysEffect)
            .filter(SysEffect.dedup_key == fx_key)
            .one()
        )
        row.status = "running"
        db.commit()
    finally:
        db.close()
    state = effect_queue.enqueue(f"{KIND_PREFIX}.b", fx_key, {"v": 999})
    assert state == "running"
    assert '"v": 1' in (_get(fx_key).payload_json or "")


def test_run_once_executes_handler_and_completes(fx_key):
    seen = {}

    @effect_queue.register_handler(f"{KIND_PREFIX}.ok")
    async def _handler(payload):  # noqa: ANN001
        seen.update(payload)

    try:
        effect_queue.enqueue(f"{KIND_PREFIX}.ok", fx_key, {"hello": fx_key})
        stats = asyncio.run(effect_queue.run_once(kinds=[f"{KIND_PREFIX}.ok"]))
        assert stats["claimed"] == 1
        assert seen.get("hello") == fx_key
        assert _get(fx_key).status == "done"
    finally:
        effect_queue._HANDLERS.pop(f"{KIND_PREFIX}.ok", None)


def test_fail_retry_then_exhausted(fx_key):
    effect_queue.enqueue(
        f"{KIND_PREFIX}.bad", fx_key, {}, max_attempts=2
    )
    # 认领后处理器抛错：attempts=1，回 pending 退避
    @effect_queue.register_handler(f"{KIND_PREFIX}.bad")
    async def _boom(payload):  # noqa: ANN001
        raise RuntimeError("boom")

    try:
        stats = asyncio.run(effect_queue.run_once(kinds=[f"{KIND_PREFIX}.bad"]))
        assert stats["failed"] == 1
        row = _get(fx_key)
        assert row.status == "pending"
        assert row.attempts == 1
        assert row.next_run_at > utcnow()  # 退避到未来
        # 拨回过去再跑一轮：attempts=2 超限 → failed 终态
        _force_ready(fx_key)
        asyncio.run(effect_queue.run_once(kinds=[f"{KIND_PREFIX}.bad"]))
        row = _get(fx_key)
        assert row.status == "failed"
        assert row.attempts == 2
        assert "boom" in (row.last_error or "")
    finally:
        effect_queue._HANDLERS.pop(f"{KIND_PREFIX}.bad", None)


def test_later_does_not_count_attempts(fx_key):
    effect_queue.enqueue(f"{KIND_PREFIX}.later", fx_key, {})
    db = SessionLocal()
    try:
        row = db.query(SysEffect).filter(SysEffect.dedup_key == fx_key).one()
        row.status = "running"
        row.run_token = RUN_TOKEN
        db.commit()
        effect_id = int(row.id)
    finally:
        db.close()
    state = effect_queue.fail(effect_id, "暂时不能做", later_seconds=60)
    assert state == "later"
    row = _get(fx_key)
    assert row.status == "later"
    assert row.attempts == 0  # later 不计失败
    # 到期后可被认领并正常完结
    _force_ready(fx_key, status="later")

    @effect_queue.register_handler(f"{KIND_PREFIX}.later")
    async def _ok(payload):  # noqa: ANN001
        return None

    try:
        asyncio.run(effect_queue.run_once(kinds=[f"{KIND_PREFIX}.later"]))
        assert _get(fx_key).status == "done"
    finally:
        effect_queue._HANDLERS.pop(f"{KIND_PREFIX}.later", None)


def test_orphan_running_failed_not_rerun(fx_key):
    effect_queue.enqueue(f"{KIND_PREFIX}.orphan", fx_key, {})
    db = SessionLocal()
    try:
        row = db.query(SysEffect).filter(SysEffect.dedup_key == fx_key).one()
        row.status = "running"
        row.run_token = "deadbeef-previous-process"
        db.commit()
    finally:
        db.close()
    rewritten = effect_queue.fail_orphan_running(RUN_TOKEN)
    assert rewritten >= 1
    row = _get(fx_key)
    assert row.status == "failed"
    assert "进程重启" in (row.last_error or "")


def test_unregistered_kind_fails(fx_key):
    effect_queue.enqueue(f"{KIND_PREFIX}.nohandler", fx_key, {})
    stats = asyncio.run(effect_queue.run_once(kinds=[f"{KIND_PREFIX}.nohandler"]))
    assert stats["claimed"] == 1 and stats["failed"] == 1
    row = _get(fx_key)
    assert row.status in ("pending", "failed")  # 未注册按失败计（退避或终态）
    assert "未注册处理器" in (row.last_error or "")
