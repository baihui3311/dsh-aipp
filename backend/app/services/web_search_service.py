"""联网搜索服务（迭代 11）：sys_config 可配搜索源抽象（D10-18 热读口径）。

- provider='none' → 搜索功能停用（chat_service 不注入 web_search 工具，模型无机会调用）
- provider='bing' → 无 key 网页抓取（httpx GET 必应搜索结果页，解析前 N 条
  {title,url,snippet}）；无需 API 密钥，开箱可用
- 其他值 → 视为不可用源（执行期返回结构化错误，对话不中断）

线程口径（同 preview_executor 先例）：resolve_provider 在事件循环线程读
sys_config（依赖 Session）；search 为纯网络同步函数，调用方经 asyncio.to_thread
卸载执行（参数不含 Session），pyodbc/httpx 同步调用均不阻塞事件循环。

失败优雅降级：网络异常/解析空结果统一返回 error 文案，由 tool_service 落
结构化 ToolOutcome（LLM 以人话解释），不向 chat 循环抛异常。
搜索结果正文会经 tool_service._filter_injection 注入过滤（D4-12）——
外部网页内容是 prompt 注入主战场，过滤后再回填 LLM。
"""
from __future__ import annotations

import logging
import re
from html import unescape
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote_plus

import httpx

from app.services.sys_config_service import get_config

logger = logging.getLogger(__name__)

WEBSEARCH_PROVIDER_KEY = "websearch.provider"
WEBSEARCH_MAX_RESULTS_KEY = "websearch.max_results"
WEBSEARCH_TIMEOUT_SECONDS = 10.0

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)

# 必应结果条目：<li class="b_algo"> 内 <h2><a href="URL">TITLE</a></h2> + 条目体。
# 摘要 <p> 单独从条目体二次搜索——可选组与 lazy 尾部同用时引擎会整体跳过可选组，
# 直接吞到 </li> 导致 snippet 恒空。
_BING_ITEM_RE = re.compile(
    r'<li class="b_algo".*?<h2[^>]*>\s*<a[^>]+href="(?P<url>https?://[^"]+)"[^>]*>'
    r"(?P<title>.*?)</a>(?P<body>.*?)</li>",
    re.DOTALL,
)
_BING_SNIPPET_RE = re.compile(r"<p[^>]*>(?P<snippet>.*?)</p>", re.DOTALL)

_TAG_RE = re.compile(r"<[^>]+>")


def _clean_text(raw: str) -> str:
    """HTML 片段 → 纯文本（去标签 + 反转实体 + 收空白）。"""
    return re.sub(r"\s+", " ", _TAG_RE.sub("", unescape(raw))).strip()


def resolve_provider(db: Optional[Any] = None) -> Tuple[str, int]:
    """读搜索源配置（热读 sys_config，D10-18）：返回 (provider, max_results)。"""
    provider = str(get_config(WEBSEARCH_PROVIDER_KEY, "none", db=db)).strip().lower()
    try:
        max_results = max(1, min(10, int(get_config(WEBSEARCH_MAX_RESULTS_KEY, 8, db=db))))
    except (TypeError, ValueError):
        max_results = 8
    return provider, max_results


def provider_available(db: Optional[Any] = None) -> bool:
    """websearch.provider 是否为可用源（none=停用；其他未知值执行期报错不注入更稳，
    但注入侧闸口只认 bing——未知源与 none 同样不注入工具）。"""
    provider, _ = resolve_provider(db)
    return provider == "bing"


def _search_bing(query: str, max_results: int) -> Dict[str, Any]:
    """必应网页抓取（无 key）：返回 {"results": [...], "error": None|str}。"""
    url = f"https://www.bing.com/search?q={quote_plus(query)}&setlang=zh-CN&count={max_results}"
    headers = {"User-Agent": _UA, "Accept-Language": "zh-CN,zh;q=0.9"}
    resp = httpx.get(url, headers=headers, timeout=WEBSEARCH_TIMEOUT_SECONDS, follow_redirects=True)
    resp.raise_for_status()
    results: List[dict] = []
    for match in _BING_ITEM_RE.finditer(resp.text):
        title = _clean_text(match.group("title") or "")
        link = _clean_text(match.group("url") or "")
        snip = _BING_SNIPPET_RE.search(match.group("body") or "")
        snippet = _clean_text(snip.group("snippet")) if snip else ""
        if title and link:
            results.append({"title": title, "url": link, "snippet": snippet})
        if len(results) >= max_results:
            break
    if not results:
        return {"results": [], "error": "搜索引擎未返回可解析的结果，请换一个关键词或稍后再试"}
    return {"results": results, "error": None}


def search(provider: str, query: str, max_results: int) -> Dict[str, Any]:
    """联网搜索纯网络段（无 Session 参数，调用方经 asyncio.to_thread 卸载）。

    任何失败都以 {"results": [], "error": 人话文案} 优雅降级，不抛异常。
    """
    if provider == "none":
        return {"results": [], "error": "联网搜索未启用（websearch.provider=none），请联系管理员在系统设置中配置"}
    if provider != "bing":
        return {"results": [], "error": f"暂不支持配置的搜索源 {provider!r}，请联系管理员调整 websearch.provider"}
    try:
        return _search_bing(query, max_results)
    except httpx.TimeoutException:
        logger.warning("联网搜索超时：query=%r", query)
        return {"results": [], "error": "联网搜索超时了，请稍后再试"}
    except Exception as exc:  # 网络/DNS/解析统一降级，对话不中断
        logger.warning("联网搜索失败：query=%r error=%s", query, exc)
        return {"results": [], "error": "联网搜索暂时不可用，请稍后再试"}


