#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""迭代 5 / T03 live 验证（验收标准 2/3/4，A1① 对账核心）。

步骤：
  1. 用量对账（A1①）：任选 7 天范围（2026-08-25~2026-08-31，覆盖全部真实数据），
     GET /stats/usage 四维度响应 vs 附录 C 对账 SQL 直查，逐字段 100% 一致判定；
     对账过程与 SQL 结果集全文输出留证
  2. tool.invoke 实证：经真实代码路径（tool_service.execute / list_views）生成一条
     六要素 tool.invoke 审计行 → GET /audit/logs?action=tool.invoke 筛出并核验
     detail_json 六要素齐全 → CSV 导出 BOM/表头/行数核验
  3. /system/status 完整快照；demo 直调 stats/audit/system 四接口全 40301

用法：m10agent-venv/Scripts/python.exe scripts/t03_live_verify.py（需服务已在 8100 运行）
输出：stdout（建议 tee logs/t03_live_verify.log）；任一判定失败退出码 1
"""
from __future__ import annotations

import asyncio
import csv
import io
import json
import sys
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend"))

from sqlalchemy import text  # noqa: E402

from app.core.database import SessionLocal  # noqa: E402
from app.core.deps import CurrentUser  # noqa: E402
from app.services import tool_service  # noqa: E402

BASE = "http://localhost:8100"
FROM, TO = "2026-08-25", "2026-08-31"

_results: list = []


def check(label: str, ok: bool, detail: str = "") -> None:
    _results.append(bool(ok))
    suffix = f"（{detail}）" if detail else ""
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}{suffix}")


def http(method: str, path: str, token: str = None, params: dict = None):
    """极简 HTTP 客户端 → (status, body_bytes, headers)。"""
    if params:
        from urllib.parse import urlencode

        path += "?" + urlencode(params)
    req = urllib.request.Request(BASE + path, method=method)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), dict(exc.headers or {})


def login(username: str, password: str) -> str:
    req = urllib.request.Request(
        BASE + "/api/v1/auth/login", method="POST",
        data=json.dumps({"username": username, "password": password}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read())["data"]["access_token"]


# ---------------------------------------------------------------------------
# 附录 C 对账 SQL（逐字一致，QA 直查唯一口径）
# ---------------------------------------------------------------------------

_AGG_COLS = """
       COUNT(*)                                           AS calls,
       SUM(CASE WHEN estimated = 0 THEN COALESCE(tokens_in, 0)  ELSE 0 END) AS tokens_in_real,
       SUM(CASE WHEN estimated = 1 THEN COALESCE(tokens_in, 0)  ELSE 0 END) AS tokens_in_est,
       SUM(CASE WHEN estimated = 0 THEN COALESCE(tokens_out, 0) ELSE 0 END) AS tokens_out_real,
       SUM(CASE WHEN estimated = 1 THEN COALESCE(tokens_out, 0) ELSE 0 END) AS tokens_out_est,
       SUM(CASE WHEN [status] = 'error' THEN 1 ELSE 0 END) AS error_count
"""
_AGG_COLS_L = """
       COUNT(*)                                           AS calls,
       SUM(CASE WHEN l.estimated = 0 THEN COALESCE(l.tokens_in, 0)  ELSE 0 END) AS tokens_in_real,
       SUM(CASE WHEN l.estimated = 1 THEN COALESCE(l.tokens_in, 0)  ELSE 0 END) AS tokens_in_est,
       SUM(CASE WHEN l.estimated = 0 THEN COALESCE(l.tokens_out, 0) ELSE 0 END) AS tokens_out_real,
       SUM(CASE WHEN l.estimated = 1 THEN COALESCE(l.tokens_out, 0) ELSE 0 END) AS tokens_out_est,
       SUM(CASE WHEN l.[status] = 'error' THEN 1 ELSE 0 END) AS error_count
"""
_RANGE = """
WHERE tenant_id = 1
  AND created_at >= CAST(:frm AS datetime2)
  AND created_at <  DATEADD(day, 1, CAST(:to AS datetime2))
