"""出站文本密钥脱敏（codex 对照 B-1，零依赖纯 stdlib re）。

四正则（openai/codex redact_secrets 同构，M10 口径）：
1. Bearer 令牌头（保留协议词原大小写）；2. sk- 密钥（≥16 位防普通词误报）；
3. AKIA AWS 访问键（固定 16 位大写数字）；4. api_key/secret_key/access_token
键值对（= 或 : 连接，保留键名）。

挂点（只脱敏不改语义——命中替换为 ***，其余字符原样）：
- tool_service._truncate_for_llm：全部工具结果进 LLM 前的唯一漏斗；
- tool_service._error_outcome：工具错误消息（MCP 上游错误文本是真险面）。
边界：仅覆盖工具结果与工具错误两条出站路径；KB 注入段为自有语料面，
不脱敏（避免破坏检索有效性）；llm_call_log 本就不存自由文本（红线自带）。
"""
import re

_REDACTED = "***"

_BEARER_RE = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9\-._~+/]+=*")
_SK_RE = re.compile(r"\bsk-[A-Za-z0-9]{16,}")
_AKIA_RE = re.compile(r"\bAKIA[0-9A-Z]{16}")
# 值段 ≥4 位且遇空白/引号/逗号/分号截断，防吞后续正常文本
_KEYVAL_RE = re.compile(
    r"(?i)\b(api[_-]?key|secret[_-]?key|access[_-]?token)\s*[=:]\s*['\"]?[^\s'\",;]{4,}"
)


def redact_secrets(text: str) -> str:
    """密钥命中替换为 ***（键名/协议词保留）。空串原样返回。"""
    if not text:
        return text
    redacted = _BEARER_RE.sub(lambda m: f"{m.group(0).split()[0]} {_REDACTED}", text)
    redacted = _SK_RE.sub(f"sk-{_REDACTED}", redacted)
    redacted = _AKIA_RE.sub(f"AKIA{_REDACTED}", redacted)
    redacted = _KEYVAL_RE.sub(lambda m: f"{m.group(1)}={_REDACTED}", redacted)
    return redacted
