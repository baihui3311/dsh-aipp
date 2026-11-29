#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""本地 OpenAI 兼容 mock LLM 服务（迭代 2 / T05，D2-12 故障注入用）。

用途（PRD A2②③ 演练）：替代真实 DeepSeek，注入超时 / key 失效 / 限流 / 5xx /
慢速 delta 等故障，验证 llm_gateway 错误分类与 chat_service 重试回退链。
全程不改动仓库根只读 .env——通过「环境变量覆盖 DEEPSEEK_BASE_URL 指向本服务」
生效（pydantic-settings 环境变量优先于 .env，D2-12）。

行为模型（--modes / MOCK_LLM_MODES，逗号分隔 model:behavior，* 为通配兜底）：
  ok       正常流式：逐字 delta + 末帧 usage（prompt=128/completion=字数）+ [DONE]
  nousage  正常流式但末帧不带 usage（验证 estimated=1 字符估算兜底，D2-5）
  slow     正常流式，delta 间隔 --delta-interval 秒（验证 15s 心跳帧，风险 R1）
  timeout  建立连接后挂起 3600s 不发任何字节（客户端 read 30s 超时触发）
  401      立即返回 401（auth_failed，key 失效演练）
  429      立即返回 429（rate_limited，限流演练）
  500      立即返回 500（server，上游 5xx 演练）

迭代 4 tool_calls 回放模式（D4-1/R1，以 T02 spike 实录帧为蓝本 logs/t02_spike_r*.jsonl）：
  toolonce  单轮工具：请求 messages 无 role='tool' → 前言 delta + tool_calls 分帧
            （id/name 仅首帧、arguments 按实录碎片化）+ finish_reason='tool_calls'；
            含 role='tool'（结果已回填）→ 纯文本总结轮（finish_reason='stop'）
  toolloop  连续 4 轮要工具（A3① 演练）：只要请求带 tools 非空且 role='tool' 数 <4，
            无条件再要 query_view；tools=[]（强制收尾轮，D4-2）→ 输出含 DSML 伪调用
            块的文本（spike R3 实录形态，验证服务端清洗）+ finish_reason='stop'
            ※ 两种模式均回放真实帧序：前言 content 帧 → tool_calls 分帧 → finish 帧

用法：
  python scripts/mock_llm_server.py --port 8399 --modes "deepseek-v4-flash:timeout,deepseek-v4-pro:ok"
  python scripts/mock_llm_server.py --modes "*:toolloop"   # A3① 连续 4 轮强制收尾演练
  服务侧生效（NSSM 托管时）：
    nssm set m10agent-api AppEnvironmentExtra DEEPSEEK_BASE_URL=http://127.0.0.1:8399/v1
    nssm restart m10agent-api
  演练完毕恢复（清空覆盖即回真实 DeepSeek）：
    nssm set m10agent-api AppEnvironmentExtra
    nssm restart m10agent-api

依赖：纯标准库（Python 依赖零新增，D2-1 顺延）。每次请求一行日志落 stdout（演练留痕）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Windows 控制台默认 GBK，统一 UTF-8 输出（与仓库脚本同口径）
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

_VALID_BEHAVIORS = {"ok", "nousage", "slow", "timeout", "401", "429", "500", "toolonce", "toolloop"}

# 各故障形态的 OpenAI 兼容错误响应体（对齐 DeepSeek 错误格式）
_ERROR_BODIES = {
    "401": (401, {"error": {"message": "Invalid API key provided", "type": "authentication_error", "code": "invalid_api_key"}}),
    "429": (429, {"error": {"message": "Rate limit reached", "type": "rate_limit_error", "code": "rate_limit_exceeded"}}),
    "500": (500, {"error": {"message": "Internal server error", "type": "server_error", "code": "internal_error"}}),
}

_ANSWER = "这是 mock 智能体的流式回答：故障注入演练链路正常。"


def parse_modes(spec: str) -> dict:
    """解析 "model:behavior,..." 为字典；校验 behavior 合法。"""
    modes: dict = {}
    for item in spec.split(","):
        item = item.strip()
        if not item:
            continue
        model, sep, behavior = item.partition(":")
        if not sep or behavior not in _VALID_BEHAVIORS:
            raise ValueError(f"非法 modes 项：{item!r}（behavior 须为 {sorted(_VALID_BEHAVIORS)}）")
        modes[model.strip()] = behavior
    return modes


