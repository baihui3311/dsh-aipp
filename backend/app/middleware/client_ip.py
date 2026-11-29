"""客户端 IP 归一化（2.1.63）。

生产链路是 IIS ARR 反代 → uvicorn（proxy_headers 默认开启，且 ARR 来源在
forwarded_allow_ips 内），ARR 写入的 X-Forwarded-For 对 IPv6 客户端是带端口的
`[::1]:52148`，ProxyHeadersMiddleware 把整串塞进 scope["client"][0]。下游
`request.client.host` 因此每条 TCP 连接都不同：
- 限流桶 rl:login:{ip}（5 次/分/IP）等于失效——防撞库闸形同虚设；
- 登录失败计数/锁定与 30+ 处审计 IP 字段拿到的也是「IP:端口」，来源不可聚合。

这里在 ASGI 层一次性把 scope["client"][0] 归一化成纯 IP，且只读 scope、
不读请求头（零伪造面）：限流、锁定、审计三条链共用同一个干净口径。
"""
from __future__ import annotations


def normalize_ip(raw: str) -> str:
    """把「IP / [IP]:端口 / IP:端口 / 多跳逗号串」收敛成纯 IP。"""
    if not raw:
        return raw
    value = raw.split(",")[0].strip()
    if value.startswith("["):
        end = value.find("]")
        if end != -1:
            return value[1:end]
        return value
    if value.count(":") == 1:
        host, _, port = value.partition(":")
        if port.isdigit():
            return host
    return value


class ClientIPNormalizerMiddleware:
    """纯 ASGI：把 scope["client"][0] 换成 normalize_ip 结果，端口归零。"""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):  # type: ignore[no-untyped-def]
        if scope["type"] in ("http", "websocket"):
            client = scope.get("client")
            if client and isinstance(client[0], str):
                ip = normalize_ip(client[0])
                if ip != client[0]:
                    scope["client"] = (ip, 0)
        await self.app(scope, receive, send)
