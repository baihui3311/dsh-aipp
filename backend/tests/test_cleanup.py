"""会话清理用例（迭代 5 / T02 验收 2/3，D5-7~D5-9，契约 7.4）。

覆盖：
- 目标集口径：软删超期入集、软删未超期/active 永不入集（status 谓词硬编码）
- dry-run 与执行共用同一目标集函数（同输入同集合，预告数=实际删除数，R2 核心）
- 级联四表核验：artifact/chat_message/chat_session 物理删除（含 tool 行）；
  llm_call_log/audit_log 行数不变（计量与审计资产红线）；未超期会话完好
- session.purge 审计：trigger/dry_run/retention_days/计数/operator 齐全
- purge_last_run_at：执行成功回写、dry-run 不回写（D5-8②）
- cleanup_lock 并发冲突 40903；分批（batch_size=1 多批）执行正确
- is_purge_due 纯函数 25h/1h/NULL 三分支；startup_purge_check 触发/不触发/时间源注入

测试会话 title 前缀 test.purge.*，raw SQL 造数（精确控制 updated_at 锚）；
超期会话由清理执行物理删除，幸存者随 conftest 水位线夹具会话末清理。
"""
from __future__ import annotations

import json
from datetime import timedelta

from sqlalchemy import text

from app.core.config import settings
from app.core.database import SessionLocal, utcnow
from app.core.redis_client import get_redis
from app.services import cleanup_service, security_service

_RETENTION = 30


def _make_session(db, *, title: str, status: str, updated_days_ago: int) -> int:
    """造会话 + 3 行消息（user/tool/assistant 各一，tool 行=msg_type tool_call）+ 1 行 artifact。"""
    sid = db.execute(
        text(
            "INSERT INTO dbo.chat_session (tenant_id, user_id, agent_code, title, status, "
            "created_at, updated_at) OUTPUT INSERTED.id "
            "VALUES (1, 1, N'test.purge', :title, :status, "
            "DATEADD(day, :cd, SYSUTCDATETIME()), DATEADD(day, :ud, SYSUTCDATETIME()))"
        ),
        {"title": title, "status": status, "cd": -updated_days_ago - 1, "ud": -updated_days_ago},
    ).scalar()
    for seq, (role, msg_type) in enumerate(
        (("user", "text"), ("tool", "tool_call"), ("assistant", "text")), start=1
    ):
        db.execute(
            text(
                "INSERT INTO dbo.chat_message (session_id, seq, role, msg_type, content_json, "
                "created_at) VALUES (:sid, :seq, :role, :mt, N'{}', SYSUTCDATETIME())"
            ),
            {"sid": sid, "seq": seq, "role": role, "mt": msg_type},
        )
    db.execute(
        text(
            "INSERT INTO dbo.artifact (tenant_id, session_id, message_id, kind, title, "
            "rows_count, truncated, meta_json, created_by, created_at) "
            "VALUES (1, :sid, NULL, N'data_table', N'test.purge', 0, 0, N'{}', 1, SYSUTCDATETIME())"
        ),
        {"sid": sid},
    )
    db.commit()
    return int(sid)


def _count(db, sql: str, **params) -> int:
    return int(db.execute(text(sql), params).scalar())


def _session_rows(db, sid: int) -> dict:
    return {
        "session": _count(db, "SELECT COUNT(*) FROM dbo.chat_session WHERE id = :s", s=sid),
        "messages": _count(db, "SELECT COUNT(*) FROM dbo.chat_message WHERE session_id = :s", s=sid),
        "artifacts": _count(db, "SELECT COUNT(*) FROM dbo.artifact WHERE session_id = :s", s=sid),
    }


def _purge_audit_count(db) -> int:
    return _count(db, "SELECT COUNT(*) FROM dbo.audit_log WHERE action = N'session.purge'")


def _latest_purge_audit(db) -> dict:
    row = db.execute(
        text(
            "SELECT TOP 1 detail_json FROM dbo.audit_log "
            "WHERE action = N'session.purge' ORDER BY id DESC"
        )
    ).scalar()
    return json.loads(row)


def _set_policy_anchor(db, *, retention_days: int, last_run: str) -> None:
    """直改策略行锚（last_run 为 SQL 表达式片段，如 'NULL' / 'DATEADD(hour,-25,SYSUTCDATETIME())'）。"""
    db.execute(
        text(
            f"UPDATE dbo.security_policy SET session_retention_days = :ret, "
            f"purge_last_run_at = {last_run} WHERE tenant_id = 1"
        ),
        {"ret": retention_days},
    )
    db.commit()
    security_service.reset_cache()  # SQL 直改绕过了写路径，清缓存强制读穿


