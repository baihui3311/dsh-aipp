"""Redis 滑动窗口限流中间件（7.1 节）。

规则：
- POST /api/v1/auth/login：5 次/分/IP（settings.login_rate_limit_per_minute）
- POST /api/v1/chat/completions：对话独立桶 rl:chat:{sub} 30 次/分/用户
  （settings.chat_rate_limit_per_minute，D2-7：与通用桶并存互不挤占，不计入通用桶）
- POST /api/v1/datasources/{id}/test 与 /views/{vid}/preview：数据源独立桶
  rl:ds:{sub} 60 次/分/用户（settings.ds_rate_limit_per_minute，D3-6：
  与通用桶并存互不挤占，不计入通用桶；原 10 桶时 LLM 多工具轮一轮 10+ 查询必触顶）
- POST /api/v1/datasources/{id}/templates/{tid}/test：模板测试（迭代 4 / D4-5，
  经 _DS_PATH_RE 扩展命中入 rl:ds 同一桶）
- 其余 /api/v1/*（携带可解析 Bearer 的请求）：120 次/分/用户（settings.api_rate_limit_per_minute；
  R10-fix 自 30 上调——SPA 快速切页实测峰值约 60 调用/分，30 桶被正常浏览打爆）
- 超限 → HTTP 429 + {"code":42901,...} + Retry-After
- IP 口径：client.host 由 ClientIPNormalizerMiddleware 先剥掉代理带来的临时端口
  （2.1.63：修「ARR 经手的每条连接一个新桶 → 登录 5 次/分/IP 失效」）
- Redis 不可用时 fail-open 放行（可用性优先，/health 已暴露降级）

实现：ZSET 滑动窗口逻辑已抽取至 app/services/rate_limiter.py（迭代 4 / D4-5，
中间件 import 调用，行为零变化）；工具执行（chat SSE 内部，无独立 HTTP 路径）
由 tool_service 经同一计数器应用层计数入 rl:ds 桶。
"""
from __future__ import annotations

import re
from typing import Awaitable, Callable, Optional

import jwt
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.core.config import settings
from app.core.errors import BizCode
from app.services.rate_limiter import WINDOW_SECONDS as _WINDOW_SECONDS
from app.services.rate_limiter import sliding_allow as _sliding_allow

_LOGIN_PATH = "/api/v1/auth/login"
_REGISTER_PATH = "/api/v1/auth/register"
_CHAT_PATH = "/api/v1/chat/completions"
_API_PREFIX = "/api/v1/"
# 数据源 test / preview / 模板测试路径（D3-6 独立桶命中正则；D4-5 扩展 templates/\d+/test）
_DS_PATH_RE = re.compile(
    r"^/api/v1/datasources/\d+/(?:test|views/\d+/preview|templates/\d+/test)$"
)
# 043 对外数据面独立桶（open 数据 API + MCP Server 数据面）：与通用桶并存互不挤占；
# X-API-Key 通道按密钥哈希分桶（明文不落日志，仅前 12 位哈希作桶标识）
_OPEN_PATH_RE = re.compile(r"^/api/v1/(?:open/data/[^/]+|mcp/srv/[^/]+)$")


def _too_many_requests(retry_after: int, message: str = "请求过于频繁，请稍后再试") -> JSONResponse:
    return JSONResponse(
        status_code=429,
        content={"code": BizCode.RATE_LIMITED, "message": message, "data": None},
        headers={"Retry-After": str(retry_after)},
    )


def _unverified_sub(token: str) -> Optional[str]:
    """不验签解析 sub（仅用于限流计数分桶，身份可信度由下游认证依赖把关）。"""
    try:
        payload = jwt.decode(token, options={"verify_signature": False})
        sub = payload.get("sub")
        return str(sub) if sub is not None else None
    except jwt.InvalidTokenError:
        return None


class RateLimitMiddleware(BaseHTTPMiddleware):
    """登录按 IP、认证接口按用户的滑动窗口限流。"""

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        path = request.url.path
        method = request.method

        if method == "POST" and (path == _LOGIN_PATH or path == _REGISTER_PATH):
            # 注册与登录共用 IP 桶（公开端点防刷；2026-10-07 注册批次）
            client_ip = request.client.host if request.client else "unknown"
            allowed, retry_after = _sliding_allow(
                f"rl:login:{client_ip}", settings.login_rate_limit_per_minute
            )
            if not allowed:
                return _too_many_requests(retry_after)
        elif method != "OPTIONS" and path.startswith(_API_PREFIX):
            authorization = request.headers.get("authorization", "")
            api_key_header = request.headers.get("x-api-key", "").strip()
            if authorization.startswith("Bearer "):
                sub = _unverified_sub(authorization[7:].strip())
            elif api_key_header:
                # X-API-Key 通道：密钥 SHA-256 前 12 位作分桶标识（明文零落日志）
                import hashlib as _hashlib

                sub = "k" + _hashlib.sha256(api_key_header.encode()).hexdigest()[:12]
            else:
                sub = None
            if sub:
                if _OPEN_PATH_RE.match(path):
                    # 对外数据面独立桶（043）：rl:open:{sub}，sys_config 可热调
                    from app.services import sys_config_service as _cfg

                    limit = int(
                        _cfg.get_config("dataapi.global_rate_per_minute", settings.open_rate_limit_per_minute)
                        or settings.open_rate_limit_per_minute
                    )
                    allowed, retry_after = _sliding_allow(f"rl:open:{sub}", limit)
                    if not allowed:
                        return _too_many_requests(retry_after, "调用太频繁了，请稍后再试")
                elif method == "POST" and path == _CHAT_PATH:
                    # 对话独立桶（D2-7）：与通用桶并存互不挤占，不再计入 rl:api
                    allowed, retry_after = _sliding_allow(
                        f"rl:chat:{sub}", settings.chat_rate_limit_per_minute
                    )
                    if not allowed:
                        return _too_many_requests(retry_after, "提问太频繁了，休息一下再试")
                elif method == "POST" and _DS_PATH_RE.match(path):
                    # 数据源独立桶（D3-6）：rl:ds:{sub} 10/分，不再计入 rl:api
                    allowed, retry_after = _sliding_allow(
                        f"rl:ds:{sub}", settings.ds_rate_limit_per_minute
                    )
                    if not allowed:
                        return _too_many_requests(retry_after, "查询太频繁了，休息一下再试")
                else:
                    allowed, retry_after = _sliding_allow(
                        f"rl:api:{sub}", settings.api_rate_limit_per_minute
                    )
                    if not allowed:
                        return _too_many_requests(retry_after)

        return await call_next(request)
