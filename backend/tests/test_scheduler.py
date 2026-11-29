"""调度器测试（迭代 6 / T03，D6-1~D6-5/D6-14；对应验收 T03-3）。

覆盖：
- sp_getapplock 选主锁 round-trip（真实 pyodbc，测试专用资源名隔离：
  获取→他人得负→显式释放→再获取；dm_tran_locks 断言点 C.2.5）
- 选主状态机三分支机器断言（持锁 resume / 未持锁保持 paused / 失锁 pause+释放+重试）
- reconcile 幂等（内存 JobStore 替身；以 job_task 为真值全量重建）
- 三模式触发器翻译（build_trigger：Interval/Cron 类型与字段）
- misfire 扫描（grace 外补记恰 1 条 missed / grace 内不补记 / 重算后不重复）
- 孤儿 running 行改写（超龄→error '进程中断，运行未完结'；新行不动）
"""
from __future__ import annotations

import asyncio
import json
from contextlib import suppress
from datetime import timedelta

import pytest
from sqlalchemy import text

from app.core.config import settings
from app.core.database import SessionLocal, utcnow
from app.services.scheduler_service import SchedulerService
from app.services.task_service import build_trigger

# 测试专用选主资源名（与生产 'm10agent:scheduler' 隔离，防与在线实例/双实例演练互踩）
TEST_LOCK_NAME = "m10agent:scheduler:pytest"


def scalar(sql: str, **params):
    db = SessionLocal()
    try:
        return db.execute(text(sql), params).scalar()
    finally:
        db.close()


def _insert_task(owner_id: int, *, name: str, schedule_type: str = "daily",
                 schedule_json: dict = None, enabled: bool = True,
                 next_run_at=None) -> int:
    """SQL 直插 job_task 行（调度器单测造数；返回 task_id）。"""
    schedule_json = schedule_json if schedule_json is not None else {"time": "08:00"}
    db = SessionLocal()
    try:
        result = db.execute(
            text(
                "SET NOCOUNT ON; "
                "INSERT INTO dbo.job_task (tenant_id, name, agent_code, app_entry_id, "
                "input_text, schedule_type, schedule_json, enabled, owner_user_id, "
                "next_run_at, created_at, updated_at) "
                "VALUES (1, :name, N'receive-tracking', NULL, N'测试输入', :stype, :sjson, "
                ":enabled, :owner, :nextrun, SYSUTCDATETIME(), SYSUTCDATETIME()); "
                "SELECT SCOPE_IDENTITY();"
            ),
            {
                "name": name,
                "stype": schedule_type,
                "sjson": json.dumps(schedule_json, ensure_ascii=False),
                "enabled": 1 if enabled else 0,
                "owner": owner_id,
                "nextrun": next_run_at,
            },
        )
        task_id = int(result.scalar())
        db.commit()
        return task_id
    finally:
        db.close()


def _delete_task(task_id: int) -> None:
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM dbo.task_run WHERE job_task_id = :tid"), {"tid": task_id})
        db.execute(text("DELETE FROM dbo.job_task WHERE id = :tid"), {"tid": task_id})
        db.commit()
    finally:
        db.close()


@pytest.fixture(scope="module")
def owner_id() -> int:
    """任务归属用户（admin；模块级）。"""
    return int(scalar("SELECT id FROM dbo.sys_user WHERE username = N'admin'"))


# ---------------------------------------------------------------------------
# 1. sp_getapplock 选主锁 round-trip（真实 pyodbc，T01 spike 口径的服务层复证）
# ---------------------------------------------------------------------------

