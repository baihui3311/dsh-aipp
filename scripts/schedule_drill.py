# -*- coding: utf-8 -*-
"""定时任务调度一键实证演练（迭代 6 / T05，A3 验收资产；顺延迭代 5 lazy_purge_drill 传统）。

六场景（对应《任务分解-迭代6》附录 C.1 用例 1~7 + 10，限流/撤点由 smoke_test 用例组覆盖）：
  S1 触发实证（A3①）：建 daily 任务 time=本地+2 分钟 → ±60s 窗内 task_run(trigger='schedule')
     success + 系统会话 source='task' + tokens 对账（C.2.1：task_run 合计=该会话
     llm_call_log 合计）
  S2 重启持久化（A3②）：nssm restart m10agent-api → 任务仍在 enabled=1、next_run_at 与
     daily 语义漂移 ≤5s、服务日志 reconcile 重建行留证
  S3 双实例选主（A3③）：同机 8101 起第二实例（同 venv、同库同 .env、仅端口不同，
     D2-12 演练机制顺延）→ dm_tran_locks APPLICATION 锁恰 1 持有者（C.2.5 快照留证）
     → 并行窗口内触发恰 1 份 task_run（C.2.4 唯一性）→ 杀持锁实例进程 → 另一实例
     ≤25s 接管（dm_tran_locks 换持有 spid，时延实测）→ 接管后触发续跑仍唯一
  S4 misfire（A3④）：停实例跨过调度点 >grace 300s 后重启 → 不补跑、不产生会话，
     每任务补记恰 1 条 task_run(status='missed')（P1 口径）
  S5 串行（A3⑤）：3 任务同一分钟到点 → 3 个会话无交叉、执行区间不重叠、全部 success
  S6 超时（A3⑤）：一次性 8101 实例注入 TASK_EXEC_TIMEOUT_SECONDS=60（预算常量化注入，
     300s 语义由 pytest monkeypatch 机器断言）+ mock_llm_server slow 形态挂流 →
     status='timeout'，已产部分 assistant 行 truncated=1 保留
  S7 自动还原（C.1 用例 10）：演练任务/会话/运行记录/审计全清、8101 与 mock 进程杀净、
     m10agent-api 恢复运行并持唯一 APPLICATION 锁、check_seed 复跑全绿

用法：
    python scripts/schedule_drill.py
    环境变量覆盖：SMOKE_BASE_URL（默认 http://localhost:8100）
                  NSSM_EXE / NSSM_SERVICE（默认 m10agent-api）
                  DRILL_SECOND_PORT（默认 8101）/ DRILL_MOCK_PORT（默认 8399）
退出码：0=六场景全过且环境已还原；1=断言失败（收尾仍会尽力执行）；2=环境不可达。
证据：docs/iter6-evidence/schedule_drill_<时间戳>.json（逐项断言与实测值）+
      second_instance_<时间戳>.log（8101 全程日志，选主/接管证据）+
      dm_tran_locks_<场景>_<时间戳>.json（C.2.5 锁快照）。

注意：演练需独占环境约 30~40 分钟（misfire 须实等 grace 300s 窗口）；期间服务多次
restart/stop/start 属预期；收料助手种子与 erp-main 零接触；真实 DeepSeek 调用约 6~8 次
（S1/S3×2/S5×3 + S6 mock 不计）。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Windows 控制台默认 GBK，统一 UTF-8 输出（与 smoke_test.py / lazy_purge_drill.py 同口径）
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

import httpx  # noqa: E402
import pyodbc  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
VENV_PYTHON = REPO_ROOT / "m10agent-venv" / "Scripts" / "python.exe"
EVIDENCE_DIR = REPO_ROOT / "docs" / "iter6-evidence"
STAMP = datetime.now().strftime("%Y%m%d_%H%M%S")

BASE_URL = os.environ.get("SMOKE_BASE_URL", "http://localhost:8100").rstrip("/")
SERVICE = os.environ.get("NSSM_SERVICE", "m10agent-api")
SECOND_PORT = int(os.environ.get("DRILL_SECOND_PORT", "8101"))
SECOND_URL = f"http://localhost:{SECOND_PORT}"
MOCK_PORT = int(os.environ.get("DRILL_MOCK_PORT", "8399"))

DRILL_MARK = "sched-drill"          # 演练任务名前缀（收尾按标记清理）
HEALTH_TIMEOUT_S = 120              # restart/start 后 /health 恢复等待上限
TRIGGER_WAIT_SLACK_S = 95           # 触发窗口：目标点 + 该余量内必须落库
TAKEOVER_LIMIT_S = 25               # D6-3④：探针 10s + 重试 15s 接管上界
MISFIRE_GRACE_S = 300               # config scheduler_misfire_grace_seconds 定稿值
TIMEOUT_BUDGET_S = 60               # S6 注入的一次性预算（TASK_EXEC_TIMEOUT_SECONDS 覆盖）

Results = List[Tuple[str, bool, str]]
results: Results = []
evidence: Dict[str, Any] = {"stamp": STAMP, "scenarios": {}}

_procs: List[subprocess.Popen] = []          # 8101 / mock 等一次性子进程（收尾必杀净）
_second_log_handle = None


def check(name: str, fn) -> str:
    """执行一个场景：fn 返回说明文字视为 PASS，抛 AssertionError 视为 FAIL。"""
    try:
        detail = fn()
    except AssertionError as exc:
        results.append((name, False, str(exc)))
        evidence["scenarios"][name] = {"pass": False, "detail": str(exc)}
        print(f"[FAIL] {name}：{exc}", flush=True)
    except Exception as exc:  # 环境类异常同样记 FAIL 并给出可读原因
        results.append((name, False, f"执行异常：{type(exc).__name__}: {exc}"))
        evidence["scenarios"][name] = {"pass": False, "detail": f"{type(exc).__name__}: {exc}"}
        print(f"[FAIL] {name}：执行异常 {type(exc).__name__}: {exc}", flush=True)
    else:
        results.append((name, True, detail))
        evidence["scenarios"][name] = {"pass": True, "detail": detail}
        print(f"[PASS] {name}：{detail}", flush=True)
    return name


# ---------------------------------------------------------------------------
# 基础设施：.env / DB / NSSM / 健康等待 / 锁快照 / 日志截取
# ---------------------------------------------------------------------------

def load_repo_env() -> Dict[str, str]:
    """只读加载仓库根 .env（环境变量优先；与 smoke_test.py 同口径）。"""
    values: Dict[str, str] = {}
    env_path = REPO_ROOT / ".env"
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


ENV = load_repo_env()


def app_db_connect() -> pyodbc.Connection:
    connect_str = (
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={ENV.get('APP_DB_SERVER', 'localhost,1433')};"
        f"DATABASE={ENV.get('APP_DB_DATABASE', 'M10AIAgent')};"
        f"UID={ENV.get('APP_DB_USER', 'sa')};"
        f"PWD={ENV.get('APP_DB_PASSWORD', '')};"
        "Encrypt=no;TrustServerCertificate=yes;"
    )
    return pyodbc.connect(connect_str, autocommit=True, timeout=15)


def db_scalar(cur: pyodbc.Cursor, sql: str, *params: Any) -> Any:
    cur.execute(sql, *params)
    row = cur.fetchone()
    return row[0] if row else None


def db_rows(cur: pyodbc.Cursor, sql: str, *params: Any) -> List[pyodbc.Row]:
    cur.execute(sql, *params)
    return cur.fetchall()


def resolve_nssm() -> str:
    """NSSM 可执行路径：环境变量 > C:\\Tools > 仓库自带 setup\\nssm-2.24。"""
    candidates = [
        os.environ.get("NSSM_EXE", ""),
        r"C:\Tools\nssm\nssm.exe",
        str(REPO_ROOT / "setup" / "nssm-2.24" / "win64" / "nssm.exe"),
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    raise FileNotFoundError("未找到 nssm.exe（可设 NSSM_EXE 环境变量指定）")


def nssm_run(nssm: str, *args: str) -> None:
    """NSSM 子命令（restart/stop/start；同步等待返回）。"""
    proc = subprocess.run([nssm, *args, SERVICE], capture_output=True, timeout=180)
    output = ((proc.stdout or b"") + (proc.stderr or b"")).decode("utf-8", errors="replace")
    output = output.replace("\x00", "")
    if proc.returncode != 0:
        raise RuntimeError(f"nssm {' '.join(args)} 失败（rc={proc.returncode}）：{output.strip()}")


def wait_health(base_url: str, timeout_s: int = HEALTH_TIMEOUT_S) -> Tuple[bool, float]:
    """轮询 /health 直至 200 status=ok。返回 (是否恢复, 耗时秒)。"""
    started = time.monotonic()
    with httpx.Client(base_url=base_url, timeout=httpx.Timeout(5.0)) as client:
        while time.monotonic() - started < timeout_s:
            try:
                resp = client.get("/health")
                if resp.status_code == 200 and resp.json().get("status") == "ok":
                    return True, round(time.monotonic() - started, 1)
            except httpx.HTTPError:
                pass
            time.sleep(1.0)
    return False, float(timeout_s)


def applock_snapshot(cur: pyodbc.Cursor, tag: str) -> List[Dict[str, Any]]:
    """C.2.5 断言点快照：sys.dm_tran_locks APPLICATION 锁持有者清单（落证据）。

    关联 dm_exec_sessions 取 host_process_id——spid 会被 SQL Server 回收复用
    （NSSM 重启实例拿回同一 spid，run4 实证），杀主/接管判定必须按 (spid, host_pid)
    进程对比较，单看 spid 会把「新进程复用旧 spid」误判为「老锁未释放/未接管」。
    """
    rows = db_rows(
        cur,
        "SELECT l.request_session_id, l.request_mode, l.request_status, "
        "       ISNULL(s.host_process_id, -1) "
        "FROM sys.dm_tran_locks l "
        "LEFT JOIN sys.dm_exec_sessions s ON s.session_id = l.request_session_id "
        "WHERE l.resource_type = 'APPLICATION'",
    )
    holders = [
        {"spid": int(r[0]), "mode": r[1], "status": r[2], "host_pid": int(r[3])}
        for r in rows
    ]
    (EVIDENCE_DIR / f"dm_tran_locks_{tag}_{STAMP}.json").write_text(
        json.dumps({"tag": tag, "at": datetime.now().isoformat(timespec="seconds"),
                    "holders": holders}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return holders


def service_log_path(nssm: str) -> Path:
    """NSSM AppStderr 指向的服务日志（uvicorn/logging 输出落在 stderr 通道）。"""
    proc = subprocess.run([nssm, "get", SERVICE, "AppStderr"], capture_output=True, timeout=30)
    text = (proc.stdout or b"").decode("utf-8", errors="replace").replace("\x00", "").strip()
    path = Path(text) if text else REPO_ROOT / "logs" / "m10agent-api.err.log"
    return path if path.is_file() else REPO_ROOT / "logs" / "m10agent-api.err.log"


def log_excerpt_after(path: Path, offset: int, needles: Tuple[str, ...]) -> List[str]:
    """截取日志 offset 之后含任一 needle 的行（reconcile/选主证据留痕）。

    服务进程（NSSM 托管 uvicorn）stderr 非 tty，logging 按 locale 落 GBK 中文；
    本机演练脚本 stdout 已 reconfigure UTF-8——两种编码并存，先 UTF-8 后 GBK 兜底。
    """
    if not path.is_file():
        return []
    with path.open("rb") as handle:
        handle.seek(offset)
        blob = handle.read()
    try:
        text = blob.decode("utf-8")
    except UnicodeDecodeError:
        text = blob.decode("gbk", errors="replace")
    return [line for line in text.splitlines() if any(n in line for n in needles)]


def kill_service_uvicorn() -> int:
    """杀掉 m10agent-api 的 uvicorn 监听进程（NSSM AppExit 默认策略自动拉起；
    杀主接管演练的「杀」即此——进程死亡，锁连接随 TCP 断连自动释放，D6-3④）。"""
    script = (
        f"$p = (Get-NetTCPConnection -LocalPort 8100 -State Listen "
        f"-ErrorAction SilentlyContinue).OwningProcess | Select-Object -First 1; "
        f"if ($p) {{ Stop-Process -Id $p -Force; Write-Output $p }}"
    )
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        capture_output=True, text=True, timeout=60,
    )
    pid_text = (proc.stdout or "").strip()
    assert pid_text, f"未找到 8100 监听进程：{proc.stderr}"
    return int(pid_text)


def start_second_instance(extra_env: Optional[Dict[str, str]] = None) -> Tuple[subprocess.Popen, Path]:
    """起第二实例（同 venv、同库同 .env、仅端口不同；日志落证据目录）。

    注意不传 M10_SCHEDULER_DISABLED（该变量为 pytest 专用闸口，实例必须跑真实调度循环）。
    """
    log_path = EVIDENCE_DIR / f"second_instance_{STAMP}.log"
    env = dict(os.environ)
    env.pop("M10_SCHEDULER_DISABLED", None)
    if extra_env:
        env.update(extra_env)
    handle = log_path.open("wb")
    global _second_log_handle
    _second_log_handle = handle
    proc = subprocess.Popen(
        [str(VENV_PYTHON), "-m", "uvicorn", "app.main:app",
         "--host", "127.0.0.1", "--port", str(SECOND_PORT)],
        cwd=str(BACKEND_DIR), env=env, stdout=handle, stderr=subprocess.STDOUT,
    )
    _procs.append(proc)
    return proc, log_path


def stop_process(proc: Optional[subprocess.Popen]) -> None:
    """杀一次性子进程（8101/mock；先 terminate 后 kill 兜底）。"""
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=10)


def kill_port_listener(port: int) -> None:
    """按端口杀监听进程（场景断言中断泄漏的第二实例兜底——run1 实证：场景内 assert
    中断会跳过收尾，8101 存活会在后续停机场景顶替选主并触发任务）。"""
    script = (
        f"$pids = (Get-NetTCPConnection -LocalPort {port} -State Listen "
        f"-ErrorAction SilentlyContinue).OwningProcess | Select-Object -Unique; "
        f"foreach ($p in $pids) {{ Stop-Process -Id $p -Force -ErrorAction SilentlyContinue }}"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", script],
                   capture_output=True, timeout=60)


def ensure_service_up(nssm: str) -> None:
    """确保 m10agent-api 在运行（nssm start 幂等守护：已在跑则不动）。"""
    ok, _ = wait_health(BASE_URL, timeout_s=8)
    if not ok:
        nssm_run(nssm, "start")
    ok, _ = wait_health(BASE_URL)
    assert ok, "m10agent-api 无法恢复运行"


def login_admin(client: httpx.Client) -> str:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin@123"})
    assert resp.status_code == 200, f"admin 登录失败：{resp.text[:200]}"
    return resp.json()["data"]["access_token"]


def create_daily_task(client: httpx.Client, token: str, *, name: str, hhmm: str,
                      input_text: str, entry_id: int) -> int:
    resp = client.post("/api/v1/tasks", headers={"Authorization": f"Bearer {token}"}, json={
        "name": name, "app_entry_id": entry_id, "input_text": input_text,
        "schedule_type": "daily", "schedule_json": {"time": hhmm}, "enabled": True,
    })
    assert resp.status_code == 200, f"建任务失败：{resp.text[:200]}"
    return int(resp.json()["data"]["id"])


def wait_terminal_run(cur: pyodbc.Cursor, task_id: int, trigger: str,
                      deadline_s: float) -> Optional[Dict[str, Any]]:
    """轮询等待某任务某 trigger 的最新 run 进入终态（非 running）。"""
    started = time.monotonic()
    while time.monotonic() - started < deadline_s:
        row = db_rows(
            cur,
            "SELECT TOP 1 id, session_id, status, error_summary, tokens_in, tokens_out, "
            "latency_ms, [trigger], started_at, finished_at "
            "FROM dbo.task_run WHERE job_task_id = ? AND [trigger] = ? ORDER BY id DESC",
            task_id, trigger,
        )
        if row and row[0][2] != "running":
            r = row[0]
            return {
                "id": int(r[0]), "session_id": r[1], "status": r[2], "error_summary": r[3],
                "tokens_in": r[4], "tokens_out": r[5], "latency_ms": r[6],
                "trigger": r[7], "started_at": r[8], "finished_at": r[9],
            }
        time.sleep(3.0)
    return None


def local_next_daily_utc(hhmm: str, after_local: Optional[datetime] = None) -> datetime:
    """daily HH:mm（本地）相对 after_local 的下一个触发点（UTC naive；与
    task_service.compute_next_run 同语义）。"""
    hour, minute = (int(p) for p in hhmm.split(":"))
    local_now = after_local or datetime.now()
    candidate = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= local_now:
        candidate += timedelta(days=1)
    return candidate.astimezone(timezone.utc).replace(tzinfo=None)


# ---------------------------------------------------------------------------
# 演练产物清理（铁律：自建自消，按 DRILL_MARK 标记定位；收尾与异常路径共用）
# ---------------------------------------------------------------------------

def cleanup_drill_rows(cur: pyodbc.Cursor) -> Dict[str, int]:
    """物理清理全部演练产物：任务/运行记录/系统会话（含消息/llm_call_log/artifact）/
    task.* 审计。幂等，可反复执行。"""
    task_ids = [
        int(r[0]) for r in db_rows(
            cur, "SELECT id FROM dbo.job_task WHERE name LIKE N'" + DRILL_MARK + "%'")
    ]
    deleted = {"tasks": 0, "runs": 0, "sessions": 0}
    if not task_ids:
        return deleted
    marks = ",".join(str(t) for t in task_ids)
    session_ids = [
        int(r[0]) for r in db_rows(
            cur,
            f"SELECT DISTINCT session_id FROM dbo.task_run WHERE job_task_id IN ({marks}) "
            "AND session_id IS NOT NULL")
    ]
    cur.execute(f"DELETE FROM dbo.task_run WHERE job_task_id IN ({marks})")
    deleted["runs"] = cur.rowcount
    for sid in session_ids:
        cur.execute("DELETE FROM dbo.artifact WHERE session_id = ?", sid)
        cur.execute("DELETE FROM dbo.llm_call_log WHERE session_id = ?", sid)
        cur.execute("DELETE FROM dbo.chat_message WHERE session_id = ?", sid)
        cur.execute("DELETE FROM dbo.chat_session WHERE id = ?", sid)
        deleted["sessions"] += 1
    cur.execute(f"DELETE FROM dbo.audit_log WHERE target LIKE N'task:%' AND ("
                + " OR ".join(f"target = N'task:{t}'" for t in task_ids) + ")")
    cur.execute(f"DELETE FROM dbo.job_task WHERE id IN ({marks})")
    deleted["tasks"] = cur.rowcount
    return deleted


# ---------------------------------------------------------------------------
# 场景实现
# ---------------------------------------------------------------------------

def scenario_trigger() -> str:
    """S1 触发实证（A3①）：daily=本地+2 分钟，±60s 窗 + 会话 + tokens 对账。"""
    cur = app_db_connect().cursor()
    with httpx.Client(base_url=BASE_URL, timeout=httpx.Timeout(15.0)) as client:
        token = login_admin(client)
        entry_id = int(db_scalar(
            cur, "SELECT TOP 1 id FROM dbo.app_entry WHERE agent_code = N'receive-tracking' "
                 "AND publish_status = 'published'"))
        target_local = datetime.now() + timedelta(minutes=2)
        hhmm = target_local.strftime("%H:%M")
        task_id = create_daily_task(
            client, token, name=f"{DRILL_MARK}-s1-trigger", hhmm=hhmm,
            input_text="用一句话回答：1+1等于几", entry_id=entry_id)
        deadline = (target_local - datetime.now()).total_seconds() + TRIGGER_WAIT_SLACK_S
        run = wait_terminal_run(cur, task_id, "schedule", deadline)
    assert run, "窗口内未产生 task_run(trigger='schedule')"
    target_utc = local_next_daily_utc(hhmm, target_local - timedelta(minutes=1))
    drift = abs((run["started_at"] - target_utc).total_seconds())
    assert drift <= 60, f"触发漂移超窗：{drift:.0f}s"
    assert run["status"] == "success", f"执行失败：{run['error_summary']}"
    source = db_scalar(cur, "SELECT source FROM dbo.chat_session WHERE id = ?",
                       run["session_id"])
    assert source == "task", f"会话 source={source}"
    log_in = int(db_scalar(
        cur, "SELECT ISNULL(SUM(tokens_in),0) FROM dbo.llm_call_log WHERE session_id = ?",
        run["session_id"]))
    log_out = int(db_scalar(
        cur, "SELECT ISNULL(SUM(tokens_out),0) FROM dbo.llm_call_log WHERE session_id = ?",
        run["session_id"]))
    assert (run["tokens_in"], run["tokens_out"]) == (log_in, log_out) and log_in > 0, \
        f"tokens 对账不符：run=({run['tokens_in']},{run['tokens_out']}) log=({log_in},{log_out})"
    evidence["s1"] = {"task_id": task_id, "run_id": run["id"], "drift_s": drift,
                      "tokens": [log_in, log_out]}
    return (f"run_id={run['id']} started_at={run['started_at']} 漂移={drift:.0f}s ≤60s；"
            f"会话 source='task'；tokens 对账 ({log_in},{log_out}) 0 diff")


def scenario_persistence(nssm: str) -> str:
    """S2 重启持久化（A3②）：restart 后任务在、next_run 正确、reconcile 日志留证。"""
    cur = app_db_connect().cursor()
    with httpx.Client(base_url=BASE_URL, timeout=httpx.Timeout(15.0)) as client:
        token = login_admin(client)
        entry_id = int(db_scalar(
            cur, "SELECT TOP 1 id FROM dbo.app_entry WHERE agent_code = N'receive-tracking' "
                 "AND publish_status = 'published'"))
        hhmm = "07:30"
        task_id = create_daily_task(
            client, token, name=f"{DRILL_MARK}-s2-persist", hhmm=hhmm,
            input_text="持久化演练", entry_id=entry_id)
    log_path = service_log_path(nssm)
    log_offset = log_path.stat().st_size if log_path.is_file() else 0
    nssm_run(nssm, "restart")
    ok, elapsed = wait_health(BASE_URL)
    assert ok, "restart 后 /health 未恢复"
    row = db_rows(cur, "SELECT enabled, next_run_at FROM dbo.job_task WHERE id = ?", task_id)
    assert row and row[0][0], "重启后任务丢失或被停用"
    expected = local_next_daily_utc(hhmm)
    drift = abs((row[0][1] - expected).total_seconds())
    assert drift <= 5, f"next_run_at 漂移 {drift:.0f}s（期望 {expected} 实际 {row[0][1]}）"
    lines = log_excerpt_after(log_path, log_offset, ("reconcile 完成", "成为调度 leader"))
    assert any("reconcile 完成" in line for line in lines), "服务日志缺 reconcile 重建行"
    reconcile_line = next(line for line in lines if "reconcile 完成" in line)
    evidence["s2"] = {"task_id": task_id, "health_recover_s": elapsed,
                      "next_run_drift_s": drift, "reconcile_log": reconcile_line[:200]}
    return (f"restart 恢复 {elapsed}s；任务在 enabled=1；next_run_at={row[0][1]} 漂移 "
            f"{drift:.0f}s；reconcile 日志留证（重建 ≥1 条）")


def scenario_dual_instance(nssm: str) -> str:
    """S3 双实例选主（A3③）：锁唯一 + 触发唯一 + 杀主接管 ≤25s + 续跑唯一。

    try/finally 结构（run1 教训）：场景内断言中断也必须杀净 8101——泄漏的第二实例
    会在后续停机场景顶替选主并触发任务（misfire 语义被污染）。
    """
    cur = app_db_connect().cursor()
    kill_port_listener(SECOND_PORT)          # 前次演练泄漏兜底
    proc8101, log8101 = start_second_instance()
    try:
        ok, _ = wait_health(SECOND_URL, timeout_s=90)
        assert ok, f"第二实例 {SECOND_URL} 未起来（日志 {log8101}）"
        time.sleep(6)  # 留足第二实例首轮获锁尝试（应失败保持 paused）
        holders = applock_snapshot(cur, "s3_parallel")
        assert len(holders) == 1, f"并行期 APPLICATION 锁持有者={len(holders)}（应恰 1）"

        with httpx.Client(base_url=BASE_URL, timeout=httpx.Timeout(15.0)) as client:
            token = login_admin(client)
            entry_id = int(db_scalar(
                cur, "SELECT TOP 1 id FROM dbo.app_entry WHERE agent_code = N'receive-tracking' "
                     "AND publish_status = 'published'"))
            # 并行窗口触发：恰 1 份 schedule run（C.2.4 唯一性）
            target_local = datetime.now() + timedelta(minutes=2)
            hhmm = target_local.strftime("%H:%M")
            task_a = create_daily_task(
                client, token, name=f"{DRILL_MARK}-s3-parallel", hhmm=hhmm,
                input_text="用一句话回答：2+2等于几", entry_id=entry_id)
            deadline = (target_local - datetime.now()).total_seconds() + TRIGGER_WAIT_SLACK_S
            run_a = wait_terminal_run(cur, task_a, "schedule", deadline)
            assert run_a and run_a["status"] == "success", f"并行触发异常：{run_a}"
            dup = int(db_scalar(
                cur, "SELECT COUNT(*) FROM (SELECT started_at FROM dbo.task_run "
                     "WHERE job_task_id = ? AND [trigger] = 'schedule' "
                     "GROUP BY started_at HAVING COUNT(*) > 1) t", task_a))
            runs_total = int(db_scalar(
                cur, "SELECT COUNT(*) FROM dbo.task_run WHERE job_task_id = ? "
                     "AND [trigger] = 'schedule'", task_a))
            assert dup == 0 and runs_total == 1, \
                f"触发不唯一：runs={runs_total} dup_points={dup}（C.2.4）"

            # 杀持锁实例：8101 日志有「已成为调度 leader」则杀 8101，否则杀 8100 uvicorn 子进程
            log_text = log8101.read_text(encoding="utf-8", errors="replace") \
                if log8101.is_file() else ""
            holder_is_8101 = "已成为调度 leader" in log_text
            old_spid = holders[0]["spid"]
            old_host_pid = holders[0]["host_pid"]
            service_log = service_log_path(nssm)
            # 杀前记录双日志 offset（接管 leader 留痕只认杀后新增行，防服务启动旧行误判）
            offset_8101 = log8101.stat().st_size if log8101.is_file() else 0
            offset_service = service_log.stat().st_size if service_log.is_file() else 0
            kill_at = time.monotonic()
            if holder_is_8101:
                stop_process(proc8101)
                killed = "8101"
            else:
                kill_service_uvicorn()
                killed = "8100(nssm 自动拉起)"

            # 杀效核验（第三轮失败教训）：老进程锁真正释放才起算接管窗——
            # 按 host_pid 判定（spid 会被回收复用，run4 实证单看 spid 恒误判）
            release_s: Optional[float] = None
            while time.monotonic() - kill_at < 45:
                gone = applock_snapshot(cur, "s3_release_probe")
                if all(h["host_pid"] != old_host_pid for h in gone):
                    release_s = round(time.monotonic() - kill_at, 1)
                    break
                time.sleep(1.0)
            assert release_s is not None, \
                f"杀后 45s 老进程（pid={old_host_pid}）锁仍未释放——杀未生效（killed={killed}）"

            # 接管时延：锁换持有进程且仍恰 1 持有者（自释放点起算真时延）
            takeover_s: Optional[float] = None
            while time.monotonic() - kill_at < release_s + TAKEOVER_LIMIT_S + 15:
                new_holders = applock_snapshot(cur, "s3_takeover_probe")
                if len(new_holders) == 1 and new_holders[0]["host_pid"] != old_host_pid:
                    takeover_s = round(time.monotonic() - kill_at - release_s, 1)
                    break
                time.sleep(1.0)
            assert takeover_s is not None and takeover_s <= TAKEOVER_LIMIT_S, \
                f"接管超时或未发生：释放后 {takeover_s}s（上界 {TAKEOVER_LIMIT_S}s，kill 总耗时 {round(time.monotonic()-kill_at,1)}s）"
            new_leader_lines = (
                log_excerpt_after(log8101, offset_8101, ("已成为调度 leader",))
                + log_excerpt_after(service_log, offset_service, ("已成为调度 leader",))
            )
            assert new_leader_lines, "接管后双实例日志均无新增 leader 留痕"
            evidence["s3_leader_log"] = new_leader_lines[0][:200]

            # 接管后续跑：触发仍唯一
            target2_local = datetime.now() + timedelta(minutes=2)
            hhmm2 = target2_local.strftime("%H:%M")
            task_b = create_daily_task(
                client, token, name=f"{DRILL_MARK}-s3-takeover", hhmm=hhmm2,
                input_text="用一句话回答：3+3等于几", entry_id=entry_id)
            deadline2 = (target2_local - datetime.now()).total_seconds() + TRIGGER_WAIT_SLACK_S
            run_b = wait_terminal_run(cur, task_b, "schedule", deadline2)
            assert run_b and run_b["status"] == "success", f"接管后续跑异常：{run_b}"
            runs_b = int(db_scalar(
                cur, "SELECT COUNT(*) FROM dbo.task_run WHERE job_task_id = ? "
                     "AND [trigger] = 'schedule'", task_b))
            assert runs_b == 1, f"接管后触发不唯一：runs={runs_b}"
    finally:
        stop_process(proc8101)

    # 终局：m10agent-api 恢复运行并重新独持锁
    ensure_service_up(nssm)
    reacquire_deadline = time.monotonic() + TAKEOVER_LIMIT_S + 20
    final_holders: List[Dict[str, Any]] = []
    while time.monotonic() < reacquire_deadline:
        final_holders = applock_snapshot(cur, "s3_final")
        if len(final_holders) == 1:
            break
        time.sleep(2.0)
    assert len(final_holders) == 1, "终局锁持有者不唯一（环境未还原）"
    evidence["s3"] = {"parallel_holders": holders, "parallel_runs": runs_total,
                      "killed": killed, "release_s": release_s, "takeover_s": takeover_s,
                      "post_takeover_runs": runs_b}
    return (f"并行期锁恰 1 持有者（spid={holders[0]['spid']}）+ 触发恰 1 份；"
            f"杀 {killed} → 锁释放 {release_s}s → 接管 {takeover_s}s ≤25s（新 spid 换持）；续跑恰 1 份；"
            f"终局 m10agent-api 独持锁（8101 已杀）")


def scenario_misfire(nssm: str) -> str:
    """S4 misfire（A3④）：停机跨点 >grace 300s → 重启不补跑 + 恰 1 条 missed（P1）。

    try/finally 保证服务恢复；开场杀净 8101 端口（泄漏实例会顶替选主在停机窗内
    触发任务污染 misfire 语义，run1 实证）。
    """
    cur = app_db_connect().cursor()
    kill_port_listener(SECOND_PORT)
    nssm_run(nssm, "stop")
    time.sleep(5)
    point_local = datetime.now() + timedelta(minutes=2)
    hhmm = point_local.strftime("%H:%M")
    point_utc = local_next_daily_utc(hhmm, point_local - timedelta(minutes=1))
    entry_id = int(db_scalar(
        cur, "SELECT TOP 1 id FROM dbo.app_entry WHERE agent_code = N'receive-tracking' "
             "AND publish_status = 'published'"))
    admin_id = int(db_scalar(cur, "SELECT id FROM dbo.sys_user WHERE username = N'admin'"))
    cur.execute(
        "INSERT INTO dbo.job_task (tenant_id, name, agent_code, app_entry_id, input_text, "
        "schedule_type, schedule_json, enabled, owner_user_id, next_run_at, created_at, updated_at) "
        "OUTPUT INSERTED.id "
        "VALUES (1, ?, N'receive-tracking', ?, N'misfire 演练输入', N'daily', ?, 1, ?, ?, "
        "SYSUTCDATETIME(), SYSUTCDATETIME())",
        f"{DRILL_MARK}-s4-misfire", entry_id, json.dumps({"time": hhmm}), admin_id, point_utc,
    )
    task_id = int(cur.fetchone()[0])
    # 等待跨过调度点 + grace 300s（实例全程停机，错过确定发生）
    wait_s = (point_utc - datetime.utcnow()).total_seconds() + MISFIRE_GRACE_S + 15
    print(f"  [INFO] S4 停机等待 {wait_s:.0f}s（调度点 {hhmm} + grace {MISFIRE_GRACE_S}s）…", flush=True)
    time.sleep(max(wait_s, 0))
    try:
        nssm_run(nssm, "start")
        ok, _ = wait_health(BASE_URL)
        assert ok, "misfire 场景 start 后 /health 未恢复"
        # missed 扫描在选主成功后执行（fire-and-forget 数秒内）
        missed = None
        for _ in range(30):
            row = db_rows(
                cur, "SELECT status, session_id, started_at FROM dbo.task_run "
                     "WHERE job_task_id = ? ORDER BY id", task_id)
            if row:
                missed = row
                break
            time.sleep(2.0)
        assert missed is not None and len(missed) == 1, \
            f"missed 补记行数={0 if missed is None else len(missed)}（应恰 1）"
        assert missed[0][0] == "missed", f"补记行 status={missed[0][0]}"
        assert missed[0][1] is None, "missed 行产生会话（红线：不补跑）"
        assert abs((missed[0][2] - point_utc).total_seconds()) < 1, \
            f"missed started_at 非被错过调度点：{missed[0][2]} vs {point_utc}"
        next_run = db_scalar(cur, "SELECT next_run_at FROM dbo.job_task WHERE id = ?", task_id)
        assert next_run and next_run > datetime.utcnow(), "reconcile 未重算 next_run_at"
    finally:
        ensure_service_up(nssm)
    evidence["s4"] = {"task_id": task_id, "missed_started_at": str(missed[0][2]),
                      "next_run_at": str(next_run)}
    return (f"停机跨点 {hhmm}+{MISFIRE_GRACE_S}s；重启后恰 1 条 missed（started_at=被错过点、"
            f"session=NULL、不补跑）；next_run_at 已重算未来值 {next_run}")


def scenario_serial() -> str:
    """S5 串行（A3⑤）：3 任务同一分钟到点 → 会话无交叉、区间不重叠、全 success。"""
    cur = app_db_connect().cursor()
    with httpx.Client(base_url=BASE_URL, timeout=httpx.Timeout(15.0)) as client:
        token = login_admin(client)
        entry_id = int(db_scalar(
            cur, "SELECT TOP 1 id FROM dbo.app_entry WHERE agent_code = N'receive-tracking' "
                 "AND publish_status = 'published'"))
        target_local = datetime.now() + timedelta(minutes=2)
        hhmm = target_local.strftime("%H:%M")
        task_ids = [
            create_daily_task(
                client, token, name=f"{DRILL_MARK}-s5-serial-{idx}", hhmm=hhmm,
                input_text=f"用一句话介绍数字 {idx}", entry_id=entry_id)
            for idx in (1, 2, 3)
        ]
        deadline = (target_local - datetime.now()).total_seconds() + TRIGGER_WAIT_SLACK_S + 180
        runs = [wait_terminal_run(cur, tid, "schedule", deadline) for tid in task_ids]
    assert all(runs), f"串行场景存在未触发任务：{runs}"
    assert all(r["status"] == "success" for r in runs), \
        f"串行场景存在失败：{[(r['id'], r['status'], r['error_summary']) for r in runs]}"
    session_ids = {r["session_id"] for r in runs}
    assert len(session_ids) == 3, f"会话交叉：{session_ids}"
    ordered = sorted(runs, key=lambda r: r["started_at"])
    for prev, nxt in zip(ordered, ordered[1:]):
        gap = (nxt["started_at"] - prev["finished_at"]).total_seconds()
        assert gap >= -0.5, f"执行区间重叠：{prev['id']}→{nxt['id']} gap={gap:.2f}s"
    evidence["s5"] = {"runs": [{"run_id": r["id"], "started_at": str(r["started_at"]),
                                "finished_at": str(r["finished_at"])} for r in ordered]}
    return (f"3 任务同点触发全 success、3 会话无交叉；区间依序不重叠"
            f"（{' → '.join(str(r['id']) for r in ordered)}）")


def scenario_timeout(nssm: str) -> str:
    """S6 超时（A3⑤）：一次性 8101 实例注入预算 60s + mock slow 挂流 → timeout + truncated。

    try/finally 保证 8101/mock 杀净 + 服务恢复（场景内断言中断不污染环境）。
    """
    cur = app_db_connect().cursor()
    kill_port_listener(SECOND_PORT)
    kill_port_listener(MOCK_PORT)
    # mock LLM（slow 形态 20s/delta：全程远超注入预算，且 20s < llm_read_timeout 30s 不触读超时）
    mock_proc = subprocess.Popen(
        [str(VENV_PYTHON), str(REPO_ROOT / "scripts" / "mock_llm_server.py"),
         "--port", str(MOCK_PORT), "--modes", "*:slow", "--delta-interval", "20"],
        cwd=str(REPO_ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
    )
    _procs.append(mock_proc)
    time.sleep(2)
    nssm_run(nssm, "stop")          # 让出选主锁（8101 接管为唯一实例）
    time.sleep(5)
    proc8101: Optional[subprocess.Popen] = None
    try:
        proc8101, _log8101 = start_second_instance(extra_env={
            "DEEPSEEK_BASE_URL": f"http://127.0.0.1:{MOCK_PORT}/v1",
            "TASK_EXEC_TIMEOUT_SECONDS": str(TIMEOUT_BUDGET_S),
        })
        ok, _ = wait_health(SECOND_URL, timeout_s=90)
        assert ok, "超时场景 8101 未起来"
        time.sleep(8)                   # 留足选主获锁
        with httpx.Client(base_url=SECOND_URL, timeout=httpx.Timeout(15.0)) as client:
            token = login_admin(client)
            entry_id = int(db_scalar(
                cur, "SELECT TOP 1 id FROM dbo.app_entry WHERE agent_code = N'receive-tracking' "
                     "AND publish_status = 'published'"))
            target_local = datetime.now() + timedelta(minutes=2)
            hhmm = target_local.strftime("%H:%M")
            task_id = create_daily_task(
                client, token, name=f"{DRILL_MARK}-s6-timeout", hhmm=hhmm,
                input_text="讲个故事", entry_id=entry_id)
            deadline = (target_local - datetime.now()).total_seconds() + TIMEOUT_BUDGET_S + 120
            run = wait_terminal_run(cur, task_id, "schedule", deadline)
        assert run, "超时场景窗口内未产生终态 run"
        assert run["status"] == "timeout", f"status={run['status']}（应 timeout）"
        truncated = int(db_scalar(
            cur, "SELECT COUNT(*) FROM dbo.chat_message WHERE session_id = ? "
                 "AND role = 'assistant' AND truncated = 1", run["session_id"]))
        assert truncated == 1, "已产部分未落库 truncated=1（D6-5②/D2-3 顺延）"
    finally:
        stop_process(proc8101)
        stop_process(mock_proc)
        ensure_service_up(nssm)
    time.sleep(8)
    holders: List[Dict[str, Any]] = []
    for _ in range(20):
        holders = applock_snapshot(cur, "s6_final")
        if len(holders) == 1:
            break
        time.sleep(2.0)
    assert len(holders) == 1, "恢复后锁持有者不唯一"
    evidence["s6"] = {"task_id": task_id, "run_id": run["id"],
                      "budget_s": TIMEOUT_BUDGET_S, "truncated_rows": truncated}
    return (f"预算 {TIMEOUT_BUDGET_S}s 注入（mock slow 挂流）→ status='timeout' "
            f"（{run['error_summary']}）；assistant truncated=1 保留；"
            f"8101/mock 已杀、m10agent-api 恢复持锁")


def scenario_restore(nssm: str) -> str:
    """S7 自动还原（C.1 用例 10）：产物全清 + 进程杀净 + 服务恢复持锁 + check_seed。"""
    cur = app_db_connect().cursor()
    deleted = cleanup_drill_rows(cur)
    # 还原口径=演练标记产物零残留（task_run 留史设计 D6-16：他人/手工验证的历史行
    # 不属本演练产物，不做全局清零断言）
    left_tasks = int(db_scalar(
        cur, "SELECT COUNT(*) FROM dbo.job_task WHERE name LIKE N'" + DRILL_MARK + "%'"))
    left_runs = int(db_scalar(
        cur, "SELECT COUNT(*) FROM dbo.task_run r JOIN dbo.job_task t ON t.id = r.job_task_id "
             "WHERE t.name LIKE N'" + DRILL_MARK + "%'"))
    assert left_tasks == 0 and left_runs == 0, \
        f"演练产物残留：job_task={left_tasks} task_run={left_runs}"
    drill_sessions = int(db_scalar(
        cur, "SELECT COUNT(*) FROM dbo.chat_session WHERE title LIKE N'" + DRILL_MARK + "%'"))
    assert drill_sessions == 0, f"演练系统会话残留 {drill_sessions}"
    for proc in _procs:
        stop_process(proc)
    ok, _ = wait_health(BASE_URL, timeout_s=30)
    assert ok, "m10agent-api 未在运行（须手工 nssm start 恢复）"
    # 选主获取为 fire-and-forget（启动后数秒内），轮询至独持锁
    holders: List[Dict[str, Any]] = []
    for _ in range(20):
        holders = applock_snapshot(cur, "s7_final")
        if len(holders) == 1:
            break
        time.sleep(2.0)
    assert len(holders) == 1, f"APPLICATION 锁残留异常：{holders}"
    proc = subprocess.run(
        [str(VENV_PYTHON), str(REPO_ROOT / "scripts" / "check_seed.py")],
        cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=300,
    )
    seed_line = "断言结果：131/131 通过"
    assert proc.returncode == 0 and seed_line in proc.stdout, \
        f"check_seed 未全绿：{proc.stdout[-300:]}"
    evidence["s7"] = {"deleted": deleted, "final_holders": holders}
    return (f"演练产物清零（任务 {deleted['tasks']}/运行 {deleted['runs']}/会话 "
            f"{deleted['sessions']}）；一次性进程杀净；服务在跑且独持锁；check_seed 131/131")


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def main() -> int:
    print("=" * 68)
    print("M10 Agent 迭代 6 定时任务调度实证演练（schedule_drill，六场景 + 还原）")
    print(f"目标服务：{BASE_URL}（NSSM {SERVICE}）；第二实例端口：{SECOND_PORT}")
    print(f"证据目录：{EVIDENCE_DIR}")
    print("=" * 68)
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)

    try:
        nssm = resolve_nssm()
        ok, _ = wait_health(BASE_URL, timeout_s=15)
        if not ok:
            print(f"[FATAL] 服务不可达（{BASE_URL}）；请先确认 m10agent-api 在运行")
            return 2
        # 开局兜底清理（上次演练中断残留：DB 产物 + 8101/mock 端口泄漏进程）
        kill_port_listener(SECOND_PORT)
        kill_port_listener(MOCK_PORT)
        cur = app_db_connect().cursor()
        cleanup_drill_rows(cur)

        check("S1 触发实证（±60s 窗 + 会话 + tokens 对账，A3①）", scenario_trigger)
        check("S2 重启持久化（任务在 + next_run 正确 + reconcile 留证，A3②）",
              lambda: scenario_persistence(nssm))
        check("S3 双实例选主（锁唯一 + 触发唯一 + 杀主接管 ≤25s + 续跑，A3③）",
              lambda: scenario_dual_instance(nssm))
        check("S4 misfire（停机跨点 >300s 不补跑 + 恰 1 条 missed，A3④）",
              lambda: scenario_misfire(nssm))
        check("S5 串行（3 任务同点区间不重叠 + 会话无交叉，A3⑤）", scenario_serial)
        check("S6 超时（预算注入 → status='timeout' + truncated=1 保留，A3⑤）",
              lambda: scenario_timeout(nssm))
    finally:
        # 收尾铁律：无论成败——产物清理、一次性进程杀净、服务恢复运行
        try:
            cur = app_db_connect().cursor()
            cleanup_drill_rows(cur)
        except Exception as exc:  # noqa: BLE001
            print(f"[WARN] 收尾清理异常：{type(exc).__name__}: {exc}")
        for proc in _procs:
            stop_process(proc)
        if "_second_log_handle" in globals() and _second_log_handle is not None:
            try:
                _second_log_handle.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            ok, _ = wait_health(BASE_URL, timeout_s=10)
            if not ok:
                print("[WARN] 服务未在运行，尝试 nssm start 恢复…")
                nssm_run(resolve_nssm(), "start")
                wait_health(BASE_URL)
        except Exception as exc:  # noqa: BLE001
            print(f"[WARN] 服务恢复异常：{type(exc).__name__}: {exc}")

    check("S7 自动还原（产物清零 + 进程杀净 + 独持锁 + check_seed，C.1⑩）",
          lambda: scenario_restore(nssm))

    passed = sum(1 for _, ok, _ in results if ok)
    failed = len(results) - passed
    evidence["summary"] = {"passed": passed, "failed": failed}
    evidence_path = EVIDENCE_DIR / f"schedule_drill_{STAMP}.json"
    evidence_path.write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("=" * 68)
    print(f"演练结果：{passed}/{len(results)} PASS，{failed} FAIL；证据 {evidence_path}")
    if failed:
        for name, ok, detail in results:
            if not ok:
                print(f"  - {name}：{detail}")
    print("=" * 68)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
