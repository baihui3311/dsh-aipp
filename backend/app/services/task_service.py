"""定时任务服务（迭代 6 / T03，契约 §7.4）。

职责：
- 任务 CRUD（数据范围=本人，他人 id 40401 不暴露存在性，约定 43）+ 启停 + 删除留史
- 启用中每用户 ≤20 闸口（40001，settings.task_max_enabled_per_user）
- 调度三模式翻译（D6-14，不暴露 cron）：build_trigger → APScheduler 触发器；
  compute_next_run 纯函数（UTC 落库本地触发，跨日/跨周/月末分支 pytest 覆盖）
- 先写库后同步调度器（共享约定 41，经 scheduler_service.sync_task / remove_job）
- 手动「立即运行」前置闸（D6-7② 双闸：进程内 running 集合 + DB running 行）→
  插 running 行后立即返回，执行由 API 层 fire-and-forget 发起
- owner 停用联动（D6-8）：触发时单点惰性判定，owner.status≠'active' →
  enabled=0 + disabled_reason='owner_disabled' + 审计 task.toggle（operator='system'）
- 写操作全部落审计 task.*（create/update/toggle/delete/run）

时区口径（D6-14/附录 D-3）：调度器 timezone=进程本地（服务器 UTC+8，无 DST）；
daily/weekly 的 HH:mm=服务器本地时间；next_run_at 落库 UTC（DATETIME2 传统），
接口 ISO UTC 下发。_utc_to_local/_local_to_utc 为本模块唯二换算点（禁散落）。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import utcnow
from app.core.deps import CurrentUser
from app.core.errors import BizCode, BizError
from app.models.agent import Agent
from app.models.catalog import AppEntry
from app.models.datasource import Datasource, DatasourceView
from app.models.rbac import SysUser
from app.models.task import JobTask, TaskRun
from app.models.webapp import WebApp
from app.schemas.common import iso_z
from app.schemas.task import TaskCreateIn, TaskUpdateIn, validate_schedule
from app.services.audit_service import write_audit
from app.services.datasource_service import granted_ds_ids
from app.services.scheduler_service import scheduler_service
from app.services.webapp_service import COLLECT_FILE_DEFAULT, COLLECT_FILE_PATTERN

logger = logging.getLogger(__name__)

__all__ = [
    "compute_next_run",
    "build_trigger",
    "substitute_target_time",
    "list_tasks",
    "get_task",
    "create_task",
    "update_task",
    "toggle_task",
    "delete_task",
    "begin_manual_run",
    "list_runs",
    "list_all_runs",
    "auto_disable_for_owner",
]

# weekly weekday(1=周一 ISO) → APScheduler CronTrigger day_of_week 字串（D6-14）
_WEEKDAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

_ENABLED_LIMIT_MESSAGE = f"启用中的任务已达上限 {settings.task_max_enabled_per_user} 个，请先停用部分任务"


# ---------------------------------------------------------------------------
# 时区换算（D6-14：UTC 落库 / 本地触发；唯二换算点）
# ---------------------------------------------------------------------------

def _utc_to_local(dt_utc: datetime) -> datetime:
    """UTC naive → 服务器本地 naive（进程时区，D6-14 书面口径）。"""
    return dt_utc.replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None)


def _local_to_utc(dt_local: datetime) -> datetime:
    """服务器本地 naive → UTC naive（naive.astimezone 按本地时区解释）。"""
    return dt_local.astimezone(timezone.utc).replace(tzinfo=None)


# ---------------------------------------------------------------------------
# compute_next_run 纯函数（D6-14；输入 UTC naive，输出 UTC naive）
# ---------------------------------------------------------------------------

def compute_next_run(
    schedule_type: str, schedule_json: Dict[str, Any], now: datetime
) -> datetime:
    """计算下一次触发时间（UTC naive）。

    - interval_hours {"hours":N}：now + N 小时（绝对时长，与时区无关；
      与 build_trigger 的 IntervalTrigger(hours=N, start_date=now+N) 首跑点一致）
    - daily {"time":"HH:mm"}：本地今日 HH:mm，已过则明日（跨日/月末自然进位）
    - weekly {"time":"HH:mm","weekday":1..7}：本地本周 weekday HH:mm，
      已过则下周（weekday 1=周一 ISO 口径，与 CronTrigger day_of_week 一致）

    schedule_json 先经 validate_schedule 规范化（非法 ValueError，与 API 同口径）。
    """
    spec = validate_schedule(schedule_type, schedule_json)
    if schedule_type == "interval_hours":
        return now + timedelta(hours=spec["hours"])

    local_now = _utc_to_local(now)
    hour, minute = (int(part) for part in spec["time"].split(":"))

    if schedule_type == "daily":
        candidate = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if candidate <= local_now:
            candidate += timedelta(days=1)
        return _local_to_utc(candidate)

    # weekly：距目标 weekday 的天数（0=当天），当天已过则 +7 天
    days_ahead = (spec["weekday"] - local_now.isoweekday()) % 7
    candidate = (local_now + timedelta(days=days_ahead)).replace(
        hour=hour, minute=minute, second=0, microsecond=0
    )
    if candidate <= local_now:
        candidate += timedelta(days=7)
    return _local_to_utc(candidate)


def build_trigger(schedule_type: str, schedule_json: Dict[str, Any]):
    """三模式 → APScheduler 触发器（D6-14 服务端翻译，不暴露 cron）。

    interval_hours→IntervalTrigger(hours=N, start_date=本地 now+N 小时)；
    daily→CronTrigger(hour, minute)；weekly→CronTrigger(day_of_week=mon..sun)。
    触发器不带显式时区 → 随调度器进程本地时区（D6-14）。

    注意（run6 实测缺陷修复）：APScheduler IntervalTrigger 首跑发生在 start_date
    本身（n=0），start_date=now 会在任务注册瞬间立即触发一次——与 compute_next_run
    展示给用户的 next_run_at=now+N 矛盾（smoke 任务全链场景实证：创建 5ms 后
    调度即触发并把手动运行挤成 40903）。start_date 取 now+N 使首跑与展示一致。
    """
    from apscheduler.triggers.cron import CronTrigger
    from apscheduler.triggers.interval import IntervalTrigger

    spec = validate_schedule(schedule_type, schedule_json)
    if schedule_type == "interval_hours":
        return IntervalTrigger(
            hours=spec["hours"],
            start_date=datetime.now() + timedelta(hours=spec["hours"]),
        )
    hour, minute = (int(part) for part in spec["time"].split(":"))
    if schedule_type == "daily":
        return CronTrigger(hour=hour, minute=minute)
    return CronTrigger(
        day_of_week=_WEEKDAY_NAMES[spec["weekday"] - 1], hour=hour, minute=minute
    )


def substitute_target_time(text: str) -> str:
    """占位转发（避免上层循环导入 task_executor；变量替换纯函数归口 task_executor）。"""
    from app.services.task_executor import substitute_variables

    return substitute_variables(text)


# ---------------------------------------------------------------------------
# 查询与输出装配
# ---------------------------------------------------------------------------

def _get_own_task(db: Session, user: CurrentUser, task_id: int) -> JobTask:
    """加载本人任务；不存在/他人 → 40401（不暴露存在性，约定 43）。"""
    task = db.get(JobTask, int(task_id))
    if task is None or task.tenant_id != 1 or task.owner_user_id != user.id:
        raise BizError(BizCode.NOT_FOUND, "资源不存在或已被删除", 404)
    return task


def _display_name_map(db: Session, tasks: List[JobTask]) -> Dict[int, Optional[str]]:
    """app_display_name 装配：entry.display_name → agent.name 覆盖语义回落（D6-13）。

    018 起 collect 任务回落 webapp.title（目标小程序名）；entry/agent/webapp
    全部缺失 → None（前端按 kind 渲染回退文案）。
    """
    result: Dict[int, Optional[str]] = {}
    entry_ids = [t.app_entry_id for t in tasks if t.app_entry_id is not None]
    entries: Dict[int, AppEntry] = {}
    if entry_ids:
        entries = {
            int(e.id): e
            for e in db.query(AppEntry).filter(AppEntry.id.in_(entry_ids)).all()
        }
    agent_codes = {t.agent_code for t in tasks if t.agent_code}
    agents: Dict[str, Agent] = {}
    if agent_codes:
        agents = {
            a.code: a
            for a in db.query(Agent).filter(Agent.code.in_(agent_codes)).all()
        }
    webapp_ids = [t.webapp_id for t in tasks if t.webapp_id is not None]
    webapps: Dict[int, WebApp] = {}
    if webapp_ids:
        webapps = {
            int(w.id): w
            for w in db.query(WebApp).filter(WebApp.id.in_(webapp_ids)).all()
        }
    for task in tasks:
        entry = entries.get(task.app_entry_id) if task.app_entry_id is not None else None
        agent = agents.get(task.agent_code) if task.agent_code else None
        webapp = webapps.get(task.webapp_id) if task.webapp_id is not None else None
        if entry is not None and entry.display_name:
            result[int(task.id)] = entry.display_name
        elif agent is not None:
            result[int(task.id)] = agent.name
        elif webapp is not None:
            result[int(task.id)] = webapp.title
        else:
            result[int(task.id)] = None
    return result


def _latest_run_map(db: Session, task_ids: List[int]) -> Dict[int, TaskRun]:
    """每任务最近一次运行（started_at DESC, id DESC 口径与历史分页一致）。"""
    if not task_ids:
        return {}
    runs = (
        db.query(TaskRun)
        .filter(TaskRun.job_task_id.in_(task_ids))
        .order_by(TaskRun.started_at.desc(), TaskRun.id.desc())
        .all()
    )
    latest: Dict[int, TaskRun] = {}
    for run in runs:
        latest.setdefault(int(run.job_task_id), run)
    return latest


def _task_out(task: JobTask, display_name: Optional[str], last_run: Optional[TaskRun]) -> Dict[str, Any]:
    """TaskOut 装配（契约 §7.4 列表/详情元素；018 起 kind+collect 字段组）。"""
    return {
        "id": int(task.id),
        "name": task.name,
        "kind": task.task_kind,
        "agent_code": task.agent_code,
        "app_entry_id": task.app_entry_id,
        "app_display_name": display_name,
        "webapp_id": task.webapp_id,
        "view_id": task.view_id,
        "datasource_id": task.datasource_id,
        "collect_file": task.collect_file,
        "schedule_type": task.schedule_type,
        "schedule_json": json.loads(task.schedule_json),
        "enabled": bool(task.enabled),
        "disabled_reason": task.disabled_reason,
        "next_run_at": iso_z(task.next_run_at),
        "last_run_at": iso_z(task.last_run_at),
        "last_run": (
            {
                "status": last_run.status,
                "started_at": iso_z(last_run.started_at),
                "finished_at": iso_z(last_run.finished_at),
            }
            if last_run is not None
            else None
        ),
    }


def list_tasks(db: Session, user: CurrentUser) -> Dict[str, Any]:
    """任务列表（契约 §7.4：enabled_count/max_enabled/items，本人范围）。"""
    tasks = (
        db.query(JobTask)
        .filter(JobTask.tenant_id == 1, JobTask.owner_user_id == user.id)
        .order_by(JobTask.id)
        .all()
    )
    enabled_count = sum(1 for t in tasks if t.enabled)
    names = _display_name_map(db, tasks)
    latest = _latest_run_map(db, [int(t.id) for t in tasks])
    return {
        "enabled_count": enabled_count,
        "max_enabled": settings.task_max_enabled_per_user,
        "items": [
            _task_out(t, names.get(int(t.id)), latest.get(int(t.id))) for t in tasks
        ],
    }


def get_task(db: Session, user: CurrentUser, task_id: int) -> Dict[str, Any]:
    """单任务全量（40401 他人）。"""
    task = _get_own_task(db, user, task_id)
    names = _display_name_map(db, [task])
    latest = _latest_run_map(db, [int(task.id)])
    return _task_out(task, names.get(int(task.id)), latest.get(int(task.id)))


# ---------------------------------------------------------------------------
# 校验与闸口
# ---------------------------------------------------------------------------

def _check_entry_and_agent(db: Session, app_entry_id: int) -> AppEntry:
    """创建/修改任务的 entry+agent 校验链（契约 §7.4）：

    entry 存在且 published（40001「应用不存在或未发布」）→ agent 在线
    （40304 同口径包装 40001「应用已下线，不可创建任务」——定稿 40001）。
    """
    entry = db.get(AppEntry, int(app_entry_id))
    if entry is None or entry.tenant_id != 1 or entry.publish_status != "published":
        raise BizError(BizCode.PARAM_INVALID, "应用不存在或未发布", 400)
    agent = db.query(Agent).filter(Agent.code == entry.agent_code).first()
    if agent is None or agent.status != "published":
        raise BizError(BizCode.PARAM_INVALID, "应用已下线，不可创建任务", 400)
    return entry


def _check_collect_targets(
    db: Session, user: CurrentUser, payload: TaskCreateIn | TaskUpdateIn
) -> str:
    """采集任务目标校验链（018，迭代 12；2026-09-23 视图/数据源选填二选一）：
    webapp 本人发布（created_by 收窄，防写他人小程序的内容污染面）→ 视图/数据源
    选填二选一：选视图=定点采集（校验存在且 active+数据源存在性随之确认+创建人
    实时持 datasource:read，数据授权链对齐 query_view 工具 D4-3③）；选数据源不选
    视图=按数据权限采集（数据源须存在+创建人持 datasource:read 或 021 使用授权
    granted_ds_ids）；都不选=仅刷新版本水位，不设数据权限闸 → collect_file 名
    合法（NULL 归一化 data.js）。返回归一化后的文件名。"""
    webapp = db.get(WebApp, int(payload.webapp_id))
    if webapp is None or webapp.tenant_id != 1 or webapp.created_by != user.id:
        raise BizError(BizCode.PARAM_INVALID, "网页小程序不存在或不属于当前用户", 400)
    if payload.view_id is not None:
        view = db.get(DatasourceView, int(payload.view_id))
        if view is None or view.status != "active":
            raise BizError(BizCode.PARAM_INVALID, "数据源视图不存在或未启用", 400)
        if db.get(Datasource, view.datasource_id) is None:
            raise BizError(BizCode.PARAM_INVALID, "数据源视图不存在或未启用", 400)
        if "datasource:read" not in user.permissions:
            raise BizError(
                BizCode.PERMISSION_DENIED, "当前账号未开通数据查询权限，请联系管理员开通", 403
            )
    elif payload.datasource_id is not None:
        ds = db.get(Datasource, int(payload.datasource_id))
        if ds is None or ds.tenant_id != 1:
            raise BizError(BizCode.PARAM_INVALID, "数据源不存在", 400)
        # 数据权限闸：持 datasource:read 豁免；否则须命中 021 使用授权
        if "datasource:read" not in user.permissions:
            allowed = granted_ds_ids(db, user)
            if allowed is not None and int(ds.id) not in allowed:
                raise BizError(
                    BizCode.PERMISSION_DENIED,
                    "当前账号未开通该数据源的查询权限，请联系管理员授权", 403,
                )
    name = (payload.collect_file or "").strip().lower() or COLLECT_FILE_DEFAULT
    if not COLLECT_FILE_PATTERN.match(name):
        raise BizError(
            BizCode.PARAM_INVALID,
            "数据文件名须为小写字母/数字开头、.js 结尾（允许 . _ -）",
            400,
        )
    return name


def _check_enabled_limit(db: Session, user_id: int, exclude_task_id: Optional[int] = None) -> None:
    """≤20 闸口（约定 43）：本人启用中任务已达上限 → 40001。

    exclude_task_id：toggle 启用路径排除任务自身（已启用任务重复启用不占用额度）。
    """
    stmt = select(func.count(JobTask.id)).where(
        JobTask.tenant_id == 1,
        JobTask.owner_user_id == user_id,
        JobTask.enabled == True,  # noqa: E712  MSSQL BIT
    )
    if exclude_task_id is not None:
        stmt = stmt.where(JobTask.id != int(exclude_task_id))
    count = int(db.scalar(stmt) or 0)
    if count >= settings.task_max_enabled_per_user:
        raise BizError(BizCode.PARAM_INVALID, _ENABLED_LIMIT_MESSAGE, 400)


def auto_disable_for_owner(db: Session, task: JobTask) -> None:
    """owner 停用联动（D6-8①）：enabled=0 + disabled_reason='owner_disabled' +
    调度器移除 + 审计 task.toggle（operator='system'）。不产生 run（调用方保证）。

    检查时机=触发时单点惰性判定（D6-8②：schedule/manual 同口径），
    owner 状态变更不主动级联。
    """
    task.enabled = False
    task.disabled_reason = "owner_disabled"
    task.next_run_at = None
    task.updated_at = utcnow()
    write_audit(
        db,
        action="task.toggle",
        user_id=None,
        target=f"task:{int(task.id)}",
        detail={"operator": "system", "enabled": False, "reason": "owner_disabled"},
    )
    db.commit()
    scheduler_service.remove_job(int(task.id))
    logger.warning("owner 已停用，任务自动关闭：task_id=%s（owner_user_id=%s）",
                   task.id, task.owner_user_id)


def _owner_active_or_disable(db: Session, task: JobTask) -> None:
    """owner 仍 active 校验；否则联动停用并抛 40001（手动路径）。"""
    owner = db.get(SysUser, task.owner_user_id)
    if owner is None or owner.status != "active":
        auto_disable_for_owner(db, task)
        raise BizError(BizCode.PARAM_INVALID, "创建者已停用，任务已自动关闭", 400)


# ---------------------------------------------------------------------------
# CRUD（先写库后同步调度器，约定 41）
# ---------------------------------------------------------------------------

def create_task(
    db: Session, user: CurrentUser, payload: TaskCreateIn, ip: str
) -> Dict[str, Any]:
    """新建任务：kind 分派校验链（chat=entry/agent、collect=webapp/view/权限 → ≤20）
    → 写库 → 同步调度器 → 审计 task.create。"""
    collect_file: Optional[str] = None
    if payload.kind == "chat":
        entry = _check_entry_and_agent(db, payload.app_entry_id)
    else:
        collect_file = _check_collect_targets(db, user, payload)
    if payload.enabled:
        _check_enabled_limit(db, user.id)

    task = JobTask(
        tenant_id=user.tenant_id,
        name=payload.name.strip(),
        task_kind=payload.kind,
        agent_code=entry.agent_code if payload.kind == "chat" else None,
        app_entry_id=int(entry.id) if payload.kind == "chat" else None,
        input_text=payload.input_text if payload.kind == "chat" else None,
        webapp_id=int(payload.webapp_id) if payload.kind == "collect" else None,
        view_id=int(payload.view_id) if payload.kind == "collect"
        and payload.view_id is not None else None,
        datasource_id=int(payload.datasource_id) if payload.kind == "collect"
        and payload.view_id is None and payload.datasource_id is not None else None,
        collect_file=collect_file,
        schedule_type=payload.schedule_type,
        schedule_json=json.dumps(payload.schedule_json, ensure_ascii=False),
        enabled=bool(payload.enabled),
        owner_user_id=user.id,
    )
    db.add(task)
    db.flush()
    write_audit(
        db,
        action="task.create",
        user_id=user.id,
        target=f"task:{int(task.id)}",
        detail={"name": task.name, "kind": task.task_kind,
                "agent_code": task.agent_code, "webapp_id": task.webapp_id,
                "view_id": task.view_id, "datasource_id": task.datasource_id,
                "collect_file": task.collect_file,
                "schedule_type": task.schedule_type, "enabled": task.enabled},
        ip=ip,
    )
    db.commit()
    # 先写库后同步调度器（约定 41；enabled=false 草稿不注册调度、next_run_at=NULL）
    scheduler_service.sync_task(int(task.id))
    # sync_task 在独立会话回写 next_run_at；本会话 expire_on_commit=False 身份映射
    # 持旧值，refresh 后再装配输出（toggle/update 同口径）
    db.refresh(task)
    return get_task(db, user, int(task.id))


def _published_entry_candidates(db: Session, limit: int = 20) -> List[Dict[str, Any]]:
    """已发布企业应用条目候选清单（save_task 回填给模型选，按 id 倒序）。"""
    rows = db.execute(
        select(AppEntry.id, AppEntry.display_name, AppEntry.agent_code, Agent.name)
        .join(Agent, Agent.code == AppEntry.agent_code)
        .where(AppEntry.tenant_id == 1, AppEntry.publish_status == "published",
               Agent.status == "published")
        .order_by(AppEntry.id.desc()).limit(limit)
    ).all()
    return [{"app_entry_id": int(r[0]), "name": r[1] or r[3] or r[2], "agent_code": r[2]}
            for r in rows]


def save_task_from_tool(
    db: Session, user: CurrentUser, *, name: str, schedule_type: str,
    schedule_json: Dict[str, Any], input_text: str,
    app_entry_id: Optional[int] = None, agent_code: Optional[str] = None,
    session_id: Optional[int] = None,
) -> Dict[str, Any]:
    """对话内创建定时任务（save_task 工具内核，2.1.76 / 060）。

    条目解析三级：显式 app_entry_id → 当前会话 agent_code 对应的最新已发布条目 →
    解析不到即 40001 回填候选清单（模型据此改参重试，自愈闭环，同 save_kb_doc 口径）。
    校验/落库/审计/调度器同步全部复用 create_task 既有链（不另立第二套口径），
    另补一条 task.create_chat 审计记来源会话。
    """
    resolved_entry = app_entry_id
    if resolved_entry is None:
        if not agent_code:
            raise BizError(
                BizCode.PARAM_INVALID,
                "未指定执行应用（app_entry_id），且当前会话无绑定智能体；"
                f"候选：{_candidates_text(db)}",
                400,
            )
        row = db.execute(
            select(AppEntry.id).join(Agent, Agent.code == AppEntry.agent_code)
            .where(AppEntry.tenant_id == 1, AppEntry.agent_code == agent_code,
                   AppEntry.publish_status == "published", Agent.status == "published")
            .order_by(AppEntry.id.desc()).limit(1)
        ).first()
        if row is None:
            raise BizError(
                BizCode.PARAM_INVALID,
                f"当前智能体「{agent_code}」尚未发布为企业应用，无法作为任务执行体；"
                f"请改用已发布应用的 app_entry_id，候选：{_candidates_text(db)}",
                400,
            )
        resolved_entry = int(row[0])

    payload = TaskCreateIn(
        name=name, kind="chat", app_entry_id=int(resolved_entry),
        input_text=input_text, schedule_type=schedule_type,
        schedule_json=dict(schedule_json or {}), enabled=True,
    )
    result = create_task(db, user, payload, ip=f"chat-tool:{session_id or 0}")
    write_audit(
        db, action="task.create_chat", user_id=user.id,
        target=f"task:{result['id']}",
        detail={"from_session_id": session_id, "name": result["name"],
                "schedule_type": result["schedule_type"],
                "next_run_at": result.get("next_run_at")},
        ip="chat-tool",
    )
    db.commit()
    return result


def _candidates_text(db: Session) -> str:
    """候选应用清单文本（回填给模型；空清单给出诚实说明而非假候选）。"""
    cands = _published_entry_candidates(db)
    if not cands:
        return "（暂无已发布的企业应用，请先在智能体管理中发布应用）"
    return "；".join(
        f"id={c['app_entry_id']} {c['name']}（{c['agent_code']}）" for c in cands[:10]
    )


def update_task(
    db: Session, user: CurrentUser, task_id: int, payload: TaskUpdateIn, ip: str
) -> Dict[str, Any]:
    """修改任务（全字段替换；kind 不可变（跨类型改名=删建），schedule 变更 →
    重算 next_run_at + reschedule）。"""
    task = _get_own_task(db, user, task_id)
    if task.task_kind != payload.kind:
        raise BizError(BizCode.PARAM_INVALID, "任务类型不可修改，请新建对应类型任务", 400)

    if payload.kind == "chat":
        entry = _check_entry_and_agent(db, payload.app_entry_id)
    else:
        collect_file = _check_collect_targets(db, user, payload)

    before = {
        "name": task.name,
        "app_entry_id": task.app_entry_id,
        "input_text": task.input_text,
        "webapp_id": task.webapp_id,
        "view_id": task.view_id,
        "datasource_id": task.datasource_id,
        "collect_file": task.collect_file,
        "schedule_type": task.schedule_type,
        "schedule_json": task.schedule_json,
    }
    task.name = payload.name.strip()
    if payload.kind == "chat":
        task.app_entry_id = int(entry.id)
        task.agent_code = entry.agent_code
        task.input_text = payload.input_text
        task.webapp_id = None
        task.view_id = None
        task.datasource_id = None
        task.collect_file = None
    else:
        task.app_entry_id = None
        task.agent_code = None
        task.input_text = None
        task.webapp_id = int(payload.webapp_id)
        task.view_id = int(payload.view_id) if payload.view_id is not None else None
        task.datasource_id = int(payload.datasource_id) if (
            payload.view_id is None and payload.datasource_id is not None
        ) else None
        task.collect_file = collect_file
    task.schedule_type = payload.schedule_type
    task.schedule_json = json.dumps(payload.schedule_json, ensure_ascii=False)
    task.updated_at = utcnow()
    changes = {
        field: {"before": before[field], "after": getattr(task, field)}
        for field in before
        if before[field] != getattr(task, field)
    }
    write_audit(
        db,
        action="task.update",
        user_id=user.id,
        target=f"task:{int(task.id)}",
        detail={"changes": changes},
        ip=ip,
    )
    db.commit()
    scheduler_service.sync_task(int(task.id))
    db.refresh(task)  # 见 create_task 注释：同步独立会话回写后刷新身份映射
    return get_task(db, user, int(task.id))


def toggle_task(
    db: Session, user: CurrentUser, task_id: int, enabled: bool, ip: str
) -> Dict[str, Any]:
    """启停（契约 §7.4）：启用=≤20 闸口+owner 仍 active+清 disabled_reason；
    停用=enabled=0、disabled_reason=NULL（手动）、调度器移除、next_run_at=NULL。"""
    task = _get_own_task(db, user, task_id)
    if enabled:
        _check_enabled_limit(db, user.id, exclude_task_id=int(task.id))
        _owner_active_or_disable(db, task)
        task.enabled = True
        task.disabled_reason = None
    else:
        task.enabled = False
        task.disabled_reason = None       # 手动停用=NULL（D6-8：区分 owner 联动）
        task.next_run_at = None
    task.updated_at = utcnow()
    write_audit(
        db,
        action="task.toggle",
        user_id=user.id,
        target=f"task:{int(task.id)}",
        detail={"enabled": bool(enabled)},
        ip=ip,
    )
    db.commit()
    if enabled:
        scheduler_service.sync_task(int(task.id))
    else:
        scheduler_service.remove_job(int(task.id))
    db.refresh(task)  # 见 create_task 注释：同步独立会话回写后刷新身份映射
    return get_task(db, user, int(task.id))


def delete_task(db: Session, user: CurrentUser, task_id: int, ip: str) -> Dict[str, Any]:
    """删除任务（硬删定义 + 调度器 remove_job；task_run 历史保留，D6-16）。"""
    task = _get_own_task(db, user, task_id)
    write_audit(
        db,
        action="task.delete",
        user_id=user.id,
        target=f"task:{int(task.id)}",
        detail={"name": task.name, "agent_code": task.agent_code},
        ip=ip,
    )
    db.delete(task)
    db.commit()
    scheduler_service.remove_job(int(task_id))
    return {"id": int(task_id), "deleted": True}


# ---------------------------------------------------------------------------
# 手动立即运行（D6-7② 双闸；执行由 API 层 fire-and-forget 发起）
# ---------------------------------------------------------------------------

def begin_manual_run(
    db: Session, user: CurrentUser, task_id: int, ip: str
) -> Dict[str, Any]:
    """手动运行前置闸：本人范围（40401）→ owner active（40001+联动停用）→
    running 集合 + DB running 行双闸（40903）→ 插 running 行 + 登记 running 集合
    → 审计 task.run → 立即返回 {run_id, status:'running'}。

    当前实例直接执行不经选主（D6-7，书面限制：ARR 跨实例小窗口由 DB running 行
    兜底，正式上线改 Redis SET NX——附录 D-4）。
    """
    task = _get_own_task(db, user, task_id)
    _owner_active_or_disable(db, task)

    if int(task.id) in scheduler_service.running_ids:
        raise BizError(BizCode.CHAT_IN_FLIGHT, "任务正在执行中，请稍候", 409)
    running_row = (
        db.query(TaskRun)
        .filter(TaskRun.job_task_id == int(task.id), TaskRun.status == "running")
        .first()
    )
    if running_row is not None:
        raise BizError(BizCode.CHAT_IN_FLIGHT, "任务正在执行中，请稍候", 409)

    run = TaskRun(
        tenant_id=task.tenant_id,
        job_task_id=int(task.id),
        status="running",
        trigger="manual",
        started_at=utcnow(),
    )
    db.add(run)
    db.flush()
    # 双闸之一：登记进程内 running 集合（execute_task 终态解除）
    scheduler_service.mark_running(int(task.id))
    write_audit(
        db,
        action="task.run",
        user_id=user.id,
        target=f"task:{int(task.id)}",
        detail={"run_id": int(run.id), "trigger": "manual"},
        ip=ip,
    )
    db.commit()
    return {"run_id": int(run.id), "status": "running"}


# ---------------------------------------------------------------------------
# 运行历史
# ---------------------------------------------------------------------------

def list_runs(
    db: Session, user: CurrentUser, task_id: int, page: int, size: int
) -> Dict[str, Any]:
    """运行历史分页（started_at DESC, id DESC 稳定分页；missed 行 tokens/产物=NULL）。"""
    _get_own_task(db, user, task_id)  # 本人范围闸（40401）
    base = select(TaskRun).where(TaskRun.job_task_id == int(task_id))
    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    rows = db.scalars(
        base.order_by(TaskRun.started_at.desc(), TaskRun.id.desc())
        .offset((page - 1) * size)
        .limit(size)
    ).all()
    items = [
        {
            "id": int(run.id),
            "trigger": run.trigger,
            "status": run.status,
            "started_at": iso_z(run.started_at),
            "finished_at": iso_z(run.finished_at),
            "latency_ms": run.latency_ms,
            "tokens_in": run.tokens_in,
            "tokens_out": run.tokens_out,
            "artifact_count": run.artifact_count,
            "error_summary": run.error_summary,
            "session_id": run.session_id,
        }
        for run in rows
    ]
    return {"items": items, "total": total, "page": page, "size": size}


def _run_out(run: TaskRun, task_name: str) -> Dict[str, Any]:
    return {
        "id": int(run.id),
        "task_id": int(run.job_task_id),
        "task_name": task_name,
        "trigger": run.trigger,
        "status": run.status,
        "started_at": iso_z(run.started_at),
        "finished_at": iso_z(run.finished_at),
        "latency_ms": run.latency_ms,
        "tokens_in": run.tokens_in,
        "tokens_out": run.tokens_out,
        "artifact_count": run.artifact_count,
        "error_summary": run.error_summary,
        "session_id": run.session_id,
    }


_RUN_ORDERS = {
    "started_desc": (TaskRun.started_at.desc(), TaskRun.id.desc()),
    "started_asc": (TaskRun.started_at.asc(), TaskRun.id.asc()),
}


def list_all_runs(
    db: Session,
    user: CurrentUser,
    status: Optional[str],
    trigger: Optional[str],
    page: int,
    size: int,
    q: Optional[str] = None,
    order: str = "started_desc",
) -> Dict[str, Any]:
    """跨任务运行记录中心（GET /tasks/runs）：task_run join job_task 按 owner_user_id
    收敛本人范围（约定 43）。任务删除后的悬挂 run（job_task 行已硬删）不出现于中心，
    历史仍按 D6-16 经 /dev/cron/{id}/runs 按任务维度回溯。

    2026-10-16 流水页目录改版 B2：q=任务名 LIKE、order=started 正/倒序、counts=页签计数。
    counts 沿用同一 owner join（否则会把 963 条悬挂行算进来，页签数字与列表对不上）。
    """
    conditions = [JobTask.owner_user_id == user.id]
    if status is not None:
        conditions.append(TaskRun.status == status)
    if trigger is not None:
        conditions.append(TaskRun.trigger == trigger)
    keyword = (q or "").strip()
    if keyword:
        conditions.append(JobTask.name.like(f"%{keyword}%"))
    join_on = TaskRun.job_task_id == JobTask.id
    total = int(
        db.scalar(
            select(func.count())
            .select_from(TaskRun)
            .join(JobTask, join_on)
            .where(*conditions)
        )
        or 0
    )
    rows = db.execute(
        select(TaskRun, JobTask.name)
        .join(JobTask, join_on)
        .where(*conditions)
        .order_by(*_RUN_ORDERS.get(order, _RUN_ORDERS["started_desc"]))
        .offset((page - 1) * size)
        .limit(size)
    ).all()
    # 页签计数：同 WHERE 但去掉 status 维度（页签本身），其余过滤（trigger/q）保留
    count_conditions = [JobTask.owner_user_id == user.id]
    if trigger is not None:
        count_conditions.append(TaskRun.trigger == trigger)
    if keyword:
        count_conditions.append(JobTask.name.like(f"%{keyword}%"))
    counts = {"running": 0, "success": 0, "error": 0, "timeout": 0, "missed": 0}
    for st, n in db.execute(
        select(TaskRun.status, func.count())
        .join(JobTask, join_on)
        .where(*count_conditions)
        .group_by(TaskRun.status)
    ).all():
        if st in counts:
            counts[str(st)] = int(n)
    return {
        "items": [_run_out(run, name) for run, name in rows],
        "total": total,
        "page": page,
        "size": size,
        "counts": counts,
    }


def get_run(db: Session, user: CurrentUser, run_id: int) -> Dict[str, Any]:
    """单条运行详情（B4）：同 owner 收敛，非本人/悬挂/不存在一律 40401（不暴露存在性）。

    列表是分页的，详情页必须能被刷新与深链打开——不能假设那一行还在当前页里。
    """
    row = db.execute(
        select(TaskRun, JobTask.name)
        .join(JobTask, TaskRun.job_task_id == JobTask.id)
        .where(TaskRun.id == run_id, JobTask.owner_user_id == user.id)
    ).first()
    if row is None:
        raise BizError(BizCode.NOT_FOUND, "资源不存在或已被删除", 404)
    run, name = row
    task = db.get(JobTask, int(run.job_task_id))
    out = _run_out(run, name)
    out["task_enabled"] = bool(task.enabled) if task is not None else False
    return out
