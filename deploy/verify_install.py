#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""部署实装验证：health → admin 登录 → 对话 SSE 首帧（隔离环境 8200）。

用法：<venv>\Scripts\python.exe deploy\verify_install.py --base-url http://localhost:8200
退出码 0=全过；打印各步骤结果供验证报告引用。
"""
from __future__ import annotations

import argparse
import json
import sys
import time

import httpx


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://localhost:8200")
    args = parser.parse_args()
    base = args.base_url.rstrip("/")
    results = []

    with httpx.Client(base_url=base, timeout=30.0) as client:
        # 1) health
        r = client.get("/health")
        ok1 = r.status_code == 200
        results.append(("health 200", ok1, f"status={r.status_code} body={r.text[:120]}"))
        if not ok1:
            return report(results)

        # 2) admin 登录
        r = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin@123"})
        ok2 = r.status_code == 200
        detail = f"status={r.status_code}"
        token = None
        if ok2:
            body = r.json()
            data = body.get("data") or {}
            token = data.get("access_token")
            detail += f" code={body.get('code')} must_change_pwd={data.get('user', {}).get('must_change_pwd')} token={'有' if token else '无'}"
        results.append(("admin 登录 200", ok2 and bool(token), detail))
        if not token:
            return report(results)

        # 3) 对话 SSE 首帧
        headers = {"Authorization": f"Bearer {token}"}
        t0 = time.monotonic()
        first_frame = None
        frame_kind = None
        try:
            with client.stream(
                "POST", "/api/v1/chat/completions",
                json={"agent_code": "general-agent", "input": "你好，请用一句话介绍你自己。"},
                headers=headers, timeout=60.0,
            ) as resp:
                ok3status = resp.status_code == 200
                ctype = resp.headers.get("content-type", "")
                if ok3status:
                    for line in resp.iter_lines():
                        if line.strip():
                            first_frame = line
                            frame_kind = line.split(":", 1)[0] if ":" in line else line[:20]
                            break
                elapsed = time.monotonic() - t0
                ok3 = ok3status and first_frame is not None
                results.append((
                    "对话 SSE 首帧",
                    ok3,
                    f"status={resp.status_code} content-type={ctype} 首帧={frame_kind} "
                    f"首帧耗时={elapsed:.1f}s 帧内容={str(first_frame)[:100]}",
                ))
        except Exception as exc:  # noqa: BLE001
            results.append(("对话 SSE 首帧", False, f"{type(exc).__name__}: {exc}"))

    return report(results)


def report(results) -> int:
    all_ok = True
    for label, ok, detail in results:
        all_ok = all_ok and ok
        print(f"[{'PASS' if ok else 'FAIL'}] {label}：{detail}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
