"""API 同步 ORM 模型（2026-12-05 API 连接与数据落库，2 张表）：api_sync_job / api_sync_run。

口径：
- **ORM 不建表**：建表由 services/api_sync_service.ensure_ddl 幂等直灌 SQLite
  （本仓模型列类型用 mssql 方言 DATETIME2/NVARCHAR，SQLite 方言 CreateTable 会抛
  CompileError，全仓「ORM 不建表」的技术根因）；
- 连接本体不建新表：复用 datasource(type='api')（Base URL + none/bearer/basic +
  DPAPI 凭证），本表只描述「拉什么、落到哪张表、怎么落、多久落一次」；
- 落库位置：warehouse 独立库（settings.warehouse_db_file），每作业一张动态表
  api_<conn_code>_<job_code>，动态表无 ORM 映射（读写走裸 SQL）；
- 红线：任何字段不存凭据明文；api_sync_run.url_redacted 只存无凭据的请求摘要。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class ApiSyncJob(Base):
    """API 同步作业（一个端点一条）。write_mode: replace/append/upsert/incremental。"""

    __tablename__ = "api_sync_job"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    code: Mapped[str] = mapped_column(NVARCHAR(64))           # ^[a-z][a-z0-9_]{1,63}$，保存后不可改
    name: Mapped[str] = mapped_column(NVARCHAR(64))
    description: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    datasource_id: Mapped[int] = mapped_column(default=1)     # 连接（datasource.type='api'）
    path: Mapped[str] = mapped_column(NVARCHAR(300))          # 端点路径（API_PATH_PATTERN 复核）
    method: Mapped[str] = mapped_column(NVARCHAR(10), default="GET")   # GET / POST（ERP 取数接口多为 POST）
    body_json: Mapped[Optional[str]] = mapped_column(NVARCHAR(), default=None)  # POST 请求体模板（支持 {watermark} 占位）
    query_json: Mapped[Optional[str]] = mapped_column(NVARCHAR(), default=None)
    rows_path: Mapped[Optional[str]] = mapped_column(NVARCHAR(120), default=None)
    page_mode: Mapped[str] = mapped_column(NVARCHAR(20), default="none")
    page_param_json: Mapped[Optional[str]] = mapped_column(NVARCHAR(), default=None)
    target_table: Mapped[str] = mapped_column(NVARCHAR(64))
    columns_json: Mapped[Optional[str]] = mapped_column(NVARCHAR(), default=None)
    write_mode: Mapped[str] = mapped_column(NVARCHAR(20), default="replace")
    pk_columns: Mapped[Optional[str]] = mapped_column(NVARCHAR(300), default=None)
    watermark_column: Mapped[Optional[str]] = mapped_column(NVARCHAR(120), default=None)
    watermark_value: Mapped[Optional[str]] = mapped_column(NVARCHAR(120), default=None)
    empty_protect: Mapped[int] = mapped_column(default=1)
    max_rows: Mapped[int] = mapped_column(default=50000)
    interval_minutes: Mapped[int] = mapped_column(default=60)  # 0=仅手动
    enabled: Mapped[int] = mapped_column(default=1)
    last_run_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    last_status: Mapped[Optional[str]] = mapped_column(NVARCHAR(20), default=None)
    last_error: Mapped[Optional[str]] = mapped_column(NVARCHAR(1000), default=None)
    last_rows: Mapped[Optional[int]] = mapped_column(BigInteger, default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)


class ApiSyncRun(Base):
    """运行留痕（trigger: manual/schedule/dry_run；status: ok/error/skipped）。

    作业/连接名存快照不挂 FK——删作业不断历史（旧版 api_data_log 既定口径）。
    """

    __tablename__ = "api_sync_run"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    job_id: Mapped[int] = mapped_column(BigInteger)
    job_code: Mapped[str] = mapped_column(NVARCHAR(64))
    conn_name: Mapped[str] = mapped_column(NVARCHAR(64))
    trigger: Mapped[str] = mapped_column(NVARCHAR(20), default="manual")
    started_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    duration_ms: Mapped[Optional[int]] = mapped_column(default=None)
    http_status: Mapped[Optional[int]] = mapped_column(default=None)
    pages_fetched: Mapped[Optional[int]] = mapped_column(default=None)
    rows_fetched: Mapped[Optional[int]] = mapped_column(default=None)
    rows_written: Mapped[Optional[int]] = mapped_column(default=None)
    truncated: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(NVARCHAR(20), default="ok")
    error: Mapped[Optional[str]] = mapped_column(NVARCHAR(1000), default=None)
    url_redacted: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    target_table: Mapped[Optional[str]] = mapped_column(NVARCHAR(64), default=None)
    schema_drift: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