class MockState:
    """服务状态：行为表 + delta 间隔 + 请求计数（演练断言用）。"""

    def __init__(self, modes: dict, delta_interval: float) -> None:
        self.modes = modes
        self.delta_interval = delta_interval
        self.counts: dict = {}
        self.lock = threading.Lock()

    def behavior_for(self, model: str) -> str:
        return self.modes.get(model, self.modes.get("*", "ok"))

    def record(self, model: str, behavior: str) -> int:
        with self.lock:
            key = f"{model}:{behavior}"
            self.counts[key] = self.counts.get(key, 0) + 1
            return self.counts[key]


def sse_chunk(model: str, content: str) -> bytes:
    chunk = {
        "id": "chatcmpl-mock",
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": model,
        "choices": [{"index": 0, "delta": {"content": content}, "finish_reason": None}],
    }
    return f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode("utf-8")


def sse_usage_chunk(model: str, completion_chars: int) -> bytes:
    chunk = {
        "id": "chatcmpl-mock",
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": model,
        "choices": [],
        "usage": {"prompt_tokens": 128, "completion_tokens": completion_chars,
                  "total_tokens": 128 + completion_chars},
    }
    return f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode("utf-8")


# ---------------------------------------------------------------------------
# 迭代 4：tool_calls 回放（以 T02 spike 实录帧为蓝本，D4-1/R1）
# ---------------------------------------------------------------------------

_MOCK_CALL_ID = "call_00_mockreplay1234567890ab"


def _sse_chunk_obj(model: str, delta: dict, finish_reason=None) -> bytes:
    chunk = {
        "id": "chatcmpl-mock",
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": model,
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
    }
    return f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode("utf-8")


def tool_call_frames(model: str, tool: str, args_text: str, preamble: str) -> list:
    """构造一轮 tool_calls 分帧（spike 实录形态）：
    前言 content 帧 → 首帧（id+type+name，arguments=''）→ arguments 逐片碎帧
    （含 1 字符碎片，复刻实录 '{"view_id": 11}' 拆 8 帧的粒度）→ finish='tool_calls'。
    """
    frames = [_sse_chunk_obj(model, {"content": preamble})]
    frames.append(_sse_chunk_obj(model, {
        "tool_calls": [{
            "index": 0, "id": _MOCK_CALL_ID, "type": "function",
            "function": {"name": tool, "arguments": ""},
        }],
    }))
    # 碎片化：前 3 片逐字符，其后按 2~3 字符切片（覆盖极细粒度）
    fragments = list(args_text[:3])
    rest = args_text[3:]
    while rest:
        fragments.append(rest[:3])
        rest = rest[3:]
    for fragment in fragments:
        frames.append(_sse_chunk_obj(model, {
            "tool_calls": [{"index": 0, "function": {"arguments": fragment}}],
        }))
    frames.append(_sse_chunk_obj(model, {}, finish_reason="tool_calls"))
    return frames


def tool_replay_frames(model: str, behavior: str, payload: dict) -> list:
    """按请求上下文决定回放帧序列（toolonce / toolloop）。"""
    messages = payload.get("messages") or []
    tools = payload.get("tools")
    tool_results = sum(1 for m in messages if m.get("role") == "tool")

    # tools=[] 强制收尾轮（D4-2）：toolloop 输出含 DSML 伪调用块的文本
    # （spike R3 实录协议外形态，验证服务端 _strip_dsml 清洗）；toolonce 给纯文本
    if isinstance(tools, list) and not tools:
        if behavior == "toolloop":
            text = (
                "基于已查询到的数据，为您总结如下：收料数据已在上方表格完整呈现。\n\n"
                "<｜｜DSML｜｜tool_calls>\n"
                "<｜｜DSML｜｜invoke name=\"query_view\">\n"
                "<｜｜DSML｜｜parameter name=\"view_id\" string=\"false\">11</｜｜DSML｜｜parameter>\n"
                "</｜｜DSML｜｜invoke>\n"
                "</｜｜DSML｜｜tool_calls>"
            )
        else:
            text = "基于查询结果：数据已在表格卡片中完整呈现，以上为简要解读。"
        return [
            _sse_chunk_obj(model, {"content": text}),
            _sse_chunk_obj(model, {}, finish_reason="stop"),
        ]

    # toolloop：role='tool' 数 <4 无条件再要工具（A3① 连续 4 轮演练）
    # toolonce：仅首轮要工具（无 tool 结果时），其后纯文本总结
    want_tool = tool_results < 4 if behavior == "toolloop" else tool_results == 0
    if want_tool and tools:
        args = json.dumps({"view_id": 11, "limit": 20}, ensure_ascii=False)
        return tool_call_frames(model, "query_view", args, "好的，我先调用 query_view 查询视图数据。")
    return [
        _sse_chunk_obj(model, {"content": "查询完成，结果已以表格卡片呈现，以上是数据解读。"}),
        _sse_chunk_obj(model, {}, finish_reason="stop"),
    ]


