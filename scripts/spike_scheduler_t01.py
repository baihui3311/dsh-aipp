#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""M10 Agent 迭代 6 / T01 spike：APScheduler + SQLAlchemyJobStore + sp_getapplock 选主实证。

对应《任务分解-迭代6》T01 spike 四项 + 用户指令「硬性执行顺序」第 1 天 a)/b)/c)：
  ① apscheduler 3.10.4 在 venv Python 3.12.10 安装与导入兼容
     （不兼容则升 3.11.x 并回填 requirements 与任务分解附录 D-2）
  ② AsyncIOScheduler 最小集成：start(paused=True) → resume/pause → shutdown(wait=False)
     生命周期干净（D6-1；paused 启动=「触发只发生在持锁实例」前提，D6-3）
  ③ sp_getapplock 行为实测（R1 核心，SQL Server 2016 RTM）：
     a. 专用锁连接（engine.raw_connection() 取 DBAPI 连接、autocommit、独占不进池）
        LockTimeout=0 非阻塞获取 ret>=0；
     b. 第二连接同资源获取得负数（互斥实证）；
     c. 持锁连接关闭后锁自动释放（Session 锁口径），第三连接可立即获取；
     d. sys.dm_tran_locks resource_type='APPLICATION' 可查（A3③ 断言点实证）；
  ④ SQLAlchemyJobStore 指向应用库：先用 006 DDL §5.5 原文预建 apscheduler_jobs，
     JobStore 直接命中既有表（checkfirst 语义）→ add daily job → 调度器关闭重建 →
     job 仍在且 next_run_time 正确（「重启不丢」JobStore 持久化半实证，D6-2）；
     表结构与 APScheduler 3.10.4 内建 Table 定义逐列核对（NVARCHAR(191)/FLOAT(53)/VARBINARY(MAX)）；
  ⑤ backend/wheels/ 离线包清单核查（apscheduler + pytz/six/tzlocal/tzdata 传递依赖）。

用法：python scripts/spike_scheduler_t01.py（在 m10agent-venv 中运行）
输出：控制台逐条 PASS/FAIL + 退出码（全过=0）；建议 tee 落 logs/ 留档：
  python scripts/spike_scheduler_t01.py 2>&1 | tee logs/t06_spike_scheduler.log
