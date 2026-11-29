"""迭代 7 T03 延迟对照（N3 初步，主理人亲执）：8100 在线对话首 token 时延，
管道空转 vs 本地 bge-m3 嵌入满载各 3 次取中位数。

运行：cd backend && CODEBUDDY_SAFE_DELETE_ENABLED=0 PYTHONPATH= \
  ../m10agent-venv/Scripts/python.exe ../scripts/latency_kb_t03.py
"""
from __future__ import annotations

import json
import statistics
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

import httpx  # noqa: E402

BASE = "http://127.0.0.1:8100/api/v1"
EVIDENCE: list[str] = []


def ev(line: str) -> None:
    print(line)
    EVIDENCE.append(line)


def login() -> str:
    r = httpx.post(f"{BASE}/auth/login", json={"username": "demo", "password": "Demo@123"}, timeout=15)
    r.raise_for_status()
    return r.json()["data"]["access_token"]


def first_token_ms(token: str) -> float:
    """发起一轮对话，测首 SSE 数据帧到达时延（读完首帧即断开，不消耗完整回答）。"""
    t0 = time.perf_counter()
    with httpx.stream(
        "POST", f"{BASE}/chat/completions",
        json={"agent_code": "general-agent", "input": "你好"},
        headers={"Authorization": f"Bearer {token}"}, timeout=60,
    ) as resp:
        resp.raise_for_status()
        for _ in resp.iter_bytes():
            return (time.perf_counter() - t0) * 1000
    return (time.perf_counter() - t0) * 1000


def burn_embedding(stop: threading.Event) -> None:
    """后台线程：bge-m3 持续嵌入批次，模拟管道满载（与管道同款推理负载）。"""
    from app.services.kb_embedding_service import embedding_service
    text = "制造业数字化转型的知识库检索增强生成管道负载测试语料。" * 8
    while not stop.is_set():
        embedding_service.embed([text] * 32)


def main() -> int:
    token = login()
    ev("[login] demo 登录成功")

    idle: list[float] = []
    for i in range(3):
        ms = first_token_ms(token)
        idle.append(ms)
        ev(f"[空转 {i+1}/3] 首 token 时延 = {ms:.0f}ms")
        time.sleep(3)

    stop = threading.Event()
    th = threading.Thread(target=burn_embedding, args=(stop,), daemon=True)
    th.start()
    time.sleep(2)  # 负载预热
    loaded: list[float] = []
    try:
        for i in range(3):
            ms = first_token_ms(token)
            loaded.append(ms)
            ev(f"[满载 {i+1}/3] 首 token 时延 = {ms:.0f}ms")
            time.sleep(3)
    finally:
        stop.set()
        th.join(timeout=10)

    mi, ml = statistics.median(idle), statistics.median(loaded)
    ev(f"[对照] 空转中位数={mi:.0f}ms 满载中位数={ml:.0f}ms 差值={ml-mi:+.0f}ms"
       f"（{'不劣化' if ml <= mi * 1.2 else '有劣化，T06 正式演练复核'}，±20% 口径）")
    log = Path(__file__).resolve().parent.parent / "logs" / "latency_kb_t03.log"
    log.write_text("\n".join(EVIDENCE) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
