"""网页小程序 ORM 模型（迭代 11 起，3 张表）：webapp / agent_webapp_binding / webapp_file。

表结构对应 scripts/ddl/011_webapp_ddl.sql、scripts/ddl/012_agent_webapp_ddl.sql、
scripts/ddl/018_webapp_data_ddl.sql，ORM 不建表。

口径：
- 网页小程序 = 对话产物（artifact kind='report'）的发布快照：html 全文内嵌
  NVARCHAR(MAX)，发布即固化（后续报告更新需重新发布，不做自动同步）
- source_agent_code / source_artifact_id 记录来源血缘（artifact 可能被删，
  两列均 NULL 允许，删除产物不影响已发布小程序）
- agent_webapp_binding = 智能体绑定网页小程序（对称 agent_skill_binding）：
  发布时自动绑定来源智能体，管理面 PUT /agents/{id} webapp_ids 全量替换式维护
- webapp_file = 数据文件（018 DDL，迭代 12）：JSONP 形态 .js 快照，采集任务
  定时 upsert；UQ(tenant_id, webapp_id, name)，webapp 删除时服务层同事务清理
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class WebApp(Base):
    """网页小程序（HTML 报告发布快照）。"""

    __tablename__ = "webapp"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    title: Mapped[str] = mapped_column(NVARCHAR(200))
    description: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    # 来源血缘：发布时来源智能体 code（会话反查）与产物 id
    source_agent_code: Mapped[Optional[str]] = mapped_column(NVARCHAR(64), default=None)
    source_artifact_id: Mapped[Optional[int]] = mapped_column(BigInteger, default=None)
    html: Mapped[str] = mapped_column(NVARCHAR(None))  # NVARCHAR(MAX)，发布快照
    created_by: Mapped[Optional[int]] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)


class AgentWebAppBinding(Base):
    """智能体绑定网页小程序（对称 AgentSkillBinding；运行期展示配置）。"""

    __tablename__ = "agent_webapp_binding"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    agent_id: Mapped[int] = mapped_column()
    webapp_id: Mapped[int] = mapped_column(BigInteger)
    created_by: Mapped[Optional[int]] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)


class WebAppFile(Base):
    """网页小程序数据文件（018 DDL，迭代 12）：采集任务定时 upsert 的 JSONP 快照。

    updated_at=最近采集时间（轻量版本端点 /latest 的判定依据，touch 语义）；
    provenance=数据血缘（2026-12-11 P1-7）：sample=会话/界面手传快照（多为示例）、
    api=API 落库表快照（真实）、erp=采集任务 ERP SQL 拉取（真实）——画廊徽标
    「示例 / 实时」的数据依据，杜绝拿示例数当经营数；
    webapp_id 不建 FK（webapp 硬删时服务层同事务清理，同 agent_webapp_binding 先例）。
    """

    __tablename__ = "webapp_file"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    webapp_id: Mapped[int] = mapped_column(BigInteger)
    name: Mapped[str] = mapped_column(NVARCHAR(100))
    kind: Mapped[str] = mapped_column(NVARCHAR(10), default="data")
    content: Mapped[str] = mapped_column(NVARCHAR(None))  # NVARCHAR(MAX)，JS 文本
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    provenance: Mapped[str] = mapped_column(NVARCHAR(10), default="sample")

class WebAppRefreshTask(Base):
    """产物页定时采集任务（自动化任务）：datasource+SELECT → webapp_file[data]。

    018 采集任务执行器随域删除后的轻量回归（2026-12-04）：后台线程到点
    SELECT → render_data_file → upsert_webapp_file（同采集管线，touch 水位）。
    sql 仅允许 SELECT/WITH 开头（写操作走应用发布/guard 流程）。
    """

    __tablename__ = "webapp_refresh_task"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    webapp_id: Mapped[int] = mapped_column(BigInteger)
    datasource_id: Mapped[int] = mapped_column(BigInteger)
    sql: Mapped[str] = mapped_column(NVARCHAR(None))  # NVARCHAR(MAX)，SELECT-only
    interval_minutes: Mapped[int] = mapped_column(default=60)
    enabled: Mapped[bool] = mapped_column(default=True)
    row_limit: Mapped[int] = mapped_column(default=500)
    last_run_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    last_status: Mapped[Optional[str]] = mapped_column(NVARCHAR(20), default=None)
    last_error: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
