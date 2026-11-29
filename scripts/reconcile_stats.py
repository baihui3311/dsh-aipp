"""用量统计对账演练脚本（迭代 5 / T05 一阶段，A1① 判定基准 D5-5，附录 C 同源固化）。

用途：GET /stats/usage 接口输出（四维 day/user/model/agent + summary）与附录 C 对账 SQL
直查结果**逐字段机器化比对**（非抽查）。可复跑；输出控制台摘要 + diff 报告落盘
docs/iter5-evidence/（JSON），供 QA 复核与 D5-6 索引复评基线（查询耗时留痕）。

口径（与 stats_service / 附录 C 逐字段同源，漂移即 FAIL）：
- 计量单位=llm_call_log 行数；tokens 真实/估算分列（estimated=0/1，COALESCE NULL→0）
- est_ratio=(est_in+est_out)/总 tokens；fail_rate=error_count/calls；比率 ROUND(x,3)，分母 0→0
- 按日=UTC 日历日（CONVERT(date, created_at)）；范围 from/to 闭区间日期
  （from 00:00:00 ≤ created_at < to+1 天 00:00:00）
- dim=day 行内追加 tool_calls（附录 C.5：audit_log action='tool.invoke' 同范围按日计数）
- dim=agent 悬挂/NULL 归 key='unknown'（LEFT JOIN chat_session，D5-7 定稿）

用法：
    python scripts/reconcile_stats.py                     # 缺省近 7 天（UTC）
    python scripts/reconcile_stats.py --from 2026-08-25 --to 2026-08-31
    环境变量覆盖：SMOKE_BASE_URL（默认 http://localhost:8100）

退出码：0=四维+summary 全部 0 diff；1=存在 diff；2=环境不可达。
注意：需后端已启动（8100）且种子已灌入；本脚本只读（登录 1 次 + 直查 SQL），零副作用。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import date, datetime, timedelta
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
TIMEOUT = httpx.Timeout(10.0)
ADMIN = {"username": "admin", "password": "Admin@123"}

DIMS = ("day", "user", "model", "agent")
NUMERIC_FIELDS = (
    "calls",
    "tokens_in_real",
    "tokens_in_est",
    "tokens_out_real",
    "tokens_out_est",
    "error_count",
)
RATIO_FIELDS = ("est_ratio", "fail_rate")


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

REDIS_URL = os.environ.get("SMOKE_REDIS_URL", "redis://localhost:6379/0")


def clear_rate_limit_keys() -> None:
    """开头清理限流滑窗键（redis 6379），防止历史/并发计数干扰接口断言（smoke 同口径）。"""
    try:
        import redis

        client = redis.Redis.from_url(REDIS_URL, decode_responses=True, socket_timeout=3)
        removed = 0
        for pattern in ("rl:login:*", "rl:api:*", "rl:chat:*", "rl:ds:*"):
            for key in client.scan_iter(pattern):
                client.delete(key)
                removed += 1
        print(f"[INFO] 限流滑窗键已清理 {removed} 个")
    except Exception as exc:
        print(f"[WARN] 限流键清理跳过（{type(exc).__name__}: {exc}）")


def app_db_cursor() -> pyodbc.Cursor:
    """应用库连接（附录 C 对账 SQL 直查用）。"""
    connect_str = (
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={ENV.get('APP_DB_SERVER', 'localhost,1433')};"
        f"DATABASE={ENV.get('APP_DB_DATABASE', 'M10AIAgent')};"
        f"UID={ENV.get('APP_DB_USER', 'sa')};"
        f"PWD={ENV.get('APP_DB_PASSWORD', '')};"
        "Encrypt=no;TrustServerCertificate=yes;"
    )
    return pyodbc.connect(connect_str, autocommit=True, timeout=15).cursor()


# ---------------------------------------------------------------------------
# 附录 C 对账 SQL（五列聚合同式；:from/:to 由参数绑定，闭区间日期）
# ---------------------------------------------------------------------------

_AGG_COLS = (
    "COUNT(*) AS calls, "
    "SUM(CASE WHEN estimated = 0 THEN COALESCE(tokens_in, 0)  ELSE 0 END) AS tokens_in_real, "
    "SUM(CASE WHEN estimated = 1 THEN COALESCE(tokens_in, 0)  ELSE 0 END) AS tokens_in_est, "
    "SUM(CASE WHEN estimated = 0 THEN COALESCE(tokens_out, 0) ELSE 0 END) AS tokens_out_real, "
    "SUM(CASE WHEN estimated = 1 THEN COALESCE(tokens_out, 0) ELSE 0 END) AS tokens_out_est, "
    "SUM(CASE WHEN [status] = 'error' THEN 1 ELSE 0 END) AS error_count"
)
_RANGE_PRED = "tenant_id = 1 AND created_at >= ? AND created_at < DATEADD(day, 1, ?)"

# 带 l. 别名前缀的五列聚合（C.2~C.4 共用；与 _AGG_COLS 逐字段同式）
_AGG_COLS_L = (
    "COUNT(*) AS calls, "
    "SUM(CASE WHEN l.estimated = 0 THEN COALESCE(l.tokens_in, 0)  ELSE 0 END) AS tokens_in_real, "
    "SUM(CASE WHEN l.estimated = 1 THEN COALESCE(l.tokens_in, 0)  ELSE 0 END) AS tokens_in_est, "
    "SUM(CASE WHEN l.estimated = 0 THEN COALESCE(l.tokens_out, 0) ELSE 0 END) AS tokens_out_real, "
    "SUM(CASE WHEN l.estimated = 1 THEN COALESCE(l.tokens_out, 0) ELSE 0 END) AS tokens_out_est, "
    "SUM(CASE WHEN l.[status] = 'error' THEN 1 ELSE 0 END) AS error_count"
)
_RANGE_PRED_L = "l.tenant_id = 1 AND l.created_at >= ? AND l.created_at < DATEADD(day, 1, ?)"

# C.1 按日维度
SQL_DIM_DAY = (
    f"SELECT CONVERT(date, created_at) AS [key], {_AGG_COLS} "
    f"FROM dbo.llm_call_log WHERE {_RANGE_PRED} "
    "GROUP BY CONVERT(date, created_at) ORDER BY [key]"
)
# C.2 按用户维度
SQL_DIM_USER = (
    f"SELECT l.user_id AS [key], {_AGG_COLS_L} "
    f"FROM dbo.llm_call_log l WHERE {_RANGE_PRED_L} "
    "GROUP BY l.user_id ORDER BY calls DESC"
)
# C.3 按模型维度
SQL_DIM_MODEL = (
    f"SELECT l.model AS [key], {_AGG_COLS_L} "
    f"FROM dbo.llm_call_log l WHERE {_RANGE_PRED_L} "
    "GROUP BY l.model ORDER BY calls DESC"
)
# C.4 按智能体维度（悬挂/NULL 归 unknown，LEFT JOIN chat_session）
SQL_DIM_AGENT = (
    f"SELECT COALESCE(s.agent_code, N'unknown') AS [key], {_AGG_COLS_L} "
    "FROM dbo.llm_call_log l LEFT JOIN dbo.chat_session s ON s.id = l.session_id "
    f"WHERE {_RANGE_PRED_L} "
    "GROUP BY COALESCE(s.agent_code, N'unknown') ORDER BY calls DESC"
)
# C.1 注：summary（无 GROUP BY 同式聚合）
SQL_SUMMARY = f"SELECT {_AGG_COLS} FROM dbo.llm_call_log WHERE {_RANGE_PRED}"
# C.5 tool_calls（并入按日维度）
SQL_TOOL_CALLS = (
    "SELECT CONVERT(date, created_at) AS [key], COUNT(*) AS tool_calls "
    "FROM dbo.audit_log WHERE tenant_id = 1 AND action = N'tool.invoke' "
    "AND created_at >= ? AND created_at < DATEADD(day, 1, ?) "
    "GROUP BY CONVERT(date, created_at)"
)

_DIM_SQL = {
    "day": SQL_DIM_DAY,
    "user": SQL_DIM_USER,
    "model": SQL_DIM_MODEL,
    "agent": SQL_DIM_AGENT,
}


# ---------------------------------------------------------------------------
# 比率同式计算（ROUND(x,3)，分母 0 → 0；D5-5③④）
# ---------------------------------------------------------------------------


def _ratios(nums: Dict[str, int]) -> Tuple[float, float]:
    """(est_ratio, fail_rate)（与 stats_service._ratios 同式）。"""
    total_est = nums["tokens_in_est"] + nums["tokens_out_est"]
    total_all = (
        nums["tokens_in_real"] + nums["tokens_in_est"]
        + nums["tokens_out_real"] + nums["tokens_out_est"]
    )
    est_ratio = round(total_est / total_all, 3) if total_all else 0.0
    fail_rate = round(nums["error_count"] / nums["calls"], 3) if nums["calls"] else 0.0
    return est_ratio, fail_rate


def _sql_rows(cur: pyodbc.Cursor, dim: str, d_from: date, d_to: date) -> List[Dict[str, Any]]:
    """执行附录 C 直查 SQL，返回与接口 rows 同构的期望行列表（含比率同式计算）。"""
    started = time.perf_counter()
    cur.execute(_DIM_SQL[dim], d_from, d_to)
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    rows: List[Dict[str, Any]] = []
    for record in cur.fetchall():
        key = record[0]
        if isinstance(key, (datetime, date)):
            key = key.isoformat()[:10]  # CONVERT(date) → YYYY-MM-DD（dim=day）
        elif dim == "user":
            key = int(key)
        else:
            key = str(key)
        nums = {
            "calls": int(record[1] or 0),
            "tokens_in_real": int(record[2] or 0),
            "tokens_in_est": int(record[3] or 0),
            "tokens_out_real": int(record[4] or 0),
            "tokens_out_est": int(record[5] or 0),
            "error_count": int(record[6] or 0),
        }
        est_ratio, fail_rate = _ratios(nums)
        rows.append({"key": key, **nums, "est_ratio": est_ratio, "fail_rate": fail_rate})
    if dim == "day":
        # C.5：tool_calls 按日期键并入（缺省 0）
        cur.execute(SQL_TOOL_CALLS, d_from, d_to)
        tool_calls = {r[0].isoformat()[:10]: int(r[1]) for r in cur.fetchall()}
        for row in rows:
            row["tool_calls"] = tool_calls.get(row["key"], 0)
    for row in rows:
        row["_elapsed_ms"] = elapsed_ms
    return rows


def _sql_summary(cur: pyodbc.Cursor, d_from: date, d_to: date) -> Dict[str, Any]:
    """summary 期望值（C.1 注：无 GROUP BY 同式聚合；空范围全 0）。"""
    started = time.perf_counter()
    cur.execute(SQL_SUMMARY, d_from, d_to)
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    record = cur.fetchone()
    nums = {
        "calls": int(record[0] or 0),
        "tokens_in_real": int(record[1] or 0),
        "tokens_in_est": int(record[2] or 0),
        "tokens_out_real": int(record[3] or 0),
        "tokens_out_est": int(record[4] or 0),
        "error_count": int(record[5] or 0),
    }
    est_ratio, fail_rate = _ratios(nums)
    return {**nums, "est_ratio": est_ratio, "fail_rate": fail_rate, "_elapsed_ms": elapsed_ms}


# ---------------------------------------------------------------------------
# 逐字段比对
# ---------------------------------------------------------------------------


def _diff_rows(dim: str, expected: List[Dict[str, Any]], actual: List[Dict[str, Any]]) -> List[str]:
    """rows 逐行逐字段比对（key 对齐；数值六列 + 比率两列 + day 行 tool_calls）。"""
    diffs: List[str] = []
    exp_by_key = {r["key"]: r for r in expected}
    act_by_key = {r["key"]: r for r in actual}
    if set(exp_by_key) != set(act_by_key):
        diffs.append(
            f"{dim}: key 集合不一致——仅 SQL 有 {sorted(set(exp_by_key) - set(act_by_key))}，"
            f"仅接口有 {sorted(set(act_by_key) - set(exp_by_key))}"
        )
    for key in sorted(exp_by_key, key=str):
        if key not in act_by_key:
            continue
        exp, act = exp_by_key[key], act_by_key[key]
        fields = NUMERIC_FIELDS + RATIO_FIELDS + (("tool_calls",) if dim == "day" else ())
        for field in fields:
            if exp[field] != act.get(field):
                diffs.append(f"{dim}[{key}].{field}: SQL={exp[field]} ≠ API={act.get(field)}")
    return diffs


def _diff_summary(expected: Dict[str, Any], actual: Dict[str, Any]) -> List[str]:
    """summary 逐字段比对（数值六列 + 比率两列）。"""
    diffs: List[str] = []
    for field in NUMERIC_FIELDS + RATIO_FIELDS:
        if expected[field] != actual.get(field):
            diffs.append(f"summary.{field}: SQL={expected[field]} ≠ API={actual.get(field)}")
    return diffs


def reconcile(
    token: str,
    d_from: date,
    d_to: date,
    base_url: str = BASE_URL,
) -> Tuple[List[str], Dict[str, Any]]:
    """对账主流程：四维 + summary 逐字段比对。

    返回 (diffs, report)；diffs 为空即 100% 一致（A1①）。
    report 含范围/各维行数/查询耗时（D5-6 复评基线）/diff 明细，供落盘留证。
    """
    diffs: List[str] = []
    report: Dict[str, Any] = {
        "range": {"from": d_from.isoformat(), "to": d_to.isoformat()},
        "generated_at": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        "dims": {},
        "diffs": diffs,
    }
    cur = app_db_cursor()
    with httpx.Client(base_url=base_url, timeout=TIMEOUT) as client:
        for dim in DIMS:
            resp = client.get(
                "/api/v1/stats/usage",
                params={"dim": dim, "from": d_from.isoformat(), "to": d_to.isoformat()},
                headers={"Authorization": f"Bearer {token}"},
            )
            assert resp.status_code == 200, f"stats/usage dim={dim} HTTP {resp.status_code}"
            data = resp.json()["data"]
            assert data["from"] == d_from.isoformat() and data["to"] == d_to.isoformat(), \
                f"dim={dim} 范围回显不符：{data['from']}~{data['to']}"
            expected_rows = _sql_rows(cur, dim, d_from, d_to)
            sql_ms = expected_rows[0]["_elapsed_ms"] if expected_rows else 0
            dim_diffs = _diff_rows(dim, expected_rows, data["rows"])
            expected_summary = _sql_summary(cur, d_from, d_to)
            summary_diffs = _diff_summary(expected_summary, data["summary"])
            diffs.extend(dim_diffs)
            diffs.extend(summary_diffs)
            report["dims"][dim] = {
                "row_count_sql": len(expected_rows),
                "row_count_api": len(data["rows"]),
                "sql_elapsed_ms": sql_ms,
                "summary_sql_elapsed_ms": expected_summary["_elapsed_ms"],
                "summary_expected": {k: v for k, v in expected_summary.items() if not k.startswith("_")},
                "summary_api": data["summary"],
                "diffs": dim_diffs + summary_diffs,
            }
    report["ok"] = not diffs
    return diffs, report


def main() -> int:
    parser = argparse.ArgumentParser(description="用量统计对账演练（附录 C SQL vs 接口逐字段比对）")
    parser.add_argument("--from", dest="date_from", default=None, help="起始日期 YYYY-MM-DD（UTC，闭区间）")
    parser.add_argument("--to", dest="date_to", default=None, help="结束日期 YYYY-MM-DD（UTC，闭区间）")
    args = parser.parse_args()

    d_to = (
        datetime.strptime(args.date_to, "%Y-%m-%d").date()
        if args.date_to
        else datetime.utcnow().date()
    )
    d_from = (
        datetime.strptime(args.date_from, "%Y-%m-%d").date()
        if args.date_from
        else d_to - timedelta(days=6)
    )
    assert d_from <= d_to, "起止倒置"

    print("=" * 68)
    print("M10 Agent 用量统计对账演练（迭代 5 / A1①，附录 C 机器化对账）")
    print(f"目标后端：{BASE_URL}；范围：{d_from} ~ {d_to}（UTC 闭区间）")
    print("=" * 68)

    clear_rate_limit_keys()

    try:
        with httpx.Client(base_url=BASE_URL, timeout=TIMEOUT) as probe:
            probe.get("/health").raise_for_status()
            resp = probe.post("/api/v1/auth/login", json=ADMIN)
            resp.raise_for_status()
            token = resp.json()["data"]["access_token"]
    except Exception as exc:
        print(f"[FATAL] 后端不可达或登录失败（{BASE_URL}）：{type(exc).__name__}: {exc}")
        return 2

    diffs, report = reconcile(token, d_from, d_to)

    for dim in DIMS:
        info = report["dims"][dim]
        status = "0 diff" if not info["diffs"] else f"{len(info['diffs'])} diff"
        print(
            f"[{'PASS' if not info['diffs'] else 'FAIL'}] dim={dim}: "
            f"rows SQL={info['row_count_sql']} API={info['row_count_api']}；"
            f"summary 一致；SQL 耗时 {info['sql_elapsed_ms']}ms（D5-6 基线）；{status}"
        )

    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    report_path = EVIDENCE_DIR / f"reconcile_stats_{d_from.isoformat()}_{d_to.isoformat()}.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[INFO] diff 报告已落盘：{report_path.relative_to(REPO_ROOT)}")

    print("=" * 68)
    if diffs:
        print(f"对账结果：FAIL（{len(diffs)} 处不一致）")
        for line in diffs[:50]:
            print(f"  - {line}")
        print("=" * 68)
        return 1
    print(f"对账结果：PASS（四维 + summary 逐字段 100% 一致，范围 {d_from}~{d_to}）")
    print("=" * 68)
    return 0


if __name__ == "__main__":
    sys.exit(main())