def test_applock_roundtrip_and_dm_tran_locks(monkeypatch):
    """获取→他实例得负（互斥）→显式释放→再获取；持锁期间 dm_tran_locks 可见。"""
    monkeypatch.setattr(settings, "scheduler_leader_lock_name", TEST_LOCK_NAME)
    baseline = int(scalar(
        "SELECT COUNT(*) FROM sys.dm_tran_locks WHERE resource_type = 'APPLICATION'"
    ))
    svc_a = SchedulerService()
    svc_b = SchedulerService()
    try:
        assert svc_a._try_acquire_leader() is True   # ① 获取成功（ret>=0）
        assert svc_b._try_acquire_leader() is False  # ② 互斥：第二连接得负数
        during = int(scalar(
            "SELECT COUNT(*) FROM sys.dm_tran_locks WHERE resource_type = 'APPLICATION'"
        ))
        assert during > baseline                     # ③ C.2.5 断言点：持锁可见
        svc_a._release_lock_conn()                   # ④ 显式释放（sp_releaseapplock+关闭）
        assert svc_b._try_acquire_leader() is True   # ⑤ 他实例立即接管
    finally:
        svc_a._release_lock_conn()
        svc_b._release_lock_conn()
    after = int(scalar(
        "SELECT COUNT(*) FROM sys.dm_tran_locks WHERE resource_type = 'APPLICATION'"
    ))
    assert after == baseline                         # ⑥ 无残留 APPLICATION 锁


# ---------------------------------------------------------------------------
# 2. 选主状态机三分支（替身调度器 + 替身锁方法，机器断言 resume/pause/重试）
# ---------------------------------------------------------------------------

class FakeScheduler:
    """调度器替身：仅记录 resume/pause 调用次数。"""

    def __init__(self) -> None:
        self.resumed = 0
        self.paused = 0

    def resume(self) -> None:
        self.resumed += 1

    def pause(self) -> None:
        self.paused += 1


def _make_loop_service(monkeypatch, acquire_seq, probe_seq):
    """装配状态机测试替身：锁方法与 DB 扫描全部打桩，间隔常量化调快。"""
    svc = SchedulerService()
    svc._scheduler = FakeScheduler()
    monkeypatch.setattr(svc, "_rewrite_orphan_runs", lambda now: 0)
    monkeypatch.setattr(svc, "_scan_missed", lambda now: 0)
    monkeypatch.setattr(svc, "_reconcile", lambda: None)
    acquires = iter(acquire_seq)
    probes = iter(probe_seq)
    calls = {"acquire": 0, "probe": 0}

    def fake_acquire():
        calls["acquire"] += 1
        return next(acquires, False)

    def fake_probe():
        calls["probe"] += 1
        return next(probes, False)

    monkeypatch.setattr(svc, "_try_acquire_leader", fake_acquire)
    monkeypatch.setattr(svc, "_probe_leader", fake_probe)
    monkeypatch.setattr(settings, "scheduler_leader_probe_seconds", 0.01)
    monkeypatch.setattr(settings, "scheduler_leader_retry_seconds", 0.01)
    return svc, calls


async def _run_loop_briefly(svc: SchedulerService, seconds: float = 0.15) -> None:
    task = asyncio.create_task(svc._leader_loop())
    await asyncio.sleep(seconds)
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


def test_leader_loop_acquire_then_lose_then_retry(monkeypatch):
    """分支①+③：获锁 → resume → 探针失败 → pause + 释放 → 回获取循环重试。"""
    svc, calls = _make_loop_service(monkeypatch, [True], [True, False])
    asyncio.run(_run_loop_briefly(svc))
    assert svc._scheduler.resumed == 1          # 获锁后 resume（成为 leader）
    assert svc._scheduler.paused == 1           # 失锁后 pause（退出 leader）
    assert calls["acquire"] >= 2                # 失锁后回到获取循环重试
    assert calls["probe"] == 2                  # 探针两次：正常 → 失败判定失锁


def test_leader_loop_never_acquire_stays_paused(monkeypatch):
    """分支②：他实例持锁 → 始终不 resume，按重试间隔持续尝试获取。"""
    svc, calls = _make_loop_service(monkeypatch, [], [])
    asyncio.run(_run_loop_briefly(svc))
    assert svc._scheduler.resumed == 0          # 未持锁：保持 paused 不触发
    assert svc._scheduler.paused == 0
    assert calls["acquire"] >= 2                # 重试循环在转（0.01s 间隔）


