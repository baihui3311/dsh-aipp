"""2.1.66：read_web_page 工具（打开网页读正文）用例。

覆盖：
- 网页正文抽取（去 script/style、块级标签换行、实体反转、标题提取）
- SSRF/护栏：非 http(s)、内网/环回地址拒绝
- read_web_page 优雅降级：空 url、不可达主机 → error 文案不抛异常
- 工具 schema 形状（name/parameters）
"""
from __future__ import annotations

import json
from unittest.mock import patch

from app.services import tool_service, web_search_service


HTML = """<html><head><title>测试公告 &amp; 说明</title>
<style>body{color:red}</style></head>
<body><script>alert('x')</script>
<h1>标题一</h1><p>第一段   内容。</p>
<div>第二段<br/>内容续</div>
</body></html>"""


class TestExtract:
    def test_extract_text_and_title(self):
        title, text = web_search_service._extract_page_text(HTML)
        assert title == "测试公告 & 说明"
        assert "alert" not in text and "color:red" not in text
        assert "标题一" in text and "第一段 内容。" in text and "第二段" in text and "内容续" in text

    def test_extract_empty(self):
        title, text = web_search_service._extract_page_text("<html><body></body></html>")
        assert text == ""


class TestGuard:
    def test_reject_non_http(self):
        assert web_search_service._is_public_http_url("ftp://example.com/a") is False
        assert web_search_service._is_public_http_url("file:///c:/a.txt") is False

    def test_reject_private_and_loopback(self):
        for url in ("http://127.0.0.1/x", "http://localhost/x", "http://192.168.1.10/x",
                    "http://10.0.0.5/x", "http://172.16.3.4/x", "http://169.254.1.1/x"):
            assert web_search_service._is_public_http_url(url) is False, url

    def test_allow_public(self):
        # 仅校验地址族判定，不做真实 DNS（example.com 公网解析在 CI 不可依赖，
        # 这里 monkeypatch getaddrinfo 返回公网地址）
        import ipaddress
        import socket

        def fake_getaddrinfo(host, *a, **k):
            return [(socket.AF_INET, None, None, "", ("93.184.216.34", 0))]

        with patch("socket.getaddrinfo", fake_getaddrinfo):
            assert web_search_service._is_public_http_url("https://example.com/a") is True


class TestReadWebPage:
    def test_empty_url(self):
        out = web_search_service.read_web_page("")
        assert out["error"] and not out["error"].startswith("网页返回")

    def test_unreachable_host_graceful(self):
        out = web_search_service.read_web_page("https://no-such-host.invalid/x")
        assert out["error"]

    def test_fetch_and_extract(self):
        """monkeypatch httpx.Client.stream：返回固定 HTML，断言抽到的正文。"""
        class FakeResp:
            status_code = 200
            headers = {"content-type": "text/html; charset=utf-8"}

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def iter_text(self):
                yield HTML

        class FakeClient:
            def __init__(self, *a, **k):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def stream(self, method, url):
                assert method == "GET"
                return FakeResp()

        with patch.object(web_search_service.httpx, "Client", FakeClient):
            out = web_search_service.read_web_page("https://example.com/gonggao")
        assert out["status"] == "ok" and out["error"] is None
        assert out["title"] == "测试公告 & 说明"
        assert "第一段" in out["content"]

    def test_truncate(self):
        class FakeResp:
            status_code = 200
            headers = {"content-type": "text/plain"}

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def iter_text(self):
                yield "很长的正文" * 3000

        class FakeClient:
            def __init__(self, *a, **k):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def stream(self, method, url):
                return FakeResp()

        # 2.1.72：服务端默认返回全文（max_chars=0），分页窗口移交 tool_service
        with patch.object(web_search_service.httpx, "Client", FakeClient):
            out = web_search_service.read_web_page("https://example.com/long")
        assert out["total_chars"] == 15000 and len(out["content"]) == 15000
        # 显式 max_chars 仍支持（调用方自行截断的兼容口径）
        with patch.object(web_search_service.httpx, "Client", FakeClient):
            out2 = web_search_service.read_web_page("https://example.com/long", max_chars=100)
        assert len(out2["content"]) <= 100


class TestSchema:
    def test_schema_shape(self):
        s = json.dumps(tool_service.build_read_web_page_tool_schema())
        assert "read_web_page" in s and '"url"' in s
