#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""迭代 3 故障注入演练（可复跑，证据落 docs/iter3-evidence/）。

演练项（对应验收 A1/A2/A3 与任务分解 §8.T05）：
  A. 连接失败三分类（D3-4）：错端口 → unreachable、错密码 → auth_failed、
     错库名 → db_denied（真实 ERP 故障注入，响应体脱敏核验）
  B. 慢视图 15s 熔断 + sys.dm_exec_requests 残留核查（D3-5④ / R2 硬验收）：
     v_agent_slow 预览 → 50401 → 熔断后立即/+2s/+5s 三次残留核查（方法论源自
     T03 spike logs/t03_spike3.log，本脚本为其固化可复跑版）
  C. 只读红线核验（A2④）：m10agent_ro 直连 ERP 执行 INSERT/UPDATE/DELETE/CREATE
     全部被数据库层拒绝

产物：
  docs/iter3-evidence/iter3-fault-injection.md（演练报告，含逐项结论与原始输出摘录）
  退出码：全部通过 0，任一失败 1。

前置：后端 8100 在跑（NSSM m10agent-api）；erp-main 已播种且凭据可用；
.env 只读引用（APP_DB_* 用于监控/管理连接，ERP_* 用于只读红线核验）。
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import pyodbc

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

REPO_ROOT = Path(__file__).resolve().parents[1]
EVIDENCE_DIR = REPO_ROOT / "docs" / "iter3-evidence"
BASE = os.environ.get("SMOKE_BASE_URL", "http://localhost:8100").rstrip("/") + "/api/v1"

LINES: list = []  # 证据文本（控制台与报告同源）
RESULTS: list = []


def emit(text: str = "") -> None:
    print(text)
    LINES.append(text)


