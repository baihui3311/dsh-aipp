#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""T02 第 1 天 spike：真实 DeepSeek 流式 tool_calls 分帧行为实测（风险 R1 / D4-1）。

实测目标（附录 D-1 待澄清项）：
  1. delta.tool_calls[] 的 index 键稳定性（乱序到达？多 index 并发？）
  2. id / function.name 是否只在首帧出现（无 id 帧形态）
  3. function.arguments 碎片粒度（单帧多大、共几帧、是否合法 JSON 前缀序列）
  4. finish_reason 取值（'tool_calls'？）与 usage 末帧形态
  5. 回填 assistant(tool_calls)+tool 后续轮行为；tools=[] 强制收尾轮行为

产出：
  logs/t02_spike_r1_frames.jsonl  第 1 轮（必触发工具）全量原始帧
  logs/t02_spike_r2_frames.jsonl  回填后续轮全量原始帧
  logs/t02_spike_r3_frames.jsonl  tools=[] 强制收尾轮全量原始帧
  logs/t02_spike_report.txt      聚合分析结论（同时打印 stdout）

用法：python scripts/spike_toolcalls_t02.py（m10agent-venv 内运行；只读 .env，禁改）
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import httpx

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
LOGS_DIR = REPO_ROOT / "logs"

sys.stdout.reconfigure(encoding="utf-8")  # Windows 控制台中文输出


def load_repo_env() -> dict:
    values: dict = {}
    env_path = REPO_ROOT / ".env"
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip('"').strip("'")
    for key in list(values.keys()):
        if key in os.environ:
            values[key] = os.environ[key]
    return values


# §7.2 四工具 schema（与 tool_service 下发生态一致；模板清单注入以占位示例代替）
TOOLS = [
    {"type": "function", "function": {
        "name": "list_views",
        "description": "列出当前可用的已注册数据视图（视图标识、中文名、用途说明）。用户提出数据查询类问题且不确定用哪个视图时，先调用本工具发现视图。",
        "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {
        "name": "get_view_schema",
        "description": "查看指定视图的列结构（列名/数据类型/是否可空）。调用 query_view 前如不了解视图结构，先调用本工具。",
        "parameters": {"type": "object", "properties": {
            "view_id": {"type": "integer", "description": "list_views 返回的视图标识"}},
            "required": ["view_id"]}}},
    {"type": "function", "function": {
        "name": "query_view",
        "description": "查询指定视图的数据（只读）。最多返回 100 行；查询结果会自动以表格卡片完整呈现给用户，你只需基于返回摘要解读。",
        "parameters": {"type": "object", "properties": {
            "view_id": {"type": "integer", "description": "视图标识"},
            "limit": {"type": "integer", "description": "返回行数上限，1-100，默认 20；超过 100 按 100 执行"}},
            "required": ["view_id"]}}},
    {"type": "function", "function": {
        "name": "run_template",
        "description": "执行已注册的 SQL 模板（口径固化的参数化查询）。当前可用模板：\n- code=receive-by-date 名称=按日期区间查收料 用途=按创建日期区间查询收料跟踪记录 参数=[{name=date_from,type=date,required=true},{name=date_to,type=date,required=true}]\n用户问题与某模板用途匹配时优先使用模板；参数按声明类型提供。",
        "parameters": {"type": "object", "properties": {
            "template_code": {"type": "string", "description": "模板编码"},
            "params": {"type": "object", "description": "参数键值对，键为声明的参数名"}},
            "required": ["template_code", "params"]}}},
]

SYSTEM_PROMPT = (
    "你是 M10 Agent 平台的通用智能助理，面向制造业用户提供问答、分析与办公协助。"
    "回答结论先行、条理清晰；不确定时明确说明，不编造数据。\n\n"
    "<!--DS_TOOLS:BEGIN-->\n"
    "【数据查询能力】你可以调用数据查询工具回答数据类问题：先用 list_views 发现可用视图，"
    "必要时用 get_view_schema 查看列结构，再用 query_view 查询；用户问题与某个 SQL 模板用途匹配时，"
    "优先用 run_template 并按要求传参。查询结果会以表格卡片形式完整呈现给用户，你只需基于返回的摘要进行解读和回答。"
    "严禁编造任何数据；工具返回错误时，用自然语言向用户解释原因并给出建议。\n"
    "<!--DS_TOOLS:END-->"
)


