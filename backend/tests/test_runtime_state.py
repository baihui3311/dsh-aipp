"""运行时状态恢复测试（2.1.73，dsh-superagent 对照 P0）：续读位落库 + 在飞影子上报。

覆盖：BatchResumeStore set/get/pop 往返、过期惰性失效、purge_expired；
在飞影子行——旧 run_token 且超 TTL → 审计 chat.interrupted 后清理，
他进程较新在飞行保留。测试用固定高位 session_id，结束清理。
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from app.core.database import SessionLocal, utcnow
from app.models.audit import AuditLog
from app.models.runtime import ChatBatchResume, ChatInflightShadow
from app.services.runtime_state import (
    RUN_TOKEN,
    batch_resume_store,
    report_interrupted_inflight,
)

_SID_BASE = 999_888_000


def _cleanup_resumes(keys) -> None:
    db = SessionLocal()
    try:
        for sid, path in keys:
            db.query(ChatBatchResume).filter(
                ChatBatchResume.session_id == sid,
                ChatBatchResume.path == path[:900],
            ).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def _cleanup_shadows(sids) -> None:
    db = SessionLocal()
    try:
        db.query(ChatInflightShadow).filter(
            ChatInflightShadow.session_id.in_(list(sids))
        ).delete(synchronize_session=False)
        db.query(AuditLog).filter(
            AuditLog.action == "chat.interrupted",
            AuditLog.target.in_([str(s) for s in sids]),
        ).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def test_batch_resume_roundtrip():
    key = (_SID_BASE + 1, "D:/tmp/fx-dir-roundtrip")
    try:
        batch_resume_store.set(key, {"cursor": "5:0", "fp": "fp-x", "ts": 123.0})
        got = batch_resume_store.get(key)
        assert got is not None
        assert got["cursor"] == "5:0"
        assert got["fp"] == "fp-x"
        assert got["ts"] == 123.0
        batch_resume_store.pop(key)
        assert batch_resume_store.get(key) is None
    finally:
        _cleanup_resumes([key])


def test_batch_resume_expired_lazily_dropped():
    key = (_SID_BASE + 2, "D:/tmp/fx-dir-expired")
    try:
        batch_resume_store.set(key, {"cursor": "1:0", "ts": 1.0})
        db = SessionLocal()
        try:
            row = (
                db.query(ChatBatchResume)
                .filter(ChatBatchResume.session_id == key[0])
                .one()
            )
            row.expire_at = utcnow() - timedelta(seconds=1)
            db.commit()
        finally:
            db.close()
        assert batch_resume_store.get(key) is None  # 过期即读不到
        db = SessionLocal()
        try:
            assert (
                db.query(ChatBatchResume).filter(ChatBatchResume.session_id == key[0]).count()
                == 0
            ), "过期行应被惰性删除"
        finally:
            db.close()
    finally:
        _cleanup_resumes([key])


def test_purge_expired_removes_rows():
    key = (_SID_BASE + 3, "D:/tmp/fx-dir-purge")
    try:
        batch_resume_store.set(key, {"cursor": "2:0", "ts": 1.0})
        db = SessionLocal()
        try:
            row = (
                db.query(ChatBatchResume)
                .filter(ChatBatchResume.session_id == key[0])
                .one()
            )
            row.expire_at = utcnow() - timedelta(seconds=1)
            db.commit()
        finally:
            db.close()
        assert batch_resume_store.purge_expired() >= 1
    finally:
        _cleanup_resumes([key])


def test_shadow_report_and_retention():
    old_sid = _SID_BASE + 11   # 他进程遗留且超 TTL → 上报+清理
    fresh_sid = _SID_BASE + 12  # 他进程较新 → 保留
    _cleanup_shadows([old_sid, fresh_sid])
    db = SessionLocal()
    try:
        now = utcnow()
        db.add(ChatInflightShadow(
            session_id=old_sid, run_token="deadbeef-previous",
            host="other-host", pid=111, started_at=now - timedelta(seconds=3600),
        ))
        db.add(ChatInflightShadow(
            session_id=fresh_sid, run_token="other-live-process",
            host="other-host", pid=222, started_at=now,
        ))
        db.commit()
    finally:
        db.close()
    try:
        reported = report_interrupted_inflight()
        assert reported >= 1
        db = SessionLocal()
        try:
            assert (
                db.query(ChatInflightShadow)
                .filter(ChatInflightShadow.session_id == old_sid)
                .count()
                == 0
            ), "超 TTL 遗留行应被清理"
            assert (
                db.query(ChatInflightShadow)
                .filter(ChatInflightShadow.session_id == fresh_sid)
                .count()
                == 1
            ), "他进程较新在飞行应保留"
            audit = (
                db.query(AuditLog)
                .filter(AuditLog.action == "chat.interrupted", AuditLog.target == str(old_sid))
                .count()
            )
            assert audit == 1, "中断应逐会话审计上报"
        finally:
            db.close()
    finally:
        _cleanup_shadows([old_sid, fresh_sid])


def test_run_token_stable():
    assert RUN_TOKEN and len(RUN_TOKEN) == 32
