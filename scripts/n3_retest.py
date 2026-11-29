# -*- coding: utf-8 -*-
"""N3 大样本复测（遗留收口 / QA P2③）：n=30 三对照组复核「管道期对话延迟不劣化」裁定。

三组：
  A DeepSeek 直连对照组（剥离平台与管道，云端抖动基线）
  B 平台空转组（管道 idle）
  C 平台嵌入满载组（本地 burn 线程持续嵌入，同 D6 口径）

指标：首 token 时延（SSE 首帧 / 直连首 chunk），各组 n=30；
判定口径同附录 D 第 9 条：C 组中位 ≤ B 组中位 ×1.2 判「不劣化」；
A 组用于区分「平台/管道引入」与「云端抖动主导」。

用法：m10agent-venv\\Scripts\\python.exe scripts\\n3_retest.py
环境：8100 在线服务运行中；限流纪律——平台组每发间隔 3s，直连组 1s。
"""
from __future__ import annotations

import json
import statistics
import sys
import threading
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.core.config import settings  # noqa: E402

BASE_URL = "http://localhost:8100"
N = 30
LOG = Path(__file__).resolve().parent.parent / "logs" / f"n3_retest_{time.strftime('%Y%m%d_%H%M%S')}.log"


def ev(line: str) -> None:
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def platform_first_token_ms(client: httpx.Client, token: str) -> float:
    """平台 SSE 首 token 时延（同 D6 口径：首帧即断）。"""
    t0 = time.perf_counter()
    with client.stream(
        "POST",
        f"{BASE_URL}/api/v1/chat/completions",
        json={"agent_code": "general-agent", "input": "你好"},
        headers={"Authorization": f"Bearer {token}"},
        timeout=httpx.Timeout(10.0, read=60.0),
    ) as resp:
        if resp.status_code != 200:
            raise RuntimeError(f"平台对话非 200：{resp.status_code}")
        for _ in resp.iter_bytes():
            return (time.perf_counter() - t0) * 1000
    return (time.perf_counter() - t0) * 1000


def direct_first_token_ms(client: httpx.Client) -> float:
    """DeepSeek 直连首 chunk 时延（OpenAI 兼容流式）。"""
    t0 = time.perf_counter()
    with client.stream(
        "POST",
        f"{settings.deepseek_base_url}/chat/completions",
        json={
            "model": settings.llm_default_model,
            "messages": [{"role": "user", "content": "你好"}],
            "stream": True,
            "max_tokens": 8,
        },
        headers={"Authorization": f"Bearer {settings.deepseek_api_key}"},
        timeout=httpx.Timeout(10.0, read=60.0),
    ) as resp:
        if resp.status_code != 200:
            raise RuntimeError(f"直连非 200：{resp.status_code}")
        for chunk in resp.iter_bytes():
            if b"content" in chunk:
                return (time.perf_counter() - t0) * 1000
    return (time.perf_counter() - t0) * 1000


def burn(stop: threading.Event) -> None:
    """嵌入满载（同 D6：本地 bge-m3 持续批嵌入）。"""
    from app.services.kb_embedding_service import embedding_service

    text = "制造业数字化转型知识库检索增强生成管道负载对照语料。" * 8
    while not stop.is_set():
        embedding_service.embed([text] * 32)


def run_group(name: str, fn, interval: float) -> list:
    pts: list = []
    errors = 0
    for i in range(N):
        try:
            pts.append(fn())
        except Exception as exc:  # noqa: BLE001
            errors += 1
            ev(f"  [{name}] 第{i + 1}发异常：{exc}")
        time.sleep(interval)
    ev(f"  [{name}] 有效样本 {len(pts)}/{N}，异常 {errors}")
    return pts


def summarize(name: str, pts: list) -> str:
    pts_sorted = sorted(pts)
    p90 = pts_sorted[int(len(pts_sorted) * 0.9) - 1] if pts_sorted else 0
    return (
        f"{name}：n={len(pts)} 中位={statistics.median(pts):.0f}ms "
        f"均值={statistics.mean(pts):.0f}ms p90={p90:.0f}ms "
        f"min={min(pts):.0f} max={max(pts):.0f}"
    )


def main() -> int:
    ev(f"N3 大样本复测启动 n={N}/组 {time.strftime('%F %T')}")
    if not settings.deepseek_api_key:
        ev("FATAL: deepseek_api_key 未配置")
        return 1

    with httpx.Client() as client:
        # ---- A 组：DeepSeek 直连对照 ----
        ev("== A 组：DeepSeek 直连对照（云端抖动基线）==")
        a_pts = run_group("A-直连", lambda: direct_first_token_ms(client), 1.0)

        # 平台登录（demo）
        login = client.post(
            f"{BASE_URL}/api/v1/auth/login",
            json={"username": "demo", "password": "Demo@123"},
            timeout=15,
        )
        login.raise_for_status()
        token = login.json()["data"]["access_token"]

        # ---- B 组：平台空转 ----
        ev("== B 组：平台空转（管道 idle）==")
        b_pts = run_group("B-空转", lambda: platform_first_token_ms(client, token), 3.0)

        # ---- C 组：平台嵌入满载 ----
        ev("== C 组：平台嵌入满载（burn 线程）==")
        stop = threading.Event()
        th = threading.Thread(target=burn, args=(stop,), daemon=True)
        th.start()
        time.sleep(2)
        try:
            c_pts = run_group("C-满载", lambda: platform_first_token_ms(client, token), 3.0)
        finally:
            stop.set()
            th.join(timeout=10)

    ev("")
    ev("== 数据汇总 ==")
    ev(f"A 原始={json.dumps([round(x) for x in a_pts])}")
    ev(f"B 原始={json.dumps([round(x) for x in b_pts])}")
    ev(f"C 原始={json.dumps([round(x) for x in c_pts])}")
    ev(summarize("A 直连", a_pts))
    ev(summarize("B 空转", b_pts))
    ev(summarize("C 满载", c_pts))

    mb, mc = statistics.median(b_pts), statistics.median(c_pts)
    ratio = mc / mb if mb else 0
    verdict = "不劣化" if mc <= mb * 1.2 else "超 +20% 阈值"
    ev(
        f"判定：C/B={ratio - 1:+.1%}（±20% 口径 → {verdict}）；"
        f"平台附加延迟（B 中位 − A 中位）={mb - statistics.median(a_pts):+.0f}ms"
    )
    ev(f"日志：{LOG}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