def stream_call(env: dict, messages: list, tools, frames_path: Path) -> dict:
    """发起一次流式调用，全量原始帧落 jsonl，返回聚合分析 dict。"""
    url = env["DEEPSEEK_BASE_URL"].rstrip("/") + "/chat/completions"
    payload = {
        "model": env.get("LLM_DEFAULT_MODEL", "deepseek-v4-flash"),
        "messages": messages,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if tools is not None:
        payload["tools"] = tools
    headers = {
        "Authorization": f"Bearer {env['DEEPSEEK_API_KEY']}",
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }
    frames: list = []
    started = time.monotonic()
    with httpx.Client(timeout=httpx.Timeout(connect=10.0, read=60.0, write=10.0, pool=10.0)) as client:
        with client.stream("POST", url, json=payload, headers=headers) as resp:
            assert resp.status_code == 200, f"HTTP {resp.status_code}: {resp.read()[:300]}"
            for line in resp.iter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[len("data:"):].strip()
                if data == "[DONE]":
                    frames.append({"_done_marker": True})
                    break
                frames.append(json.loads(data))
    latency_ms = int((time.monotonic() - started) * 1000)
    frames_path.write_text(
        "\n".join(json.dumps(f, ensure_ascii=False) for f in frames) + "\n",
        encoding="utf-8",
    )

    # ---- 聚合分析 ----
    analysis: dict = {"frame_count": len(frames), "latency_ms": latency_ms}
    tc_frames: list = []          # 含 delta.tool_calls 的帧
    content_parts: list = []
    finish_reasons: list = []
    usage_frames: list = []
    index_seen: list = []         # (index, has_id, has_name, args_len) 逐帧记录
    for frame in frames:
        if frame.get("_done_marker"):
            continue
        if frame.get("usage"):
            usage_frames.append(frame["usage"])
        choices = frame.get("choices") or []
        if not choices:
            continue
        choice = choices[0]
        if choice.get("finish_reason"):
            finish_reasons.append(choice["finish_reason"])
        delta = choice.get("delta") or {}
        if delta.get("content"):
            content_parts.append(delta["content"])
        for item in delta.get("tool_calls") or []:
            tc_frames.append(item)
            fn = item.get("function") or {}
            index_seen.append({
                "index": item.get("index"),
                "has_id": bool(item.get("id")),
                "id": item.get("id"),
                "type": item.get("type"),
                "has_name": bool(fn.get("name")),
                "name": fn.get("name"),
                "args_fragment": fn.get("arguments"),
                "args_len": len(fn.get("arguments") or ""),
            })
    analysis["finish_reasons"] = finish_reasons
    analysis["usage_frames"] = usage_frames
    analysis["content_text"] = "".join(content_parts)
    analysis["content_frame_count"] = len(content_parts)
    analysis["tool_call_frame_count"] = len(tc_frames)
    analysis["per_frame_index_detail"] = index_seen

    # 按 index 聚合（与网关 D4-1 同一算法）
    merged: dict = {}
    order: list = []
    for item in tc_frames:
        idx = item.get("index")
        if idx not in merged:
            merged[idx] = {"id": None, "name": None, "args_parts": []}
            order.append(idx)
        if item.get("id"):
            merged[idx]["id"] = item["id"]
        fn = item.get("function") or {}
        if fn.get("name"):
            merged[idx]["name"] = fn["name"]
        if fn.get("arguments"):
            merged[idx]["args_parts"].append(fn["arguments"])
    aggregated = []
    for idx in order:
        entry = merged[idx]
        args_raw = "".join(entry["args_parts"])
        try:
            parsed = json.loads(args_raw) if args_raw else None
            args_valid = True
        except json.JSONDecodeError:
            parsed = None
            args_valid = False
        aggregated.append({
            "index": idx, "id": entry["id"], "name": entry["name"],
            "args_raw": args_raw, "args_json_valid": args_valid, "args_parsed": parsed,
            "fragment_count": len(entry["args_parts"]),
        })
    analysis["aggregated_tool_calls"] = aggregated
    return analysis


def main() -> int:
    env = load_repo_env()
    if not env.get("DEEPSEEK_API_KEY"):
        print("缺少 DEEPSEEK_API_KEY，无法执行 spike")
        return 1
    LOGS_DIR.mkdir(exist_ok=True)
    report: list = []

    def log(line: str = "") -> None:
        print(line)
        report.append(line)

    log("=" * 72)
    log("T02 spike：DeepSeek 流式 tool_calls 分帧行为实测")
    log(f"model={env.get('LLM_DEFAULT_MODEL')}  time={time.strftime('%Y-%m-%d %H:%M:%S')}")
    log("=" * 72)

    # ---- 第 1 轮：必触发工具的问题 ----
    user_q = "帮我查一下收料数据，先用 list_views 看看有哪些可用视图"
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_q},
    ]
    log(f"\n[R1] 问题：{user_q}")
    r1 = stream_call(env, messages, TOOLS, LOGS_DIR / "t02_spike_r1_frames.jsonl")
    log(f"  帧数={r1['frame_count']}  latency={r1['latency_ms']}ms")
    log(f"  finish_reasons={r1['finish_reasons']}")
    log(f"  usage={r1['usage_frames']}")
    log(f"  content 帧数={r1['content_frame_count']}  前言文本={r1['content_text']!r}")
    log(f"  tool_calls 分帧数={r1['tool_call_frame_count']}")
    for d in r1["per_frame_index_detail"]:
        log(f"    frame: index={d['index']} has_id={d['has_id']} id={d['id']} "
            f"has_name={d['has_name']} name={d['name']} args_len={d['args_len']} "
            f"args={d['args_fragment']!r}")
    log("  聚合结果：")
    for tc in r1["aggregated_tool_calls"]:
        log(f"    index={tc['index']} id={tc['id']} name={tc['name']} "
            f"fragments={tc['fragment_count']} args_valid={tc['args_json_valid']}")
        log(f"      args_raw={tc['args_raw']!r}")

    # ---- 第 2 轮：回填 assistant(tool_calls) + tool 结果后续轮 ----
    if r1["aggregated_tool_calls"]:
        first = r1["aggregated_tool_calls"][0]
        assistant_msg = {
            "role": "assistant",
            "content": r1["content_text"] or None,
            "tool_calls": [{
                "id": first["id"],
                "type": "function",
                "function": {"name": first["name"], "arguments": first["args_raw"]},
            }],
        }
        tool_result = json.dumps({
            "status": "ok",
            "views": [{"view_id": 11, "view_name": "dbo.v_agent_receive_tracking",
                       "display_name": "收料跟踪", "description": "收料单业务可读子集"}],
        }, ensure_ascii=False)
        messages2 = messages + [
            assistant_msg,
            {"role": "tool", "tool_call_id": first["id"], "content": tool_result},
        ]
        log("\n[R2] 回填 list_views 结果后续轮（期望：再要 get_view_schema/query_view 或直接作答）")
        r2 = stream_call(env, messages2, TOOLS, LOGS_DIR / "t02_spike_r2_frames.jsonl")
        log(f"  帧数={r2['frame_count']}  latency={r2['latency_ms']}ms")
        log(f"  finish_reasons={r2['finish_reasons']}  usage={r2['usage_frames']}")
        log(f"  content 帧数={r2['content_frame_count']}  文本={r2['content_text'][:200]!r}")
        log(f"  tool_calls 分帧数={r2['tool_call_frame_count']}")
        for d in r2["per_frame_index_detail"]:
            log(f"    frame: index={d['index']} has_id={d['has_id']} "
                f"name={d['name']} args_len={d['args_len']} args={d['args_fragment']!r}")
        for tc in r2["aggregated_tool_calls"]:
            log(f"    聚合: index={tc['index']} id={tc['id']} name={tc['name']} "
                f"fragments={tc['fragment_count']} args_valid={tc['args_json_valid']} "
                f"args={tc['args_raw']!r}")

        # ---- 第 3 轮：tools=[] 强制收尾（D4-2 第 4 轮物理保障） ----
        if r2["aggregated_tool_calls"]:
            second = r2["aggregated_tool_calls"][0]
            messages3 = messages2 + [
                {"role": "assistant", "content": r2["content_text"] or None,
                 "tool_calls": [{"id": second["id"], "type": "function",
                                 "function": {"name": second["name"], "arguments": second["args_raw"]}}]},
                {"role": "tool", "tool_call_id": second["id"],
                 "content": json.dumps({"status": "ok", "columns": [{"name": "收料单号", "data_type": "nvarchar"}],
                                        "row_count": 0, "rows": []}, ensure_ascii=False)},
            ]
        else:
            messages3 = messages2
        log("\n[R3] tools=[] 强制收尾轮（附录 D-4 假设实证：应返回纯文本）")
        r3 = stream_call(env, messages3, [], LOGS_DIR / "t02_spike_r3_frames.jsonl")
        log(f"  帧数={r3['frame_count']}  latency={r3['latency_ms']}ms")
        log(f"  finish_reasons={r3['finish_reasons']}  usage={r3['usage_frames']}")
        log(f"  tool_calls 分帧数={r3['tool_call_frame_count']}（应为 0）")
        log(f"  纯文本={r3['content_text'][:300]!r}")

    (LOGS_DIR / "t02_spike_report.txt").write_text("\n".join(report) + "\n", encoding="utf-8")
    print(f"\n报告与帧存档已写入 logs/：t02_spike_r1/r2/r3_frames.jsonl + t02_spike_report.txt")
    return 0


if __name__ == "__main__":
    sys.exit(main())
