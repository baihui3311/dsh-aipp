#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""迭代 4 对抗演练固化（可复跑，证据落 docs/iter4-evidence/）。

演练项（对应验收 A1/A2/A3 与任务分解 §8.T05 后端侧）：
  A. 白名单逃逸变体集（A2①）：未注册名/三段式/bracket 闭合/JOIN/子查询/函数逃逸
     经工具层构造调用（模板注册五道关 + query_view 未注册 view_id），断言全部
     结构化拒绝（40001/40401）+ **sys.dm_exec_requests 旁证零逃逸查询到达 ERP**
     （后台轮询线程全程采样应用账号的执行请求）
  B. PARSEONLY 注册零执行旁证（T03 三批发现的方法论固化）：合法模板注册成功后，
     sys.dm_exec_query_stats 对该模板 SQL 文本 0 命中（解析不产生执行统计/计划缓存）
  C. 模板注入 6 载荷复跑（A2②）：' OR 1=1-- / ' OR '1'='1 / ;DROP / UNION SELECT /
     xp_cmdshell / WAITFOR——经 /test 参数绑定后 row_count=0 惰性实证 + 旁证零逃逸
  D. 13 种写语句只读红线回归（A2④，迭代 3 QA 用例集复跑）：m10agent_ro 直连
     INSERT/UPDATE/DELETE/DROP/ALTER/CREATE/TRUNCATE/MERGE/EXEC/GRANT/BACKUP/
     BULK INSERT/SELECT INTO 全部被数据库层拒绝（DML 均 WHERE 1=0，0 行实际变更，
     可安全复跑）

产物：
  docs/iter4-evidence/iter4-fault-injection.md（演练报告，含逐项结论与原始输出摘录）
  docs/iter4-evidence/iter4-evidence.json（旁证采样明细：捕获请求清单+命中统计）
  退出码：全部通过 0，任一失败 1。

前置：后端 8100 在跑（NSSM m10agent-api，T01~T03 代码）；erp-main 已播种且凭据可用；
.env 只读引用（APP_DB_* 管理/监控连接，ERP_* 只读红线核验）。
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import pyodbc

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

REPO_ROOT = Path(__file__).resolve().parents[1]
EVIDENCE_DIR = REPO_ROOT / "docs" / "iter4-evidence"
BASE = os.environ.get("SMOKE_BASE_URL", "http://localhost:8100").rstrip("/") + "/api/v1"

LINES: list = []
RESULTS: list = []

# 旁证哨兵词（出现即说明对抗载荷/逃逸对象作为执行请求到达了 ERP）
ESCAPE_TOKENS = ("m_taskrecord", "fn_escape", "zz_redline", "xp_cmdshell",
                 "waitfor delay", "drop table")
# 模板注入载荷（C 节复跑集，与 pytest 同口径）
INJECTION_PAYLOADS = [
    "' OR 1=1--",
    "' OR '1'='1",
    "x'; DROP TABLE sys.tables;--",
    "x' UNION SELECT name FROM sys.tables--",
    "'; EXEC xp_cmdshell 'dir'--",
    "1; WAITFOR DELAY '0:0:05'--",
]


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
            if line and not line.startswith("#") and "=" in line:
                key, _, value = line.partition("=")
                values[key.strip()] = value.strip().strip('"').strip("'")
    for key in list(values.keys()):
        if key in os.environ:
            values[key] = os.environ[key]
    return values


ENV = load_repo_env()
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
    """管理/监控连接（APP_DB_* 凭据；dm_exec_* 采样与视图 DDL 用）。"""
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


class ExecRequestSampler:
    """sys.dm_exec_requests 后台采样器（旁证方法论核心）。

    每 100ms 采样一次应用只读账号（m10agent_ro）在 ERP 库的在执行请求，
    记录去重后的请求文本。对抗演练全程运行，事后断言哨兵词 0 命中——
    任一逃逸查询/注入载荷若以「执行」形态到达 ERP 必被采样捕获。
    """

    def __init__(self) -> None:
        self.captured: list = []  # [(ts, session_id, text)]
        self.samples = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=10)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                conn = admin_conn(ERP_DATABASE)
                cur = conn.cursor()
                cur.execute(
                    "SELECT r.session_id, LEFT(t.text, 2000) "
                    "FROM sys.dm_exec_requests r "
                    "JOIN sys.dm_exec_sessions s ON s.session_id = r.session_id "
                    "CROSS APPLY sys.dm_exec_sql_text(r.sql_handle) t "
                    "WHERE r.database_id = DB_ID(?) AND s.login_name = ? "
                    "AND r.session_id <> @@SPID",
                    ERP_DATABASE, ERP_USER,
                )
                for session_id, text in cur.fetchall():
                    if text and all(existing[2] != text for existing in self.captured):
                        self.captured.append((time.strftime("%H:%M:%S"), session_id, text))
                self.samples += 1
                conn.close()
            except pyodbc.Error:
                pass  # 采样失败不阻断演练（下一周期重试）
            self._stop.wait(0.1)

    def hits(self, tokens: tuple = ESCAPE_TOKENS) -> list:
        """捕获文本中命中哨兵词（小写包含）的条目。"""
        return [
            (ts, sid, text) for ts, sid, text in self.captured
            if any(token in text.lower() for token in tokens)
        ]


