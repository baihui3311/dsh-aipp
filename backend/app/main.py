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

import time as _time

_STARTED_AT = _time.time()  # B-3（现场报告 2026-12-11）：/health 带启动时长，面板/doctor 据此判定实例身份


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """后台采集线程：30s 一轮，串行跑「产物页数据刷新」与「API 同步作业」两类到点任务。

    单线程串行是刻意的：两类任务都写 SQLite（应用库 / warehouse），并发写会撞
    busy_timeout 后 database is locked；线程持有独立 SessionLocal（与请求池隔离），
    异常只记日志不退出循环。
    """
    import threading
    import time as _time

    stop = threading.Event()

    def _collector_loop() -> None:
        from app.core.database import SessionLocal as _SL
        from app.services import api_sync_service as _api
        from app.services import webapp_refresh_service as _wrs
        from app.services import webapp_service as _ws

        _wrs.ensure_ddl(_SL())
        _api.ensure_ddl(_SL())
        # P1-7 迁移（现场报告 2026-12-11）：webapp_file.provenance 数据血缘列，
        # 必须在读路径（gallery/files_brief SELECT 全列）之前补齐存量库。
        try:
            _ws.ensure_provenance_column(_SL())
        except Exception:
            logger.exception("provenance 列迁移失败（忽略）")
        # P0-1 兜底（现场报告 2026-12-11）：warehouse 数据源行此前只由手动
        # POST /api-connections/warehouse 创建，缺失时 ds_views/视图消费入口会踩空。
        # 幂等注册（已存在直接返回；失败仅告警不阻断启动）。
        try:
            _api.ensure_warehouse_datasource(_SL())
        except Exception:
            logger.exception("warehouse 数据源兜底注册失败（忽略）")
        logger.info("采集线程已启动（30s 扫描周期：产物页刷新 + API 同步）")
        while not stop.is_set():
            try:
                db = _SL()
                try:
                    outcomes = _wrs.run_due(db)
                    for o in outcomes:
                        logger.info("采集任务 %s -> %s", o["task_id"], "ok" if o.get("ok") else o.get("error", "")[:120])
                    for o in _api.run_due(db):
                        logger.info("API 作业 %s -> %s", o.get("code"), "ok" if o.get("ok") else o.get("error", "")[:120])
                finally:
                    db.close()
            except Exception:
                logger.exception("采集轮询异常")
            stop.wait(30)

    t = threading.Thread(target=_collector_loop, name="webapp-refresh-collector", daemon=True)
    t.start()
    try:
        yield
    finally:
        stop.set()
        t.join(timeout=5)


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

# CORS（最外层）：本机单用户。
#
# allow_origin_regex 的由来（现场报告 M10-PUB-CORS-20261210）：原配置只放行
# Vite 5173，而 DSH 桌面宿主的 Web 端口每次启动随机分配（实测 6525/2978/38858/9716…），
# 宿主面板以 iframe + fetch 跨源访问 8010，Origin 永远不在静态清单里——
# CORSMiddleware 只回 allow-credentials 不回 allow-origin，浏览器判无效 CORS，
# 面板长期显示「后端不可达」而 /health 实际 200（命令行无 Origin 头测不出来）。
# 修复：allow_origin_regex 放行任意本机回环来源（http/https + localhost/127.0.0.1/[::1]
# + 任意端口），覆盖 DSH 随机端口且不放宽到外部主机（evil.com/内网 IP 实测仍拒绝）。
# 注意：allow_credentials=True 时 ACAO 必须回显具体来源，不能是 *。
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$",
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
    """应用库探活 + 进程身份（pid/启动秒数/库路径）。

    B-3（现场报告 2026-12-11）：面板探活此前 no-cors 拿不到状态码与响应体，
    8010 被别的服务占用时误判「可达」。返回体带 {status,db,version} 身份三元组
    （面板 mismatch 判定依据）与 pid/uptime_s/db_path/warehouse（doctor 冒烟用）。
    """
    db = "up" if _db_up() else "down"
    return JSONResponse(
        status_code=200 if db == "up" else 503,
        content={
            "status": "ok" if db == "up" else "degraded",
            "db": db,
            "version": settings.app_version,
            "pid": os.getpid(),
            "uptime_s": int(_time.time() - _STARTED_AT),
            "db_path": settings.app_db_path,
            "warehouse": str(settings.warehouse_db_file),
        },
    )


