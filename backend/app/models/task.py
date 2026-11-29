"""定时任务 ORM 模型（迭代 6 / 006 DDL §5.3/§5.4，2 张表）：job_task / task_run。

- job_task=业务真值（D6-2）：调度器运行时物化（apscheduler_jobs）由 JobStore 自管，
  本模块**不建** apscheduler_jobs ORM（共享约定 41：业务代码禁止直接读写该表）。
- task_run 历史资产解耦（D6-16）：job_task_id / session_id 均不建 FK（任务删除历史
  保留、会话清理后悬挂），ORM 同样不声明 ForeignKey——与库内无 FK 口径一致。
- job_task.app_entry_id / owner_user_id 建 FK NO ACTION（entry 只下线不删除、
  用户只启停不删除，无悬挂面）；agent_code 弱关联 agent.code（app_entry 先例不建 FK）。
- MSSQL BIT 列比较一律 `== True`（enabled / tools_enabled 同守，迭代 1 踩坑顺延）。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, Boolean, ForeignKey, NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class JobTask(Base):
    """定时任务定义（R6-07；schedule_type: interval_hours/daily/weekly，D6-14 三模式）。

    018 DDL（迭代 12）起 task_kind 分派两类执行管线：'chat'=LLM 对话任务
    （agent_code/input_text/app_entry_id 有语义，服务层强制非空）、'collect'=
    网页数据采集（webapp_id/view_id/collect_file 有语义，agent_code/input_text
    放宽 NULL）。next_run_at 落库 UTC（DATETIME2 传统），由调度器在两处回写：
    add/reschedule 后 + 每次触发后（共享约定 41）；disabled_reason=
    'owner_disabled' 为 owner 停用联动自动关闭标记（D6-8），手动停用=NULL。
    """

    __tablename__ = "job_task"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    name: Mapped[str] = mapped_column(NVARCHAR(100))
    task_kind: Mapped[str] = mapped_column(NVARCHAR(10), default="chat")
    agent_code: Mapped[Optional[str]] = mapped_column(NVARCHAR(64), default=None)  # 018 放宽 NULL：chat 弱关联 agent.code（不建 FK），collect 无语义
    app_entry_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("app_entry.id"), default=None
    )
    input_text: Mapped[Optional[str]] = mapped_column(NVARCHAR(4000), default=None)  # 018 放宽 NULL：collect 无提示词
    webapp_id: Mapped[Optional[int]] = mapped_column(BigInteger, default=None)   # collect：目标小程序（弱引用）
    view_id: Mapped[Optional[int]] = mapped_column(BigInteger, default=None)     # collect：数据源视图（弱引用）
    datasource_id: Mapped[Optional[int]] = mapped_column(BigInteger, default=None)  # 041 collect：数据源（弱引用；view_id 为空时按数据源全部启用视图采集）
    collect_file: Mapped[Optional[str]] = mapped_column(NVARCHAR(100), default=None)  # collect：目标文件名，NULL=默认 data.js
    schedule_type: Mapped[str] = mapped_column(NVARCHAR(20))
    schedule_json: Mapped[str] = mapped_column(NVARCHAR(500))   # {"hours":4}/{"time":"08:00"}/+weekday
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    owner_user_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    disabled_reason: Mapped[Optional[str]] = mapped_column(NVARCHAR(50), default=None)
    last_run_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    next_run_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)


class TaskRun(Base):
    """运行历史（R6-07；status: running/success/error/timeout/missed；trigger: schedule/manual）。

    无 FK（D6-16）：job_task_id 在任务删除后悬挂（历史保留可查）、session_id 在会话
    清理后悬挂（历史页「查看会话」按存在性渲染，已清理则灰显）；missed 行
    session_id/tokens/产物=NULL（实例停机错过不补跑，D6-4）。
    """

    __tablename__ = "task_run"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    job_task_id: Mapped[int] = mapped_column()                  # 无 FK（D6-16）
    session_id: Mapped[Optional[int]] = mapped_column(BigInteger, default=None)  # 无 FK（D6-16）
    status: Mapped[str] = mapped_column(NVARCHAR(20))
    error_summary: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    tokens_in: Mapped[Optional[int]] = mapped_column(default=None)
    tokens_out: Mapped[Optional[int]] = mapped_column(default=None)
    latency_ms: Mapped[Optional[int]] = mapped_column(default=None)
    artifact_count: Mapped[Optional[int]] = mapped_column(default=None)
    trigger: Mapped[str] = mapped_column(NVARCHAR(20))
    started_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
