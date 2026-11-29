"""2.1.63 客户端 IP 归一化 + 登录限流真实生效。

背景：经 IIS ARR 反代时 scope["client"][0] 是 `[::1]:52148`（临时端口混进 IP），
rl:login:{ip} 每条连接一个新桶 → 「登录 5 次/分/IP」防撞库闸形同虚设，
审计与锁定记录的来源 IP 也不可聚合。
"""
import asyncio

import pytest

from app.middleware.client_ip import ClientIPNormalizerMiddleware, normalize_ip


class TestNormalizeIp:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("[::1]:52148", "::1"),          # ARR IPv6 客户端（缺陷原形）
            ("[2001:db8::1]:8443", "2001:db8::1"),
            ("127.0.0.1", "127.0.0.1"),
            ("192.168.10.3:52148", "192.168.10.3"),
            ("203.0.113.7, 127.0.0.1", "203.0.113.7"),  # 多跳取最左
            ("::1", "::1"),                  # 纯 IPv6（多冒号）不误剥
            ("unknown", "unknown"),
            ("", ""),
        ],
    )
    def test_cases(self, raw, expected):
        assert normalize_ip(raw) == expected


async def _capture_scope_client(middleware_scope_client):
    seen = {}

    async def inner(scope, receive, send):
        seen["client"] = scope["client"]
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    middleware = ClientIPNormalizerMiddleware(inner)
    scope = {
        "type": "http",
        "path": "/api/v1/auth/login",
        "method": "POST",
        "headers": [],
        "client": middleware_scope_client,
        "query_string": b"",
        "scheme": "http",
    }

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    messages = []

    async def send(message):
        messages.append(message)

    await middleware(scope, receive, send)
    return seen["client"]


def test_middleware_strips_port_from_scope():
    result = asyncio.run(_capture_scope_client(("[::1]:52148", 0)))
    assert result == ("::1", 0)


def test_middleware_keeps_clean_ipv4():
    result = asyncio.run(_capture_scope_client(("192.168.10.3", 52148)))
    assert result == ("192.168.10.3", 52148)


def test_login_bucket_is_stable_and_throttled(client):
    """同一来源 IP 连打：前 5 次走到认证（401），第 6 次被限流（429 + code 42901）。

    归一化前键里带临时端口，每连接一个新桶，永远不会出 429。
    """
    bodies = {"username": "rl.nonexistent", "password": "X@12345678"}
    codes = [client.post("/api/v1/auth/login", json=bodies).status_code for _ in range(6)]
    assert codes[:5] == [401] * 5, codes
    assert codes[5] == 429, codes
    assert client.post("/api/v1/auth/login", json=bodies).json()["code"] == 42901


def test_normalizer_is_outer_to_rate_limit():
    """add_middleware 后加者居外层，而 user_middleware 是「外层在前」的表 ⇒
    归一化的下标必须小于限流，否则限流仍吃带端口的 IP。

    TestClient 的对端 IP 天生干净，掩盖了这个顺序问题——只能用栈序断言兜住。
    """
    from app.main import app
    from app.middleware.client_ip import ClientIPNormalizerMiddleware as Normalizer
    from app.middleware.rate_limit import RateLimitMiddleware as Limiter

    classes = [m.cls for m in app.user_middleware]
    assert Normalizer in classes and Limiter in classes
    assert classes.index(Normalizer) < classes.index(Limiter), classes
