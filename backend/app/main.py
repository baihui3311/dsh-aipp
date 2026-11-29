"""FastAPI 入口：建 app、挂 CORS / 限流 / 请求日志 / 全局异常处理 / v1 路由、/health。

中间件顺序（add_middleware 后加者居外层）：
  CORS（最外，预检短路、429 也带 CORS 头）→ ClientIPNormalizer（2.1.63：先把 scope
  里带临时端口的对端 IP 洗成纯 IP）→ RateLimit（T02）→ RequestLog（最内）。

迭代 5 / D5-9：lifespan startup 为「会话清理懒自动」唯一锚点（无后台常驻原则顺延：
禁请求钩子、禁定时线程）——fire-and-forget 不阻塞应用起监听，任务内任何异常
仅落日志，应用启动永远成功；shutdown 阶段无清理责任。

迭代 6 / 拍板①（D6-1/D6-3，共享约定 39 破例收窄面）：lifespan 追加挂载「主事件
循环内一个受 sp_getapplock 选主约束的 AsyncIOScheduler 调度循环」——同为
fire-and-forget 不阻塞起监听，调度器内任何异常仅落日志；shutdown 取消调度任务
（scheduler.shutdown(wait=False) + 显式释放选主锁连接，dm_tran_locks 无残留）。
M10_SCHEDULER_DISABLED=1 时跳过挂载（pytest 进程经 conftest 置位——测试不跑真实
调度循环，调度器行为由 test_scheduler.py 以替身/内存 JobStore 机器断言）。
"""
from __future__ import annotations

import asyncio
import json as _json
import logging
import os
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import AsyncIterator, Set

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.api.v1.router import router as v1_router
from app.core.config import settings
from app.core.database import SessionLocal, engine
from app.core.errors import register_exception_handlers
from app.core.logging import RequestLogMiddleware, configure_logging
from app.core.redis_client import redis_ping
from app.core.security import decode_token, is_jti_revoked
from app.middleware.client_ip import ClientIPNormalizerMiddleware
from app.middleware.rate_limit import RateLimitMiddleware
from app.models.rbac import SysUser
from app.services import cleanup_service, effect_queue, local_bridge, model_channel_service
from app.services import event_sources, runtime_state  # noqa: F401  event_sources=效果处理器注册副作用（source.biz_alert / workitem.run）
from app.services.scheduler_service import scheduler_service

configure_logging(settings.log_level)
logger = logging.getLogger(__name__)

# fire-and-forget 任务句柄集合（防 GC 提前回收 task，Python 已知陷阱）
_background_tasks: Set[asyncio.Task] = set()


