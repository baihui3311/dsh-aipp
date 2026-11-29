"""LLM 网关：OpenAI 协议薄封装（D2-1——不引入 LiteLLM，httpx 流式直连，零新增依赖）。

职责：
- httpx AsyncClient 流式调用 OpenAI 兼容 ``POST {base_url}/chat/completions``（DeepSeek）
- 请求携带 ``stream_options.include_usage=true``，从末帧 chunk 提取 usage；
  usage 缺失时按字符估算兜底（est = ceil(chars/2)，D2-5）并标记 estimated=True
- 失败分类为脱敏枚举 LlmErrorType（timeout/rate_limited/auth_failed/bad_request/server/unknown）
- 超时预算分级（config.py）：connect 5s / read 30s / 单次调用总预算 120s

迭代 4（D4-1）tools/tool_calls 扩展（零新增依赖，DeepSeek 原生兼容 OpenAI tools 参数）：
- 请求侧：可选 ``tools`` 参数，非 None 即序列化进 payload（含 tools=[] 强制收尾形态，
  D4-2）；tools=None 不下发该字段（无 datasource:read 用户模型根本没机会产生 tool_call）
- 响应侧：tool_calls 分帧宽容聚合——chunk 的 delta.tool_calls[] 每项带 index，
  id/function.name 只在首帧出现，function.arguments 为逐帧 JSON 文本碎片；
  按 index 键聚合 {id, name, args_parts}，末帧拼接得完整 arguments 字符串
- arguments JSON 解析不在网关做（交 tool_service 统一校验，失败走结构化错误回填，D4-1③）

spike 实录（2026-08-30，deepseek-v4-flash，logs/t02_spike_r1/r2/r3_frames.jsonl）：
- index 键每帧稳定携带；id/name 仅首帧（call_00_xxx 形态），后续帧均无 id 无 name
- arguments 碎片化极细：{"view_id": 11} 被拆 8 帧（含 1 字符碎片 '{'、'"'、'view'…）
- finish_reason：要工具轮='tool_calls'、纯文本轮='stop'；usage 末帧两种轮次均正常
- 要工具轮 content 前言先于 tool_calls 帧到达（调用方照常透传，产品允许行为，D4-1④）
- delta.reasoning_content（推理帧）忽略不聚合（与既有行为一致）
- ⚠ 推理帧会不断"喂活"HTTP 读超时但不计 content——推理型通道可能光思考不输出
  空转到底（2026-09-12 glm-flash 实证：报告轮 300s 零正文被总预算掐断）。防御：
  content-idle 超时（相邻 content delta 间隔上限，settings.llm_content_idle_timeout_seconds，
  默认 120s）——超过即按 TIMEOUT 失败回重试链，归类 timeout（可重试语义不变）
- ⚠ 协议外发现：tools=[] 收尾轮模型仍想调工具时会以**文本形式输出 DSML 伪调用**
  （<｜｜DSML｜｜tool_calls>…），不产生结构化 tool_calls 帧——聚合器天然免疫；
  DSML 文本清洗在 chat_service 强制收尾分支完成（见该处注释）

敏感红线（共享约定 9）：API key、供应商原始报错、堆栈只进本模块服务端日志；
向上只抛 LlmCallError（脱敏枚举 + 无敏感信息的 detail），绝不携带 key/堆栈/原始报文体。

扩展点（D2-1）：网关接口按"消息列表进、delta 流+用量出"抽象；未来接第二家
非 OpenAI 兼容供应商时以 LiteLLM 替换本实现层，调用方（chat_service）零改动。
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Awaitable, Callable, Dict, List, Optional

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

__all__ = [
    "LlmErrorType",
    "LlmCallError",
    "LlmUsage",
    "StreamResult",
    "ToolCall",
    "est_tokens",
    "stream_chat_completion",
]


class LlmErrorType(str, Enum):
    """错误分类脱敏枚举（与 llm_call_log.error_type 的 CHECK 约束一一对应）。"""

    TIMEOUT = "timeout"
    RATE_LIMITED = "rate_limited"
    AUTH_FAILED = "auth_failed"
    BAD_REQUEST = "bad_request"
    SERVER = "server"
    UNKNOWN = "unknown"


class LlmCallError(Exception):
    """网关调用失败：只携带脱敏枚举与无敏感信息的 detail（供服务端日志）。"""

    def __init__(self, error_type: LlmErrorType, detail: str = "") -> None:
        super().__init__(f"{error_type.value}: {detail}")
        self.error_type = error_type
        self.detail = detail


@dataclass(frozen=True)
class LlmUsage:
    """一次调用的 token 计量。estimated=True 表示 usage 缺失走字符估算（D2-5）。"""

    prompt_tokens: int
    completion_tokens: int
    estimated: bool = False


@dataclass(frozen=True)
class ToolCall:
    """一次工具调用（分帧聚合终态，D4-1）。

    arguments_raw 为拼接后的完整 arguments JSON 文本（未解析——解析与校验
    归 tool_service，失败走结构化错误回填）。
    """

    id: str
    name: str
    arguments_raw: str


@dataclass(frozen=True)
class StreamResult:
    """流式调用成功结果：全文 + 计量 + 延迟（请求发出→流结束毫秒）+ 工具调用清单。

    tool_calls 非空 = 本轮模型要求调工具（finish_reason='tool_calls' 或聚合到
    分帧，宽容判定）；空列表 = 纯文本终轮。finish_reason 取末帧 choices[0] 的
    原始值（'stop'/'tool_calls'/'length'/None——DSH 对照 P0-1：'length'=max_tokens
    剪尾，调用方据此做断点续写；None=供应商未回传，按不截断处理）。
    """

    text: str
    usage: LlmUsage
    latency_ms: int
    tool_calls: List[ToolCall] = field(default_factory=list)
    finish_reason: Optional[str] = None


# on_delta 回调：每收到一个上游 delta 文本片段即 await 调用一次
OnDelta = Callable[[str], Awaitable[None]]


def est_tokens(text: str) -> int:
    """token 估算：est = ceil(unicode_chars / 2)（中文保守上界，D2-6）。"""
    return math.ceil(len(text) / 2)


def _estimate_usage(messages: list, text: str) -> "LlmUsage":
    """usage 缺失 → 字符估算兜底，保证计量字段非 NULL（D2-5）。
    content 可为多模态数组（2026-10-17 视觉输入）：文本段参与估算，图片项
    按每张 1000 tokens 计（真实用量以响应 usage 为准）。
    """
    prompt_est = 0
    for m in messages:
        c = m.get("content")
        if isinstance(c, str):
            prompt_est += est_tokens(c)
        elif isinstance(c, list):
            prompt_est += sum(
                est_tokens(p.get("text", ""))
                for p in c if isinstance(p, dict) and p.get("type") == "text"
            )
            prompt_est += 1000 * sum(
                1 for p in c if isinstance(p, dict) and p.get("type") == "image_url"
            )
    return LlmUsage(
        prompt_tokens=prompt_est,
        completion_tokens=est_tokens(text),
        estimated=True,
    )


def _classify_http_status(status_code: int) -> LlmErrorType:
    """HTTP 状态码 → 脱敏错误枚举（D2-4 可重试判定的输入）。"""
    if status_code in (401, 403):
        return LlmErrorType.AUTH_FAILED
    if status_code == 429:
        return LlmErrorType.RATE_LIMITED
    if 400 <= status_code < 500:
        return LlmErrorType.BAD_REQUEST
    if status_code >= 500:
        return LlmErrorType.SERVER
    return LlmErrorType.UNKNOWN


async def _consume_stream(
    client: httpx.AsyncClient,
    url: str,
    payload: dict,
    headers: dict,
    on_delta: OnDelta,
    content_idle_timeout: float,
) -> tuple[str, Optional[dict], List[ToolCall]]:
    """发起请求并逐帧消费 SSE，返回 (全文, usage 或 None, 聚合后的 tool_calls, finish_reason)。

    错误分类抛出 LlmCallError。tool_calls 分帧宽容聚合（D4-1②，spike 实证口径）：
    按 index 键合并，id/name 取首帧非空值，arguments 纯拼接；index 缺失帧兜底归入
    当前最大 index（宽容合并，不崩溃）；末帧统一返回，arguments JSON 解析不在此做。
    content-idle（相邻 content delta 间隔超 content_idle_timeout）按 TIMEOUT 失败——
    推理帧不计时（见模块 docstring 空转批次注），检查点在每帧到达后，过冲以
    httpx 读超时（相邻 chunk 间隙）为界。
    """
    async with client.stream("POST", url, json=payload, headers=headers) as resp:
        if resp.status_code != 200:
            # 供应商原始报文体只进服务端日志（红线：不向上透出）
            body = (await resp.aread())[:500]
            error_type = _classify_http_status(resp.status_code)
            logger.warning(
                "LLM 网关上游错误：status=%s type=%s body=%s",
                resp.status_code, error_type.value, body.decode("utf-8", errors="replace"),
            )
            raise LlmCallError(error_type, f"upstream http {resp.status_code}")

        parts: List[str] = []
        usage: Optional[dict] = None
        finish_reason: Optional[str] = None
        # index → {"id": str|None, "name": str|None, "args_parts": [str]}
        merged: Dict[int, dict] = {}
        index_order: List[int] = []
        last_content_at = time.monotonic()
        async for line in resp.aiter_lines():
            if time.monotonic() - last_content_at > content_idle_timeout:
                # 正文空闲超时（空转批次）：推理帧持续但零 content，快速失败回重试链
                raise LlmCallError(LlmErrorType.TIMEOUT, "content_idle")
            if not line.startswith("data:"):
                continue  # 忽略注释帧/空行（心跳等）
            data = line[len("data:"):].strip()
            if data == "[DONE]":
                break
            try:
                chunk = json.loads(data)
            except json.JSONDecodeError:
                logger.warning("LLM 网关：跳过无法解析的流帧（%d 字节）", len(data))
                continue
            # usage 通常在 choices 为空的末帧（include_usage=true），兼容内嵌形态
            if chunk.get("usage"):
                usage = chunk["usage"]
            choices = chunk.get("choices") or []
            if not choices:
                continue
            finish_reason = choices[0].get("finish_reason") or finish_reason
            delta = choices[0].get("delta") or {}
            content = delta.get("content")
            if content:
                last_content_at = time.monotonic()
                parts.append(content)
                await on_delta(content)
            # delta.reasoning_content（推理帧）忽略不聚合，与既有行为一致
            for item in delta.get("tool_calls") or []:
                if not isinstance(item, dict):
                    continue
                index = item.get("index")
                if index is None:
                    # 无 index 帧（spike 未观察到，宽容兜底）：归入当前最大 index
                    index = index_order[-1] if index_order else 0
                index = int(index)
                if index not in merged:
                    merged[index] = {"id": None, "name": None, "args_parts": []}
                    index_order.append(index)
                entry = merged[index]
                if item.get("id"):
                    entry["id"] = str(item["id"])
                function = item.get("function") or {}
                if function.get("name"):
                    entry["name"] = str(function["name"])
                if function.get("arguments"):
                    entry["args_parts"].append(str(function["arguments"]))

        tool_calls: List[ToolCall] = []
        for index in index_order:
            entry = merged[index]
            if not entry["name"]:
                # 无名帧组（畸形流）：跳过不产出（tool_service 无从校验，记日志留痕）
                logger.warning("LLM 网关：tool_calls 分帧缺少 function.name（index=%s），跳过", index)
                continue
            tool_calls.append(ToolCall(
                # id 缺失兜底合成（spike 未观察到，防御）：tool 结果回填需 tool_call_id 配对
                id=entry["id"] or f"call_{index}_synth",
                name=entry["name"],
                arguments_raw="".join(entry["args_parts"]),
            ))
        return "".join(parts), usage, tool_calls, finish_reason


async def stream_chat_completion(
    *,
    model: str,
    messages: List[dict],
    on_delta: OnDelta,
    tools: Optional[List[dict]] = None,
    base_url: Optional[str] = None,
    api_key: Optional[str] = None,
    connect_timeout: Optional[float] = None,
    read_timeout: Optional[float] = None,
    total_timeout: Optional[float] = None,
    content_idle_timeout: Optional[float] = None,
    thinking_disabled: bool = False,
) -> StreamResult:
    """流式 chat/completions 单次调用（重试/回退编排由 chat_service 负责，D2-4）。

    参数默认取自 settings（.env 只读；故障注入时经环境变量覆盖 base_url，D2-12）。
    - tools：非 None 即序列化进 payload（OpenAI 标准 tools 数组；tools=[] 为
      D4-2 强制收尾形态——模型物理上无法再产生结构化 tool_calls）；None 不下发
    - thinking_disabled（2026-09-12 空转批次）：True 即 payload 注入
      ``thinking={"type":"disabled"}``——DeepSeek v4 思考模型（v4-pro 实证）在
      上下文含 assistant(tool_calls) 时强制要求回传 reasoning_content（网关按
      既有口径不聚合推理帧），带工具上下文的思考轮必 400；回退跳（兜底尝试）
      由调用方置 True 绕开该契约（探针 P3 实证 200）。仅回退跳下发，主用
      模型请求零变化
    - 成功：返回 StreamResult（usage 缺失自动字符估算并标 estimated=True；
      tool_calls 为分帧聚合终态，空列表=纯文本轮）
    - 失败：抛 LlmCallError（脱敏枚举）；key/堆栈/原始报文只进服务端日志
    """
    resolved_base_url = (base_url or settings.deepseek_base_url).rstrip("/")
    resolved_key = api_key if api_key is not None else settings.deepseek_api_key
    timeout = httpx.Timeout(
        connect=connect_timeout or settings.llm_connect_timeout_seconds,
        read=read_timeout or settings.llm_read_timeout_seconds,
        write=10.0,
        pool=5.0,
    )
    budget = total_timeout or settings.llm_total_timeout_seconds
    url = f"{resolved_base_url}/chat/completions"
    payload = {
        "model": model,
        "messages": messages,
        "stream": True,
        # D2-5：流式默认不返 usage，必须显式开启，末帧携带 prompt/completion tokens
        "stream_options": {"include_usage": True},
    }
    if tools is not None:
        # D4-1①：OpenAI 标准 [{"type":"function","function":{...}}]，DeepSeek 原生兼容
        payload["tools"] = tools
    if thinking_disabled:
        payload["thinking"] = {"type": "disabled"}
    headers = {
        "Authorization": f"Bearer {resolved_key}",
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }

    started = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            # 单次调用总预算 120s：wait_for 超时即取消底层流
            text, usage, tool_calls, finish_reason = await asyncio.wait_for(
                _consume_stream(
                    client, url, payload, headers, on_delta,
                    content_idle_timeout=(
                        content_idle_timeout
                        if content_idle_timeout is not None
                        else settings.llm_content_idle_timeout_seconds
                    ),
                ),
                timeout=budget,
            )
    except LlmCallError:
        raise
    except (asyncio.TimeoutError, httpx.TimeoutException) as exc:
        logger.warning("LLM 网关调用超时：model=%s exc=%s", model, type(exc).__name__)
        raise LlmCallError(LlmErrorType.TIMEOUT, type(exc).__name__) from exc
    except httpx.ConnectError as exc:
        # 连接不可达（DNS/拒连/网络闪断）：归 server（上游不可用语义，可重试，D2-4）
        logger.warning("LLM 网关连接失败：model=%s exc=%s", model, type(exc).__name__)
        raise LlmCallError(LlmErrorType.SERVER, f"connect: {type(exc).__name__}") from exc
    except Exception as exc:  # noqa: BLE001 —— 兜底分类 unknown，堆栈只进日志
        logger.exception("LLM 网关未知异常：model=%s", model)
        raise LlmCallError(LlmErrorType.UNKNOWN, type(exc).__name__) from exc

    latency_ms = int((time.monotonic() - started) * 1000)
    if usage and "prompt_tokens" in usage and "completion_tokens" in usage:
        meter = LlmUsage(
            prompt_tokens=int(usage["prompt_tokens"]),
            completion_tokens=int(usage["completion_tokens"]),
            estimated=False,
        )
    else:
        meter = _estimate_usage(messages, text)
        logger.warning("LLM 网关：usage 缺失，按字符估算计量（model=%s，estimated=1）", model)
    return StreamResult(
        text=text, usage=meter, latency_ms=latency_ms,
        tool_calls=tool_calls, finish_reason=finish_reason,
    )