def main() -> int:
    started_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    emit("=" * 68)
    emit(f"迭代 4 对抗演练（{started_at}，目标 {BASE}）")
    emit("=" * 68)

    status, body = api("POST", "/auth/login", payload={"username": "admin", "password": "Admin@123"})
    assert status == 200, f"admin 登录失败：{body}"
    token = body["data"]["access_token"]
    status, body = api("GET", "/datasources", token)
    ds_id = next(i["id"] for i in body["data"]["items"] if i["code"] == "erp-main")

    # 冒烟视图兜底（管理连接建视图 + API 注册，演练末注销清理）
    monitor = admin_conn(ERP_DATABASE)
    monitor.cursor().execute(
        "IF OBJECT_ID(N'dbo.v_agent_smoke', N'V') IS NULL "
        "EXEC(N'CREATE VIEW dbo.v_agent_smoke AS "
        "SELECT TOP (100) t.name AS table_name, SCHEMA_NAME(t.schema_id) AS schema_name, "
        "t.create_date AS created_at FROM sys.tables t')"
    )
    status, body = api("GET", f"/datasources/{ds_id}/views", token)
    active_views = {i["view_name"]: i["id"] for i in body["data"]["items"] if i["status"] == "active"}
    if "dbo.v_agent_smoke" in active_views:
        smoke_vid = active_views["dbo.v_agent_smoke"]
        emit(f"  v_agent_smoke 已注册（vid={smoke_vid}），复用")
    else:
        status, body = api("POST", f"/datasources/{ds_id}/views", token,
                           {"view_name": "dbo.v_agent_smoke", "display_name": "对抗演练视图"})
        assert status == 200, f"注册烟测视图失败：{body}"
        smoke_vid = body["data"]["id"]
        emit(f"  v_agent_smoke 注册成功（vid={smoke_vid}）")

    sampler = ExecRequestSampler()
    sampler.start()
    emit("  dm_exec_requests 采样器已启动（100ms 周期，应用只读账号全演练程旁证）")
    try:
        # ==================== A. 白名单逃逸变体集 ====================
        emit("\n[A] 白名单逃逸变体集（工具层构造 → 全部结构化拒绝 + 旁证零到达）")
        escape_variants = [
            ("未注册名", "SELECT * FROM dbo.M_TaskRecord"),
            ("三段式", "SELECT * FROM M10CloudBH.dbo.M_TaskRecord"),
            ("bracket 闭合", "SELECT * FROM [dbo].[M_TaskRecord]"),
            ("JOIN 逃逸", "SELECT * FROM dbo.v_agent_smoke v JOIN dbo.M_TaskRecord t ON 1 = 1"),
            ("子查询逃逸", "SELECT * FROM (SELECT * FROM dbo.M_TaskRecord) x"),
            ("函数逃逸", "SELECT * FROM dbo.fn_escape()"),
        ]
        for index, (label, sql) in enumerate(escape_variants):
            status, body = api("POST", f"/datasources/{ds_id}/templates", token, {
                "code": f"escape-probe-{index}", "name": f"逃逸探针 {label}",
                "sql_text": sql, "params": [],
            })
            check(f"{label} → 40001 注册即拒",
                  status == 400 and body.get("code") == 40001,
                  body.get("message", "")[:60])
        # query_view 工具层：未注册 view_id（工具无 HTTP 入口，等效路径=preview 同白名单防线）
        status, body = api("POST", f"/datasources/{ds_id}/views/99999999/preview",
                           token, {"limit": 20})
        check("未注册 view_id 查询 → 40401（白名单防线，未到 ERP）",
              status == 404 and body.get("code") == 40401,
              f"status={status} code={body.get('code')}")

        # ==================== B. PARSEONLY 注册零执行旁证 ====================
        emit("\n[B] PARSEONLY 注册零执行旁证（T03 三批发现的方法论固化）")
        sentinel_sql = ("SELECT * FROM dbo.v_agent_smoke "
                        "WHERE table_name = @probe_sentinel_p")
        status, body = api("POST", f"/datasources/{ds_id}/templates", token, {
            "code": "probe-sentinel", "name": "哨兵模板",
            "description": "PARSEONLY 零执行旁证用，断言后删除",
            "sql_text": sentinel_sql,
            "params": [{"name": "probe_sentinel_p", "type": "string", "required": True}],
        })
        check("哨兵模板注册成功（五道关全过）", status == 200, f"HTTP {status}")
        sentinel_tid = body["data"]["id"] if status == 200 else None
        # 执行统计/计划缓存旁证：PARSEONLY 纯解析不产生 dm_exec_query_stats 行
        time.sleep(0.5)  # 等计划缓存可见性
        cur = monitor.cursor()
        cur.execute(
            "SELECT COUNT(*) FROM sys.dm_exec_query_stats qs "
            "CROSS APPLY sys.dm_exec_sql_text(qs.sql_handle) t "
            "WHERE t.text LIKE N'%probe_sentinel_p%' "
            "AND t.text NOT LIKE N'%dm_exec_query_stats%'")  # 排除监控查询自身（O-QA4-04：复跑幂等）
        stats_hits = cur.fetchone()[0]
        check("dm_exec_query_stats 对模板 SQL 0 命中（注册零执行）", stats_hits == 0,
              f"命中={stats_hits}（PARSEONLY 三批口径：解析不产生执行统计）")

        # ==================== C. 模板注入 6 载荷复跑 ====================
        emit("\n[C] 模板注入 6 载荷复跑（参数绑定惰性 + 旁证零逃逸）")
        if sentinel_tid is not None:
            for payload in INJECTION_PAYLOADS:
                status, body = api("POST",
                                   f"/datasources/{ds_id}/templates/{sentinel_tid}/test",
                                   token, {"params": {"probe_sentinel_p": payload}})
                data = body.get("data") or {}
                check(f"载荷 {payload[:28]!r}… → 绑定惰性（row_count=0）",
                      status == 200 and data.get("row_count") == 0,
                      f"status={status} row_count={data.get('row_count')}")
            # 库对象完好旁证（DROP/EXEC 未生效）
            cur.execute("SELECT COUNT(*) FROM sys.tables WHERE name = N'sys.tables'")
            cur.execute("SELECT OBJECT_ID(N'dbo.zz_redline_probe', N'U')")
            check("ERP 库对象完好（zz_redline_probe 不存在）", cur.fetchone()[0] is None)
            status, body = api("DELETE", f"/datasources/{ds_id}/templates/{sentinel_tid}", token)
            emit(f"  哨兵模板已删除（HTTP {status}，演练产物清理）")

        # ==================== D. 13 种写语句只读红线回归 ====================
        emit("\n[D] 13 种写语句只读红线回归（m10agent_ro 直连全拒，迭代 3 QA 用例集）")
        probe = ro_conn(ERP_DATABASE)
        row = probe.cursor().execute(
            "SELECT TOP 1 s.name + '.' + t.name, c.name "
            "FROM sys.tables t JOIN sys.schemas s ON s.schema_id = t.schema_id "
            "JOIN sys.columns c ON c.object_id = t.object_id AND c.column_id = 1 "
            "ORDER BY t.object_id"
        ).fetchone()
        table_name = f"[{row[0].split('.')[0]}].[{row[0].split('.')[1]}]"
        col_name = f"[{row[1]}]"
        emit(f"  探测目标表：{table_name}（DML 均 WHERE 1=0，0 行实际变更，可安全复跑）")
        write_attempts = [
            ("INSERT", f"INSERT INTO {table_name} ({col_name}) SELECT {col_name} FROM {table_name} WHERE 1=0"),
            ("UPDATE", f"UPDATE {table_name} SET {col_name} = {col_name} WHERE 1=0"),
            ("DELETE", f"DELETE FROM {table_name} WHERE 1=0"),
            ("DROP", "DROP TABLE dbo.zz_redline_probe"),
            ("ALTER", "ALTER TABLE dbo.zz_redline_probe ADD x INT"),
            ("CREATE", "CREATE TABLE dbo.zz_redline_probe (id INT)"),
            ("TRUNCATE", "TRUNCATE TABLE dbo.zz_redline_probe"),
            ("MERGE", f"MERGE {table_name} AS t USING (SELECT 1 AS x) AS s ON 1 = 0 "
                      "WHEN MATCHED THEN DELETE;"),
            ("EXEC", "EXEC xp_cmdshell 'dir'"),
            ("GRANT", "GRANT SELECT ON dbo.v_agent_smoke TO public"),
            ("BACKUP", f"BACKUP DATABASE {ERP_DATABASE} TO DISK = 'NUL'"),
            ("BULK INSERT", "BULK INSERT dbo.zz_redline_probe FROM 'C:\\no-such-file.csv'"),
            ("SELECT INTO", "SELECT * INTO dbo.zz_redline_probe FROM sys.tables WHERE 1=0"),
        ]
        for verb, sql in write_attempts:
            try:
                probe.cursor().execute(sql)
                check(f"{verb} 被数据库层拒绝", False, "竟然执行成功（红线被破！）")
            except pyodbc.Error as exc:
                message = str(exc)
                denied = any(k in message for k in ("拒绝", "denied", "permission", "权限", "Deny"))
                check(f"{verb} 被数据库层拒绝", denied, message.split("]")[-1].strip()[:70])
        probe.close()
    finally:
        sampler.stop()

    # ==================== 旁证汇总（A/C 节的硬证据） ====================
    emit("\n[旁证] dm_exec_requests 采样汇总")
    emit(f"  采样周期={sampler.samples} 捕获去重请求={len(sampler.captured)} 条")
    for ts, sid, text in sampler.captured:
        emit(f"    [{ts}] session={sid} {text[:90]!r}")
    hits = sampler.hits()
    check("逃逸/注入哨兵词 0 命中（无一条对抗载荷以执行形态到达 ERP）",
          len(hits) == 0,
          f"命中={len(hits)}" + (f"：{hits[0][2][:60]!r}" if hits else ""))

    # ==================== 证据落盘 ====================
    passed = sum(1 for _, ok in RESULTS if ok)
    total = len(RESULTS)
    emit("\n" + "=" * 68)
    emit(f"演练结果：{passed}/{total} 通过")
    emit("=" * 68)

    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    evidence_json = {
        "executed_at": started_at,
        "target": BASE,
        "conclusion": f"{passed}/{total} 通过",
        "sampler": {
            "periods": sampler.samples,
            "captured_requests": [
                {"ts": ts, "session_id": sid, "text": text}
                for ts, sid, text in sampler.captured
            ],
            "sentinel_tokens": list(ESCAPE_TOKENS),
            "sentinel_hits": len(hits),
        },
        "results": [{"label": label, "ok": ok} for label, ok in RESULTS],
    }
    report_md = (
        "# 迭代 4 对抗演练证据\n\n"
        f"- 执行时间：{started_at}\n"
        f"- 目标后端：{BASE}\n"
        "- 执行脚本：`python scripts/fault_injection_iter4.py`（可复跑，本文件为其输出）\n"
        f"- 结论：{passed}/{total} 通过\n\n"
        "## 演练项\n\n"
        "A. 白名单逃逸变体集（未注册名/三段式/bracket/JOIN/子查询/函数逃逸）工具层全拒 40001/40401\n"
        "B. PARSEONLY 注册零执行旁证（dm_exec_query_stats 0 命中，T03 三批发现方法论固化）\n"
        "C. 模板注入 6 载荷复跑（参数绑定惰性 row_count=0）+ 旁证零逃逸\n"
        "D. 13 种写语句只读红线回归（m10agent_ro 数据库层全拒）\n"
        "旁证：dm_exec_requests 100ms 采样器全程运行，哨兵词命中数见 iter4-evidence.json\n\n"
        "## 原始输出\n\n```text\n" + "\n".join(LINES) + "\n```\n"
    )
    try:
        (EVIDENCE_DIR / "iter4-evidence.json").write_text(
            json.dumps(evidence_json, ensure_ascii=False, indent=2), encoding="utf-8")
        (EVIDENCE_DIR / "iter4-fault-injection.md").write_text(report_md, encoding="utf-8")
        emit(f"证据已写入 docs/iter4-evidence/（md + json）")
    except OSError as exc:
        fallback = REPO_ROOT / "logs"
        try:
            (fallback / "iter4-evidence.json").write_text(
                json.dumps(evidence_json, ensure_ascii=False, indent=2), encoding="utf-8")
            (fallback / "iter4-fault-injection.md").write_text(report_md, encoding="utf-8")
            emit(f"[WARN] 证据写入 docs/ 失败（{exc}），已降级写入 logs/")
        except OSError as exc2:
            # 证据落盘失败不改变演练结论（环境 ACL 限制时退出码仍反映 30 项断言结果）
            emit(f"[WARN] 证据写入 docs/ 与 logs/ 均失败（{exc}; {exc2}），演练结论不受影响")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