# ---------------------------------------------------------------------------
# 网页小程序真实路由（018 全屏页契约）：/webapp/{id} 直接伺服产物 HTML；
# /latest 版本水位与 /files/{name} 数据文件沿用 api/v1 同款载荷。
# 须注册在 SPA 兜底之前——否则 /webapp/{id} 落进 index.html（画廊），
# 「打开」按钮与页面自举 fetch 全部打空（2026-12-04 实测缺陷）。
# ---------------------------------------------------------------------------
from fastapi.responses import HTMLResponse, Response  # noqa: E402
from app.models.webapp import WebApp as _WebApp  # noqa: E402


@app.get("/webapp/{webapp_id}", include_in_schema=False, summary="网页小程序产物页（动态网页：自动注入数据脚本与轮询刷新）")
def webapp_page(webapp_id: int) -> Response:
    """产物页 = 存储 HTML + 服务端合成的动态层：

    - <head> 前注入 <script src="/webapp/{id}/files/data">（M10_DATA_FILES['data']，
      页面直接读它渲染；无数据文件时不注入）；
    - 注入 30s 轮询 /webapp/{id}/latest 的水位守卫，水位变化自动 location.reload()，
      重载后服务端重新合成最新数据脚本——页面与数据彻底解耦（app_update(data) 在线生效）。
    """
    import json as _json

    from sqlalchemy import select as _select

    from app.core.database import SessionLocal as _SessionLocal
    from app.services import webapp_service as _webapp_service

    db = _SessionLocal()
    try:
        w = db.scalar(_select(_WebApp).where(_WebApp.tenant_id == 1, _WebApp.id == int(webapp_id)))
        if w is None:
            raise HTTPException(status_code=404, detail="webapp 不存在")
        wid = int(w.id)
        latest = _webapp_service.latest(db, wid)
        ts = (latest.get("files") or {}).get("data") or "none"
        inject = ""
        if ts != "none":
            inject += f'<script src="/webapp/{wid}/files/data"></script>\n'
        inject += (
            '<script>(function p(){fetch("/webapp/' + str(wid) + '/latest").then(function(r){return r.json()})'
            ".then(function(j){var t=((j.data||{}).files||{})[\"data\"]||\"none\";"
            "if(t!==_M10_TS_)location.reload();else setTimeout(p,30000)})"
            ".catch(function(){setTimeout(p,30000)})})();</script>"
        ).replace("_M10_TS_", _json.dumps(ts))
        html = w.html
        if "</head>" in html:
            html = html.replace("</head>", inject + "</head>", 1)
        else:
            html = inject + html
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})
    finally:
        db.close()


@app.get("/webapp/{webapp_id}/latest", include_in_schema=False, summary="产物页版本水位（全屏页轮询）")
def webapp_page_latest(webapp_id: int) -> JSONResponse:
    from app.core.database import SessionLocal as _SessionLocal
    from app.schemas.common import ok as _ok
    from app.services import webapp_service as _webapp_service

    db = _SessionLocal()
    try:
        return JSONResponse(_ok(_webapp_service.latest(db, int(webapp_id))))
    finally:
        db.close()


@app.get("/webapp/{webapp_id}/files/{name}", include_in_schema=False, summary="产物页数据文件（JSONP .js 原文，script 注入用）")
def webapp_page_file(webapp_id: int, name: str) -> Response:
    from app.core.database import SessionLocal as _SessionLocal
    from app.services import webapp_service as _webapp_service

    db = _SessionLocal()
    try:
        f = _webapp_service.get_webapp_file(db, int(webapp_id), name)
        return Response(f["content"], media_type="application/javascript; charset=utf-8",
                        headers={"Cache-Control": "no-cache"})
    finally:
        db.close()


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