# ---------------- 网页正文读取（2.1.66：让智能体能打开并阅读网页） ----------------
WEB_PAGE_MAX_BYTES = 2 * 1024 * 1024
WEB_PAGE_MAX_CHARS = 8_000
_WEB_TITLE_RE = re.compile(r'<title[^>]*>(?P<title>.*?)</title>', re.DOTALL | re.IGNORECASE)
_SKIP_BLOCK_RE = re.compile(
    r'<(script|style|noscript|svg|head)\b[^>]*>.*?</\1>', re.DOTALL | re.IGNORECASE)
_BLOCK_TAGS_RE = re.compile(
    r'</?(p|div|br|li|tr|td|th|h[1-6]|section|article|header|footer|ul|ol|table|blockquote|pre)[^>]*>',
    re.IGNORECASE,
)


def _is_public_http_url(url: str) -> bool:
    """SSRF 护栏：仅 http(s)，且主机不得解析到内网/环回/链路本地地址。"""
    try:
        from urllib.parse import urlparse
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return False
        import ipaddress
        import socket
        infos = socket.getaddrinfo(parsed.hostname, None)
        for info in infos:
            addr = ipaddress.ip_address(str(info[4][0]))
            if (addr.is_private or addr.is_loopback or addr.is_link_local
                    or addr.is_reserved or addr.is_multicast or addr.is_unspecified):
                return False
        return True
    except Exception:
        return False


def _extract_page_text(html: str) -> tuple:
    """HTML → (title, 正文文本)。去 script/style 后按块级标签换行再清洗。"""
    title_m = _WEB_TITLE_RE.search(html)
    title = _clean_text(title_m.group("title"))[:120] if title_m else ""
    body = _SKIP_BLOCK_RE.sub(" ", html)
    body = _BLOCK_TAGS_RE.sub(chr(10), body)
    body = _TAG_RE.sub("", body)
    ws = re.compile(r"[ \t\r\f\v]+")


    lines = [ws.sub(" ", unescape(line)).strip() for line in body.splitlines()]
    text = chr(10).join(line for line in lines if line)
    return title, text


def read_web_page(url: str, max_chars: int = 0) -> Dict[str, Any]:
    """打开网页并抽取正文文本（纯网络同步函数，调用方经 asyncio.to_thread 卸载）。

    2.1.72：默认**不再服务端截断**（max_chars=0 = 返回全文），分页窗口由调用方
    （tool_service）按 offset 切——原 8000 字截断+通用 4000 收口双重砍是现场
    "网页数据抽不全"的根因。任何失败都以 {"url":…, "error": 人话文案} 优雅降级，
    不抛异常。护栏：仅 http(s)；主机不得解析到内网/环回地址（SSRF）；响应体 ≤2MB。
    """
    clean = str(url or "").strip()
    if not clean:
        return {"url": clean, "error": "url 必填"}
    if not _is_public_http_url(clean):
        return {"url": clean, "error": "仅支持公网 http/https 网页地址，内网与本机地址不可读取"}
    try:
        with httpx.Client(
            timeout=WEBSEARCH_TIMEOUT_SECONDS, follow_redirects=True, headers={"User-Agent": _UA, "Accept-Language": "zh-CN,zh;q=0.9"},
        ) as client:
            with client.stream("GET", clean) as resp:
                ctype = (resp.headers.get("content-type") or "").lower()
                if resp.status_code >= 400:
                    return {"url": clean, "error": f"网页返回 {resp.status_code}，无法读取（可能需要登录或链接已失效）"}
                if "html" not in ctype and "text/plain" not in ctype and "json" not in ctype:
                    return {"url": clean, "error": f"该链接不是网页（{ctype.split(';')[0]}），无法按文本读取"}
                chunks, total = [], 0
                for chunk in resp.iter_text():
                    chunks.append(chunk)
                    total += len(chunk)
                    if total >= WEB_PAGE_MAX_BYTES:
                        break
        raw = "".join(chunks)
        title, text = _extract_page_text(raw)
        if not text:
            return {"url": clean, "title": title, "error": "网页没有可提取的正文（可能是纯脚本渲染的页面），请换一个来源"}
        return {
            "url": clean, "title": title, "status": "ok",
            "content": text if max_chars <= 0 else text[:max_chars],
            "total_chars": len(text),
            "error": None,
        }
    except httpx.TimeoutException:
        logger.warning("网页读取超时：url=%r", clean)
        return {"url": clean, "error": "打开网页超时了，请稍后再试"}
    except Exception as exc:
        logger.warning("网页读取失败：url=%r error=%s", clean, exc)
        return {"url": clean, "error": "网页读取失败：链接无法访问或已失效，请确认后重试"}
