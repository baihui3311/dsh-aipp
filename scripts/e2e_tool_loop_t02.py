#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""T02 验收 2/4 实测：真实 DeepSeek 全链路（NSSM 服务 8100，不重启动应用）。

步骤：
  1. admin 登录；erp-main 注册 v_agent_smoke（已 active 则复用）
  2. admin 发数据类问题 → 抓 SSE 全帧存档 logs/t02_e2e_sse_frames.txt
  3. 断言：事件序列 tool_start→tool_end→artifact→delta→done 齐全；
     llm_call_log 每轮一行 round_no 正确、message_id 统一回填、done tokens=各轮合计；
     artifact 落库且 message_id 回填；tool.invoke 审计六要素零行内容零凭据
  4. demo 发数据类问题 → 零 tool 事件且得引导语（A3③/A2③ 对话侧）

用法：python scripts/e2e_tool_loop_t02.py（服务已带 T02 代码运行在 8100）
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


def db_cursor(env: dict):
    conn = pyodbc.connect(
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={env['APP_DB_SERVER']};DATABASE={env['APP_DB_DATABASE']};"
        f"UID={env['APP_DB_USER']};PWD={env['APP_DB_PASSWORD']};"
        "Encrypt=no;TrustServerCertificate=yes;",
        autocommit=True, timeout=15,
    )
    return conn, conn.cursor()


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


def chat_sse(headers: dict, payload: dict) -> list:
    with httpx.Client(timeout=httpx.Timeout(connect=10.0, read=600.0, write=10.0, pool=10.0)) as client:
        with client.stream("POST", f"{BASE}/chat/completions", json=payload, headers=headers) as resp:
            assert resp.status_code == 200, f"chat http {resp.status_code}: {resp.read()[:300]}"
            raw = "".join(resp.iter_text())
    return parse_sse(raw), raw


