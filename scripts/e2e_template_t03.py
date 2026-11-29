#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""T03 live 验收（NSSM 8100 真实 DeepSeek；验收 2/3 实测）。

步骤：
  1. 负向 live：注册含未注册表（M_TaskRecord）/写语句（DELETE）模板 → 均 40001
  2. 注册附录 C 同构模板 smoke-by-date（v_agent_smoke + DATEADD 双 date 参数，
     与 receive-by-date 同结构）→ 200；test 接口注入载荷 date_from 传
     "2026-01-01' OR 1=1--" → 40001 类型校验拒绝（执行管线零到达 ERP）
  3. admin 真实问「用模板查烟测视图里 2020 年以后创建的对象」→ 事件序列含
     run_template tool_start→tool_end(ok)→artifact→done；artifact 行与 tool 行核验
  4. 收尾：删除 stand-in 模板（环境不留临时资产；附录 C 正式模板待用户视图就位后注册）

注：v_agent_receive_tracking 由用户（DBA）创建，本脚本运行时若视图不存在走
v_agent_smoke 等价模板先行验证（报告注明「待用户视图就位后复验」）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pyodbc

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
LOGS_DIR = REPO_ROOT / "logs"
BASE = "http://localhost:8100/api/v1"

sys.stdout.reconfigure(encoding="utf-8")
PASS, FAIL = "PASS", "FAIL"
results: list = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    suffix = f"（{detail}）" if detail else ""
    print(f"  [{PASS if ok else FAIL}] {label}{suffix}")


def load_env() -> dict:
    values: dict = {}
    for raw_line in (REPO_ROOT / ".env").read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()
    return values


def parse_sse(raw: str) -> list:
    events, current = [], None
    for line in raw.splitlines():
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            current = line[len("event:"):].strip()
        elif line.startswith("data:") and current:
            events.append({"event": current, "data": json.loads(line[len("data:"):].strip())})
            current = None
    return events