class MockHandler(BaseHTTPRequestHandler):
    state: MockState  # 由工厂注入（类属性）

    def log_message(self, fmt: str, *args) -> None:  # 屏蔽默认访问日志（自定义一行式）
        pass

    def _log(self, text: str) -> None:
        print(f"[mock-llm {time.strftime('%H:%M:%S')}] {text}", flush=True)

    def do_POST(self) -> None:  # noqa: N802（BaseHTTPRequestHandler 命名）
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self.send_error(404, "not found")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            self.send_error(400, "bad request")
            return

        model = str(payload.get("model", "unknown"))
        behavior = self.state.behavior_for(model)
        nth = self.state.record(model, behavior)
        self._log(f"#{nth} model={model} behavior={behavior}")

        # ---- 即时错误形态 ----
        if behavior in _ERROR_BODIES:
            status, body = _ERROR_BODIES[behavior]
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        # ---- 超时形态：挂起不发字节（客户端 read 超时触发）----
        if behavior == "timeout":
            time.sleep(3600)  # 客户端必然先于此时长放弃（read 30s / 总预算 120s）
            return

        # ---- tool_calls 回放形态（迭代 4，toolonce / toolloop）----
        if behavior in ("toolonce", "toolloop"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            try:
                frames = tool_replay_frames(model, behavior, payload)
                for frame in frames:
                    self.wfile.write(frame)
                    self.wfile.flush()
                self.wfile.write(sse_usage_chunk(model, 64))
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                self._log(f"客户端中断（model={model}）")
            return

        # ---- 流式形态（ok / nousage / slow）----
        interval = self.state.delta_interval if behavior == "slow" else min(self.state.delta_interval, 0.05)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            for ch in _ANSWER:
                self.wfile.write(sse_chunk(model, ch))
                self.wfile.flush()
                if interval > 0:
                    time.sleep(interval)
            if behavior != "nousage":
                self.wfile.write(sse_usage_chunk(model, len(_ANSWER)))
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            self._log(f"客户端中断（model={model}）")


def main() -> int:
    parser = argparse.ArgumentParser(description="OpenAI 兼容 mock LLM 服务（故障注入演练）")
    parser.add_argument("--port", type=int, default=int(os.environ.get("MOCK_LLM_PORT", "8399")))
    parser.add_argument(
        "--modes",
        default=os.environ.get("MOCK_LLM_MODES", "*:ok"),
        help='行为表，如 "deepseek-v4-flash:timeout,deepseek-v4-pro:ok" 或 "*:401"',
    )
    parser.add_argument(
        "--delta-interval",
        type=float,
        default=float(os.environ.get("MOCK_LLM_DELTA_INTERVAL", "0.05")),
        help="slow 形态 delta 间隔秒（>15 可验证心跳帧）",
    )
    args = parser.parse_args()

    modes = parse_modes(args.modes)
    MockHandler.state = MockState(modes, args.delta_interval)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), MockHandler)
    print(f"[mock-llm] listening on http://127.0.0.1:{args.port}/v1/chat/completions")
    print(f"[mock-llm] modes={modes} delta_interval={args.delta_interval}s")
    print("[mock-llm] 生效方式：DEEPSEEK_BASE_URL=http://127.0.0.1:%d/v1（环境变量覆盖，不动 .env）" % args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("[mock-llm] stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