def test_leader_loop_probe_failure_recovers_leadership(monkeypatch):
    """分支③延伸：失锁 pause 后再次获锁可重新 resume（接管回路可逆）。"""
    svc, _calls = _make_loop_service(monkeypatch, [True, True], [False, False])
    asyncio.run(_run_loop_briefly(svc, seconds=0.25))
    assert svc._scheduler.resumed == 2          # 第二次获锁再次成为 leader
    assert svc._scheduler.paused == 2           # 两次失锁均 pause


# ---------------------------------------------------------------------------
# 3. reconcile 幂等 + 触发器翻译（内存 JobStore 替身；不触 apscheduler_jobs 表）
# ---------------------------------------------------------------------------

def test_reconcile_rebuilds_jobs_idempotently(owner_id):
    """reconcile：以 job_task(enabled=1) 为真值全量重建，重跑幂等；next_run_at 回写。"""
    task_a = _insert_task(owner_id, name="测试reconcile甲",
                          schedule_type="daily", schedule_json={"time": "08:00"})
    task_b = _insert_task(owner_id, name="测试reconcile乙",
                          schedule_type="interval_hours", schedule_json={"hours": 4})
    task_off = _insert_task(owner_id, name="测试reconcile丙", enabled=False)

    async def main() -> None:
        from apscheduler.schedulers.asyncio import AsyncIOScheduler

        sched = AsyncIOScheduler()              # 默认 MemoryJobStore（测试替身）
        sched.start(paused=True)
        svc = SchedulerService()
        svc._scheduler = sched
        try:
            await asyncio.to_thread(svc._reconcile)
            job_ids = {job.id for job in sched.get_jobs()}
            assert f"task:{task_a}" in job_ids and f"task:{task_b}" in job_ids
            assert f"task:{task_off}" not in job_ids     # 停用任务不注册
            await asyncio.to_thread(svc._reconcile)      # 重跑幂等
            assert len([j for j in sched.get_jobs() if j.id.startswith("task:")]) >= 2
            job_ids2 = {job.id for job in sched.get_jobs()}
            assert job_ids2 == job_ids
        finally:
            sched.shutdown(wait=False)

    try:
        asyncio.run(main())
        # next_run_at 回写（compute_next_run 口径，UTC 落库）
        assert scalar("SELECT next_run_at FROM dbo.job_task WHERE id = :tid",
                      tid=task_a) is not None
        assert scalar("SELECT next_run_at FROM dbo.job_task WHERE id = :tid",
                      tid=task_b) is not None
    finally:
        _delete_task(task_a)
        _delete_task(task_b)
        _delete_task(task_off)


def test_build_trigger_three_modes():
    """三模式触发器翻译（D6-14）：类型与字段机器断言。"""
    from apscheduler.triggers.cron import CronTrigger
    from apscheduler.triggers.interval import IntervalTrigger

    trig = build_trigger("interval_hours", {"hours": 4})
    assert isinstance(trig, IntervalTrigger)
    assert trig.interval == timedelta(hours=4)

    trig = build_trigger("daily", {"time": "08:00"})
    assert isinstance(trig, CronTrigger)
    assert "hour='8'" in str(trig) and "minute='0'" in str(trig)
    assert "day_of_week" not in str(trig)

    trig = build_trigger("weekly", {"time": "08:00", "weekday": 1})
    assert isinstance(trig, CronTrigger)
    assert "day_of_week='mon'" in str(trig)     # weekday 1=周一（ISO 口径）

    trig = build_trigger("weekly", {"time": "23:59", "weekday": 7})
    assert "day_of_week='sun'" in str(trig) and "hour='23'" in str(trig)


# ---------------------------------------------------------------------------
# 4. misfire 扫描（P1/D6-4）
# ---------------------------------------------------------------------------

