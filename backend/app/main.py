"""FastAPI 入口（发布台版）：建 app、挂 CORS / 请求日志 / 全局异常处理 / v1 路由、/health。

发布台口径（功能设计报告最终版）：
- 无登录：deps 层固定 admin 上下文；无限流/ClientIP 归一（本机 127.0.0.1 边界）
- 无后台循环：调度/KB 管道/效果队/清理随域删除，lifespan 仅占位
- /health：仅应用库探活 + 版本（redis 字段随依赖删除移除）
"""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.api.v1.router import router as v1_router
from app.core.config import settings
from app.core.database import engine
from app.core.errors import register_exception_handlers
from app.core.logging import RequestLogMiddleware, configure_logging

configure_logging(settings.log_level)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """发布台无后台常驻：调度/管道/效果队/清理已随域删除，仅 yield 占位。"""
    yield


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    docs_url="/api/v1/docs",
    openapi_url="/api/v1/openapi.json",
    redoc_url=None,
    lifespan=lifespan,
)

# 请求日志（请求ID / 耗时），最内层
app.add_middleware(RequestLogMiddleware)

# CORS（最外层）：本机单用户，收敛 localhost
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 全局异常处理（统一 {"code","message","data"} 封装）
register_exception_handlers(app)

# v1 业务路由
app.include_router(v1_router, prefix="/api/v1")


def _db_up() -> bool:
    """健康检查用：SELECT 1 探活应用库，异常返回 False（不抛出，保证 /health 可降级）。"""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        logger.exception("健康检查：应用库连接失败")
        return False


@app.get("/health", tags=["meta"], summary="健康检查（无需认证）")
def health() -> JSONResponse:
    """应用库探活；down 时 status=degraded 且 HTTP 503。"""
    db = "up" if _db_up() else "down"
    return JSONResponse(
        status_code=200 if db == "up" else 503,
        content={
            "status": "ok" if db == "up" else "degraded",
            "db": db,
            "version": settings.app_version,
        },
    )


# ---------------------------------------------------------------------------
# 静态托管：M10_WEB_DIST 显式指定 > backend 上级的 web/dist；缺失则不挂载。
# 须注册在 v1 路由与 /health 之后（FastAPI 按注册顺序匹配，业务路由优先命中）。
# ---------------------------------------------------------------------------


def _resolve_web_dist() -> Path | None:
    env_dir = os.environ.get("M10_WEB_DIST", "").strip()
    if env_dir:
        candidate = Path(env_dir)
        return candidate if (candidate / "index.html").is_file() else None
    candidate = Path(__file__).resolve().parents[2] / "web" / "dist"
    return candidate if (candidate / "index.html").is_file() else None


_web_dist = _resolve_web_dist()
if _web_dist is not None:
    _dist_resolved = _web_dist.resolve()

    if (_web_dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=_web_dist / "assets"), name="spa-assets")

    @app.get("/{spa_path:path}", include_in_schema=False)
    def spa_fallback(spa_path: str) -> FileResponse:
        """SPA fallback：命中 dist 内真实文件直接下发，其余路径一律回 index.html
        （前端 history 路由）；api/* 未匹配路由保持 404 JSON 语义，不回落页面。"""
        if spa_path.startswith("api"):
            raise HTTPException(status_code=404, detail="Not Found")
        candidate = (_web_dist / spa_path).resolve()
        if candidate.is_file() and _dist_resolved in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(_web_dist / "index.html", headers={"Cache-Control": "no-cache"})

    logger.info("CS 静态托管已启用，前端产物目录：%s", _dist_resolved)