class TestPurgeDryRunAndExecute:
    """dry-run/执行一致性 + 级联范围核验（A1④ 后端机器断言）。"""

    def test_dry_run_equals_execute_and_cascade_scope(self, client, admin_headers):
        db = SessionLocal()
        try:
            # 存量基线（当前库面无超期软删；断言以 delta 表达，口径稳健）
            baseline_ids = cleanup_service._target_sessions(db, _RETENTION, utcnow())
            baseline_counts = cleanup_service._count_cascade(db, baseline_ids)

            expired = [
                _make_session(db, title=f"test.purge.expired{i}", status="deleted", updated_days_ago=40)
                for i in (1, 2)
            ]
            survivor = _make_session(db, title="test.purge.survivor", status="deleted", updated_days_ago=3)
            active_old = _make_session(db, title="test.purge.activeold", status="active", updated_days_ago=60)

            llm_before = _count(db, "SELECT COUNT(*) FROM dbo.llm_call_log")
            audit_before = _count(db, "SELECT COUNT(*) FROM dbo.audit_log")

            # 共用目标集断言（同输入同集合，R2 核心）：服务层目标集 = 基线 + 本用例 2 个超期
            ids_now = cleanup_service._target_sessions(db, _RETENTION, utcnow())
            assert set(ids_now) == set(baseline_ids) | set(expired)
            expected = cleanup_service._count_cascade(db, ids_now)

            # dry-run 预览：计数与服务层目标集函数逐一相等
            dry = client.post("/api/v1/sessions/purge", headers=admin_headers, json={"dry_run": True})
            assert dry.status_code == 200
            d = dry.json()["data"]
            assert d["dry_run"] is True and d["retention_days"] == _RETENTION
            assert {
                "sessions": d["sessions"],
                "messages": d["messages"],
                "artifacts": d["artifacts"],
            } == expected
            assert d["sessions"] == len(baseline_ids) + 2
            assert d["messages"] == baseline_counts["messages"] + 6  # 每会话 3 行（含 tool 行）
            assert d["artifacts"] == baseline_counts["artifacts"] + 2
            # dry-run 零物理删除
            for sid in expired:
                assert _session_rows(db, sid) == {"session": 1, "messages": 3, "artifacts": 1}

            # 执行：预告数=实际删除数
            exe = client.post("/api/v1/sessions/purge", headers=admin_headers, json={"dry_run": False})
            assert exe.status_code == 200
            e = exe.json()["data"]
            assert e["dry_run"] is False
            assert (e["sessions"], e["messages"], e["artifacts"]) == (
                d["sessions"], d["messages"], d["artifacts"],
            )

            # 四表核验：超期会话级联物理删除（artifact→message→session）
            for sid in expired:
                assert _session_rows(db, sid) == {"session": 0, "messages": 0, "artifacts": 0}
            # 软删 3 天会话与 active 60 天会话完好（active 永不入目标集）
            assert _session_rows(db, survivor) == {"session": 1, "messages": 3, "artifacts": 1}
            assert _session_rows(db, active_old) == {"session": 1, "messages": 3, "artifacts": 1}
            # llm_call_log / audit_log 红线：计量资产零删除；audit 仅 +2 条 session.purge
            assert _count(db, "SELECT COUNT(*) FROM dbo.llm_call_log") == llm_before
            assert _count(db, "SELECT COUNT(*) FROM dbo.audit_log") == audit_before + 2

            # 审计内容：execute 行 trigger/dry_run/retention/计数/operator 齐全
            latest = _latest_purge_audit(db)
            assert latest["trigger"] == "manual"
            assert latest["dry_run"] is False
            assert latest["retention_days"] == _RETENTION
            assert latest["operator"] == "admin"
            assert (latest["sessions"], latest["messages"], latest["artifacts"]) == (
                e["sessions"], e["messages"], e["artifacts"],
            )
            # 执行成功回写 purge_last_run_at（D5-8②）
            ts = db.execute(
                text("SELECT purge_last_run_at FROM dbo.security_policy WHERE tenant_id = 1")
            ).scalar()
            assert ts is not None and ts > utcnow() - timedelta(minutes=5)
        finally:
            db.close()

    def test_batch_size_one_multi_batch(self, client, admin_headers, monkeypatch):
        """分批执行（D5-7）：batch_size=1 时 2 个超期会话分两批删净。"""
        monkeypatch.setattr(settings, "purge_batch_size", 1)
        db = SessionLocal()
        try:
            expired = [
                _make_session(db, title=f"test.purge.batch{i}", status="deleted", updated_days_ago=40)
                for i in (1, 2)
            ]
            exe = client.post("/api/v1/sessions/purge", headers=admin_headers, json={"dry_run": False})
            assert exe.status_code == 200
            for sid in expired:
                assert _session_rows(db, sid)["session"] == 0
        finally:
            db.close()

    def test_concurrent_purge_40903(self, client, admin_headers):
        """cleanup_lock 持锁冲突 → 40903（D5-8①）。"""
        get_redis().set("cleanup_lock", "1", ex=60)
        try:
            resp = client.post("/api/v1/sessions/purge", headers=admin_headers, json={"dry_run": False})
            assert resp.status_code == 409
            assert resp.json()["code"] == 40903
        finally:
            get_redis().delete("cleanup_lock")

    def test_dry_run_does_not_stamp_last_run(self, client, admin_headers):
        """dry-run 不回写 purge_last_run_at（D5-8②）。"""
        db = SessionLocal()
        try:
            _set_policy_anchor(db, retention_days=_RETENTION, last_run="NULL")
            resp = client.post("/api/v1/sessions/purge", headers=admin_headers, json={"dry_run": True})
            assert resp.status_code == 200
            ts = db.execute(
                text("SELECT purge_last_run_at FROM dbo.security_policy WHERE tenant_id = 1")
            ).scalar()
            assert ts is None
        finally:
            db.close()


