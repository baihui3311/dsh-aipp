"""统一业务异常 BizError(code, message, http_status) 与全局异常处理器。

契约（7.1 节）：
- 失败响应 {"code":<业务码>,"message":<用户可读信息>,"data":null}，HTTP 状态码语义化
- 共享约定 5：错误信息面向用户可读，堆栈一律不透出（50000 仅记服务端日志）
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)


class BizCode:
    """业务错误码表（7.1 节，前后端共用口径，前端按 code 分支）。"""

    PARAM_INVALID = 40001       # 参数校验失败（含密码不合策略）
    BAD_CREDENTIALS = 40101     # 用户名或密码错误
    TOKEN_INVALID = 40102       # 令牌无效/过期/已吊销
    ACCOUNT_LOCKED = 40103      # 账号已锁定（10 分钟）
    PERMISSION_DENIED = 40301   # 已认证但无权限点
    ACCOUNT_DISABLED = 40302    # 账号已停用
    BUILTIN_PROTECTED = 40303   # 内置对象保护（如内置角色禁删）
    AGENT_OFFLINE = 40304       # 智能体已下线（迭代 2 / R2-11）：该智能体已下线，本会话仅供回看
    ACCOUNT_PENDING = 40305     # 注册待审核（2026-10-07）：自注册账号须 admin 审核通过后方可登录
    NOT_FOUND = 40401           # 资源不存在
    UNIQUE_CONFLICT = 40901     # 唯一性冲突（用户名/code 重复）
    HAS_RELATIONS = 40902       # 存在关联数据（如角色下仍有用户）
    CHAT_IN_FLIGHT = 40903      # 同会话在飞流互斥（迭代 3 / D3-1 偏差：PRD 原文 40901 与 UNIQUE_CONFLICT 冲突，改用 40903）：上一条回复生成中，请稍候
    NEED_CONFIRM = 40904        # 守闸 prompt 档待确认（2026-12-11 P1-6）：写操作需带 confirm=true 重试（或界面人工操作）
    RATE_LIMITED = 42901        # 触发限流
    INTERNAL_ERROR = 50000      # 服务器内部错误（堆栈不透出）
    LLM_UNAVAILABLE = 50301     # 模型服务暂不可用（迭代 2 / R2-05/D3）：智能体暂时开小差了，请稍后重试
    PREVIEW_TIMEOUT = 50401     # 预览查询 15s 超时熔断（迭代 3 / D3-5④）：数据查询超时，已自动中止，请稍后重试
    DS_UNREACHABLE = 50402      # 视图相关路径目标库连接失败（迭代 3 / D-QA-01 增补）：数据源连接失败，请先在数据源页测试连通性


class BizError(Exception):
    """业务异常：业务码 + 用户可读信息 + HTTP 状态码（+ 可选附加数据，如剩余尝试次数）。"""

    def __init__(
        self,
        code: int,
        message: str,
        http_status: int = 400,
        data: Optional[Any] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.data = data


def _body(code: int, message: str, data: Any = None) -> dict[str, Any]:
    return {"code": code, "message": message, "data": data}


async def biz_error_handler(request: Request, exc: BizError) -> JSONResponse:
    """业务异常：按 BizError 自带 code / http_status 返回。"""
    return JSONResponse(status_code=exc.http_status, content=_body(exc.code, exc.message, exc.data))


async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """参数校验失败：统一 40001，仅透出首个错误的字段与原因，不透出内部结构。"""
    first = exc.errors()[0] if exc.errors() else {}
    loc = ".".join(str(p) for p in first.get("loc", []) if p not in ("body", "query", "path"))
    detail = f"{loc} {first.get('msg', '')}".strip()
    message = f"参数校验失败：{detail}" if detail else "参数校验失败"
    return JSONResponse(status_code=400, content=_body(BizCode.PARAM_INVALID, message))


async def http_error_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    """框架级 HTTP 异常（404/405 等）对齐统一封装。"""
    if exc.status_code == 404:
        code, message = BizCode.NOT_FOUND, "资源不存在"
    elif exc.status_code >= 500:
        code, message = BizCode.INTERNAL_ERROR, "服务器内部错误，请稍后重试"
    else:
        code, message = BizCode.PARAM_INVALID, str(exc.detail)
    return JSONResponse(status_code=exc.status_code, content=_body(code, message))


async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """未捕获异常：50000，堆栈仅落服务端日志，不透出客户端（共享约定 5）。"""
    logger.exception("未捕获异常：%s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content=_body(BizCode.INTERNAL_ERROR, "服务器内部错误，请稍后重试"),
    )


def register_exception_handlers(app: FastAPI) -> None:
    """向 app 注册全部全局异常处理器。"""
    app.add_exception_handler(BizError, biz_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, validation_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(StarletteHTTPException, http_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(Exception, unhandled_error_handler)