"""
from __future__ import annotations

import asyncio
import importlib.metadata as md
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pyodbc

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
WHEELS_DIR = REPO_ROOT / "backend" / "wheels"

# 本 spike 验证的目标版本（与 requirements.txt 固定值一致，附录 D-2）
TARGET_APSCHEDULER_VERSION = "3.10.4"
# sp_getapplock 资源名（与 config.scheduler_leader_lock_name 定稿值一致，共享约定 40）
LOCK_RESOURCE = "m10agent:scheduler"
# JobStore 测试 job id 前缀（spike 结束后清理，绝不留痕污染 006 预建表）
SPIKE_JOB_ID = "spike_t01_daily_probe"

_results: list = []


def check(label: str, ok: bool, detail: str = "") -> None:
    """记录并打印一条断言结果。"""
    _results.append(bool(ok))
    suffix = f"（{detail}）" if detail else ""
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}{suffix}")


def load_repo_env(env_path: Path) -> dict:
    """解析仓库根 .env（KEY=VALUE）。只读，不修改文件；环境变量优先。"""
    values: dict = {}
    if env_path.exists():
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip('"').strip("'")
    for key in list(values.keys()):
        if key in os.environ:
            values[key] = os.environ[key]
    return values


def build_connect_str(env: dict) -> str:
    """拼装 pyodbc 连接串（D-2：Encrypt=no;TrustServerCertificate=yes）。"""
    return (
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={env.get('APP_DB_SERVER', 'localhost,1433')};"
        f"DATABASE={env.get('APP_DB_DATABASE', 'M10AIAgent')};"
        f"UID={env.get('APP_DB_USER', 'sa')};"
        f"PWD={env.get('APP_DB_PASSWORD', '')};"
        "Encrypt=no;TrustServerCertificate=yes;"
    )


# ---------------------------------------------------------------------------
# ① 导入兼容
# ---------------------------------------------------------------------------

def spike_import() -> None:
    """① apscheduler 3.10.4 + 传递依赖在 Python 3.12.10 导入兼容实证。"""
    print("[1] apscheduler 导入兼容（Python %s）" % sys.version.split()[0])
    import warnings

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        from apscheduler.schedulers.asyncio import AsyncIOScheduler  # noqa: F401
        from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore  # noqa: F401
        from apscheduler.triggers.cron import CronTrigger  # noqa: F401
        from apscheduler.triggers.interval import IntervalTrigger  # noqa: F401
        AsyncIOScheduler()  # 构造不接触事件循环，安全
    version = md.version("apscheduler")
    check("apscheduler 版本 = %s" % TARGET_APSCHEDULER_VERSION,
          version == TARGET_APSCHEDULER_VERSION, f"实际={version}")
    check("核心类导入零告警（AsyncIOScheduler/SQLAlchemyJobStore/Cron/Interval）",
          len(caught) == 0, "告警=%s" % [str(w.message)[:80] for w in caught])
    for pkg in ("pytz", "six", "tzlocal", "tzdata"):
        try:
            check(f"传递依赖 {pkg} 已安装", True, f"版本={md.version(pkg)}")
        except md.PackageNotFoundError:
            check(f"传递依赖 {pkg} 已安装", False, "未安装")


# ---------------------------------------------------------------------------
# ② AsyncIOScheduler paused 生命周期
# ---------------------------------------------------------------------------

async def _spike_asyncio_lifecycle() -> bool:
    """start(paused=True) → 加 job 不触发 → resume → pause → shutdown(wait=False) 干净退出。"""
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    from apscheduler.schedulers.base import STATE_PAUSED, STATE_RUNNING
    from apscheduler.triggers.interval import IntervalTrigger

    fired: list = []
    scheduler = AsyncIOScheduler()
    scheduler.start(paused=True)
    started_paused = scheduler.running and scheduler.state == STATE_PAUSED
    scheduler.add_job(
        lambda: fired.append(1), IntervalTrigger(seconds=1),
        id="spike_paused_probe", replace_existing=True,
    )
    await asyncio.sleep(1.5)  # paused 态等待超过一个触发周期
    not_fired_while_paused = len(fired) == 0
    scheduler.resume()
    resumed = scheduler.state == STATE_RUNNING
    scheduler.pause()
    paused_again = scheduler.state == STATE_PAUSED
    scheduler.remove_job("spike_paused_probe")
    scheduler.shutdown(wait=False)
    # wait=False=非阻塞关停：关停协程在事件循环下一个 tick 才执行完，让出循环后再断言
    await asyncio.sleep(0.2)
    stopped = not scheduler.running
    ok = started_paused and not_fired_while_paused and resumed and paused_again and stopped
    print(
        f"  生命周期帧：paused启动={started_paused} paused不触发={not_fired_while_paused} "
        f"resume={resumed} 再pause={paused_again} shutdown后停止={stopped}"
    )
    return ok


def spike_asyncio_scheduler() -> None:
    """② AsyncIOScheduler 最小集成（D6-1：start(paused=True)/shutdown(wait=False)）。"""
    print("[2] AsyncIOScheduler paused 启动 / resume / pause / shutdown(wait=False)")
    ok = asyncio.run(_spike_asyncio_lifecycle())
    check("paused 启动不触发 + resume/pause 切换 + shutdown(wait=False) 干净", ok)


# ---------------------------------------------------------------------------
# ③ sp_getapplock 行为实测（R1 核心）
# ---------------------------------------------------------------------------

def _try_getapplock(conn: pyodbc.Connection, resource: str, timeout_ms: int = 0) -> int:
    """在给定连接上非阻塞获取 APPLICATION 锁，返回 sp_getapplock 返回值。

    ret >= 0：获取成功（0=同步授予，1=等待后授予——LockTimeout=0 下不会出现>0 的等待授予）；
    ret < 0：失败（-1=超时即被他人持有，-2=已取消，-3=死锁牺牲，-999=参数错误）。
    """
    cursor = conn.cursor()
    cursor.execute(
        "DECLARE @r INT; "
        "EXEC @r = sp_getapplock @Resource = ?, @LockMode = 'Exclusive', "
        "@LockOwner = 'Session', @LockTimeout = ?; "
        "SELECT @r;",
        resource, timeout_ms,
    )
    row = cursor.fetchone()
    # drain 多余结果集
    while cursor.nextset():
        pass
    return int(row[0])


def _dm_tran_locks_app(conn: pyodbc.Connection) -> list:
    """查询 sys.dm_tran_locks 中 APPLICATION 锁（A3③ 断言点，C.2.5）。"""
    cursor = conn.cursor()
    cursor.execute(
        "SELECT request_session_id, resource_description, request_mode, request_status "
        "FROM sys.dm_tran_locks WHERE resource_type = 'APPLICATION'"
    )
    return [tuple(row) for row in cursor.fetchall()]


# 陷阱实证子进程代码（pooling 必须在进程首条 connect 之前设定，故陷阱用例独立进程跑）：
# pooling=True（pyodbc 默认）下 close() 仅还池不关闭物理会话，Session 锁仍持有。
# 写成临时 .py 文件执行（规避 -c 多层引号嵌套），运行后删除。
_TRAP_CHILD_CODE = '''\
import sys

import pyodbc

connect_str = sys.argv[1]
lock_conn = pyodbc.connect(connect_str, autocommit=True, timeout=15)
cursor = lock_conn.cursor()
cursor.execute(
    "DECLARE @r INT; EXEC @r = sp_getapplock @Resource='m10agent:scheduler:trap',"
    " @LockMode='Exclusive', @LockOwner='Session', @LockTimeout=0; SELECT @r;"
)
print("ret", cursor.fetchone()[0])
# 观察连接在 close 之前建立（独立于被测锁连接）
observer = pyodbc.connect(connect_str, autocommit=True, timeout=15)
observer_cursor = observer.cursor()
lock_conn.close()  # pooling=True（默认）：仅还池，物理会话与 Session 锁均残留
observer_cursor.execute(
    "SELECT COUNT(*) FROM sys.dm_tran_locks WHERE resource_type='APPLICATION'"
    " AND resource_description LIKE '%scheduler:trap%'"
)
print("left", observer_cursor.fetchone()[0])
# 再开一条连接（触发池复用），锁仍残留（sp_reset_connection 不释放 Session 锁）
reuse = pyodbc.connect(connect_str, autocommit=True, timeout=15)
observer_cursor.execute(
    "SELECT COUNT(*) FROM sys.dm_tran_locks WHERE resource_type='APPLICATION'"
    " AND resource_description LIKE '%scheduler:trap%'"
)
print("left2", observer_cursor.fetchone()[0])
'''


def spike_applock() -> None:
    """③ sp_getapplock 双连接互斥 / 自动释放 / dm_tran_locks 断言点（D6-3 全部前提）。

    ※ spike 重大发现（R1 处置结论，已写入 scheduler_service 骨架注释）：
    pyodbc 默认开启驱动级连接池（SQL_ATTR_CONNECTION_POOLING）——连接 .close() 仅把
    物理会话还池而不关闭，Session 级 APPLICATION 锁残留在空闲池化会话上**不会**随
    close() 释放（子进程实证 left=1），池复用也不可靠释放（left2=1，
    sp_reset_connection 不清理 Session 锁）；且复用同一物理会话时 sp_getapplock
    同会话可重入返回成功（假接管）。pooling 是进程级 ODBC 环境属性（首条 connect
    时定型），故生产选主锁连接必须：① 进程内任何 pyodbc 连接创建前
    pyodbc.pooling=False（本进程实证：pooling=False 时 close() 锁立即释放）；
    ② 失锁/关闭前显式 EXEC sp_releaseapplock 双保险；③ 杀进程场景由 TCP 断连兜底
    自动释放（不受连接池影响，D6-3④ 结论仍成立）。
    """
    print("[3] sp_getapplock 选主行为实测（SQL Server 2016 RTM，Session 锁口径）")
    import subprocess

    env = load_repo_env(REPO_ROOT / ".env")
    connect_str = build_connect_str(env)

    # 3.0 陷阱实证（R1 关键发现，子进程独立 ODBC 环境跑）：pooling=True 时 close() 不释放
    import tempfile

    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".py", prefix="m10_spike_trap_", delete=False, encoding="utf-8"
    ) as tmp:
        tmp.write(_TRAP_CHILD_CODE)
        trap_path = tmp.name
    try:
        proc = subprocess.run(
            [sys.executable, trap_path, connect_str],
            capture_output=True, text=True, timeout=60,
        )
    finally:
        os.unlink(trap_path)
    out_lines = proc.stdout.strip().splitlines()
    trap_ret = next((int(x.split()[1]) for x in out_lines if x.startswith("ret")), None)
    trap_left = next((int(x.split()[1]) for x in out_lines if x.startswith("left ")), None)
    trap_left2 = next((int(x.split()[1]) for x in out_lines if x.startswith("left2")), None)
    check("陷阱实证：pooling=True（默认）时 close() 后 Session 锁残留在空闲池化会话（生产必须规避）",
          trap_ret is not None and trap_ret >= 0 and trap_left == 1,
          f"ret={trap_ret} left={trap_left} left2={trap_left2} "
          f"stderr={proc.stderr.strip()[:120]}")

    # 生产口径：锁连接绕开 pyodbc 驱动级连接池（必须在本进程首条 pyodbc connect 之前设定）
    pyodbc.pooling = False

    # 专用锁连接 a：autocommit、持锁期间独占不复用不进池（D6-3①）
    conn_a = pyodbc.connect(connect_str, autocommit=True, timeout=15)
    # 观察连接：查 dm_tran_locks 用（与被测锁连接分离）
    conn_obs = pyodbc.connect(connect_str, autocommit=True, timeout=15)

    ret_a = _try_getapplock(conn_a, LOCK_RESOURCE)
    check("连接 A 获取锁 ret >= 0（LockTimeout=0 非阻塞）", ret_a >= 0, f"ret={ret_a}")
    cur_a = conn_a.cursor()
    cur_a.execute(
        "SELECT session_id, login_time FROM sys.dm_exec_sessions WHERE session_id = @@SPID"
    )
    spid_a_conn, login_a = cur_a.fetchone()

    locks = _dm_tran_locks_app(conn_obs)
    hit = [r for r in locks if LOCK_RESOURCE in (r[1] or "")]
    check("sys.dm_tran_locks 可查 APPLICATION 锁（A3③ 断言点）", len(hit) >= 1,
          f"明细={[(r[0], (r[1] or '').strip(), r[2], r[3]) for r in locks]}")
    check("dm_tran_locks 中可见本资源且 GRANT", len(hit) == 1 and hit[0][3] == "GRANT",
          f"命中={[(r[0], r[2], r[3]) for r in hit]}")
    spid_a = hit[0][0] if hit else None

    # 第二连接同资源获取 → 负数（互斥实证，双实例「仅一份触发」的根本依据）
    conn_b = pyodbc.connect(connect_str, autocommit=True, timeout=15)
    ret_b = _try_getapplock(conn_b, LOCK_RESOURCE)
    check("连接 B 同资源获取得负数（互斥实证）", ret_b < 0, f"ret={ret_b}")
    conn_b.close()

    # 持锁连接关闭 → Session 锁自动释放（杀主接管的根本依据，D6-3④）
    conn_a.close()
    locks_after = _dm_tran_locks_app(conn_obs)
    hit_after = [r for r in locks_after if LOCK_RESOURCE in (r[1] or "")]
    check("持锁连接物理关闭后锁自动释放（pooling=False，dm_tran_locks 无本资源）",
          len(hit_after) == 0,
          f"剩余={[(r[0], (r[1] or '').strip()) for r in locks_after]}")

    # 第三连接立即获取成功（接管时延 ≈ 0，实证 ≤25s 接管窗口上限充裕）
    # 注：spid 会被 SQL Server 复用，「真实新会话」以 login_time 变化为准
    conn_c = pyodbc.connect(connect_str, autocommit=True, timeout=15)
    ret_c = _try_getapplock(conn_c, LOCK_RESOURCE)
    check("连接 C 接管获取 ret >= 0（自动释放后立即可获取）", ret_c >= 0, f"ret={ret_c}")
    cur_c = conn_c.cursor()
    cur_c.execute(
        "SELECT session_id, login_time FROM sys.dm_exec_sessions WHERE session_id = @@SPID"
    )
    spid_c, login_c = cur_c.fetchone()
    # 真实新会话判定：spid 不同 → 直接成立；spid 相同（复用）→ login_time 必须更晚
    genuine_new = (
        spid_c != spid_a_conn or (login_a is not None and login_c > login_a)
    )
    check("接管为真实新会话（spid 不同或 login_time 更晚，非同会话重入假象）",
          genuine_new,
          f"spid_a={spid_a_conn} spid_c={spid_c} login_a={login_a} login_c={login_c}")
    conn_c.close()
    conn_obs.close()


# ---------------------------------------------------------------------------
# ④ SQLAlchemyJobStore 与 006 预建表对齐 + 重启保持
# ---------------------------------------------------------------------------

# 006 DDL §5.5 原文（任务分解第 5 章全量照抄段，spike 先行建表实证；006 正式脚本同文幂等）
APScheduler_JOBS_DDL = """
IF OBJECT_ID(N'dbo.apscheduler_jobs', N'U') IS NULL
CREATE TABLE dbo.apscheduler_jobs (
  id            NVARCHAR(191) NOT NULL CONSTRAINT PK_apscheduler_jobs PRIMARY KEY,
  next_run_time FLOAT(53) NULL,
  job_state     VARBINARY(MAX) NOT NULL
);
""".strip()

APScheduler_JOBS_INDEX_DDL = """
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_aj_next_run_time'
               AND object_id = OBJECT_ID(N'dbo.apscheduler_jobs'))
  CREATE INDEX IX_aj_next_run_time ON dbo.apscheduler_jobs (next_run_time);
