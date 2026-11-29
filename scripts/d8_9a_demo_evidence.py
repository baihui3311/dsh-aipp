#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""D8-9a demo 实测留证：使用点用户拉本人 artifact 200（方案 A 线上实证）。

链路：demo 登录（r_user 持 biz:po-tracking:use、无 datasource:read）
→ po-tracking-agent 真实 SSE 对话产出 artifact
→ GET /api/v1/chat/artifacts/{id} → 断言 200 且全量字段齐全
（D8-9a 前：此请求 40301；补遗后：使用点命中放行）。

证据落 logs/d8_9a_demo_artifact_200.log；任一断言失败非零码退出。

运行：cd backend && ../m10agent-venv/Scripts/python.exe ../scripts/d8_9a_demo_evidence.py
环境变量覆盖：QA_BASE_URL（默认 http://localhost:8100）、QA_DEMO_PWD
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import httpx

BASE_URL = os.environ.get("QA_BASE_URL", "http://localhost:8100").rstrip("/")
API = BASE_URL + "/api/v1"
DEMO = {"username": "demo", "password": os.environ.get("QA_DEMO_PWD", "Demo@123")}
TIMEOUT = httpx.Timeout(connect=10.0, read=600.0, write=10.0, pool=10.0)

LINES: list[str] = []


def ev(line: str) -> None:
    print(line, flush=True)
    LINES.append(line)


def parse_sse(raw: str) -> list[dict]:
    events, current = [], None
    for line in raw.splitlines():
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            current = line[len("event:"):].strip()
        elif line.startswith("data:") and current:
            try:
                events.append({"event": current, "data": json.loads(line[len("data:"):].strip())})
            except json.JSONDecodeError:
                pass
            current = None
    return events


def main() -> int:
    with httpx.Client(timeout=TIMEOUT) as client:
        resp = client.post(f"{API}/auth/login", json=DEMO)
        assert resp.status_code == 200, f"demo 登录失败：{resp.status_code} {resp.text[:200]}"
        token = resp.json()["data"]["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        ev("[1/3] demo 登录 200（r_user：biz:po-tracking:use，无 datasource:read）")

        with client.stream(
            "POST", f"{API}/chat/completions",
            json={"agent_code": "po-tracking-agent", "input": "CGDD000005 到哪一步了"},
            headers=headers,
        ) as resp:
            assert resp.status_code == 200, f"对话 HTTP {resp.status_code}"
            raw = "".join(resp.iter_text())
        events = parse_sse(raw)
        artifacts = [e["data"] for e in events if e["event"] == "artifact"]
        assert artifacts, "本轮对话未产出 artifact（LLM 未走工具），请重跑"
        artifact_id = int(artifacts[0]["artifact_id"])
        done = next((e["data"] for e in events if e["event"] == "done"), {})
        ev(f"[2/3] po-tracking-agent 对话 200：artifact_id={artifact_id} "
           f"session_id={done.get('session_id')} message_id={done.get('message_id')}")

        resp = client.get(f"{API}/chat/artifacts/{artifact_id}", headers=headers)
        ev(f"[3/3] GET /chat/artifacts/{artifact_id} → HTTP {resp.status_code}")
        assert resp.status_code == 200, (
            f"D8-9a 失效：使用点用户拉本人 artifact 应 200，实得 "
            f"{resp.status_code} {resp.text[:300]}"
        )
        data = resp.json()["data"]
        assert data["id"] == artifact_id and data["kind"] == "data_table"
        assert isinstance(data["columns"], list) and isinstance(data["rows"], list)
        ev(f"      全量字段：kind={data['kind']} title={data['title']!r} "
           f"row_count={data['row_count']} truncated={data['truncated']} "
           f"columns={len(data['columns'])} rows={len(data['rows'])}")

    ev("[OK] D8-9a demo 实测通过：仅使用点用户拉本人 artifact 200（补遗前 40301）")
    return 0


if __name__ == "__main__":
    try:
        code = main()
    except AssertionError as exc:
        ev(f"[FAIL] {exc}")
        code = 1
    except Exception as exc:  # noqa: BLE001
        ev(f"[FAIL] 执行异常 {type(exc).__name__}: {exc}")
        code = 1
    log = Path(__file__).resolve().parent.parent / "logs" / "d8_9a_demo_artifact_200.log"
    log.write_text("\n".join(LINES) + "\n", encoding="utf-8")
    sys.exit(code)