def _check_default_channel() -> None:
    """迭代 10 / T26①（D10-20）：默认模型通道启动巡检——默认通道缺失/disabled
    仅 WARNING 告警不阻断启动（告警语义）；任何异常仅落日志。"""
    try:
        db = SessionLocal()
        try:
            ok = model_channel_service.check_default_channel_startup(db)
        finally:
            db.close()
        if not ok:
            logger.warning(
                "启动巡检：默认模型通道缺失或不可用（is_default=1 行须存在且非 disabled）"
            )
    except Exception:  # noqa: BLE001 —— 巡检失败绝不阻断启动
        logger.exception("启动巡检：默认模型通道检查执行失败（不阻断启动）")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """startup：会话清理懒自动锚点（D5-9）。

    同步 SQLAlchemy 调用经 asyncio.to_thread 放线程池，create_task 不 await——
    大批量删除可能分钟级，绝不阻塞应用起监听；任务任何异常仅 logger.exception。
    进程退出时进行中任务随进程终止：已提交批次不受影响，未提交批回滚
    （D5-7 批间独立提交口径兜底）。
    """
    task = asyncio.create_task(asyncio.to_thread(cleanup_service.startup_purge_check))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)

    # 迭代 10 / T26①（D10-20）：默认模型通道启动巡检 fire-and-forget 挂载——
    # 同步 DB 调用放线程池不阻塞起监听（同 cleanup 先例）；缺失/disabled 仅告警
    channel_task = asyncio.create_task(asyncio.to_thread(_check_default_channel))
    _background_tasks.add(channel_task)
    channel_task.add_done_callback(_background_tasks.discard)

    # 迭代 6 / D6-1/D6-3：应用内调度器 fire-and-forget 挂载（paused 启动 + 选主循环；
    # 异常仅落日志不阻塞起监听，共享约定 39）。M10_SCHEDULER_DISABLED=1 跳过（pytest）。
    scheduler_task: asyncio.Task | None = None
    if os.environ.get("M10_SCHEDULER_DISABLED") != "1":
        scheduler_task = asyncio.create_task(scheduler_service.scheduler_main())
        _background_tasks.add(scheduler_task)
        scheduler_task.add_done_callback(_background_tasks.discard)

    # 迭代 7 / D7-12（共享约定 47 破例收窄面内第二例）：知识库文档管道拾取循环
    # fire-and-forget 挂载——受同一 leader 状态约束（scheduler_service.is_leader），
    # 非 leader 空转零 DB 写入，串行逐份即「全局同时仅 1 个管道」；异常仅落日志。
    # M10_KB_PIPELINE_DISABLED=1 跳过（pytest conftest 置位，同调度器开关先例）。
    from app.services.kb_pipeline_service import pipeline_main

    pipeline_task: asyncio.Task | None = None
    if os.environ.get("M10_KB_PIPELINE_DISABLED") != "1":
        pipeline_task = asyncio.create_task(pipeline_main())
        _background_tasks.add(pipeline_task)
        pipeline_task.add_done_callback(_background_tasks.discard)

    # 2.1.73 / dsh 对照 P0：效果队 Passes 循环 fire-and-forget 挂载（仅 leader 认领；
    # M10_EFFECTS_DISABLED=1 跳过，pytest 同调度器/管道开关先例）
    effects_task: asyncio.Task | None = None
    if os.environ.get("M10_EFFECTS_DISABLED") != "1":
        effects_task = asyncio.create_task(effect_queue.effects_main())
        _background_tasks.add(effects_task)
        effects_task.add_done_callback(_background_tasks.discard)

    # 2.1.73：启动上报——上一进程遗留的在飞影子行逐会话审计 chat.interrupted 后清理
    report_task = asyncio.create_task(
        asyncio.to_thread(runtime_state.report_interrupted_inflight)
    )
    _background_tasks.add(report_task)
    report_task.add_done_callback(_background_tasks.discard)
    yield
    # shutdown：取消调度循环（scheduler_main finally 内 shutdown(wait=False) +
    # 显式释放选主锁连接）；purge 任务独立于请求生命周期无清理责任
    if scheduler_task is not None and not scheduler_task.done():
        scheduler_task.cancel()
        with suppress(asyncio.CancelledError):
            await scheduler_task
    # shutdown：取消管道拾取循环（无持锁资源，取消即终；进行中文档残留 parsing
    # 由新 leader 上任僵尸回收重置 pending 重跑，D7-13③）
    if pipeline_task is not None and not pipeline_task.done():
        pipeline_task.cancel()
        with suppress(asyncio.CancelledError):
            await pipeline_task
    # shutdown：取消效果队 Passes 循环（无持锁资源，取消即终；在跑效果由下任
    # leader 上任时按遗留 running 诚实落 failed 不补跑）
    if effects_task is not None and not effects_task.done():
        effects_task.cancel()
        with suppress(asyncio.CancelledError):
            await effects_task


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    docs_url="/api/v1/docs",           # 契约 7.1：文档入口
    openapi_url="/api/v1/openapi.json",
    redoc_url=None,
    lifespan=lifespan,
)

# 请求日志（请求ID / 耗时），最内层
app.add_middleware(RequestLogMiddleware)

# 限流（T02）：登录 5 次/分/IP，认证用户 120 次/分/用户
app.add_middleware(RateLimitMiddleware)

