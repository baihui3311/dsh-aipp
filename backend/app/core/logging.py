"""JSON 结构化日志（请求ID / 用户 / 耗时）与 uvicorn 日志接管。

- JsonFormatter：单行 JSON 输出，自动附带 request_id / user_id（上下文变量）
- configure_logging：配置 root logger 并接管 uvicorn 三个自带 logger，避免双份/纯文本输出
- RequestLogMiddleware：每请求注入 request_id（响应头 X-Request-ID 回传），记录方法/路径/状态/耗时/IP
"""
from __future__ import annotations

import contextvars
import json
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

# 请求上下文：由 RequestLogMiddleware 写入 request_id；user_id 由 T02 认证依赖写入
request_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")
user_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("user_id", default="-")


class JsonFormatter(logging.Formatter):
    """单行 JSON 日志格式（ensure_ascii=False 保留中文）。"""

    # 允许从 record.extra 透传到 JSON 的字段
    _EXTRA_KEYS = ("method", "path", "status", "duration_ms", "ip")

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": request_id_ctx.get("-"),
            "user_id": user_id_ctx.get("-"),
        }
        for key in self._EXTRA_KEYS:
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level: str = "INFO") -> None:
    """配置 root logger 为 JSON 输出，并接管 uvicorn 日志。"""
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level.upper())

    # 接管 uvicorn 自带 logger：清空其默认 handler，向上冒泡走 root 的 JSON 输出
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        child = logging.getLogger(name)
        child.handlers.clear()
        child.propagate = True


class RequestLogMiddleware(BaseHTTPMiddleware):
    """请求日志中间件：注入 request_id，记录 方法/路径/状态码/耗时/客户端IP。"""

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = uuid.uuid4().hex[:12]
        token = request_id_ctx.set(request_id)
        start = time.perf_counter()
        logger = logging.getLogger("app.request")
        client_ip = request.client.host if request.client else "-"
        try:
            response = await call_next(request)
        except Exception:
            duration_ms = round((time.perf_counter() - start) * 1000, 1)
            logger.exception(
                "request failed",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status": 500,
                    "duration_ms": duration_ms,
                    "ip": client_ip,
                },
            )
            raise
        duration_ms = round((time.perf_counter() - start) * 1000, 1)
        logger.info(
            "request done",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "duration_ms": duration_ms,
                "ip": client_ip,
            },
        )
        response.headers["X-Request-ID"] = request_id
        request_id_ctx.reset(token)
        return response
