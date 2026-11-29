"""SQLAlchemy 2.0 engine / session 工厂。

- 默认 SQLite 本机单文件（APP_DB_KIND=sqlite）：WAL + busy_timeout + foreign_keys；
  并在每连接 `ATTACH DATABASE <同文件> AS dbo`——服务层原生 SQL 的 `dbo.` 限定名
  与裸表名指向同一批表，历史 T-SQL 面零改动（本机化决策 2026-11-28）
- APP_DB_KIND=mssql 回退 pyodbc：连接串由 config.settings 拼装（D-2：Encrypt=no +
  TrustServerCertificate=yes），pool_pre_ping=True 口径原样保留
- engine 创建不立即建连（首次使用时连接），导入安全
- T02/T03 的 ORM 模型统一继承本模块 Base
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import settings


def utcnow() -> datetime:
    """当前 UTC 时间（naive，与库内 DATETIME2(3) UTC 口径一致，共享约定 2）。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    """全部 ORM 模型的声明式基类（SQLAlchemy 2.0 风格）。"""


def _sqlite_engine() -> Engine:
    """SQLite engine：WAL + busy_timeout；每连接 ATTACH 同文件为 dbo schema。"""
    settings.app_db_file.parent.mkdir(parents=True, exist_ok=True)
    eng = create_engine(
        settings.sqlalchemy_url,
        connect_args={"check_same_thread": False, "timeout": 15},
    )

    @event.listens_for(eng, "connect")
    def _on_connect(dbapi_conn, _record):  # noqa: ANN001
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.execute("PRAGMA busy_timeout=5000")
        cur.execute("PRAGMA foreign_keys=ON")
        # dbo. 前缀由 before_cursor_execute 中央剥离（单库无 schema，全部表在 main）
        cur.close()

    @event.listens_for(eng, "before_cursor_execute", retval=True)
    def _translate(  # noqa: ANN001
        conn, cursor, statement, parameters, context, executemany
    ):
        # 标量方言全库归一（SYSUTCDATETIME/GETDATE/N''/ISJSON/SCOPE_IDENTITY）
        from app.core.dbtranslate import translate_sql
        return translate_sql(statement), parameters

    return eng


def _mssql_engine() -> Engine:
    """SQL Server engine（原口径）。"""
    # pool_pre_ping=True：取用连接前先探活，规避 SQL Server 空闲断连导致的半开连接
    return create_engine(
        settings.sqlalchemy_url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10,
        pool_recycle=1800,
    )


engine = _sqlite_engine() if settings.is_sqlite else _mssql_engine()

SessionLocal = sessionmaker(
    bind=engine,
    class_=Session,
    autoflush=False,
    expire_on_commit=False,
)


def get_db() -> Generator[Session, None, None]:
    """FastAPI 依赖：请求级数据库会话（T02 将在 core/deps.py 中包装为统一入口）。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