""".strip()


def _spike_job_probe(task_id: int) -> None:
    """JobStore 持久化测试用模块级 job func（可导入=pickle 可序列化，D6-2 同口径）。"""
    # spike 永不真正触发（paused / 立即 shutdown），函数体无需任何逻辑
    _ = task_id


def spike_jobstore() -> None:
    """④ SQLAlchemyJobStore：预建表逐列对齐 + add job → 重建 scheduler → job 仍在。"""
    print("[4] SQLAlchemyJobStore 指向应用库（006 §5.5 预建表对齐 + 重启保持）")
    from sqlalchemy import create_engine
    from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.triggers.cron import CronTrigger

    env = load_repo_env(REPO_ROOT / ".env")
    connect_str = build_connect_str(env)
    import urllib.parse

    url = "mssql+pyodbc:///?odbc_connect=" + urllib.parse.quote_plus(connect_str)
    engine = create_engine(url, pool_pre_ping=True)

    # 4.0 按 006 §5.5 原文预建表（幂等；006 正式脚本执行时同文零影响）
    with engine.begin() as conn:
        conn.exec_driver_sql(APScheduler_JOBS_DDL)
        conn.exec_driver_sql(APScheduler_JOBS_INDEX_DDL)
    # 清理 spike 可能遗留的 job 行（幂等重跑）
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "DELETE FROM dbo.apscheduler_jobs WHERE id = ?", (SPIKE_JOB_ID,)
        )

    # 4.1 内建 Table 定义逐列核对（Unicode(191) PK / Float(25+) index / LargeBinary）
    # 直接构造 JobStore 读取其 metadata Table 定义做列级比对
    from sqlalchemy import Float, LargeBinary, Unicode

    store = SQLAlchemyJobStore(url=url, engine_options={"pool_pre_ping": True})
    builtin_cols = {col.name: col for col in store.jobs_t.c}
    with engine.connect() as conn:
        rows = conn.exec_driver_sql(
            "SELECT c.name, t.name AS type_name, c.max_length, c.is_nullable, "
            "       CASE WHEN pk.column_id IS NULL THEN 0 ELSE 1 END AS is_pk "
            "FROM sys.columns c "
            "JOIN sys.types t ON t.user_type_id = c.user_type_id "
            "LEFT JOIN ("
            "  SELECT ic.column_id FROM sys.indexes i "
            "  JOIN sys.index_columns ic ON ic.object_id = i.object_id AND ic.index_id = i.index_id "
            "  WHERE i.object_id = OBJECT_ID(N'dbo.apscheduler_jobs') AND i.is_primary_key = 1"
            ") pk ON pk.column_id = c.column_id "
            "WHERE c.object_id = OBJECT_ID(N'dbo.apscheduler_jobs')"
        ).fetchall()
    db_cols = {r[0]: {"type": r[1], "max_length": r[2], "nullable": bool(r[3]), "pk": int(r[4])}
               for r in rows}
    print(f"  APScheduler 内建 Table 列："
          f"{ {n: str(c.type) for n, c in builtin_cols.items()} }")
    print(f"  库内 apscheduler_jobs 列：{db_cols}")
    db_side_ok = (
        db_cols.get("id", {}).get("type") == "nvarchar" and db_cols["id"]["max_length"] == 382
        and db_cols["id"]["pk"] == 1 and not db_cols["id"]["nullable"]
        and db_cols.get("next_run_time", {}).get("type") == "float"
        and db_cols["next_run_time"]["nullable"]
        and db_cols.get("job_state", {}).get("type") == "varbinary"
        and db_cols["job_state"]["max_length"] == -1 and not db_cols["job_state"]["nullable"]
    )
    builtin_side_ok = (
        isinstance(builtin_cols["id"].type, Unicode) and builtin_cols["id"].type.length == 191
        and builtin_cols["id"].primary_key
        and isinstance(builtin_cols["next_run_time"].type, Float)
        and isinstance(builtin_cols["job_state"].type, LargeBinary)
        and not builtin_cols["job_state"].nullable
    )
    col_ok = db_side_ok and builtin_side_ok
    check("表结构与内建 Table 逐列对齐（NVARCHAR(191) PK / FLOAT(53) / VARBINARY(MAX)）",
          bool(col_ok))

    # 4.2 add daily job → shutdown → 重建 scheduler → job 仍在且 next_run_time 正确
    scheduler1 = BackgroundScheduler(jobstores={"default": store}, timezone="Asia/Shanghai")
    scheduler1.start(paused=True)
    scheduler1.add_job(
        _spike_job_probe, CronTrigger(hour=8, minute=30),
        args=[1], id=SPIKE_JOB_ID, replace_existing=True,
        misfire_grace_time=300, coalesce=True,
    )
    job1 = scheduler1.get_job(SPIKE_JOB_ID)
    next1 = job1.next_run_time if job1 else None
    scheduler1.shutdown(wait=False)

    store2 = SQLAlchemyJobStore(url=url, engine_options={"pool_pre_ping": True})
    scheduler2 = BackgroundScheduler(jobstores={"default": store2}, timezone="Asia/Shanghai")
    scheduler2.start(paused=True)
    job2 = scheduler2.get_job(SPIKE_JOB_ID)
    next2 = job2.next_run_time if job2 else None
    scheduler2.shutdown(wait=False)

    check("重建 scheduler 后 job 仍在（JobStore 持久化，重启不丢半实证）", job2 is not None)
    ok_next = (
        next1 is not None and next2 is not None
        and abs((next1 - next2).total_seconds()) < 1
        and next2 > datetime.now(next2.tzinfo) - timedelta(minutes=1)
    )
    check("next_run_time 正确（daily 08:30，未来时刻，重建一致）", ok_next,
          f"next1={next1} next2={next2}")

    # 4.3 JobStore 落库行形态实证（pickle 二进制 + float next_run_time，业务代码禁读写）
    with engine.connect() as conn:
        row = conn.exec_driver_sql(
            "SELECT id, next_run_time, DATALENGTH(job_state) FROM dbo.apscheduler_jobs "
            "WHERE id = ?", (SPIKE_JOB_ID,)
        ).fetchone()
    check("库内行形态：id 字符串 + float next_run_time + pickle job_state（>100B）",
          row is not None and row[1] is not None and row[2] > 100,
          f"行={tuple(row) if row else None}")

    # 4.4 spike 清理：删除测试 job（表保留，006 幂等）
    store3 = SQLAlchemyJobStore(url=url, engine_options={"pool_pre_ping": True})
    scheduler3 = BackgroundScheduler(jobstores={"default": store3}, timezone="Asia/Shanghai")
    scheduler3.start(paused=True)
    scheduler3.remove_job(SPIKE_JOB_ID)
    scheduler3.shutdown(wait=False)
    with engine.connect() as conn:
        leftover = conn.exec_driver_sql(
            "SELECT COUNT(*) FROM dbo.apscheduler_jobs WHERE id = ?", (SPIKE_JOB_ID,)
        ).fetchone()[0]
    check("spike job 已清理（不留痕）", leftover == 0)
    engine.dispose()


# ---------------------------------------------------------------------------
# ⑤ wheels/ 离线包清单核查
# ---------------------------------------------------------------------------

def spike_wheels() -> None:
    """⑤ backend/wheels/ 核查 apscheduler + 传递依赖离线 wheel（部署包补齐责任）。"""
    print("[5] wheels/ 离线包清单核查（backend/wheels）")
    required = ("apscheduler", "pytz", "six", "tzlocal", "tzdata")
    names = [p.name.lower() for p in WHEELS_DIR.glob("*.whl")] if WHEELS_DIR.exists() else []
    for pkg in required:
        hit = any(n.startswith(pkg.lower() + "-") for n in names)
        check(f"wheels 含 {pkg} 离线包", hit)


def main() -> int:
    print("=" * 68)
    print("M10 Agent 迭代 6 / T01 spike：APScheduler + JobStore + sp_getapplock")
    print("=" * 68)
    spike_import()
    spike_asyncio_scheduler()
    spike_applock()
    spike_jobstore()
    spike_wheels()
    print("=" * 68)
    passed = sum(1 for r in _results if r)
    total = len(_results)
    print(f"spike 断言：{passed}/{total} 通过")
    if passed == total:
        print("spike 结论：全部实证通过（版本定稿见 requirements.txt 注释）。")
        return 0
    print("spike 结论：存在 FAIL 项，按任务分解附录 D-2 处置（升级 3.11.x 并回填）。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