def main() -> int:
    env = load_env()
    with httpx.Client(timeout=httpx.Timeout(connect=10.0, read=600.0, write=10.0, pool=10.0)) as client:
        admin = client.post(f"{BASE}/auth/login", json={"username": "admin", "password": "Admin@123"})
        admin_headers = {"Authorization": f"Bearer {admin.json()['data']['access_token']}"}

        print("[1] 负向 live：未注册表 / 写语句模板注册拒绝")
        resp = client.post(f"{BASE}/datasources/1/templates", json={
            "code": "bad-unreg", "name": "坏模板",
            "sql_text": "SELECT * FROM dbo.M_TaskRecord", "params": [],
        }, headers=admin_headers)
        check("引用未注册表 → 40001", resp.status_code == 400 and resp.json()["code"] == 40001,
              resp.json().get("message", ""))
        resp = client.post(f"{BASE}/datasources/1/templates", json={
            "code": "bad-write", "name": "坏模板",
            "sql_text": "DELETE FROM dbo.v_agent_smoke WHERE 1 = 1", "params": [],
        }, headers=admin_headers)
        check("写语句 → 40001", resp.status_code == 400 and resp.json()["code"] == 40001,
              resp.json().get("message", ""))
        resp = client.post(f"{BASE}/datasources/1/templates", json={
            "code": "bad-inject-reg", "name": "坏模板",
            "sql_text": "SELECT * FROM dbo.v_agent_smoke WHERE table_name = @p' OR 1=1--", "params": [],
        }, headers=admin_headers)
        check("注册期注入（注释/未声明占位）→ 40001",
              resp.status_code == 400 and resp.json()["code"] == 40001, resp.json().get("message", ""))

        print("[2] 附录 C 同构模板 smoke-by-date 注册 + 注入载荷类型校验")
        resp = client.post(f"{BASE}/datasources/1/templates", json={
            "code": "smoke-by-date",
            "name": "按日期区间查烟测",
            "description": "按创建日期区间查询烟测视图（附录 C receive-by-date 同构 stand-in）",
            "sql_text": "SELECT * FROM dbo.v_agent_smoke "
                        "WHERE created_at >= @date_from AND created_at < DATEADD(day, 1, @date_to)",
            "params": [
                {"name": "date_from", "type": "date", "required": True, "example": "2020-01-01"},
                {"name": "date_to", "type": "date", "required": True, "example": "2026-12-31"},
            ],
        }, headers=admin_headers)
        check("模板注册成功（五道关全过）", resp.status_code == 200, resp.text[:120])
        tid = resp.json()["data"]["id"]

        resp = client.post(f"{BASE}/datasources/1/templates/{tid}/test", json={
            "params": {"date_from": "2026-01-01' OR 1=1--", "date_to": "2026-12-31"},
        }, headers=admin_headers)
        check("date_from 注入载荷 → 40001 类型校验拒绝（ERP 零到达）",
              resp.status_code == 400 and resp.json()["code"] == 40001,
              resp.json().get("message", ""))
        resp = client.post(f"{BASE}/datasources/1/templates/{tid}/test", json={
            "params": {"date_from": "2020-01-01", "date_to": "2026-12-31"},
        }, headers=admin_headers)
        check("test 接口合法参数走通", resp.status_code == 200,
              f"row_count={resp.json()['data']['row_count']}" if resp.status_code == 200 else resp.text[:100])

        print("[3] admin 真实问答触发 run_template（真实 DeepSeek）…")
        with client.stream("POST", f"{BASE}/chat/completions", json={
            "agent_code": "general-agent",
            "input": "用 smoke-by-date 模板帮我查一下 2020 年到 2026 年创建的烟测对象",
        }, headers=admin_headers) as sse:
            raw = "".join(sse.iter_text())
        (LOGS_DIR / "t03_e2e_sse_frames.txt").write_text(raw, encoding="utf-8")
        events = parse_sse(raw)
        sequence = [e["event"] for e in events]
        tool_names = [e["data"]["tool"] for e in events if e["event"] == "tool_start"]
        print(f"  事件序列工具段：{tool_names}")
        check("run_template 被调用", "run_template" in tool_names, str(tool_names))
        ends = [e for e in events if e["event"] == "tool_end" and e["data"]["tool"] == "run_template"]
        check("run_template tool_end ok", bool(ends) and ends[0]["data"]["status"] == "ok")
        check("artifact 事件产出", "artifact" in sequence)
        check("done 收尾", sequence[-1] == "done")
        if ends:
            done = [e for e in events if e["event"] == "done"][0]["data"]
            conn = pyodbc.connect(
                "DRIVER={ODBC Driver 18 for SQL Server};"
                f"SERVER={env['APP_DB_SERVER']};DATABASE={env['APP_DB_DATABASE']};"
                f"UID={env['APP_DB_USER']};PWD={env['APP_DB_PASSWORD']};"
                "Encrypt=no;TrustServerCertificate=yes;", autocommit=True, timeout=15)
            cur = conn.cursor()
            cur.execute(
                "SELECT COUNT(*) FROM dbo.artifact WHERE session_id = ? AND message_id = ?",
                done["session_id"], done["message_id"])
            check("artifact 落库并回填 message_id", int(cur.fetchone()[0]) >= 1)
            cur.execute(
                "SELECT detail_json FROM dbo.audit_log WHERE action = N'tool.invoke' "
                "AND JSON_VALUE(detail_json, N'$.session_id') = CAST(? AS NVARCHAR(20))",
                done["session_id"])
            audit_rows = cur.fetchall()
            tpl_audit = [json.loads(r[0]) for r in audit_rows
                         if json.loads(r[0]).get("tool") == "run_template"]
            check("tool.invoke(run_template) 审计落行", bool(tpl_audit))
            if tpl_audit:
                check("审计含模板标识与结果码",
                      tpl_audit[0].get("target_object") == "smoke-by-date"
                      and tpl_audit[0].get("result") == "ok")
            conn.close()

        print("[4] 收尾：删除 stand-in 模板（附录 C 正式模板待用户视图就位后注册）")
        resp = client.delete(f"{BASE}/datasources/1/templates/{tid}", headers=admin_headers)
        check("stand-in 模板已删除", resp.status_code == 200)

    print("=" * 68)
    passed = sum(1 for r in results if r)
    print(f"T03 live 断言：{passed}/{len(results)} 通过")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