def test_scan_missed_records_exactly_one_row(owner_id):
    """grace(300s) 外错过 → 补记恰 1 条 missed（started_at=被错过的调度点）；
    reconcile 重算 next_run_at 后二次扫描不重复补记（coalesce 语义）。"""
    missed_point = utcnow() - timedelta(seconds=settings.scheduler_misfire_grace_seconds + 100)
    task_id = _insert_task(owner_id, name="测试missed", next_run_at=missed_point)
    try:
        svc = SchedulerService()
        assert svc._scan_missed(utcnow()) == 1
        row = scalar(
            "SELECT TOP 1 status FROM dbo.task_run WHERE job_task_id = :tid "
            "ORDER BY id DESC", tid=task_id)
        assert row == "missed"
        started = scalar(
            "SELECT TOP 1 started_at FROM dbo.task_run WHERE job_task_id = :tid "
            "ORDER BY id DESC", tid=task_id)
        assert abs((started - missed_point).total_seconds()) < 1   # 锚=被错过的调度点
        assert scalar(
            "SELECT TOP 1 [trigger] FROM dbo.task_run WHERE job_task_id = :tid "
            "ORDER BY id DESC", tid=task_id) == "schedule"
        assert scalar(
            "SELECT TOP 1 session_id FROM dbo.task_run WHERE job_task_id = :tid "
            "ORDER BY id DESC", tid=task_id) is None               # missed 行无会话
        # 模拟 reconcile 重算后：next_run_at 置未来 → 二次扫描 0（不重复补记）
        db = SessionLocal()
        try:
            db.execute(
                text("UPDATE dbo.job_task SET next_run_at = DATEADD(day, 1, SYSUTCDATETIME()) "
                     "WHERE id = :tid"), {"tid": task_id})
            db.commit()
        finally:
            db.close()
        assert svc._scan_missed(utcnow()) == 0
        assert int(scalar(
            "SELECT COUNT(*) FROM dbo.task_run WHERE job_task_id = :tid AND status = 'missed'",
            tid=task_id)) == 1
    finally:
        _delete_task(task_id)


def test_scan_missed_within_grace_not_recorded(owner_id):
    """grace 内（300s）的过期 next_run_at 不补记（实例抖动由 misfire_grace 补跑）。"""
    within_grace = utcnow() - timedelta(seconds=settings.scheduler_misfire_grace_seconds - 60)
    task_id = _insert_task(owner_id, name="测试grace内", next_run_at=within_grace)
    try:
        svc = SchedulerService()
        assert svc._scan_missed(utcnow()) == 0
        assert int(scalar(
            "SELECT COUNT(*) FROM dbo.task_run WHERE job_task_id = :tid", tid=task_id)) == 0
    finally:
        _delete_task(task_id)


# ---------------------------------------------------------------------------
# 5. 孤儿 running 行改写（D6-7④）
# ---------------------------------------------------------------------------

def test_rewrite_orphan_runs(owner_id):
    """超龄(600s) running 行 → error '进程中断，运行未完结'；新 running 行不动。"""
    task_id = _insert_task(owner_id, name="测试孤儿行")
    db = SessionLocal()
    try:
        db.execute(
            text(
                "INSERT INTO dbo.task_run (tenant_id, job_task_id, status, [trigger], started_at) "
                "VALUES (1, :tid, N'running', N'schedule', DATEADD(second, -700, SYSUTCDATETIME())); "
                "INSERT INTO dbo.task_run (tenant_id, job_task_id, status, [trigger], started_at) "
                "VALUES (1, :tid, N'running', N'manual', DATEADD(second, -10, SYSUTCDATETIME()));"
            ),
            {"tid": task_id},
        )
        db.commit()
    finally:
        db.close()
    try:
        svc = SchedulerService()
        assert svc._rewrite_orphan_runs(utcnow()) == 1
        rows_status = scalar(
            "SELECT COUNT(*) FROM dbo.task_run WHERE job_task_id = :tid "
            "AND status = 'error' AND error_summary = N'进程中断，运行未完结'",
            tid=task_id)
        assert int(rows_status) == 1
        assert int(scalar(
            "SELECT COUNT(*) FROM dbo.task_run WHERE job_task_id = :tid AND status = 'running'",
            tid=task_id)) == 1                                      # 新行保持 running
    finally:
        _delete_task(task_id)
