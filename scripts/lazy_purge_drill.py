"""启动懒自动清理实证演练（迭代 5 / T05 一阶段，A3①，D5-9 故障注入式双场景）。

场景 A（触发）：security_policy.purge_last_run_at 置 25h 前 → nssm restart m10agent-api
    → 断言 audit_log 出现 trigger=startup 的 session.purge 行且 dry_run=false、
    预造的软删超期会话（含消息/artifact）被物理清理、对照会话（软删 3 天）完好、
    llm_call_log 行数不变、purge_last_run_at 被回写。
场景 B（不触发）：purge_last_run_at 置当前时刻 → restart → 宽限期后断言
    无新增 trigger=startup 的 session.purge 行。
收尾（铁律）：purge 锚点恢复演练前值、对照产物物理清理、策略行其余字段零变更核验；
证据 JSON 落 docs/iter5-evidence/。

用法：
    python scripts/lazy_purge_drill.py
    环境变量覆盖：SMOKE_BASE_URL（默认 http://localhost:8100）
                  NSSM_EXE（默认 C:\\Tools\\nssm\\nssm.exe，缺位回退仓库 setup\\nssm-2.24）
                  NSSM_SERVICE（默认 m10agent-api）

退出码：0=双场景全过且环境已恢复；1=断言失败（收尾仍会尽力执行）；2=环境不可达。
注意：本脚本只触碰 security_policy.purge_last_run_at 一个字段 + 自建自消的演练会话，
erp-main/active 视图等一切业务资产零接触；两次 NSSM restart 间服务短暂不可用属预期。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Windows 控制台默认 GBK，统一 UTF-8 输出（与 smoke_test.py 同口径）
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

import httpx  # noqa: E402
import pyodbc  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
EVIDENCE_DIR = REPO_ROOT / "docs" / "iter5-evidence"

BASE_URL = os.environ.get("SMOKE_BASE_URL", "http://localhost:8100").rstrip("/")
SERVICE = os.environ.get("NSSM_SERVICE", "m10agent-api")
DRILL_MARK = "lazy-drill"  # 演练产物标记（title 前缀，收尾按标记清理）

HEALTH_TIMEOUT_S = 120     # restart 后 /health 恢复等待上限
AUDIT_TIMEOUT_S = 120      # 场景 A 启动懒自动审计行等待上限（fire-and-forget 异步）
GRACE_SECONDS_B = 25       # 场景 B 宽限：启动任务为异步，须留足执行窗再断言「未发生」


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
    """应用库连接（演练造数/断言/恢复用）。"""
    connect_str = (
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={ENV.get('APP_DB_SERVER', 'localhost,1433')};"
        f"DATABASE={ENV.get('APP_DB_DATABASE', 'M10AIAgent')};"
        f"UID={ENV.get('APP_DB_USER', 'sa')};"
        f"PWD={ENV.get('APP_DB_PASSWORD', '')};"
        "Encrypt=no;TrustServerCertificate=yes;"
    )
    return pyodbc.connect(connect_str, autocommit=True, timeout=15)


# ---------------------------------------------------------------------------
# 基础设施：NSSM 重启 / 健康等待 / 审计轮询
# ---------------------------------------------------------------------------


def nssm_restart(nssm: str) -> None:
    """NSSM 重启服务（同步等待命令返回）。"""
    proc = subprocess.run(
        [nssm, "restart", SERVICE], capture_output=True, text=False, timeout=120
    )
    # nssm 输出在中文 Windows 上为 GBK 且可能含 \x00（UTF-16 痕迹），按字节容错解码
    output = ((proc.stdout or b"") + (proc.stderr or b"")).decode("utf-8", errors="replace")
    output = output.replace("\x00", "")
    if proc.returncode != 0:
        raise RuntimeError(f"nssm restart 失败（rc={proc.returncode}）：{output.strip()}")


def wait_health(timeout_s: int = HEALTH_TIMEOUT_S) -> Tuple[bool, float]:
    """轮询 /health 直至 200。返回 (是否恢复, 恢复耗时秒)。"""
    started = time.monotonic()
    with httpx.Client(base_url=BASE_URL, timeout=httpx.Timeout(5.0)) as client:
        while time.monotonic() - started < timeout_s:
            try:
                resp = client.get("/health")
                if resp.status_code == 200 and resp.json().get("status") == "ok":
                    return True, round(time.monotonic() - started, 1)
            except httpx.HTTPError:
                pass
            time.sleep(1.0)
    return False, float(timeout_s)


def probe_health_latency_ms() -> int:
    """单次 /health 延迟（fire-and-forget 实证：清理进行中服务请求照常响应）。"""
    started = time.perf_counter()
    with httpx.Client(base_url=BASE_URL, timeout=httpx.Timeout(10.0)) as client:
        resp = client.get("/health")
        resp.raise_for_status()
    return int((time.perf_counter() - started) * 1000)


def _startup_purge_rows(cur: pyodbc.Cursor, after_id: int) -> List[Tuple[int, str]]:
    """id > after_id 的 trigger=startup session.purge 审计行（id, detail_json）。"""
    cur.execute(
        "SELECT id, detail_json FROM dbo.audit_log "
        "WHERE action = N'session.purge' AND id > ? "
        "AND JSON_VALUE(detail_json, N'$.trigger') = N'startup' "
        "ORDER BY id",
        after_id,
    )
    return [(int(r[0]), r[1]) for r in cur.fetchall()]


def wait_startup_purge(cur: pyodbc.Cursor, after_id: int, timeout_s: int = AUDIT_TIMEOUT_S) -> Optional[Tuple[int, Dict[str, Any]]]:
    """轮询等待启动懒自动审计行出现（fire-and-forget 异步，最长 AUDIT_TIMEOUT_S）。"""
    started = time.monotonic()
    while time.monotonic() - started < timeout_s:
        rows = _startup_purge_rows(cur, after_id)
        if rows:
            return rows[0][0], json.loads(rows[0][1])
        time.sleep(2.0)
    return None


# ---------------------------------------------------------------------------
# 演练造数与清理（铁律：自建自消，按 DRILL_MARK 标记定位）
# ---------------------------------------------------------------------------


def fabricate_sessions(cur: pyodbc.Cursor) -> Dict[str, int]:
    """预造演练会话：1 个软删 31 天（应被懒自动清理）+ 1 个软删 3 天（对照应完好）。

    超期会话附 2 条消息（含 1 条 tool 行）+ 1 个 artifact，验证级联顺序正确性。
    返回 {"expired_session_id", "control_session_id", "expired_messages", "expired_artifacts"}。
    """
    cur.execute("SELECT id FROM dbo.sys_user WHERE username = N'admin'")
    admin_id = int(cur.fetchone()[0])
    now = datetime.utcnow()

    def _insert_session(title: str, updated_at: datetime) -> int:
        cur.execute(
            "INSERT INTO dbo.chat_session "
            "(tenant_id, user_id, agent_code, title, summary, is_pinned, status, created_at, updated_at) "
            "OUTPUT INSERTED.id "
            "VALUES (1, ?, N'general-agent', ?, NULL, 0, N'deleted', ?, ?)",
            admin_id, title, updated_at, updated_at,
        )
        return int(cur.fetchone()[0])

    expired_sid = _insert_session(f"{DRILL_MARK}-expired", now - timedelta(days=31))
    for seq, role, msg_type in ((1, "user", "text"), (2, "tool", "tool_call")):
        cur.execute(
            "INSERT INTO dbo.chat_message "
            "(session_id, seq, role, msg_type, content_json, truncated, created_at) "
            "VALUES (?, ?, ?, ?, N'{}', 0, ?)",
            expired_sid, seq, role, msg_type, now - timedelta(days=31),
        )
    cur.execute(
        "INSERT INTO dbo.artifact "
        "(tenant_id, session_id, message_id, kind, title, storage_key, rows_count, truncated, "
        " meta_json, created_by, created_at) "
        "VALUES (1, ?, NULL, N'data_table', ?, NULL, 1, 0, "
        " N'{\"columns\":[],\"rows\":[]}', ?, ?)",
        expired_sid, f"{DRILL_MARK}-artifact", admin_id, now - timedelta(days=31),
    )
    control_sid = _insert_session(f"{DRILL_MARK}-control", now - timedelta(days=3))
    cur.execute(
        "INSERT INTO dbo.chat_message "
        "(session_id, seq, role, msg_type, content_json, truncated, created_at) "
        "VALUES (?, 1, N'user', N'text', N'{}', 0, ?)",
        control_sid, now - timedelta(days=3),
    )
    return {
        "expired_session_id": expired_sid,
        "control_session_id": control_sid,
        "expired_messages": 2,
        "expired_artifacts": 1,
    }


def cleanup_drill_rows(cur: pyodbc.Cursor) -> int:
    """按 DRILL_MARK 标记物理清理一切残留演练产物（幂等兜底，级联顺序同 D5-7）。"""
    cur.execute(
        "SELECT id FROM dbo.chat_session WHERE title LIKE N'" + DRILL_MARK + "-%'"
    )
    sids = [int(r[0]) for r in cur.fetchall()]
    if not sids:
        return 0
    marks = ",".join(str(s) for s in sids)
    cur.execute(f"DELETE FROM dbo.artifact WHERE session_id IN ({marks})")
    cur.execute(f"DELETE FROM dbo.chat_message WHERE session_id IN ({marks})")
    cur.execute(f"DELETE FROM dbo.chat_session WHERE id IN ({marks})")
    return len(sids)


def _counts(cur: pyodbc.Cursor) -> Dict[str, int]:
    """附录 C.6 四表 COUNT 快照。"""
    cur.execute(
        "SELECT (SELECT COUNT(*) FROM dbo.chat_session),"
        "       (SELECT COUNT(*) FROM dbo.chat_message),"
        "       (SELECT COUNT(*) FROM dbo.artifact),"
        "       (SELECT COUNT(*) FROM dbo.llm_call_log),"
        "       (SELECT COUNT(*) FROM dbo.audit_log)"
    )
    row = cur.fetchone()
    return {
        "chat_session": int(row[0]),
        "chat_message": int(row[1]),
        "artifact": int(row[2]),
        "llm_call_log": int(row[3]),
        "audit_log": int(row[4]),
    }


def _policy_row(cur: pyodbc.Cursor) -> Dict[str, Any]:
    """security_policy 单行全字段快照（演练前后其余字段零变更核验用）。"""
    cur.execute(
        "SELECT pwd_min_length, pwd_require_upper, pwd_require_lower, pwd_require_digit, "
        "pwd_history_count, pwd_expire_days, login_fail_threshold, login_lock_seconds, "
        "session_retention_days, purge_last_run_at "
        "FROM dbo.security_policy WHERE tenant_id = 1"
    )
    row = cur.fetchone()
    assert row, "security_policy 策略行缺失"
    return {
        "pwd_min_length": int(row[0]),
        "pwd_require_upper": bool(row[1]),
        "pwd_require_lower": bool(row[2]),
        "pwd_require_digit": bool(row[3]),
        "pwd_history_count": int(row[4]),
        "pwd_expire_days": int(row[5]),
        "login_fail_threshold": int(row[6]),
        "login_lock_seconds": int(row[7]),
        "session_retention_days": int(row[8]),
        "purge_last_run_at": row[9],
    }


def _set_purge_anchor(cur: pyodbc.Cursor, value: Optional[datetime]) -> None:
    """直改 purge_last_run_at（仅锚点一个字段；服务进程 60s TTL 缓存由重启规避）。"""
    if value is None:
        cur.execute(
            "UPDATE dbo.security_policy SET purge_last_run_at = NULL WHERE tenant_id = 1"
        )
    else:
        cur.execute(
            "UPDATE dbo.security_policy SET purge_last_run_at = ? WHERE tenant_id = 1", value
        )


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def main() -> int:
    print("=" * 68)
    print("M10 Agent 启动懒自动清理实证演练（迭代 5 / A3① 双场景）")
    print(f"目标后端：{BASE_URL}；服务：{SERVICE}")
    print("=" * 68)

    try:
        nssm = resolve_nssm()
        conn = app_db_connect()
        conn.close()
        with httpx.Client(base_url=BASE_URL, timeout=httpx.Timeout(5.0)) as probe:
            probe.get("/health").raise_for_status()
    except Exception as exc:
        print(f"[FATAL] 环境不可达：{type(exc).__name__}: {exc}")
        return 2
    print(f"[INFO] nssm={nssm}")

    checks: List[Tuple[str, bool, str]] = []
    evidence: Dict[str, Any] = {
        "service": SERVICE,
        "generated_at": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        "scenario_a": {},
        "scenario_b": {},
        "restore": {},
    }

    def record(name: str, ok: bool, detail: str) -> None:
        checks.append((name, ok, detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}：{detail}")

    conn = app_db_connect()
    cur = conn.cursor()
    ids: Dict[str, int] = {}
    original_policy: Optional[Dict[str, Any]] = None
    original_anchor: Optional[datetime] = None
    try:
        # ---- 前置：快照原始锚点与策略行；预造演练会话（含历史残留兜底清理） ----
        cleanup_drill_rows(cur)
        original_policy = _policy_row(cur)
        original_anchor = original_policy["purge_last_run_at"]
        evidence["original_purge_last_run_at"] = (
            original_anchor.isoformat() if original_anchor else None
        )
        ids = fabricate_sessions(cur)
        baseline_counts = _counts(cur)
        cur.execute("SELECT ISNULL(MAX(id), 0) FROM dbo.audit_log")
        baseline_audit_id = int(cur.fetchone()[0])
        print(
            f"[INFO] 原始锚点={evidence['original_purge_last_run_at']}；"
            f"预造 expired_sid={ids['expired_session_id']} control_sid={ids['control_session_id']}"
        )

        # ==================== 场景 A：锚点 25h 前 → 重启 → 应触发 ====================
        print("-" * 68)
        print("场景 A：purge_last_run_at 置 25h 前 → nssm restart → 断言启动懒自动执行")
        _set_purge_anchor(cur, datetime.utcnow() - timedelta(hours=25))
        nssm_restart(nssm)
        healthy, elapsed = wait_health()
        record("A. 服务重启恢复", healthy, f"/health 200，耗时 {elapsed}s")
        if not healthy:
            raise RuntimeError("场景 A：服务重启后 120s 内未恢复健康")

        # fire-and-forget 实证：清理（异步任务）进行中/前后，服务请求照常响应
        latency = probe_health_latency_ms()
        record("A. 清理期间服务照常响应（fire-and-forget）", latency < 5000,
               f"/health 单次 {latency}ms < 5000ms")

        found = wait_startup_purge(cur, baseline_audit_id)
        record("A. trigger=startup 审计行出现", found is not None,
               f"audit_id={found[0]}" if found else f"{AUDIT_TIMEOUT_S}s 内未出现")
        if found is None:
            raise RuntimeError("场景 A：启动懒自动审计行未出现")
        audit_id, detail = found
        evidence["scenario_a"]["audit_id"] = audit_id
        evidence["scenario_a"]["audit_detail"] = detail

        a_ok = (
            detail.get("trigger") == "startup"
            and detail.get("dry_run") is False
            and detail.get("operator") == "system"
            and int(detail.get("sessions", 0)) >= 1
        )
        record("A. 审计 detail 五要素", a_ok,
               f"trigger={detail.get('trigger')} dry_run={detail.get('dry_run')} "
               f"operator={detail.get('operator')} sessions={detail.get('sessions')} "
               f"messages={detail.get('messages')} artifacts={detail.get('artifacts')}")

        # 清理正确性：超期会话三联物理删除；对照会话完好
        cur.execute("SELECT COUNT(*) FROM dbo.chat_session WHERE id = ?",
                    ids["expired_session_id"])
        expired_gone = cur.fetchone()[0] == 0
        cur.execute("SELECT COUNT(*) FROM dbo.chat_message WHERE session_id = ?",
                    ids["expired_session_id"])
        expired_msgs_gone = cur.fetchone()[0] == 0
        cur.execute("SELECT COUNT(*) FROM dbo.artifact WHERE session_id = ?",
                    ids["expired_session_id"])
        expired_arts_gone = cur.fetchone()[0] == 0
        record("A. 超期会话级联物理删除", expired_gone and expired_msgs_gone and expired_arts_gone,
               f"session_gone={expired_gone} messages_gone={expired_msgs_gone} "
               f"artifact_gone={expired_arts_gone}")
        cur.execute("SELECT COUNT(*) FROM dbo.chat_session WHERE id = ? AND status = N'deleted'",
                    ids["control_session_id"])
        control_intact = cur.fetchone()[0] == 1
        record("A. 对照会话（软删 3 天）完好", control_intact,
               f"control_sid={ids['control_session_id']} 仍在库")

        after_counts = _counts(cur)
        record("A. llm_call_log 行数不变（D5 红线）",
               after_counts["llm_call_log"] == baseline_counts["llm_call_log"],
               f"{baseline_counts['llm_call_log']} → {after_counts['llm_call_log']}")
        evidence["scenario_a"]["counts_before"] = baseline_counts
        evidence["scenario_a"]["counts_after"] = after_counts

        # 锚点回写核验（D5-8②：仅执行成功回写）
        anchor_after_a = _policy_row(cur)["purge_last_run_at"]
        record("A. purge_last_run_at 已回写", anchor_after_a is not None
               and anchor_after_a > datetime.utcnow() - timedelta(minutes=30),
               f"purge_last_run_at={anchor_after_a}")
        evidence["scenario_a"]["anchor_after"] = (
            anchor_after_a.isoformat() if anchor_after_a else None
        )

        # ==================== 场景 B：锚点置当前 → 重启 → 不应触发 ====================
        print("-" * 68)
        print("场景 B：purge_last_run_at 置当前时刻 → nssm restart → 断言不执行")
        _set_purge_anchor(cur, datetime.utcnow())
        cur.execute("SELECT ISNULL(MAX(id), 0) FROM dbo.audit_log")
        baseline_audit_id_b = int(cur.fetchone()[0])
        nssm_restart(nssm)
        healthy_b, elapsed_b = wait_health()
        record("B. 服务重启恢复", healthy_b, f"/health 200，耗时 {elapsed_b}s")
        if not healthy_b:
            raise RuntimeError("场景 B：服务重启后 120s 内未恢复健康")
        time.sleep(GRACE_SECONDS_B)  # 异步任务执行窗：留足时间再断言「未发生」
        leaked = _startup_purge_rows(cur, baseline_audit_id_b)
        record("B. 宽限期内无 trigger=startup 审计行（未执行）", not leaked,
               f"宽限 {GRACE_SECONDS_B}s，新增 startup 审计行={len(leaked)}")
        evidence["scenario_b"]["grace_seconds"] = GRACE_SECONDS_B
        evidence["scenario_b"]["leaked_rows"] = len(leaked)
        cur.execute("SELECT COUNT(*) FROM dbo.chat_session WHERE id = ?",
                    ids["control_session_id"])
        record("B. 对照会话仍未被清理", cur.fetchone()[0] == 1, "control 会话在库")

        ok_all = all(ok for _, ok, _ in checks)
        return_code = 0 if ok_all else 1
    except Exception as exc:
        record("演练执行", False, f"异常中断：{type(exc).__name__}: {exc}")
        return_code = 1
    finally:
        # ---- 收尾（铁律）：锚点恢复演练前值 + 演练产物清理 + 策略行零变更核验 ----
        print("-" * 68)
        print("收尾：锚点恢复 / 产物清理 / 策略行核验")
        try:
            removed = cleanup_drill_rows(cur)
            if original_policy is not None:
                _set_purge_anchor(cur, original_anchor)
            final_policy = _policy_row(cur)
            restored_anchor = final_policy["purge_last_run_at"]
            anchor_ok = original_policy is None or (
                (restored_anchor is None and original_anchor is None)
                or (restored_anchor is not None and original_anchor is not None
                    and abs((restored_anchor - original_anchor).total_seconds()) < 1)
            )
            others_ok = original_policy is None or all(
                final_policy[k] == original_policy[k]
                for k in final_policy
                if k != "purge_last_run_at"
            )
            cur.execute("SELECT COUNT(*) FROM dbo.chat_session WHERE title LIKE N'"
                        + DRILL_MARK + "-%'")
            residue = cur.fetchone()[0]
            record("收尾. 锚点恢复演练前值", anchor_ok,
                   f"purge_last_run_at={restored_anchor}")
            record("收尾. 策略行其余字段零变更", others_ok, "9 字段逐值比对一致")
            record("收尾. 演练产物零残留", residue == 0 and removed >= 0,
                   f"本轮清理 {removed} 个残留会话，标记残留={residue}")
            evidence["restore"] = {
                "anchor_restored": restored_anchor.isoformat() if restored_anchor else None,
                "anchor_ok": anchor_ok,
                "policy_fields_ok": others_ok,
                "residue_sessions": int(residue),
            }
            if not (anchor_ok and others_ok and residue == 0):
                return_code = 1
        except Exception as exc2:
            record("收尾", False, f"收尾异常：{type(exc2).__name__}: {exc2}")
            return_code = 1
        conn.close()

    evidence["ok"] = return_code == 0
    evidence["checks"] = [
        {"name": n, "ok": ok, "detail": d} for n, ok, d in checks
    ]
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    evidence_path = EVIDENCE_DIR / f"lazy_purge_drill_{stamp}.json"
    evidence_path.write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    print(f"[INFO] 证据已落盘：{evidence_path.relative_to(REPO_ROOT)}")

    print("=" * 68)
    passed = sum(1 for _, ok, _ in checks if ok)
    print(f"演练结果：{passed}/{len(checks)} PASS，退出码 {return_code}")
    print("=" * 68)
    return return_code


if __name__ == "__main__":
    sys.exit(main())