# 客户端 IP 归一化（2.1.63）：剥掉 ARR/代理塞进 scope 的临时端口。
# add_middleware 后加者居外层 ⇒ 必须注册在限流之后，限流才吃到干净 IP。
app.add_middleware(ClientIPNormalizerMiddleware)

# CORS（最外层）：开发期放行 Vite dev（5173），生产期由部署包收紧
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 全局异常处理（统一 {"code","message","data"} 封装）
register_exception_handlers(app)

# v1 业务路由（T02：auth/users/roles/permissions；T03 追加 catalog）
app.include_router(v1_router, prefix="/api/v1")


# ---------------------------------------------------------------------------
# 2.1.55 桌面客户端本地文件代理桥（方案A阶段1）：read_local_file 磁盘执行派发
# 用户本机（见 app/services/local_bridge.py）。WS 握手带不了 Authorization 头，
# token 走 query；校验口径与 get_current_user 同源（JWT/吊销/停用/token_version）。
# ---------------------------------------------------------------------------
@app.websocket("/api/v1/ws/local-bridge")
async def ws_local_bridge(ws: WebSocket, token: str = "") -> None:
    """桌面客户端文件代理长连接：注册 user→连接，收 tool_result 落回 Future。"""
    await ws.accept()
    try:
        payload = decode_token(token, expected_type="access")
        if is_jti_revoked(str(payload.get("jti", ""))):
            await ws.close(code=4401, reason="token_revoked")
            return
    except Exception:
        await ws.close(code=4401, reason="token_invalid")
        return
    db = SessionLocal()
    user_id: int | None = None
    try:
        user = db.get(SysUser, int(payload["sub"]))
        if (user is None or user.status != "active"
                or user.token_version != int(payload.get("tv", -1))):
            await ws.close(code=4401, reason="token_invalid")
            return
        user_id = user.id
    finally:
        db.close()
    await local_bridge.register(user_id, ws)
    try:
        await ws.send_text(_json.dumps(
            {"type": "bridge_ready", "version": settings.app_version}))
        while True:
            raw = await ws.receive_text()
            try:
                msg = _json.loads(raw)
            except ValueError:
                continue
            mtype = msg.get("type")
            if mtype == "tool_result":
                result = msg.get("result")
                local_bridge.settle(
                    str(msg.get("id") or ""),
                    result if isinstance(result, dict) else None,
                )
            elif mtype == "ping":
                await ws.send_text(_json.dumps({"type": "pong"}))
    except WebSocketDisconnect:
        pass
    finally:
        if user_id is not None:
            local_bridge.unregister(user_id, ws)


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
    """契约 7.6：全部 up 返回 200；任一下游 down 则 status=degraded 且 HTTP 503。"""
    db = "up" if _db_up() else "down"
    redis_status = "up" if redis_ping() else "down"
    ok = db == "up" and redis_status == "up"
    return JSONResponse(
        status_code=200 if ok else 503,
        content={
            "status": "ok" if ok else "degraded",
            "db": db,
            "redis": redis_status,
            "version": settings.app_version,
        },
    )


# ---------------------------------------------------------------------------
# CS 模式静态托管（2026-09-06）：桌面客户端直连本服务，由后端直接下发前端产物。
# 目录解析顺序：M10_WEB_DIST 显式指定 > backend 上级的 web/dist（开发仓与部署
# 目录同构：InstallDir 下 backend/ 与 web/dist 同级）；目录缺失则不挂载——
# BS/IIS 模式与 pytest 行为不变。须注册在 v1 路由与 /health 之后（FastAPI 按
# 注册顺序匹配，业务路由优先命中）。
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
        # 入口页禁止启发式缓存：FileResponse 只带 ETag/Last-Modified，Chromium 会按
        # 启发式直接用旧缓存不回源，客户端/浏览器拿不到新版本（CS 窗控让位失效即此因）
        return FileResponse(_web_dist / "index.html", headers={"Cache-Control": "no-cache"})

    logger.info("CS 静态托管已启用，前端产物目录：%s", _dist_resolved)
