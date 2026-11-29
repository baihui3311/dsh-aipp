"""定时任务 schema（迭代 6 / 契约 §7.4）：TaskCreateIn / TaskUpdateIn / TaskToggleIn /
TaskOut / TaskListOut / TaskRunOut（含 schedule 三模式校验器）。

- 调度三模式（D6-14，不暴露 cron，服务端翻译）：
  interval_hours {"hours":1..168 整数}；daily {"time":"HH:mm"}；
  weekly {"time":"HH:mm","weekday":1..7}（weekday 1=周一，ISO 口径）
- 数据范围=本人（他人 id 40401 不暴露存在性）；启用中每用户 ≤20（40001，D6-x/约定 43）
- 时间字段：next_run_at/last_run_at/started_at/finished_at 输出 ISO 8601 带 Z（UTC）
- 任务类型（018 DDL，迭代 12）：kind='chat'（LLM 对话任务，app_entry_id+input_text
  必填）/ kind='collect'（网页数据采集，webapp_id 必填；view_id / datasource_id
  选填二选一——选视图=定点采集该视图推数据；选数据源不选视图=按数据权限采集该
  数据源全部启用视图逐个推数据文件；都不选=仅刷新网页小程序版本水位；
  collect_file 可选默认 data.js）——交叉校验在 model_validator，服务层再做
  存在性/权限链复核
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

# 调度三模式常量（D6-14）
SCHEDULE_TYPES = ("interval_hours", "daily", "weekly")
INTERVAL_HOURS_MIN = 1
INTERVAL_HOURS_MAX = 168          # 一周
TIME_HHMM_PATTERN = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
WEEKDAY_MIN = 1                    # 周一（ISO 口径）
WEEKDAY_MAX = 7                    # 周日
# 启用中任务每用户上限（40001 闸口；与 config.task_max_enabled_per_user 一致）
TASK_MAX_ENABLED_PER_USER = 20

# 任务类型（018 DDL，迭代 12）：chat=对话任务 / collect=网页数据采集
TASK_KINDS = ("chat", "collect")
TASK_KIND = Literal["chat", "collect"]


def validate_schedule(schedule_type: str, schedule_json: Dict[str, Any]) -> Dict[str, Any]:
    """校验 schedule_json 与 schedule_type 匹配（三模式，D6-14）。

    非法一律 ValueError（pydantic 统一映射 40001）；返回规范化后的 dict
    （仅保留本模式定义字段，剔除多余键，防库内 JSON 杂键漂移）。
    """
    if schedule_type == "interval_hours":
        hours = schedule_json.get("hours")
        if not isinstance(hours, int) or isinstance(hours, bool):
            raise ValueError("interval_hours 模式 schedule_json.hours 必须为整数")
        if not (INTERVAL_HOURS_MIN <= hours <= INTERVAL_HOURS_MAX):
            raise ValueError(f"hours 须在 {INTERVAL_HOURS_MIN}~{INTERVAL_HOURS_MAX} 之间")
        return {"hours": hours}
    if schedule_type == "daily":
        time_text = schedule_json.get("time")
        if not isinstance(time_text, str) or not TIME_HHMM_PATTERN.match(time_text):
            raise ValueError("daily 模式 schedule_json.time 必须为 HH:mm（00:00~23:59）")
        return {"time": time_text}
    if schedule_type == "weekly":
        time_text = schedule_json.get("time")
        if not isinstance(time_text, str) or not TIME_HHMM_PATTERN.match(time_text):
            raise ValueError("weekly 模式 schedule_json.time 必须为 HH:mm（00:00~23:59）")
        weekday = schedule_json.get("weekday")
        if not isinstance(weekday, int) or isinstance(weekday, bool):
            raise ValueError("weekly 模式 schedule_json.weekday 必须为整数")
        if not (WEEKDAY_MIN <= weekday <= WEEKDAY_MAX):
            raise ValueError(f"weekday 须在 {WEEKDAY_MIN}~{WEEKDAY_MAX} 之间（1=周一，ISO 口径）")
        return {"time": time_text, "weekday": weekday}
    raise ValueError(f"schedule_type 仅支持 {'/'.join(SCHEDULE_TYPES)}")


def _cross_check_kind(
    kind: str,
    app_entry_id: Optional[int],
    input_text: Optional[str],
    webapp_id: Optional[int],
    view_id: Optional[int],
    datasource_id: Optional[int] = None,
) -> None:
    """kind 与字段组交叉校验（chat/collect 互斥必填；ValueError → 40001）。"""
    if kind == "chat":
        if app_entry_id is None:
            raise ValueError("对话任务必须选择应用（app_entry_id）")
        if not input_text or not input_text.strip():
            raise ValueError("对话任务必须填写执行提示词（input_text）")
        if webapp_id is not None or view_id is not None or datasource_id is not None:
            raise ValueError("对话任务不支持网页采集字段（webapp_id/view_id/datasource_id）")
        return
    # collect（view_id/datasource_id 选填二选一；都不选=仅刷新网页小程序版本水位）
    if webapp_id is None:
        raise ValueError("采集任务必须选择目标网页小程序（webapp_id）")
    if app_entry_id is not None:
        raise ValueError("采集任务不支持应用字段（app_entry_id）")
    if input_text is not None and input_text.strip():
        raise ValueError("采集任务不支持执行提示词（input_text）")
    if view_id is not None and datasource_id is not None:
        raise ValueError("数据源视图与数据源二选一，请勿同时选择")


class TaskCreateIn(BaseModel):
    """新建任务请求（POST /tasks；enabled=false 创建=草稿，不注册调度）。"""

    name: str = Field(min_length=1, max_length=100)
    kind: TASK_KIND = "chat"
    app_entry_id: Optional[int] = None
    input_text: Optional[str] = Field(default=None, max_length=4000)
    webapp_id: Optional[int] = None
    view_id: Optional[int] = None
    datasource_id: Optional[int] = None
    collect_file: Optional[str] = Field(default=None, max_length=100)
    schedule_type: str
    schedule_json: Dict[str, Any]
    enabled: bool = True

    @model_validator(mode="after")
    def _guard(self) -> "TaskCreateIn":
        self.schedule_json = validate_schedule(self.schedule_type, self.schedule_json)
        _cross_check_kind(
            self.kind, self.app_entry_id, self.input_text,
            self.webapp_id, self.view_id, self.datasource_id,
        )
        return self


class TaskUpdateIn(BaseModel):
    """修改任务请求（PUT /tasks/{id}；全字段替换，schedule 变更 → 重算 next_run_at）。"""

    name: str = Field(min_length=1, max_length=100)
    kind: TASK_KIND = "chat"
    app_entry_id: Optional[int] = None
    input_text: Optional[str] = Field(default=None, max_length=4000)
    webapp_id: Optional[int] = None
    view_id: Optional[int] = None
    datasource_id: Optional[int] = None
    collect_file: Optional[str] = Field(default=None, max_length=100)
    schedule_type: str
    schedule_json: Dict[str, Any]

    @model_validator(mode="after")
    def _guard(self) -> "TaskUpdateIn":
        self.schedule_json = validate_schedule(self.schedule_type, self.schedule_json)
        _cross_check_kind(
            self.kind, self.app_entry_id, self.input_text,
            self.webapp_id, self.view_id, self.datasource_id,
        )
        return self


class TaskToggleIn(BaseModel):
    """启停请求（POST /tasks/{id}/toggle）。"""

    enabled: bool


class TaskRunBriefOut(BaseModel):
    """最近运行摘要（TaskOut.last_run 内嵌；列表页徽标数据源）。"""

    status: str
    started_at: Optional[str]
    finished_at: Optional[str]


class TaskOut(BaseModel):
    """任务列表/详情元素（契约 §7.4；app_display_name 经 entry 覆盖语义取 display_name→agent 名）。

    018 DDL（迭代 12）起含 kind 与 collect 字段组；agent_code 放宽 Optional
    （collect 任务无对话智能体）。
    """

    id: int
    name: str
    kind: str = "chat"
    agent_code: Optional[str] = None
    app_entry_id: Optional[int]
    app_display_name: Optional[str]
    webapp_id: Optional[int] = None
    view_id: Optional[int] = None
    datasource_id: Optional[int] = None
    collect_file: Optional[str] = None
    schedule_type: str
    schedule_json: Dict[str, Any]
    enabled: bool
    disabled_reason: Optional[str]
    next_run_at: Optional[str]
    last_run_at: Optional[str]
    last_run: Optional[TaskRunBriefOut] = None


class TaskListOut(BaseModel):
    """任务列表响应 data（契约 §7.4：enabled_count/max_enabled 供「启用中 N/20」说明行）。"""

    enabled_count: int
    max_enabled: int
    items: List[TaskOut] = Field(default_factory=list)


class TaskRunOut(BaseModel):
    """运行历史元素（GET /tasks/{id}/runs；missed 行 session_id/tokens/产物=NULL）。"""

    id: int
    trigger: str
    status: str
    started_at: Optional[str]
    finished_at: Optional[str]
    latency_ms: Optional[int]
    tokens_in: Optional[int]
    tokens_out: Optional[int]
    artifact_count: Optional[int]
    error_summary: Optional[str]
    session_id: Optional[int]


class TaskRunGlobalOut(TaskRunOut):
    """跨任务运行记录元素（GET /tasks/runs；join job_task 附任务名，本人范围）。"""

    task_id: int
    task_name: str