"""
_RANGE_L = """
WHERE l.tenant_id = 1
  AND l.created_at >= CAST(:frm AS datetime2)
  AND l.created_at <  DATEADD(day, 1, CAST(:to AS datetime2))
"""
C1_SQL = ("SELECT CONVERT(date, created_at) AS [key]," + _AGG_COLS
          + "FROM dbo.llm_call_log" + _RANGE
          + "GROUP BY CONVERT(date, created_at) ORDER BY [key]")
C2_SQL = ("SELECT l.user_id AS [key]," + _AGG_COLS_L + "FROM dbo.llm_call_log l" + _RANGE_L
          + "GROUP BY l.user_id ORDER BY calls DESC")
C3_SQL = ("SELECT l.model AS [key]," + _AGG_COLS_L + "FROM dbo.llm_call_log l" + _RANGE_L
          + "GROUP BY l.model ORDER BY calls DESC")
C4_SQL = ("SELECT COALESCE(s.agent_code, N'unknown') AS [key]," + _AGG_COLS_L
          + "FROM dbo.llm_call_log l LEFT JOIN dbo.chat_session s ON s.id = l.session_id"
          + _RANGE_L + "GROUP BY COALESCE(s.agent_code, N'unknown') ORDER BY calls DESC")
C5_SQL = ("SELECT CONVERT(date, created_at) AS [key], COUNT(*) AS tool_calls "
          "FROM dbo.audit_log WHERE tenant_id = 1 AND action = N'tool.invoke'"
          " AND created_at >= CAST(:frm AS datetime2)"
          " AND created_at < DATEADD(day, 1, CAST(:to AS datetime2))"
          " GROUP BY CONVERT(date, created_at)")
C_SUM_SQL = "SELECT" + _AGG_COLS + "FROM dbo.llm_call_log" + _RANGE

_FIELDS = ("calls", "tokens_in_real", "tokens_in_est",
           "tokens_out_real", "tokens_out_est", "error_count")


def _ratios(calls, errors, tin_r, tin_e, tout_r, tout_e):
    total = tin_r + tin_e + tout_r + tout_e
    return (round((tin_e + tout_e) / total, 3) if total else 0.0,
            round(errors / calls, 3) if calls else 0.0)


def _print_sql_rows(tag: str, rows: list) -> None:
    print(f"    [SQL {tag}] {len(rows)} 行：")
    for r in rows:
        print("      " + json.dumps({k: (str(v) if v is not None else None)
                                     for k, v in dict(r).items()}, ensure_ascii=False))


def _reconcile_row(api_row: dict, sql_row: dict, key) -> list:
    """单行逐字段比对 → 差异清单（空=一致）。"""
    diffs = []
    if api_row["key"] != key:
        diffs.append(f"key 接口={api_row['key']} SQL={key}")
    for f in _FIELDS:
        if api_row[f] != int(sql_row[f]):
            diffs.append(f"{f} 接口={api_row[f]} SQL={int(sql_row[f])}")
    er, fr = _ratios(int(sql_row["calls"]), int(sql_row["error_count"]),
                     int(sql_row["tokens_in_real"]), int(sql_row["tokens_in_est"]),
                     int(sql_row["tokens_out_real"]), int(sql_row["tokens_out_est"]))
    if api_row["est_ratio"] != er:
        diffs.append(f"est_ratio 接口={api_row['est_ratio']} SQL同式={er}")
    if api_row["fail_rate"] != fr:
        diffs.append(f"fail_rate 接口={api_row['fail_rate']} SQL同式={fr}")
    return diffs


def reconcile_usage(admin_token: str) -> None:
    print(f"\n== 1. 用量对账（A1①，范围 {FROM}~{TO}，接口 vs 附录 C SQL 逐字段）==")
    db = SessionLocal()
    try:
        dims = [("day", C1_SQL, lambda r: str(r["key"])),
                ("user", C2_SQL, lambda r: int(r["key"])),
                ("model", C3_SQL, lambda r: str(r["key"])),
                ("agent", C4_SQL, lambda r: str(r["key"]))]
        for dim, sql, key_fn in dims:
            status, body, _ = http("GET", "/api/v1/stats/usage", admin_token,
                                   {"dim": dim, "from": FROM, "to": TO})
            api = json.loads(body)["data"]
            sql_rows = [dict(r) for r in db.execute(
                text(sql), {"frm": FROM, "to": TO}).mappings()]
            _print_sql_rows(f"C.{dims.index((dim, sql, key_fn)) + 1} dim={dim}", sql_rows)
            diffs = []
            if len(api["rows"]) != len(sql_rows):
                diffs.append(f"行数 接口={len(api['rows'])} SQL={len(sql_rows)}")
            for api_row, sql_row in zip(api["rows"], sql_rows):
                diffs.extend(_reconcile_row(api_row, sql_row, key_fn(sql_row)))
            # summary 对账
            sum_row = dict(db.execute(text(C_SUM_SQL), {"frm": FROM, "to": TO}).mappings().one())
            for f in _FIELDS:
                if api["summary"][f] != int(sum_row[f] or 0):
                    diffs.append(f"summary.{f} 接口={api['summary'][f]} SQL={int(sum_row[f] or 0)}")
            er, fr = _ratios(int(sum_row["calls"] or 0), int(sum_row["error_count"] or 0),
                             int(sum_row["tokens_in_real"] or 0), int(sum_row["tokens_in_est"] or 0),
                             int(sum_row["tokens_out_real"] or 0), int(sum_row["tokens_out_est"] or 0))
            if api["summary"]["est_ratio"] != er:
                diffs.append(f"summary.est_ratio 接口={api['summary']['est_ratio']} SQL同式={er}")
            if api["summary"]["fail_rate"] != fr:
                diffs.append(f"summary.fail_rate 接口={api['summary']['fail_rate']} SQL同式={fr}")
            check(f"dim={dim} 对账 100% 一致（{len(api['rows'])} 行 + summary）",
                  status == 200 and not diffs, "；".join(diffs) if diffs else "逐字段全等")
            if dim == "day":
                tc = {str(r["key"]): int(r["tool_calls"]) for r in db.execute(
                    text(C5_SQL), {"frm": FROM, "to": TO}).mappings()}
                tc_diffs = [f"{r['key']}: 接口={r.get('tool_calls')} SQL={tc.get(r['key'], 0)}"
                            for r in api["rows"] if r.get("tool_calls") != tc.get(r["key"], 0)]
                check("tool_calls 并入按日维度与 C.5 一致", not tc_diffs,
                      "；".join(tc_diffs) if tc_diffs else f"按日计数={tc}")
        print(f"    [SQL C.sum] {json.dumps({k: int(v or 0) for k, v in sum_row.items()})}")
    finally:
        db.close()


def generate_tool_invoke() -> None:
    """经真实代码路径生成一条 tool.invoke 审计行（list_views，不落 artifact）。"""
    print("\n== 2.1 生成 tool.invoke 演示记录（tool_service.execute 真实代码路径）==")
    db = SessionLocal()
    try:
        session_id = int(db.execute(
            text("SELECT MAX(id) FROM dbo.chat_session WHERE user_id = 1")).scalar())
        user = CurrentUser(
            id=1, username="admin", name="系统管理员", tenant_id=1, status="active",
            must_change_pwd=False, token_version=0, roles=["r_admin"],
            role_names=["系统管理员"], permissions={"datasource:read"}, jti="t03-live",
        )
        preview = tool_service.CallPreview(
            name="list_views", args={}, display="查看已注册视图", args_public={},
        )
        outcome = asyncio.run(tool_service.execute(db, user, session_id, preview))
        check("tool.invoke 记录生成", outcome.status == "ok",
              f"session_id={session_id} row_count={outcome.row_count}")
    finally:
        db.close()


def verify_audit(admin_token: str) -> None:
    print("\n== 2.2 审计筛选 action=tool.invoke + detail_json 六要素 + CSV 导出 ==")
    status, body, _ = http("GET", "/api/v1/audit/logs", admin_token,
                           {"action": "tool.invoke", "size": 20})
    data = json.loads(body)["data"]
    check("action=tool.invoke 筛出记录", status == 200 and data["total"] >= 1,
          f"total={data['total']}")
    item = data["items"][0]
    detail = json.loads(item["detail_json"])
    six = ["session_id", "tool", "args", "datasource", "target_object", "row_count"]
    missing = [k for k in six if k not in detail]
    check("detail_json 六要素齐全（原文不截断）", not missing,
          f"keys={sorted(detail.keys())}" + (f" 缺={missing}" if missing else ""))
    print(f"    [样本] id={item['id']} target={item['target']} detail_json={item['detail_json'][:300]}")

    status, body, headers = http("GET", "/api/v1/audit/logs/export", admin_token,
                                 {"action": "tool.invoke"})
    text_body = body.decode("utf-8")
    rows = list(csv.reader(io.StringIO(text_body.lstrip("\ufeff"))))
    check("CSV 导出 BOM 头", text_body.startswith("\ufeff"))
    check("CSV 表头正确", rows[0] == ["id", "created_at", "user_id", "username",
                                      "action", "target", "ip", "detail_json"],
          ",".join(rows[0]))
    check("CSV 行数=筛选命中数", len(rows) - 1 == data["total"],
          f"csv={len(rows) - 1} total={data['total']}")
    disposition = next((v for k, v in headers.items()
                        if k.lower() == "content-disposition"), "")
    check("CSV Content-Disposition 文件名",
          "audit_" in disposition and ".csv" in disposition, disposition)
    print(f"    [CSV] 前 2 行：{rows[0]} / {str(rows[1])[:200] if len(rows) > 1 else ''}")


def verify_system_and_perms(admin_token: str, demo_token: str) -> None:
    print("\n== 3. /system/status 快照 + demo 直调 40301 矩阵 ==")
    status, body, _ = http("GET", "/api/v1/system/status", admin_token)
    data = json.loads(body)["data"]
    print(f"    [快照] {json.dumps(data, ensure_ascii=False)}")
    check("system/status 完整快照", status == 200 and all(
        k in data for k in ("version", "uptime_seconds", "db", "redis", "tables", "generated_at")))
    check("db/redis 均 up", data["db"]["status"] == "up" and data["redis"]["status"] == "up",
          f"db={data['db']} redis={data['redis']}")
    db = SessionLocal()
    try:
        mismatches = []
        for table, count in data["tables"].items():
            direct = int(db.execute(text(f"SELECT COUNT(*) FROM dbo.{table}")).scalar())
            if count != direct:
                mismatches.append(f"{table}: 接口={count} 直查={direct}")
        check("8 表行数快照与直查一致", not mismatches and len(data["tables"]) == 8,
              "；".join(mismatches) if mismatches else f"tables={data['tables']}")
    finally:
        db.close()

    for path in ["/api/v1/stats/usage", "/api/v1/system/status",
                 "/api/v1/audit/logs", "/api/v1/audit/logs/export"]:
        status, body, _ = http("GET", path, demo_token)
        code = json.loads(body).get("code")
        check(f"demo 直调 {path} → 40301", status == 403 and code == 40301,
              f"http={status} code={code}")


def main() -> int:
    print("=" * 72)
    print("迭代 5 / T03 live 验证（用量对账 + 审计筛选/导出 + 系统状态 + 权限矩阵）")
    print("=" * 72)
    admin_token = login("admin", "Admin@123")
    demo_token = login("demo", "Demo@123")
    reconcile_usage(admin_token)
    generate_tool_invoke()
    verify_audit(admin_token)
    verify_system_and_perms(admin_token, demo_token)
    print("\n" + "=" * 72)
    total, passed = len(_results), sum(_results)
    print(f"结果：{passed}/{total} PASS")
    print("=" * 72)
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