class TestIsPurgeDue:
    """is_purge_due 纯函数三分支（D5-9③）。"""

    def test_null_is_due(self):
        assert cleanup_service.is_purge_due(None, utcnow(), 24) is True

    def test_25h_ago_is_due(self):
        now = utcnow()
        assert cleanup_service.is_purge_due(now - timedelta(hours=25), now, 24) is True

    def test_1h_ago_not_due(self):
        now = utcnow()
        assert cleanup_service.is_purge_due(now - timedelta(hours=1), now, 24) is False


class TestStartupPurgeCheck:
    """启动懒自动（A3① 后端半）：触发/不触发/时间源注入。

    执行面最小化：演练用例一律先把 retention 收窄到 365 天（库面不存在超 1 年的
    软删会话，项目库 2026-08 新建），只验证「触发→同管线执行→审计→锚回写」链路。
    """

    def test_due_executes_with_startup_trigger(self):
        db = SessionLocal()
        try:
            _set_policy_anchor(db, retention_days=365, last_run="DATEADD(hour, -25, SYSUTCDATETIME())")
            before = _purge_audit_count(db)
            cleanup_service.startup_purge_check()
            assert _purge_audit_count(db) == before + 1
            latest = _latest_purge_audit(db)
            assert latest["trigger"] == "startup"
            assert latest["dry_run"] is False
            assert latest["operator"] == "system"
            assert latest["retention_days"] == 365
            assert latest["sessions"] == 0  # 365 天截断超出项目库龄，目标集为空
            # 执行成功锚回写（接近当前时刻）
            ts = db.execute(
                text("SELECT purge_last_run_at FROM dbo.security_policy WHERE tenant_id = 1")
            ).scalar()
            assert ts is not None and ts > utcnow() - timedelta(minutes=5)
        finally:
            db.close()

    def test_recent_anchor_skips(self):
        db = SessionLocal()
        try:
            _set_policy_anchor(db, retention_days=365, last_run="DATEADD(hour, -1, SYSUTCDATETIME())")
            before = _purge_audit_count(db)
            cleanup_service.startup_purge_check()
            assert _purge_audit_count(db) == before  # 未触发：无新审计
            ts = db.execute(
                text("SELECT purge_last_run_at FROM dbo.security_policy WHERE tenant_id = 1")
            ).scalar()
            # 锚未被回写（仍在约 1h 前）
            assert ts is not None and ts < utcnow() - timedelta(minutes=30)
        finally:
            db.close()

    def test_time_source_injection(self):
        """时间源可注入（D5-9④）：锚=23h 前（真实 now 未到期），注入 now+2h → 25h 视角到期。"""
        db = SessionLocal()
        try:
            _set_policy_anchor(db, retention_days=365, last_run="DATEADD(hour, -23, SYSUTCDATETIME())")
            before = _purge_audit_count(db)
            cleanup_service.startup_purge_check(now=utcnow() + timedelta(hours=2))
            assert _purge_audit_count(db) == before + 1
        finally:
            db.close()


class TestPurgePermission:
    """无 session:purge 直调 40301（A2②）。"""

    def test_noperm_forbidden(self, client, noperm_headers):
        resp = client.post("/api/v1/sessions/purge", headers=noperm_headers, json={"dry_run": True})
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301