def check(label: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((label, bool(ok)))
    emit(f"  [{'PASS' if ok else 'FAIL'}] {label}" + (f"（{detail}）" if detail else ""))


def load_repo_env() -> dict:
    values: dict = {}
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
ERP_HOST = ENV.get("ERP_SERVER", "localhost,1433").split(",")[0].strip()
ERP_DATABASE = ENV.get("ERP_DATABASE", "M10CloudBH")
ERP_USER = ENV.get("ERP_USER", "")
ERP_PASSWORD = ENV.get("ERP_PASSWORD", "")


def api(method: str, path: str, token: str | None = None, payload: dict | None = None,
        timeout: int = 60) -> tuple:
    req = urllib.request.Request(BASE + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    body = json.dumps(payload).encode() if payload is not None else None
    try:
        with urllib.request.urlopen(req, body, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode())


def admin_conn(database: str) -> pyodbc.Connection:
    """管理/监控连接（APP_DB_* 凭据；熔断残留核查与慢视图 DDL 用）。"""
    connect_str = (
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={ENV.get('APP_DB_SERVER', 'localhost,1433')};"
        f"DATABASE={database};"
        f"UID={ENV.get('APP_DB_USER', 'sa')};"
        f"PWD={ENV.get('APP_DB_PASSWORD', '')};"
        "Encrypt=no;TrustServerCertificate=yes;"
    )
    return pyodbc.connect(connect_str, autocommit=True, timeout=15)


def ro_conn(database: str) -> pyodbc.Connection:
    """只读账号连接（ERP_* 凭据；红线核验用）。"""
    connect_str = (
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={ENV.get('ERP_SERVER', 'localhost,1433')};"
        f"DATABASE={database};"
        f"UID={ERP_USER};"
        f"PWD={ERP_PASSWORD};"
        "Encrypt=no;TrustServerCertificate=yes;"
    )
    return pyodbc.connect(connect_str, autocommit=True, timeout=15)


def main() -> int:
    started_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    emit("=" * 68)
    emit(f"迭代 3 故障注入演练（{started_at}，目标 {BASE}）")
    emit("=" * 68)

    status, body = api("POST", "/auth/login", payload={"username": "admin", "password": "Admin@123"})
    assert status == 200, f"admin 登录失败：{body}"
    token = body["data"]["access_token"]

    status, body = api("GET", "/datasources", token)
    ds_id = next(i["id"] for i in body["data"]["items"] if i["code"] == "erp-main")

    # ==================== A. 连接失败三分类 ====================
    emit("\n[A] 连接失败三分类（错端口/错密码/错库名，真实 ERP 故障注入）")
    fault_cases = [
        ("fault-port", {"port": 1499}, "unreachable"),
        ("fault-auth", {"password": "FaultWrong!8823"}, "auth_failed"),
        ("fault-db", {"database": "M10CloudBH_NoSuchDb"}, "db_denied"),
    ]
    for code, overrides, expect_reason in fault_cases:
        payload = {
            "name": f"故障注入 {code}", "code": code, "type": "mssql",
            "host": ERP_HOST, "port": 1433, "database": ERP_DATABASE,
            "auth_type": "sql", "username": ERP_USER, "password": ERP_PASSWORD,
            "remark": "故障注入演练，断言后删除",
        }
        payload.update(overrides)
        status, body = api("POST", "/datasources", token, payload)
        assert status == 200, f"创建故障数据源失败：{body}"
        fid = body["data"]["id"]
        status, body = api("POST", f"/datasources/{fid}/test", token)
        data = body["data"]
        leaked = ERP_PASSWORD and ERP_PASSWORD in json.dumps(body)
        check(
            f"{code} → {expect_reason}",
            status == 200 and data["success"] is False
            and data["reason_code"] == expect_reason and not leaked,
            f"reason_code={data['reason_code']} latency={data['latency_ms']}ms 脱敏={'OK' if not leaked else '泄漏!'}",
        )
        api("DELETE", f"/datasources/{fid}", token)

    # ==================== B. 慢视图熔断 + dm_exec_requests 残留核查 ====================
    emit("\n[B] 慢视图 15s 熔断 50401 + sys.dm_exec_requests 残留核查（R2 硬验收）")
    monitor = admin_conn(ERP_DATABASE)
    monitor.cursor().execute(
        "IF OBJECT_ID(N'dbo.v_agent_slow', N'V') IS NULL "
        "EXEC(N'CREATE VIEW dbo.v_agent_slow AS "
        "SELECT TOP (2000000000) o.name AS object_name, c.name AS column_name "
        "FROM sys.all_objects o CROSS JOIN sys.all_columns c ORDER BY o.name, c.name')"
    )
    status, body = api("GET", f"/datasources/{ds_id}/views", token)
    existing = {i["view_name"]: i["id"] for i in body["data"]["items"]}
    if "dbo.v_agent_slow" in existing:
        slow_vid = existing["dbo.v_agent_slow"]
        emit("  v_agent_slow 已注册，复用")
    else:
        status, body = api("POST", f"/datasources/{ds_id}/views", token,
                           {"view_name": "dbo.v_agent_slow", "display_name": "熔断演练慢视图"})
        assert status == 200, f"注册慢视图失败：{body}"
        slow_vid = body["data"]["id"]
        emit(f"  v_agent_slow 注册成功（vid={slow_vid}）")

    def residue(tag: str) -> int:
        cur = monitor.cursor()
        cur.execute(
            "SELECT r.session_id, r.status, LEFT(t.text, 100) "
            "FROM sys.dm_exec_requests r "
            "CROSS APPLY sys.dm_exec_sql_text(r.sql_handle) t "
            "WHERE r.database_id = DB_ID(?) AND t.text LIKE N'%v_agent_slow%' "
            "AND t.text NOT LIKE N'%dm_exec_requests%' AND r.session_id <> @@SPID",
            ERP_DATABASE,
        )
        rows = cur.fetchall()
        emit(f"  [{tag}] sys.dm_exec_requests 残留 = {len(rows)}")
        for r in rows:
            emit(f"    session={r[0]} status={r[1]} text={r[2]!r}")
        return len(rows)

    residue("熔断前基线")
    started = time.monotonic()
    status, body = api("POST", f"/datasources/{ds_id}/views/{slow_vid}/preview",
                       token, {"limit": 20}, timeout=60)
    elapsed = time.monotonic() - started
    check(
        "慢视图熔断 50401（14~25s 窗口）",
        status == 504 and body.get("code") == 50401 and 14.0 <= elapsed <= 25.0,
        f"status={status} code={body.get('code')} 耗时={elapsed:.1f}s",
    )
    r_now = residue("熔断后立即")
    time.sleep(2)
    r_2s = residue("熔断后 +2s")
    time.sleep(3)
    r_5s = residue("熔断后 +5s")
    check("服务端查询被真实 kill（三时点 0 残留）", r_now == 0 and r_2s == 0 and r_5s == 0,
          f"{r_now}/{r_2s}/{r_5s}")
    status, body = api("DELETE", f"/datasources/{ds_id}/views/{slow_vid}", token)
    emit(f"  v_agent_slow 已注销（HTTP {status}）")
    app_cur = admin_conn(ENV.get("APP_DB_DATABASE", "M10AIAgent")).cursor()
    app_cur.execute("DELETE FROM dbo.datasource_view WHERE id = ?", slow_vid)
    emit("  注销软删行已物理清理（演练产物）")

    # ==================== C. 只读红线核验（A2④） ====================
    emit("\n[C] 只读红线核验（m10agent_ro 直连写操作全拒）")
    # 取任一真实用户表与首列；全部写语句带 WHERE 1=0 —— 即便权限防线失守也 0 行实际变更，
    # 使本演练可安全复跑（权限核验在编译/执行阶段即发生，与命中行数无关）
    probe = ro_conn(ERP_DATABASE)
    row = probe.cursor().execute(
        "SELECT TOP 1 s.name + '.' + t.name, c.name "
        "FROM sys.tables t JOIN sys.schemas s ON s.schema_id = t.schema_id "
        "JOIN sys.columns c ON c.object_id = t.object_id AND c.column_id = 1 "
        "ORDER BY t.object_id"
    ).fetchone()
    assert row, "ERP 库内无可用探测表"
    table_name, col_name = f"[{row[0].split('.')[0]}].[{row[0].split('.')[1]}]", f"[{row[1]}]"
    emit(f"  探测目标表：{table_name}（写语句均 WHERE 1=0，0 行实际变更）")
    write_attempts = [
        ("INSERT", f"INSERT INTO {table_name} ({col_name}) SELECT {col_name} FROM {table_name} WHERE 1=0"),
        ("UPDATE", f"UPDATE {table_name} SET {col_name} = {col_name} WHERE 1=0"),
        ("DELETE", f"DELETE FROM {table_name} WHERE 1=0"),
        ("CREATE", "CREATE TABLE dbo.zz_redline_probe (id INT)"),
    ]
    for verb, sql in write_attempts:
        try:
            probe.cursor().execute(sql)
            check(f"{verb} 被数据库层拒绝", False, "竟然执行成功（红线被破！）")
        except pyodbc.Error as exc:
            message = str(exc)
            denied = any(k in message for k in ("拒绝", "denied", "permission", "权限"))
            check(f"{verb} 被数据库层拒绝", denied,
                  message.split("]")[-1].strip()[:80])
    probe.close()

    # ==================== 证据落盘 ====================
    passed = sum(1 for _, ok in RESULTS if ok)
    total = len(RESULTS)
    emit("\n" + "=" * 68)
    emit(f"演练结果：{passed}/{total} 通过")
    emit("=" * 68)

    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    report = EVIDENCE_DIR / "iter3-fault-injection.md"
    report_text = (
        "# 迭代 3 故障注入演练证据\n\n"
        f"- 执行时间：{started_at}\n"
        f"- 目标后端：{BASE}\n"
        "- 执行脚本：`python scripts/fault_injection_iter3.py`（可复跑，本文件为其输出）\n"
        f"- 结论：{passed}/{total} 通过\n\n"
        "## 演练项\n\n"
        "A. 连接失败三分类（错端口→unreachable / 错密码→auth_failed / 错库名→db_denied，响应脱敏）\n"
        "B. 慢视图 15s 熔断 50401 + sys.dm_exec_requests 三时点残留核查（attention cancel 实证）\n"
        "C. 只读红线：m10agent_ro 直连 INSERT/UPDATE/DELETE/CREATE 全拒（A2④）\n\n"
        "## 原始输出\n\n```text\n" + "\n".join(LINES) + "\n```\n"
    )
    try:
        report.write_text(report_text, encoding="utf-8")
        emit(f"证据已写入 {report.relative_to(REPO_ROOT)}")
    except OSError as exc:
        # 证据文件被占用/只读时不阻断演练结论，降级落 logs/
        fallback = REPO_ROOT / "logs" / "iter3-fault-injection.md"
        fallback.write_text(report_text, encoding="utf-8")
        emit(f"[WARN] 证据写入 {report} 失败（{exc}），已降级写入 {fallback.relative_to(REPO_ROOT)}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
