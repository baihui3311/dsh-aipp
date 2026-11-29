"""应用内调度器服务（迭代 6 / T01 骨架 + T03 全量实现）。

职责（D6-1~D6-5/D6-14，共享约定 39~41）：
- AsyncIOScheduler 生命周期：lifespan startup `start(paused=True)`、shutdown
  `shutdown(wait=False)`——**恒以 paused 态启动**，触发只发生在持锁实例（选主 resume）
- SQLAlchemyJobStore 指向应用库（apscheduler_jobs 表由 006 DDL §5.5 预建，JobStore
  checkfirst 命中既有表；业务代码禁止直接读写该表，共享约定 41）
- sp_getapplock 选主状态机（D6-3，ARR 四进一）：获取 → 保活 → 失锁接管三分支
- 启动 reconcile（job_task=业务真值全量重建调度，D6-2）/ missed 扫描（P1，D6-4）/
  孤儿 running 行改写（D6-7④）/ 全局串行锁（D6-5）/ next_run_at 回写（D6-14）

T03 实现口径补记（对骨架注释的两处落实偏差，均书面记录）：
1. next_run_at 回写不取 job.next_run_time 而统一走 task_service.compute_next_run
   纯函数重算——APScheduler 3.x 在 paused 态不处理待触发队列，job.next_run_time
   恒为 None（D6-14「取 job.next_run_time」在 paused 选主架构下不可得）；
   compute_next_run 与本模块触发器翻译（build_trigger）同源同语义，回写值与
   触发器实际下一次触发一致（触发器 start_date=now、Cron 本地时区口径相同）。
2. missed 扫描补记行的 started_at 取任务原 next_run_at（被错过的调度点，UTC），
   语义=「本应在此时触发而错过」，历史页灰字「实例停机错过（不补跑）」以此呈现。

────────────────────────────────────────────────────────────────────────
T01 spike 结论（证据 logs/t06_spike_scheduler.log，scripts/spike_scheduler_t01.py
25/25 通过；SQL Server 2016 RTM 实测）：

1. apscheduler==3.10.4 在 venv Python 3.12.10 导入零告警、AsyncIOScheduler
   start(paused=True) → resume/pause → shutdown(wait=False) 生命周期干净
   （版本定稿 3.10.4 无需升 3.11.x，附录 D-2 闭环）。
2. sp_getapplock 选主前提三项实证：
   a. 专用锁连接 LockTimeout=0 非阻塞获取 ret>=0；第二连接同资源获取得负数
      （互斥实证，双实例「仅一份触发」的根本依据）；
   b. sys.dm_tran_locks WHERE resource_type='APPLICATION' 可查持锁 spid 与
      GRANT 状态（A3③ 断言点，schedule_drill 固化 C.2.5）；
   c. 持锁连接**物理关闭**后锁立即自动释放，第三连接（真实新会话，
      login_time 更晚）立即接管成功（Session 锁口径，杀主接管的依据）。
3. ※ R1 重大发现——pyodbc 驱动级连接池陷阱（本模块锁管理的直接设计依据）：
   pyodbc 默认 pooling=True，连接 .close() 仅把物理会话还池而不关闭，Session 级
   APPLICATION 锁残留在空闲池化会话上**不随 close() 释放**（spike 子进程实证
   left=1），池复用也不可靠释放（left2=1，sp_reset_connection 不清理 Session 锁）；
   复用同一物理会话时 sp_getapplock 同会话可重入返回成功（假接管）。
   pooling 是进程级 ODBC 环境属性（首条 connect 时定型）。处置（双保险）：
   ① 本模块导入时即 `pyodbc.pooling = False`——须早于进程内任何 pyodbc 连接
      （main.py 在 lifespan 早期导入本模块；SQLAlchemy 自管连接池不依赖 pyodbc
      池，全局关闭对既有请求路径零影响；spike 实证 pooling=False 时 close()
      锁立即释放）；
   ② 失锁/关停路径**显式 EXEC sp_releaseapplock** 后再关闭连接——即便 ① 因
      导入顺序未生效，优雅释放仍确定；杀进程场景由 TCP 断连兜底自动释放
      （不受连接池影响，D6-3④ 成立）。
4. SQLAlchemyJobStore 与 006 §5.5 预建表逐列对齐实证：id NVARCHAR(191) PK /
   next_run_time FLOAT(53) / job_state VARBINARY(MAX)（pickle，spike 实测行
   1065B）；add daily job → 调度器关闭重建 → job 仍在且 next_run_time 一致
   （「重启不丢」JobStore 持久化半实证；另半=reconcile 以 job_task 重建，D6-2）。
────────────────────────────────────────────────────────────────────────
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta
from typing import Optional, Set

import pyodbc
from sqlalchemy import update

from app.core.config import settings
from app.core.database import SessionLocal, engine, utcnow
from app.models.task import JobTask, TaskRun

# R1 处置①：进程级关闭 pyodbc 驱动级连接池（须在进程内任何 pyodbc 连接创建前；
# 见模块 docstring spike 结论 3。SQLAlchemy 自管池不受影响）
pyodbc.pooling = False

logger = logging.getLogger(__name__)

# sp_getapplock 调用模板（D6-3②：Exclusive / Session / LockTimeout=0 非阻塞）
_GETAPPLOCK_SQL = (
    "DECLARE @r INT; "
    "EXEC @r = sp_getapplock @Resource = ?, @LockMode = 'Exclusive', "
    "@LockOwner = 'Session', @LockTimeout = 0; "
    "SELECT @r;"
)
_RELEASEAPPLOCK_SQL = (
    "DECLARE @r INT; "
    "EXEC @r = sp_releaseapplock @Resource = ?, @LockOwner = 'Session'; "
    "SELECT @r;"
)


def job_id_of(task_id: int) -> str:
    """调度器 job id 规约（task:{id}；args=[task_id]，job func=run_scheduled_job）。"""
    return f"task:{task_id}"


class SchedulerService:
    """应用内调度器（AsyncIOScheduler + SQLAlchemyJobStore + sp_getapplock 选主）。

    状态机三分支（D6-3③，_leader_loop 循环体）：
      ① 获取：paused 态启动 → _try_acquire_leader 成功 → 先行孤儿 running 行改写 +
         missed 扫描（P1，锚点=获取锁而非进程启动，双实例不重复补记）→ reconcile
         → scheduler.resume()（成为 leader，触发只发生在持锁实例）；
      ② 保活：每 settings.scheduler_leader_probe_seconds(10s) 锁连接 SELECT 1
         探针，异常即失锁；
      ③ 失锁接管：scheduler.pause() + 显式 release + 释放锁连接 + 回获取循环
         （每 settings.scheduler_leader_retry_seconds(15s) 重试）；杀主实例连接
         随进程死亡，他实例 ≤25s 内接管（探针 10s + 重试 15s 上界，spike 实证
         释放后接管时延≈0）。

    任务执行并发控制（2.1.73 起）：全局 _exec_lock 已由 task_executor._task_slots
    （asyncio.Semaphore(effect_task_concurrency)）替代——默认 1 与全局串行等价，
    调大允许多任务并行；本模块不再持有执行锁。

    _running（D6-7② 双闸之一）：手动「立即运行」与调度触发共享的进程内 running
    集合（key=task_id）；ARR 正式上线改 Redis SET NX——书面限制（附录 D-4）。
    """

    def __init__(self) -> None:
        # AsyncIOScheduler 实例在 scheduler_main 内创建（须绑定运行中的事件循环；
        # 构造本身不接触循环）；测试可注入替身/内存 JobStore 实例
        self._scheduler = None
        # 专用锁连接（D6-3①：持锁期间独占、不复用、不进 SQLAlchemy 池；
        # pyodbc 层 pooling 已于模块导入时关闭）
        self._lock_conn: Optional[pyodbc.Connection] = None
        # 进程内 running 集合（D6-7②，key=task_id；与 task_executor 共用）
        self._running: Set[int] = set()
        # 选主状态（D7-12①：kb 管道拾取闸唯一真值源；_on_become_leader 置 True、
        # _on_lose_leader 置 False，两处钩子内一行赋值，零新状态机）
        self._is_leader: bool = False

    # ------------------------------------------------------------------
    # running 集合（D6-7② 双闸之一；task_service/task_executor 消费）
    # ------------------------------------------------------------------

    @property
    def running_ids(self) -> Set[int]:
        """进程内执行中任务 id 集合（只读视图；40903 防重判定用）。"""
        return self._running

    @property
    def is_leader(self) -> bool:
        """选主状态只读属性（D7-12①：kb 管道拾取循环唯一拾取闸）。"""
        return self._is_leader

    def mark_running(self, task_id: int) -> None:
        """登记任务进入执行（begin_manual_run / 调度触发入口）。"""
        self._running.add(int(task_id))

    def unmark_running(self, task_id: int) -> None:
        """执行终态解除登记（success/error/timeout 全分支）。"""
        self._running.discard(int(task_id))

    # ------------------------------------------------------------------
    # 选主锁管理（T01 可测实现——pyodbc 层，spike 实证口径）
    # ------------------------------------------------------------------

    def _try_acquire_leader(self) -> bool:
        """尝试获取选主锁（非阻塞）。成功=True（本实例=leader），被他人持有/异常=False。

        每次调用新建专用锁连接（autocommit、独占不进池）；获取失败立即释放连接。
        ret>=0=持锁（spike 实证 ret=0）；ret<0=他实例持有（spike 实证 ret=-1）。
        任何异常仅落日志返回 False（共享约定 39：调度器异常永不阻断应用）。
        SQLite（本机单进程）：恒为主，不建锁连接（applock 为 SQL Server 专有）。
        """
        if settings.is_sqlite:
            if self._lock_conn is None:
                logger.info("SQLite 模式：单进程恒为主（跳过 sp_getapplock 选主）")
            self._lock_conn = None
            return True
        self._release_lock_conn()
        try:
            conn = pyodbc.connect(settings.pyodbc_connect_str, autocommit=True, timeout=15)
            cursor = conn.cursor()
            cursor.execute(_GETAPPLOCK_SQL, settings.scheduler_leader_lock_name)
            ret = int(cursor.fetchone()[0])
            while cursor.nextset():
                pass
        except pyodbc.Error:
            logger.exception("选主锁获取异常（按未持锁处理，下轮重试）")
            return False
        if ret >= 0:
            self._lock_conn = conn
            logger.info("选主锁获取成功（resource=%s，ret=%d），本实例成为 leader",
                        settings.scheduler_leader_lock_name, ret)
            return True
        logger.info("选主锁被他实例持有（ret=%d），保持 paused 待下轮重试", ret)
        try:
            conn.close()
        except pyodbc.Error:
            pass
        return False

    def _probe_leader(self) -> bool:
        """持锁保活探针（D6-3③）：锁连接 SELECT 1，正常=True；异常/无连接=False=失锁。"""
        if settings.is_sqlite:
            return True  # 恒为主：无锁连接可断
        if self._lock_conn is None:
            return False
        try:
            cursor = self._lock_conn.cursor()
            cursor.execute("SELECT 1")
            cursor.fetchone()
            return True
        except pyodbc.Error:
            logger.exception("选主锁保活探针失败（判定失锁，进入失锁接管分支）")
            return False

    def _release_lock_conn(self) -> None:
        """释放选主锁与锁连接（R1 处置②：显式 sp_releaseapplock 双保险后物理关闭）。"""
        conn, self._lock_conn = self._lock_conn, None
        if conn is None:
            return
        try:
            cursor = conn.cursor()
            cursor.execute(_RELEASEAPPLOCK_SQL, settings.scheduler_leader_lock_name)
            while cursor.nextset():
                pass
        except pyodbc.Error:
            # 连接已断时释放必然失败——Session 锁随物理连接死亡自动释放（spike 实证），
            # 仅落日志不影响状态机推进
            logger.exception("显式 sp_releaseapplock 失败（连接或已断，锁随连接关闭自动释放）")
        try:
            conn.close()
        except pyodbc.Error:
            pass

    # ------------------------------------------------------------------
    # 调度器主循环与选主状态机（D6-1/D6-3；lifespan fire-and-forget 挂载）
    # ------------------------------------------------------------------

    async def scheduler_main(self) -> None:
        """调度器主循环（lifespan fire-and-forget 挂载，共享约定 39）。

        序列：AsyncIOScheduler(start(paused=True)，jobstores={'default':
        SQLAlchemyJobStore(engine=engine)}，timezone=进程本地) → 选主循环
        （获取/保活/失锁接管三分支，间隔走 config 常量）→ 取消时
        shutdown(wait=False) + 释放锁连接。
        任何异常仅 logger.exception，应用启动与请求服务永不被阻断。
        """
        try:
            from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
            from apscheduler.schedulers.asyncio import AsyncIOScheduler

            self._scheduler = AsyncIOScheduler(
                jobstores={"default": SQLAlchemyJobStore(engine=engine)},
                jobdefaults={
                    "misfire_grace_time": settings.scheduler_misfire_grace_seconds,
                    "coalesce": True,
                    "max_instances": 1,
                },
                # timezone 缺省=进程本地（D6-14：HH:mm=服务器本地时间，书面记录）
            )
            self._scheduler.start(paused=True)
            logger.info("应用内调度器已启动（paused，等待选主；触发只发生在持锁实例）")
            await self._leader_loop()
        except asyncio.CancelledError:
            # lifespan shutdown 取消：走 finally 优雅停止（shutdown wait=False）
            raise
        except Exception:  # noqa: BLE001 —— 共享约定 39：调度器异常永不阻断应用
            logger.exception("调度器主循环异常退出（应用服务不受影响）")
        finally:
            if self._scheduler is not None:
                try:
                    self._scheduler.shutdown(wait=False)
                except Exception:  # noqa: BLE001
                    logger.exception("调度器 shutdown 异常（进程退出路径，仅落日志）")
                self._scheduler = None
            self._release_lock_conn()

    async def _leader_loop(self) -> None:
        """选主状态机循环：获取→resume→保活探针→失锁 pause→释放→重试（D6-3③）。

        pyodbc 锁操作与同步 DB 扫描均经 asyncio.to_thread 放线程池，
        不阻塞主事件循环（在线 SSE 零影响，R2 缓释）。
        """
        while True:
            try:
                acquired = await asyncio.to_thread(self._try_acquire_leader)
            except Exception:  # noqa: BLE001
                # 瞬态 DB 异常（锁探测/服务重启窗口）不得永久杀死选主循环——
                # S3 演练实证：外层「主循环异常退出」会让该实例永远退出选主（接管静默失效）
                logger.exception("选主锁获取异常（%ss 后重试，选主循环保持存活）",
                                 settings.scheduler_leader_retry_seconds)
                await asyncio.sleep(settings.scheduler_leader_retry_seconds)
                continue
            if acquired:
                await self._on_become_leader()
                while True:
                    await asyncio.sleep(settings.scheduler_leader_probe_seconds)
                    try:
                        alive = await asyncio.to_thread(self._probe_leader)
                    except Exception:  # noqa: BLE001
                        # 探针异常按失锁处理（安全方向）：pause+释放+回获取循环自愈
                        logger.exception("leader 保活探针异常（按失锁处理，释放后回获取循环）")
                        alive = False
                    if not alive:
                        break
                self._on_lose_leader()
            else:
                await asyncio.sleep(settings.scheduler_leader_retry_seconds)

    async def _on_become_leader(self) -> None:
        """成为 leader 的入场序列（启动与接管两路径同锚点，D6-4/D6-7④）：

        孤儿 running 行改写 → missed 扫描（P1）→ reconcile 全量重建 → resume。
        各步独立 try——单步失败不阻断后续与 resume（共享约定 39）。
        """
        def work() -> None:
            now = utcnow()
            try:
                orphans = self._rewrite_orphan_runs(now)
                if orphans:
                    logger.warning("孤儿 running 行改写 %d 条（进程中断，运行未完结）", orphans)
            except Exception:  # noqa: BLE001
                logger.exception("孤儿 running 行改写失败（下轮接管再试）")
            try:
                missed = self._scan_missed(now)
                if missed:
                    logger.info("missed 补记 %d 条（实例停机错过，不补跑）", missed)
            except Exception:  # noqa: BLE001
                logger.exception("missed 扫描失败（下轮接管再试）")
            try:
                self._reconcile()
            except Exception:  # noqa: BLE001
                logger.exception("启动 reconcile 失败（JobStore 持久化兜底，下轮再试）")

        await asyncio.to_thread(work)
        self._is_leader = True  # D7-12①：管道拾取闸开（is_leader 一行赋值）
        if self._scheduler is not None:
            self._scheduler.resume()
            logger.info("本实例已成为调度 leader（resume；触发仅发生于此实例）")

    def _on_lose_leader(self) -> None:
        """失锁接管分支：pause（本实例不再触发）+ 显式释放锁连接，回获取循环。"""
        logger.warning("选主锁丢失，本实例退出 leader（pause + 释放锁连接，待重试）")
        self._is_leader = False  # D7-12①：管道拾取闸关（is_leader 一行赋值）
        if self._scheduler is not None:
            try:
                self._scheduler.pause()
            except Exception:  # noqa: BLE001
                logger.exception("调度器 pause 异常（失锁接管路径，仅落日志）")
        self._release_lock_conn()

    # ------------------------------------------------------------------
    # reconcile / missed 扫描 / 孤儿 running 改写（同步 DB，经 to_thread 调用）
    # ------------------------------------------------------------------

    def _reconcile(self) -> None:
        """启动 reconcile（D6-2）：读 job_task(enabled=1) 全量重建调度
        （先 remove_all 后逐条 add，幂等）；next_run_at 由回写口径同步。"""
        if self._scheduler is None:
            return
        db = SessionLocal()
        try:
            tasks = (
                db.query(JobTask)
                .filter(JobTask.tenant_id == 1, JobTask.enabled == True)  # noqa: E712  MSSQL BIT
                .all()
            )
            self._scheduler.remove_all_jobs()
            for task in tasks:
                self._add_job(task)
                self._writeback_next_run(db, task)
            db.commit()
            # T07（D10-24）：remove_all_jobs 连带清掉命令超时扫描 job，同点补挂（幂等）
            self._add_command_expire_scan_job()
            logger.info("reconcile 完成：以 job_task 为真值重建调度 %d 条", len(tasks))
        finally:
            db.close()

    def _scan_missed(self, now: datetime) -> int:
        """missed 扫描（P1/D6-4）：enabled=1 AND next_run_at < now-grace 的任务，
        每任务补记恰 1 条 task_run(status='missed', trigger='schedule')；锚点=
        leader 获取锁（启动与接管两路径），返回补记行数。

        补记行的 started_at=任务原 next_run_at（被错过的调度点）；不回放执行、
        不产生会话；扫描后由 reconcile 重算 next_run_at 回写（二次获锁不重复补记，
        coalesce 语义=多次错过合并一条）。
        """
        cutoff = now - timedelta(seconds=settings.scheduler_misfire_grace_seconds)
        db = SessionLocal()
        try:
            rows = (
                db.query(JobTask)
                .filter(
                    JobTask.tenant_id == 1,
                    JobTask.enabled == True,  # noqa: E712  MSSQL BIT
                    JobTask.next_run_at.isnot(None),
                    JobTask.next_run_at < cutoff,
                )
                .all()
            )
            for task in rows:
                db.add(TaskRun(
                    tenant_id=task.tenant_id,
                    job_task_id=task.id,
                    session_id=None,          # missed 行无会话（不补跑）
                    status="missed",
                    trigger="schedule",
                    started_at=task.next_run_at,  # 被错过的调度点（UTC）
                ))
            db.commit()
            return len(rows)
        finally:
            db.close()

    def _rewrite_orphan_runs(self, now: datetime) -> int:
        """孤儿 running 行改写（D6-7④）：status='running' AND started_at <
        now-task_run_orphan_seconds(600s) → status='error'、error_summary=
        '进程中断，运行未完结'，返回改写行数（双实例演练与 kill 接管后历史页语义诚实）。"""
        cutoff = now - timedelta(seconds=settings.task_run_orphan_seconds)
        db = SessionLocal()
        try:
            result = db.execute(
                update(TaskRun)
                .where(
                    TaskRun.tenant_id == 1,
                    TaskRun.status == "running",
                    TaskRun.started_at < cutoff,
                )
                .values(
                    status="error",
                    error_summary="进程中断，运行未完结",
                    finished_at=now,
                )
            )
            db.commit()
            return int(result.rowcount or 0)
        finally:
            db.close()

    # ------------------------------------------------------------------
    # job 同步与 next_run_at 回写（共享约定 41：先写库后同步调度器）
    # ------------------------------------------------------------------

    def _add_command_expire_scan_job(self) -> None:
        """命令超时扫描挂载点（迭代 10 / T07，D10-24）：每 60s 扫 write_command
        draft/confirmed 且 expire_at<now → cancelled + 审计 command.expire。

        job func=command_service.run_expire_scan（模块级可导入，JobStore pickle
        前提）；paused 态注册零触发，选主 resume 后仅 leader 实例触发（双实例
        不重复扫描——扫描本身亦幂等，CAS 逐行防并发误伤）。
        """
        from apscheduler.triggers.interval import IntervalTrigger

        from app.services import command_service

        if self._scheduler is None:
            return
        self._scheduler.add_job(
            command_service.run_expire_scan,
            trigger=IntervalTrigger(seconds=command_service.EXPIRE_SCAN_INTERVAL_SECONDS),
            id=command_service.EXPIRE_SCAN_JOB_ID,
            name="command.expire_scan",
            replace_existing=True,
            misfire_grace_time=settings.scheduler_misfire_grace_seconds,
            coalesce=True,
            max_instances=1,
        )

    def _add_job(self, task: JobTask) -> None:
        """按三模式翻译注册/替换 job（D6-14；misfire grace + coalesce + max_instances=1）。

        job func=task_executor.run_scheduled_job（模块级可导入，JobStore pickle
        序列化前提，D6-2）；局部导入规避与 task_executor 的循环依赖。
        """
        from app.services.task_executor import run_scheduled_job
        from app.services.task_service import build_trigger

        trigger = build_trigger(task.schedule_type, json.loads(task.schedule_json))
        self._scheduler.add_job(
            run_scheduled_job,
            trigger=trigger,
            id=job_id_of(int(task.id)),
            args=[int(task.id)],
            name=str(task.name),
            replace_existing=True,
            misfire_grace_time=settings.scheduler_misfire_grace_seconds,
            coalesce=True,
            max_instances=1,
        )

    def _remove_job_if_exists(self, task_id: int) -> None:
        """从调度器移除任务（存在才删，幂等）。"""
        if self._scheduler is None:
            return
        try:
            self._scheduler.remove_job(job_id_of(task_id))
        except Exception:  # noqa: BLE001 —— JobLookupError=本就不存在，按幂等成功处理
            pass

    def _writeback_next_run(self, db, task: JobTask) -> None:
        """next_run_at 回写（D6-14）：以 compute_next_run 纯函数重算（UTC 落库）。

        不取 job.next_run_time 的缘由见模块 docstring 补记 1（paused 态恒 None）；
        回写时机两处：add/reschedule 后（sync_task/reconcile）、每次触发后
        （task_executor 终态 finalize）。
        """
        from app.services.task_service import compute_next_run

        if task.enabled:
            task.next_run_at = compute_next_run(
                task.schedule_type, json.loads(task.schedule_json), utcnow()
            )
        else:
            task.next_run_at = None
        task.updated_at = utcnow()

    def sync_task(self, task_id: int) -> None:
        """先写库后同步调度器（共享约定 41 唯一入口）：upsert/remove job + 回写 next_run_at。

        调度器未挂载（如测试进程经 M10_SCHEDULER_DISABLED 关闭）时仅做回写；
        任何异常仅落日志不抛出——调度同步失败不得让业务 CRUD 请求失败
        （共享约定 39；JobStore 持久化 + 下次 reconcile 兜底）。
        """
        db = SessionLocal()
        try:
            task = db.get(JobTask, int(task_id))
            if task is None:
                return
            if self._scheduler is not None:
                if task.enabled:
                    self._add_job(task)
                else:
                    self._remove_job_if_exists(int(task.id))
            self._writeback_next_run(db, task)
            db.commit()
        except Exception:  # noqa: BLE001
            logger.exception("同步调度器失败（task_id=%s；下次 reconcile 兜底）", task_id)
        finally:
            db.close()

    def upsert_job(self, task: JobTask) -> None:
        """注册/替换调度 job（调度器未挂载时幂等空转；回写走 sync_task）。"""
        if self._scheduler is None:
            return
        try:
            self._add_job(task)
        except Exception:  # noqa: BLE001
            logger.exception("注册调度 job 失败（task_id=%s）", getattr(task, "id", None))

    def remove_job(self, task_id: int) -> None:
        """从调度器移除任务（删除/停用/owner 联动停用时调用，幂等）。"""
        self._remove_job_if_exists(int(task_id))

    def next_run_writeback(self, task_id: int) -> None:
        """next_run_at 回写（独立会话版；每次触发后由 task_executor 终态调用）。"""
        db = SessionLocal()
        try:
            task = db.get(JobTask, int(task_id))
            if task is None:
                return
            self._writeback_next_run(db, task)
            db.commit()
        except Exception:  # noqa: BLE001
            logger.exception("next_run_at 回写失败（task_id=%s）", task_id)
        finally:
            db.close()


# 模块级单例（main.py lifespan 挂载 scheduler_main；锁管理方法 T01 即可单测）
scheduler_service = SchedulerService()