def main() -> int:
    env = load_env()
    with httpx.Client(timeout=30.0) as client:
        admin = client.post(f"{BASE}/auth/login", json={"username": "admin", "password": "Admin@123"})
        assert admin.status_code == 200, admin.text
        admin_headers = {"Authorization": f"Bearer {admin.json()['data']['access_token']}"}
        demo = client.post(f"{BASE}/auth/login", json={"username": "demo", "password": "Demo@123"})
        demo_headers = {"Authorization": f"Bearer {demo.json()['data']['access_token']}"}

        # 1) erp-main 注册 v_agent_smoke（active 复用，否则注册/重注册）
        conn, cur = db_cursor(env)
        cur.execute(
            "SELECT id, status FROM dbo.datasource_view WHERE datasource_id = 1 "
            "AND view_name = N'dbo.v_agent_smoke' ORDER BY id DESC"
        )
        existing = cur.fetchone()
        if existing and existing[1] == "active":
            vid = existing[0]
            print(f"[1] v_agent_smoke 已注册（vid={vid}），复用")
        else:
            resp = client.post(
                f"{BASE}/datasources/1/views",
                json={"view_name": "dbo.v_agent_smoke", "display_name": "烟测视图",
                      "description": "T02 真实链路验收视图（100 行系统表子集）"},
                headers=admin_headers,
            )
            assert resp.status_code == 200, f"注册视图失败：{resp.text}"
            vid = resp.json()["data"]["id"]
            print(f"[1] v_agent_smoke 注册完成（vid={vid}）")

        # 2) admin 数据问答（真实 DeepSeek，事件序列断言）
        print("[2] admin 数据问答（真实 DeepSeek）…")
        question = f"帮我查一下烟测视图（view_id={vid}）里的数据，前 5 行即可"
        events, raw = chat_sse(admin_headers, {"agent_code": "general-agent", "input": question})
        (LOGS_DIR / "t02_e2e_sse_frames.txt").write_text(raw, encoding="utf-8")
        sequence = [e["event"] for e in events]
        print(f"  事件序列：{' → '.join(sequence)}")

        check("含 tool_start", "tool_start" in sequence)
        check("含 tool_end", "tool_end" in sequence)
        check("tool_end status=ok", any(
            e["event"] == "tool_end" and e["data"]["status"] == "ok" for e in events))
        check("含 artifact 事件（紧跟 tool_end 之后）", any(
            sequence[i] == "tool_end" and i + 1 < len(sequence) and sequence[i + 1] == "artifact"
            for i in range(len(sequence))))
        check("含 delta（助手文字概述）", "delta" in sequence)
        check("done 收尾", sequence[-1] == "done")
        # 时序硬约束：tool_start→tool_end→[artifact]→（下一 tool_start|delta）→done
        order_ok = True
        for i, e in enumerate(events):
            if e["event"] == "tool_end" and i + 1 < len(sequence):
                nxt = sequence[i + 1]
                if nxt not in ("artifact", "tool_start", "delta", "done"):
                    order_ok = False
        check("时序约束 tool_start→tool_end→[artifact]→…→done", order_ok)

        done = [e for e in events if e["event"] == "done"][0]["data"]
        sid, mid = done["session_id"], done["message_id"]
        tool_names = [e["data"]["tool"] for e in events if e["event"] == "tool_start"]
        print(f"  工具调用序列：{tool_names}；done tokens_in={done['tokens_in']} tokens_out={done['tokens_out']}")

        # 3) 库内核验
        print("[3] 库内核验（llm_call_log / artifact / tool 行 / 审计）…")
        cur.execute(
            "SELECT round_no, attempt, status, tokens_in, tokens_out, message_id "
            "FROM dbo.llm_call_log WHERE session_id = ? ORDER BY id", sid)
        logs = cur.fetchall()
        rounds = sorted({int(l[0]) for l in logs})
        check("llm_call_log 覆盖每轮（round_no 1..N）", rounds == list(range(1, len(rounds) + 1)),
              f"rounds={rounds} 行数={len(logs)}")
        check("llm_call_log message_id 统一回填最终 assistant", all(int(l[5] or 0) == mid for l in logs))
        sum_in = sum(int(l[3] or 0) for l in logs if l[2] == "ok")
        sum_out = sum(int(l[4] or 0) for l in logs if l[2] == "ok")
        check("done tokens=各轮 ok 行合计",
              sum_in == done["tokens_in"] and sum_out == done["tokens_out"],
              f"sum=({sum_in},{sum_out}) done=({done['tokens_in']},{done['tokens_out']})")

        cur.execute(
            "SELECT COUNT(*) FROM dbo.chat_message WHERE session_id = ? AND role = N'tool' "
            "AND msg_type = N'tool_call'", sid)
        tool_rows = int(cur.fetchone()[0])
        check("tool 行落库（role='tool'）数量=tool_start 数", tool_rows == len(tool_names),
              f"{tool_rows} vs {len(tool_names)}")

        cur.execute(
            "SELECT id, message_id, rows_count, meta_json FROM dbo.artifact WHERE session_id = ?", sid)
        arts = cur.fetchall()
        check("artifact 已产生", len(arts) >= 1, f"{len(arts)} 个")
        check("artifact.message_id 全部回填", all(int(a[1] or 0) == mid for a in arts))
        if arts:
            meta = json.loads(arts[0][3])
            check("artifact meta 内嵌 columns+rows", bool(meta.get("columns")) and "rows" in meta)

        cur.execute(
            "SELECT detail_json FROM dbo.audit_log WHERE action = N'tool.invoke' "
            "AND JSON_VALUE(detail_json, N'$.session_id') = CAST(? AS NVARCHAR(20))", sid)
        audit_rows = cur.fetchall()
        check("tool.invoke 审计行数=工具执行数", len(audit_rows) == len(tool_names),
              f"{len(audit_rows)} vs {len(tool_names)}")
        six_ok = True
        leak_ok = True
        for (detail_json,) in audit_rows:
            detail = json.loads(detail_json)
            for key in ("session_id", "tool", "args", "datasource", "target_object",
                        "row_count", "truncated", "latency_ms", "result", "operator"):
                if key not in detail:
                    six_ok = False
            if env.get("ERP_PASSWORD") and env["ERP_PASSWORD"] in detail_json:
                leak_ok = False
            if meta.get("rows") and str(meta["rows"][0][0]) in detail_json:
                leak_ok = False
        check("tool.invoke 审计六要素齐全", six_ok)
        check("审计零行内容零凭据", leak_ok)

        # 4) demo 引导语（零工具痕迹）
        print("[4] demo 数据类问题（引导语 + 零 tool 事件）…")
        events2, raw2 = chat_sse(demo_headers, {"agent_code": "general-agent", "input": "查一下最近的采购订单"})
        seq2 = {e["event"] for e in events2}
        demo_text = "".join(e["data"]["content"] for e in events2 if e["event"] == "delta")
        check("demo 零 tool/artifact 事件",
              "tool_start" not in seq2 and "tool_end" not in seq2 and "artifact" not in seq2)
        check("demo 得引导语（未开通权限口径）", "未开通数据查询权限" in demo_text,
              demo_text[:80])
        conn.close()

    print("=" * 68)
    passed = sum(1 for r in results if r)
    print(f"E2E 断言：{passed}/{len(results)} 通过")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
