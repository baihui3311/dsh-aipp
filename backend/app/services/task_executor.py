"""任务执行器（迭代 6 / T03，D6-5~D6-9，共享约定 42/43；018 起双管线分派）。

执行管线（D6-6 非流式=消费流式生成器，chat_service 零重构）：
  ① owner 实时身份：build_current_user(db, owner, jti=f"task:{task_id}")——
     与 deps.get_current_user 共享同一装配函数（D6-6①），roles→permissions
     每次执行实时 JOIN（撤 datasource:read 即退化纯对话，零工具调用不报错不造假数）；
  ② 变量替换（P1 R6-12）：{{today}}/{{yesterday}}/{{now}} 先替换再进 prepare_chat
     → user 消息落库为替换后文本；
  ③ prepare_chat（校验链/标记段裁剪/工具装配/user 落库全复用，D4-3 管线零特殊化；
     agent 已下线 40304 → task_run error、error_summary='智能体已下线'，不产生会话）；
  ④ async for drain stream_chat 全部 SSE 帧不外发：done 取 tokens/session_id、
     artifact 计数、error 记失败；
  ⑤ 收尾：会话 title=任务名+运行时间、source='task' 回写；task_run 终态落库
     （tokens=done 合计、artifact_count、latency_ms=墙钟）；job_task.last_run_at /
     next_run_at 回写（D6-14 触发后回写点）。

采集管线（018 DDL，迭代 12，task_kind='collect' 分派，无 LLM 零 token）：
  ① owner 实时身份同上（datasource:read 撤点即 error run，实时权限语义保持）；
  ② 权限二次复核（datasource:read，D4-3③ 语义）→ 视图/数据源存在性校验；
  ③ execute_view_query 公共核心（并发闸/IsView/TOP n/15s 熔断/序列化全套复用，
     limit=ds_preview_max_rows 与预览同上限，truncated 数据驱动）；
  ④ render_data_file 确定性渲染（无 LLM：同输入同输出）→ upsert_webapp_file
     （UQ 三元组 + touch webapp.updated_at 版本水位）→ 审计 webapp.data_refresh；
  ⑤ task_run 终态落库（tokens=NULL、artifact_count=0，成功含 row_count 于审计）。

护栏（双管线共用）：
- 并发槽（2.1.73 起，替代原 D6-5 全局 _exec_lock）：_task_slots
  asyncio.Semaphore(effect_task_concurrency)，默认 1=行为与全局串行一致，
  调大即允许多任务并行；排队协程挂起不占线程、不伤在线 SSE；
- 300s 超时（D6-5）：asyncio.wait_for → status='timeout'；
- owner 停用联动（D6-8）：触发时单点惰性判定，status≠'active' → 任务自动
  enabled=0+disabled_reason='owner_disabled'，不产生 run；
- 限流隔离（D6-9）：本模块=进程内调用链不经过 HTTP 层，30/分通用桶天然零消耗；
  ds 桶按 owner 键照常计数（query_view 应用层，不开豁免口子）。

job func 可导入性（D6-2）：run_scheduled_job 为模块级函数，JobStore pickle
序列化引用 "app.services.task_executor:run_scheduled_job"，args=[task_id]。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, Optional

from app.core.config import settings
from app.core.database import SessionLocal, utcnow
from app.core.errors import BizCode, BizError
from app.models.chat import ChatMessage, ChatSession
from app.models.datasource import Datasource, DatasourceView
from app.models.rbac import SysUser
from app.models.task import JobTask, TaskRun
from app.models.webapp import WebApp
from app.schemas.chat import ChatSendIn
from app.schemas.common import iso_z
from app.services import chat_service, effect_queue, webapp_service
from app.services.audit_service import write_audit
from app.services.datasource_service import granted_ds_ids
from app.services.preview_executor import execute_view_query
from app.services.scheduler_service import scheduler_service
from app.services.user_service import build_current_user
from starlette.concurrency import run_in_threadpool

logger = logging.getLogger(__name__)

# 并发槽（2.1.73）：原 scheduler_service._exec_lock 全局串行的可配置替身——
# 默认 effect_task_concurrency=1 与全局串行行为一致；调大即允许多任务并行执行
_task_slots: asyncio.Semaphore = asyncio.Semaphore(max(1, settings.effect_task_concurrency))

__all__ = [
    "RunOutcome",
    "substitute_variables",
    "run_scheduled_job",
    "execute_task",
]

# 变量替换（P1 R6-12）：{{today}}=本地 YYYY-MM-DD、{{yesterday}}=本地昨日、
# {{now}}=本地 YYYY-MM-DD HH:mm；共享纯函数（chat 发送侧预置提示词同一函数口径）
_VARIABLE_PATTERN = re.compile(r"\{\{\s*(today|yesterday|now)\s*\}\}")


def substitute_variables(text: str, now: Optional[datetime] = None) -> str:
    """替换输入文本中的时间变量（本地时区口径，D6-14；纯函数可单测）。

    now 缺省=当前服务器本地时间；未知变量名原样保留（不静默吞掉用户文本）。
    """
    local_now = now if now is not None else datetime.now()
    values = {
        "today": local_now.strftime("%Y-%m-%d"),
        "yesterday": (local_now - timedelta(days=1)).strftime("%Y-%m-%d"),
        "now": local_now.strftime("%Y-%m-%d %H:%M"),
    }
    return _VARIABLE_PATTERN.sub(lambda m: values[m.group(1)], text)


@dataclass
class RunOutcome:
    """drain stream_chat 的解析结果（done/artifact/error 三类事件的聚合）。"""

    session_id: Optional[int] = None
    tokens_in: Optional[int] = None
    tokens_out: Optional[int] = None
    artifact_count: int = 0
    error_message: Optional[str] = None


def _parse_sse_frame(frame: str) -> Optional[tuple]:
    """解析单条 SSE 帧为 (event, data_dict)；心跳注释帧/异常帧 → None。"""
    if not frame or frame.startswith(":"):
        return None
    event: Optional[str] = None
    data_text: Optional[str] = None
    for line in frame.splitlines():
        if line.startswith("event:"):
            event = line[len("event:"):].strip()
        elif line.startswith("data:"):
            data_text = line[len("data:"):].strip()
    if not event or not data_text:
        return None
    try:
        return event, json.loads(data_text)
    except json.JSONDecodeError:
        logger.warning("跳过解析失败的 SSE 帧：event=%s", event)
        return None


async def _drain_stream(prepared: chat_service.PreparedChat) -> RunOutcome:
    """消费 stream_chat 全部 SSE 帧不外发（D6-6③）：done 取 tokens/session_id、
    artifact 计数、error 记失败。工具循环/重试回退/DSML 清洗/tool 行落库/
    artifact 双轨/llm_call_log 计量全部由 chat_service 既有管线完成（零改动复用）。
    """
    outcome = RunOutcome(session_id=prepared.session_id)
    async for frame in chat_service.stream_chat(prepared):
        parsed = _parse_sse_frame(frame)
        if parsed is None:
            continue
        event, data = parsed
        if event == "done":
            outcome.tokens_in = data.get("tokens_in")
            outcome.tokens_out = data.get("tokens_out")
            outcome.session_id = data.get("session_id", outcome.session_id)
        elif event == "artifact":
            outcome.artifact_count += 1
        elif event == "error":
            outcome.error_message = str(data.get("message") or "执行失败")[:500]
    return outcome


async def run_scheduled_job(task_id: int) -> None:
    """调度触发入口（模块级可导入，JobStore args=[task_id]，D6-2）。

    任何异常仅 logger.exception——job 失败不自动重试，下个调度点自然再跑
    （约定 43）；APScheduler 侧 max_instances=1 防同任务重入。

    2.1.73 起调度触发改走持久效果队（effect_queue，kind='task.run'，
    dedup=f"task:{task_id}"）：入队即返回，执行由 Passes 循环认领——进程在
    「入队后、执行前」崩溃时效果行可见（failed/排队中），不再静默丢失；
    遗留 running 效果由 leader 上任时诚实落 failed 不补跑（对齐 D6-4）。
    """
    try:
        state = effect_queue.enqueue(
            "task.run", f"task:{int(task_id)}", {"task_id": int(task_id)}
        )
        if state == "error":
            # 入队失败（DB 瞬态）：退回进程内直接执行，保证本周期任务不丢
            logger.warning("效果入队失败，退回直接执行：task_id=%s", task_id)
            await execute_task(int(task_id), trigger="schedule")
    except Exception:  # noqa: BLE001 —— 调度器内异常永不外抛（共享约定 39）
        logger.exception("调度触发执行异常：task_id=%s", task_id)


async def execute_task(
    task_id: int, trigger: str, run_id: Optional[int] = None
) -> Optional[Dict[str, Any]]:
    """任务执行入口（并发槽排队点，2.1.73 起替代全局 _exec_lock）。

    - trigger='schedule'（run_id=None）：running 集合闸（重复触发跳过）→
      owner 校验 → 插 running 行 → 执行；
    - trigger='manual'（run_id 由 begin_manual_run 预插，running 集合已登记）：
      直接复用该行执行；
    - 终态（success/error/timeout）统一 finalize：会话回写 + task_run 落库 +
      last_run_at/next_run_at 回写 + 解除 running 登记。
    """
    async with _task_slots:  # 并发槽（effect_task_concurrency；1=与原全局串行等价）
        return await _execute_locked(int(task_id), trigger, run_id)


def _finalize(
    db,
    *,
    task: JobTask,
    run: TaskRun,
    status: str,
    session_id: Optional[int],
    error_summary: Optional[str],
    tokens_in: Optional[int],
    tokens_out: Optional[int],
    artifact_count: Optional[int],
    latency_ms: int,
) -> None:
    """终态落库（D6-6④）：会话 title/source 回写 + task_run 终态 + last_run_at。

    会话 title=任务名+运行时间（本地，D6-6④）；source='task'（R6-09 系统会话标记，
    历史页「定时任务」徽标数据源）。
    """
    if session_id is not None:
        session = db.get(ChatSession, int(session_id))
        if session is not None:
            session.source = "task"
            session.title = f"{task.name} · {datetime.now():%Y-%m-%d %H:%M}"[:200]
    run.status = status
    run.session_id = session_id
    run.error_summary = error_summary
    run.tokens_in = tokens_in
    run.tokens_out = tokens_out
    run.artifact_count = artifact_count
    run.latency_ms = latency_ms
    run.finished_at = utcnow()
    task.last_run_at = run.started_at
    task.updated_at = utcnow()
    db.commit()


async def _execute_locked(
    task_id: int, trigger: str, run_id: Optional[int]
) -> Optional[Dict[str, Any]]:
    """串行锁内执行体（schedule/manual 同管线）。"""
    started = time.monotonic()
    db = SessionLocal()
    run: Optional[TaskRun] = None
    session_id: Optional[int] = None
    try:
        task = db.get(JobTask, task_id)
        if task is None or task.tenant_id != 1:
            logger.warning("任务不存在，跳过执行：task_id=%s", task_id)
            return None

        if run_id is None:
            # ---- 调度触发路径：running 集合闸（D6-7②；max_instances=1 之外的兜底层）----
            if task_id in scheduler_service.running_ids:
                logger.warning("任务已在执行中，调度触发跳过：task_id=%s", task_id)
                return None
            # owner 停用联动（D6-8：触发时单点惰性判定，不产生 run）
            owner = db.get(SysUser, task.owner_user_id)
            if owner is None or owner.status != "active":
                from app.services.task_service import auto_disable_for_owner

                auto_disable_for_owner(db, task)
                return None
            run = TaskRun(
                tenant_id=task.tenant_id,
                job_task_id=task_id,
                status="running",
                trigger="schedule",
                started_at=utcnow(),
            )
            db.add(run)
            db.commit()
            scheduler_service.mark_running(task_id)
        else:
            # ---- 手动路径：run 行与 running 登记已由 begin_manual_run 完成 ----
            run = db.get(TaskRun, int(run_id))
            if run is None:
                logger.warning("手动运行行不存在，跳过执行：run_id=%s", run_id)
                scheduler_service.unmark_running(task_id)
                return None

        # ① owner 实时身份（D6-6①/D6-8③：每次执行重新装配，撤点即退化纯对话）
        owner = db.get(SysUser, task.owner_user_id)
        owner_ctx = build_current_user(db, owner, jti=f"task:{task_id}")

        # 018 双管线分派：collect=确定性采集（无 LLM 零 token），chat=对话管线
        if task.task_kind == "collect":
            # 2026-09-23 用户口径「执行不影响前端操作」：采集体（渲染/落库/提交，
            # ds 模式逐视图循环）是同步重活，直接跑会阻塞事件循环拖慢全部前端
            # 请求——整体移入线程池，线程内自带事件循环消费异步查询核心
            # （execute_view_query 内部 to_thread 在子线程同样安全）。全局串行锁
            # 仍由本协程持有（asyncio.Lock 排队不阻塞），DB 会话线程内新建不跨线程共享。
            return await run_in_threadpool(
                _execute_collect_in_thread,
                task_id=int(task.id), trigger=trigger, run_id=int(run.id),
                owner_ctx=owner_ctx, started=started,
            )

        # ② 变量替换（P1 R6-12：替换后文本进 prepare_chat → user 消息落库为替换后文本）
        input_text = substitute_variables(task.input_text)

        # ③ prepare_chat（D4-3 实时权限管线零特殊化；agent 下线 → 不产生会话）
        # 同步 DB 编排经线程池执行，不阻塞事件循环（与 HTTP 路由同口径）
        try:
            prepared = await run_in_threadpool(
                chat_service.prepare_chat,
                db,
                owner_ctx,
                ChatSendIn(
                    agent_code=task.agent_code,
                    input=input_text,
                    session_id=None,
                    entry_id=task.app_entry_id,
                ),
            )
            session_id = int(prepared.session_id)
        except BizError as exc:
            error_summary = (
                "智能体已下线" if exc.code == BizCode.AGENT_OFFLINE else exc.message[:500]
            )
            _finalize(
                db, task=task, run=run, status="error", session_id=None,
                error_summary=error_summary, tokens_in=None, tokens_out=None,
                artifact_count=None, latency_ms=int((time.monotonic() - started) * 1000),
            )
            logger.warning("任务流前校验失败：task_id=%s code=%s", task_id, exc.code)
            return {"run_id": int(run.id), "status": "error"}

        # ④ drain（300s wait_for 超时 → CancelledError 分支已产部分 truncated=1，D6-5②）
        status = "error"
        error_summary: Optional[str] = None
        tokens_in: Optional[int] = None
        tokens_out: Optional[int] = None
        artifact_count: Optional[int] = None
        try:
            outcome = await asyncio.wait_for(
                _drain_stream(prepared), timeout=settings.task_exec_timeout_seconds
            )
            session_id = outcome.session_id or session_id
            if outcome.error_message:
                error_summary = outcome.error_message
            else:
                status = "success"
                tokens_in = outcome.tokens_in
                tokens_out = outcome.tokens_out
                artifact_count = outcome.artifact_count
        except asyncio.TimeoutError:
            status = "timeout"
            error_summary = f"执行超时（{settings.task_exec_timeout_seconds}s），已自动中止"
        except asyncio.CancelledError:
            # 进程关停取消：按未完结诚实落库（D6-7④ 孤儿口径的人为取消等价）后上抛
            _finalize(
                db, task=task, run=run, status="error", session_id=session_id,
                error_summary="进程中断，运行未完结", tokens_in=None, tokens_out=None,
                artifact_count=None, latency_ms=int((time.monotonic() - started) * 1000),
            )
            scheduler_service.unmark_running(task_id)
            raise

        # ⑤ 终态落库（tokens=done 合计；对账口径=该会话 llm_call_log 合计，附录 C.2）
        latency_ms = int((time.monotonic() - started) * 1000)
        _finalize(
            db, task=task, run=run, status=status, session_id=session_id,
            error_summary=error_summary, tokens_in=tokens_in, tokens_out=tokens_out,
            artifact_count=artifact_count, latency_ms=latency_ms,
        )
        logger.info(
            "任务执行完结：task_id=%s run_id=%s trigger=%s status=%s latency=%dms",
            task_id, run.id, trigger, status, latency_ms,
        )
        return {"run_id": int(run.id), "status": status}
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 —— 执行器异常兜底：run 行诚实落 error 不外抛
        logger.exception("任务执行未捕获异常：task_id=%s trigger=%s", task_id, trigger)
        if run is not None:
            try:
                task_row = db.get(JobTask, task_id)
                if task_row is not None:
                    _finalize(
                        db, task=task_row, run=run, status="error",
                        session_id=session_id, error_summary="服务器内部错误",
                        tokens_in=None, tokens_out=None, artifact_count=None,
                        latency_ms=int((time.monotonic() - started) * 1000),
                    )
            except Exception:  # noqa: BLE001
                logger.exception("任务执行兜底落库失败：task_id=%s", task_id)
        return {"run_id": int(run.id), "status": "error"} if run is not None else None
    finally:
        if run is not None:
            scheduler_service.unmark_running(task_id)
            # D6-14 触发后回写点：next_run_at 重算（调度与手动同口径；任务仍启用才回写）
            try:
                scheduler_service.next_run_writeback(task_id)
            except Exception:  # noqa: BLE001
                logger.exception("next_run_at 回写异常：task_id=%s", task_id)
        db.close()


# ---------------------------------------------------------------------------
# 效果队处理器（2.1.73）：调度触发的实际执行体由 Passes 循环在此认领
# ---------------------------------------------------------------------------

@effect_queue.register_handler("task.run")
async def _handle_task_run(payload: Dict[str, Any]) -> None:
    task_id = int(payload.get("task_id") or 0)
    if task_id <= 0:
        raise ValueError(f"task.run payload 缺 task_id：{payload!r}")
    await execute_task(task_id, "schedule")


# ---------------------------------------------------------------------------
# 采集管线（018 DDL，迭代 12；task_kind='collect'，无 LLM 零 token）
# ---------------------------------------------------------------------------

_COLLECT_PERMISSION_MESSAGE = "当前账号未开通数据查询权限，请联系管理员开通"


def _view_file_name(view_name: str) -> str:
    """按数据源采集模式下视图→数据文件名派生（确定性）：取末段标识符、非法
    字符归一 _、非字母数字开头补前缀、补 .js 后缀（与 COLLECT_FILE_PATTERN 同宽）。"""
    base = view_name.strip().lower().split(".")[-1]
    base = re.sub(r"[^a-z0-9._-]+", "_", base).strip("._-") or "view"
    if not re.match(r"^[a-z0-9]", base):
        base = f"v_{base}"
    return f"{base[:80].rstrip('._-')}.js"


async def _collect_by_datasource(db, task: JobTask, owner_ctx) -> int:
    """按数据源采集（041，2026-09-23）：数据权限闸（datasource:read 豁免，否则
    须命中 021 使用授权 granted_ds_ids）→ 枚举该数据源全部启用视图 → 逐视图
    execute_view_query（公共核心全套防线）→ 按视图名派生数据文件名渲染推送
    （upsert 含 touch webapp.updated_at）。collect_file 在本模式无语义。

    单视图失败不中断（失败明细入审计+留痕报告），全部失败抛首个 BizError（error run）；
    返回 {"row_count", "datasource", "views": pushed, "failed": failed}（会话留痕用）。
    execute_view_query 无用户参数，视图数据面与定点采集
    同口径（RLS 口径 P0 待拍板，本批次不扩面）。
    """
    if "datasource:read" not in owner_ctx.permissions:
        allowed = granted_ds_ids(db, owner_ctx)
        if allowed is not None and int(task.datasource_id) not in allowed:
            raise BizError(BizCode.PERMISSION_DENIED, _COLLECT_PERMISSION_MESSAGE, 403)
    ds = db.get(Datasource, int(task.datasource_id))
    if ds is None or ds.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "数据源不存在", 404)
    views = (
        db.query(DatasourceView)
        .filter(
            DatasourceView.datasource_id == int(ds.id),
            DatasourceView.status == "active",
        )
        .order_by(DatasourceView.id)
        .all()
    )
    if not views:
        raise BizError(BizCode.NOT_FOUND, "数据源暂无已启用视图，无法采集", 404)

    pushed: list = []
    failed: list = []
    first_error: Optional[BizError] = None
    used: set = set()
    for view in views:
        file_name = _view_file_name(view.view_name)
        seq = 2
        while file_name in used:  # 末段同名视图去重：name_2.js、name_3.js…
            file_name = f"{file_name[:-3]}_{seq}.js"
            seq += 1
        used.add(file_name)
        try:
            data = await execute_view_query(
                db, int(ds.id), int(view.id),
                limit=settings.ds_preview_max_rows, for_tool=True,
            )
        except BizError as exc:
            failed.append({"view": view.view_name, "error": exc.message[:200]})
            first_error = first_error or exc
            continue
        content = webapp_service.render_data_file(
            file_name,
            view_name=view.view_name,
            columns=data["columns"],
            rows=data["rows"],
            truncated=bool(data.get("truncated")),
            updated_at=iso_z(utcnow()),
        )
        webapp_service.upsert_webapp_file(db, int(task.webapp_id), file_name, content)
        # 逐视图立即提交：upsert 会 UPDATE webapp.updated_at 持行级 X 锁，
        # 若跨循环挂到末尾统一 commit，目录页 JOIN webapp 的读会被锁等待卡住数十秒
        db.commit()
        pushed.append({"file": file_name, "view": view.view_name,
                       "row_count": int(data["row_count"]),
                       "truncated": bool(data.get("truncated"))})
    total = sum(int(p["row_count"]) for p in pushed)
    write_audit(
        db, action="webapp.data_refresh", user_id=owner_ctx.id,
        target=str(int(task.webapp_id)),
        detail={
            "task_id": int(task.id), "mode": "datasource",
            "datasource": ds.code, "file": None, "view": None,
            "views": pushed, "row_count": total,
            "truncated": any(bool(p["truncated"]) for p in pushed),
            "failed": failed,
        },
    )
    db.commit()
    if not pushed and first_error is not None:
        raise first_error
    return {"row_count": total, "datasource": ds.code, "views": pushed, "failed": failed}


async def _run_collect(db, task: JobTask, owner_ctx) -> Dict[str, Any]:
    """采集执行体：权限复核 → 视图查询（公共核心全套防线）→ 确定性渲染 →
    upsert 数据文件 + touch webapp.updated_at → 审计。返回留痕明细
    {"row_count", "mode": view/datasource/touch, "target", "files": [...]}
    （会话留痕用，2026-09-23）。

    BizError 直抛（调用方落 error run + error_summary）：
    - 权限二次复核（D4-3③ 语义）：撤 datasource:read 即 error，实时权限语义保持；
    - 视图/数据源存在性：018 不建 FK，物理删除后触发 → 404「视图不存在或未启用」；
    - execute_view_query 内部 42901（并发闸满）/50402（连接失败）/50000（查询失败）
      透传——调度重跑下一周期自然恢复。

    视图选填二选一（2026-09-23）：task.view_id 为空且 task.datasource_id 为空 →
    不拉数不写文件，仅 touch webapp.updated_at + 审计（row_count=0），网页小程序
    内容保持不变；task.datasource_id 非空 → 按数据权限采集该数据源全部启用视图
    （_collect_by_datasource）。
    """
    if task.view_id is None:
        if task.datasource_id is None:
            webapp_service.touch_webapp(db, int(task.webapp_id))
            write_audit(
                db, action="webapp.data_refresh", user_id=owner_ctx.id,
                target=str(int(task.webapp_id)),
                detail={"task_id": int(task.id), "file": None, "view": None,
                        "row_count": 0, "truncated": False},
            )
            db.commit()
            return {"row_count": 0, "mode": "touch", "target": None, "files": [],
                    "failed": []}
        res = await _collect_by_datasource(db, task, owner_ctx)
        return {"row_count": res["row_count"], "mode": "datasource",
                "target": res["datasource"], "files": res["views"],
                "failed": res["failed"]}
    if "datasource:read" not in owner_ctx.permissions:
        raise BizError(BizCode.PERMISSION_DENIED, _COLLECT_PERMISSION_MESSAGE, 403)
    view = db.get(DatasourceView, int(task.view_id))
    ds = db.get(Datasource, view.datasource_id) if view is not None else None
    if view is None or view.status != "active" or ds is None or ds.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "数据源视图不存在或未启用", 404)

    data = await execute_view_query(
        db, int(ds.id), int(view.id),
        limit=settings.ds_preview_max_rows, for_tool=True,
    )
    file_name = task.collect_file or webapp_service.COLLECT_FILE_DEFAULT
    content = webapp_service.render_data_file(
        file_name,
        view_name=view.view_name,
        columns=data["columns"],
        rows=data["rows"],
        truncated=bool(data.get("truncated")),
        updated_at=iso_z(utcnow()),
    )
    webapp_service.upsert_webapp_file(db, int(task.webapp_id), file_name, content)
    write_audit(
        db, action="webapp.data_refresh", user_id=owner_ctx.id,
        target=str(int(task.webapp_id)),
        detail={
            "task_id": int(task.id), "file": file_name, "view": view.view_name,
            "row_count": int(data["row_count"]), "truncated": bool(data.get("truncated")),
        },
    )
    db.commit()
    return {"row_count": int(data["row_count"]), "mode": "view",
            "target": view.view_name, "failed": [],
            "files": [{"file": file_name, "view": view.view_name,
                       "row_count": int(data["row_count"]),
                       "truncated": bool(data.get("truncated"))}]}


def _record_collect_session(
    db,
    *,
    task: JobTask,
    owner_ctx,
    trigger: str,
    status: str,
    error_summary: Optional[str],
    detail: Optional[Dict[str, Any]],
) -> int:
    """采集运行留痕会话（2026-09-23，用户口径「会话不要清理，要留记录」）：
    source='task' 系统会话（_finalize 回写 title）+ user/assistant 两条 text 消息
    ——user=采集指令，assistant=执行结果明细（文件/行数/失败原因）。会话留存在
    历史页「定时任务」分组，运行记录「查看」按钮经 run.session_id 回放。

    agent_code 取任务绑定值，collect 任务未绑定时用 collect-task 占位
    （agent 表无此行 → 回放端 offline 横幅=仅供回看，不影响消息渲染）。
    留痕失败只降级日志不阻断 run 终态落库。
    """
    try:
        webapp = db.get(WebApp, int(task.webapp_id))
        webapp_desc = f"「{webapp.title}」" if webapp is not None else f"#{task.webapp_id}"
        trigger_desc = "定时调度" if trigger == "schedule" else "手动运行"
        if detail is not None and detail["mode"] == "view":
            scope = f"指定视图「{detail['target']}」"
        elif detail is not None and detail["mode"] == "datasource":
            scope = f"数据源「{detail['target']}」全部启用视图（按数据权限采集）"
        else:
            scope = "未指定视图/数据源（仅刷新小程序版本水位）"
        user_text = (
            f"【定时采集】{task.name}\n"
            f"目标小程序：{webapp_desc}\n"
            f"采集范围：{scope}\n"
            f"触发方式：{trigger_desc}"
        )
        if status == "success" and detail is not None:
            # 数据更新报告（2026-09-23 用户口径「查看会话要看到更新了哪些内容」）
            lines = [
                "📊 数据更新报告",
                f"更新时间：{datetime.now():%Y-%m-%d %H:%M:%S}",
                f"目标小程序：{webapp_desc}",
            ]
            if detail["files"]:
                lines.append(
                    f"更新内容：{len(detail['files'])} 个数据文件，"
                    f"共 {detail['row_count']} 行数据"
                )
                for item in detail["files"]:
                    cut = "（已截断）" if item.get("truncated") else ""
                    lines.append(f"- {item['file']}（来源视图 {item['view']}，"
                                 f"{item['row_count']} 行{cut}）")
            else:
                lines.append("更新内容：无（仅刷新小程序版本水位，网页内容保持不变）")
            failed_items = detail.get("failed") or []
            if failed_items:
                lines.append(f"失败视图：{len(failed_items)} 个（单视图失败不影响其余视图）")
                for item in failed_items:
                    lines.append(f"- {item['view']}：{item['error']}")
            assistant_text = "\n".join(lines)
        elif status == "timeout":
            assistant_text = (
                f"⚠️ 数据更新报告：采集执行超时（{settings.task_exec_timeout_seconds}s），"
                "已自动中止，本次未产生数据更新。"
            )
        else:
            assistant_text = (
                f"⚠️ 数据更新报告：采集执行失败：{error_summary or '未知错误'}，"
                "本次未产生数据更新。"
            )
        session = ChatSession(
            tenant_id=task.tenant_id,
            user_id=owner_ctx.id,
            agent_code=task.agent_code or "collect-task",
            title="新对话",
            source="task",
        )
        db.add(session)
        db.flush()
        for seq, (role, text) in enumerate(
            [("user", user_text), ("assistant", assistant_text)], start=1
        ):
            db.add(ChatMessage(
                session_id=session.id, seq=seq, role=role, msg_type="text",
                content_json=json.dumps({"text": text}, ensure_ascii=False),
            ))
        db.commit()
        return int(session.id)
    except Exception:  # noqa: BLE001 —— 留痕失败不阻断 run 终态
        db.rollback()
        logger.exception("采集运行留痕会话落库失败：task_id=%s", task.id)
        return None


def _execute_collect_in_thread(
    *,
    task_id: int,
    trigger: str,
    run_id: int,
    owner_ctx,
    started: float,
) -> Optional[Dict[str, Any]]:
    """采集管线线程池入口（2026-09-23 执行后台化）：线程内新建 DB 会话与事件循环，
    复用 _execute_collect_locked 全套护栏（超时/留痕/终态落库）。owner_ctx 为已
    装配的不可变身份对象，跨线程传递安全；进程关停时本线程随解释器收尾，
    running 登记由调用方 finally 统一解除。"""
    db = SessionLocal()
    try:
        task = db.get(JobTask, task_id)
        run = db.get(TaskRun, int(run_id))
        if task is None or run is None:
            logger.warning("采集执行前置行缺失，跳过：task_id=%s run_id=%s", task_id, run_id)
            return None
        return asyncio.run(_execute_collect_locked(
            db, task=task, run=run, owner_ctx=owner_ctx,
            trigger=trigger, started=started,
        ))
    finally:
        db.close()


async def _execute_collect_locked(
    db,
    *,
    task: JobTask,
    run: TaskRun,
    owner_ctx,
    trigger: str,
    started: float,
) -> Dict[str, Any]:
    """串行锁内采集执行体（schedule/manual 同管线）：执行 → 留痕会话 → 终态落库。

    2026-09-23 起经 _execute_collect_in_thread 在线程池事件循环内运行
    （执行不影响前端操作）；tokens=NULL（无 LLM）；artifact_count 成功=0、
    异常/超时=None；超时与 CancelledError 口径对齐 chat 管线（D6-5/D6-7④）。
    每次执行落一条 source='task' 留痕会话（会话不清理，运行记录可回放）。
    """
    status = "error"
    error_summary: Optional[str] = None
    artifact_count: Optional[int] = None
    detail: Optional[Dict[str, Any]] = None
    try:
        try:
            detail = await asyncio.wait_for(
                _run_collect(db, task, owner_ctx),
                timeout=settings.task_exec_timeout_seconds,
            )
            status = "success"
            artifact_count = 0
            logger.info(
                "采集任务执行完结：task_id=%s run_id=%s trigger=%s rows=%d",
                task.id, run.id, trigger, detail["row_count"],
            )
        except asyncio.TimeoutError:
            status = "timeout"
            error_summary = f"执行超时（{settings.task_exec_timeout_seconds}s），已自动中止"
        except BizError as exc:
            error_summary = exc.message[:500]
        latency_ms = int((time.monotonic() - started) * 1000)
        session_id = _record_collect_session(
            db, task=task, owner_ctx=owner_ctx, trigger=trigger,
            status=status, error_summary=error_summary, detail=detail,
        )
        _finalize(
            db, task=task, run=run, status=status, session_id=session_id,
            error_summary=error_summary, tokens_in=None, tokens_out=None,
            artifact_count=artifact_count, latency_ms=latency_ms,
        )
        return {"run_id": int(run.id), "status": status}
    except asyncio.CancelledError:
        _finalize(
            db, task=task, run=run, status="error", session_id=None,
            error_summary="进程中断，运行未完结", tokens_in=None, tokens_out=None,
            artifact_count=None, latency_ms=int((time.monotonic() - started) * 1000),
        )
        raise
