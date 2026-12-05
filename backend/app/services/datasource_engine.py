"""每数据源独立 SQLAlchemy engine 注册表（迭代 3 / D3-3；多类型扩展 2026-09-23）。

机制：
- 进程内 dict[ds_id → (fingerprint, engine)] + threading.Lock；
- fingerprint=sha256(type|host|port|database|auth_type|username|conn_json_encrypted)，
  取用时不一致即 dispose 旧 engine 重建（改密/改配/改类型天然失效）；
- DELETE / PUT 数据源显式 invalidate；
- 池参数（settings）：pool_size=1 / max_overflow=2（单数据源最多 3 物理连接）
  / pool_timeout=5 / pool_recycle=1800 / pool_pre_ping=True（与应用库同口径）；
- connect 事件注入（D3-5）：
  · mssql：SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED（即席只读查询不持
    共享锁，与 ERP 报表 NOLOCK 惯例一致）+ dbapi_conn.timeout=预览超时
    （pyodbc 语句超时，超时即发 attention cancel）；
  · mysql：SET SESSION TRANSACTION ISOLATION LEVEL READ UNCOMMITTED（同口径）；
    连接/读写超时经 connect_args（pymysql connect_timeout/read_timeout）；
  · postgresql：connect_args（connect_timeout + options=-c statement_timeout=…ms）；
    pg 无 READ UNCOMMITTED（语义映射 READ COMMITTED），只读会话不做隔离级注入；
- api 类型无 SQL engine：get_engine 显式拒绝（调用方须走 preview_executor 的
  api 拉数分支，httpx 直连）。

红线：连接串含密码，仅存在于内存；不打印、不落日志、不进异常 message。
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import urllib.parse
from typing import Dict, Tuple

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine

from app.core.config import settings
from app.core.dpapi import unprotect
from app.core.errors import BizCode, BizError
from app.models.datasource import Datasource

logger = logging.getLogger(__name__)

# 有 SQL engine 的数据源类型（api 类型走 httpx 拉数，不建池；sqlite=本地库文件池）
SQL_DS_TYPES = ("mssql", "mysql", "postgresql", "sqlite")


def decrypt_conn_json(ds: Datasource) -> dict:
    """解密数据源 conn JSON（DPAPI CurrentUser，D3-2）。明文仅在内存中使用。"""
    plain = unprotect(ds.conn_json_encrypted)
    try:
        return json.loads(plain.decode("utf-8"))
    finally:
        plain = b""  # 尽力尽早失效（解释器不保证立即回收）


def build_pyodbc_connect_str(conn: dict) -> str:
    """conn JSON → 裸 pyodbc 连接串（D-2 同口径：Encrypt=no;TrustServerCertificate=yes）。"""
    server = f"{conn['host']},{int(conn.get('port', 1433))}"
    return (
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={server};"
        f"DATABASE={conn['database']};"
        f"UID={conn.get('username', '')};"
        f"PWD={conn.get('password', '')};"
        "Encrypt=no;TrustServerCertificate=yes;"
    )


def build_sqlalchemy_url(ds_type: str, conn: dict) -> str:
    """conn JSON → 方言 SQLAlchemy URL（密码经 URL 编码，仅内存拼装，禁止日志）。"""
    user = urllib.parse.quote_plus(str(conn.get("username") or ""))
    pwd = urllib.parse.quote_plus(str(conn.get("password") or ""))
    host = str(conn["host"])
    port = int(conn.get("port") or 0)
    db = str(conn.get("database") or "")
    if ds_type == "mysql":
        return f"mysql+pymysql://{user}:{pwd}@{host}:{port}/{db}?charset=utf8mb4"
    if ds_type == "postgresql":
        return f"postgresql+psycopg2://{user}:{pwd}@{host}:{port}/{db}"
    raise ValueError(f"非 SQL 类型数据源：{ds_type}")


def fingerprint_of(ds: Datasource) -> str:
    """engine 失效指纹：任一连接要素、类型或密文变化即不同（改密/改配/改类型天然失效重建）。"""
    raw = "|".join(
        [
            ds.type or "",
            ds.host or "",
            str(ds.port or ""),
            ds.database_name or "",
            ds.auth_type or "",
            ds.username or "",
            ds.conn_json_encrypted or "",
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class EngineRegistry:
    """数据源 engine 注册表（单例使用；指纹比对/失效重建/invalidate）。"""

    def __init__(self) -> None:
        self._items: Dict[int, Tuple[str, Engine]] = {}
        self._lock = threading.Lock()

    def _create_engine(self, ds: Datasource) -> Engine:
        """按当前凭据新建 engine（解密仅发生在建池时；connect 事件注入只读会话与语句超时）。"""
        if ds.type == "api":
            # api 类型无 SQL 池；此分支防御性拒绝（调用方应在 preview_executor 走 api 分支）
            raise BizError(
                BizCode.INTERNAL_ERROR, "API 类型数据源无 SQL 连接池", 500
            )
        if ds.type == "sqlite":
            # 本地 SQLite 库（2026-12-05 warehouse 落库面）：无凭据、按文件路径建池，
            # WAL + busy_timeout 与应用库同口径（读写并发靠单写者线程串行 + 短事务）
            from pathlib import Path

            path = Path(ds.host or "")
            if not path.is_file():
                raise BizError(BizCode.DS_UNREACHABLE, f"SQLite 库文件不存在：{path}", 502)
            url = "sqlite:///" + str(path).replace("\\", "/")
            engine = create_engine(
                url,
                pool_size=settings.ds_pool_size,
                max_overflow=settings.ds_pool_max_overflow,
                pool_timeout=settings.ds_pool_timeout_seconds,
                pool_recycle=settings.ds_pool_recycle_seconds,
                pool_pre_ping=True,
                connect_args={"check_same_thread": False, "timeout": 15},
            )

            @event.listens_for(engine, "connect")
            def _on_connect_sqlite(dbapi_conn, _record) -> None:  # noqa: ANN001, ANN202
                cursor = dbapi_conn.cursor()
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute(f"PRAGMA busy_timeout={int(settings.ds_pool_timeout_seconds) * 1000}")
                cursor.close()

            return engine
        conn_info = decrypt_conn_json(ds)
        try:
            if ds.type == "mssql":
                connect_str = build_pyodbc_connect_str(conn_info)
                url = "mssql+pyodbc:///?odbc_connect=" + urllib.parse.quote_plus(connect_str)
                connect_args: dict = {}
            else:
                url = build_sqlalchemy_url(ds.type, conn_info)
                t = int(settings.ds_preview_timeout_seconds)
                if ds.type == "mysql":
                    connect_args = {
                        "connect_timeout": t,
                        "read_timeout": t,
                        "write_timeout": t,
                    }
                else:  # postgresql
                    connect_args = {
                        "connect_timeout": t,
                        "options": f"-c statement_timeout={t * 1000}",
                    }
        finally:
            conn_info.clear()
        engine = create_engine(
            url,
            pool_size=settings.ds_pool_size,
            max_overflow=settings.ds_pool_max_overflow,
            pool_timeout=settings.ds_pool_timeout_seconds,
            pool_recycle=settings.ds_pool_recycle_seconds,
            pool_pre_ping=True,
            connect_args=connect_args,
        )

        @event.listens_for(engine, "connect")
        def _on_connect(dbapi_conn, _record) -> None:  # noqa: ANN001, ANN202
            if ds.type == "mssql":
                # D3-5：语句超时（超时 pyodbc 发 attention cancel，ERP 侧查询被 kill）
                dbapi_conn.timeout = settings.ds_preview_timeout_seconds
                # D3-5 只读会话：READ UNCOMMITTED，避免慢视图窗口内阻塞 ERP 写入
                cursor = dbapi_conn.cursor()
                try:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED")
                finally:
                    cursor.close()
            elif ds.type == "mysql":
                # 同口径只读会话（pg 无 READ UNCOMMITTED 语义，跳过）
                cursor = dbapi_conn.cursor()
                try:
                    cursor.execute("SET SESSION TRANSACTION ISOLATION LEVEL READ UNCOMMITTED")
                finally:
                    cursor.close()

        return engine

    def get_engine(self, ds: Datasource) -> Engine:
        """取数据源 engine：指纹一致直接复用；不一致 dispose 旧 engine 重建。

        api 类型数据源无 SQL engine，显式 50000（调用方须走 api 拉数分支）。
        """
        if ds.type == "api":
            raise BizError(
                BizCode.INTERNAL_ERROR,
                f"数据源 {ds.code} 为 API 类型，无 SQL 连接池",
                500,
            )
        fingerprint = fingerprint_of(ds)
        with self._lock:
            entry = self._items.get(ds.id)
            if entry is not None and entry[0] == fingerprint:
                return entry[1]

        # 建池放锁外（解密+建 engine 不占锁）；换入时再校验防并发重复建
        new_engine = self._create_engine(ds)
        with self._lock:
            current = self._items.get(ds.id)
            if current is not None and current[0] == fingerprint:
                # 并发下他人已建好同指纹 engine：弃新用旧
                new_engine.dispose()
                return current[1]
            self._items[ds.id] = (fingerprint, new_engine)
        if current is not None:
            current[1].dispose()
        return new_engine

    def invalidate(self, ds_id: int) -> None:
        """显式失效并 dispose（数据源更新/删除时调用）。"""
        with self._lock:
            entry = self._items.pop(ds_id, None)
        if entry is not None:
            entry[1].dispose()

    def dispose_all(self) -> None:
        """全部失效（测试收尾/进程收尾用）。"""
        with self._lock:
            entries = list(self._items.values())
            self._items.clear()
        for _, engine in entries:
            engine.dispose()


# 模块级单例（NSSM 单 worker 进程内共享）
engine_registry = EngineRegistry()
