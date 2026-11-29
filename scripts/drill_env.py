# -*- coding: utf-8 -*-
"""演练/验收脚本连接串统一入口（P1 清理：仓库内不再出现数据库明文口令）。

口径：
- 平台自用库（M10AIAgent）← .env APP_DB_*（与后端 config.py 同源）
- 业务库管理员（K3 AIS 建视图等 DDL 演练）← .env MSSQL_ADMIN_*（SERVER 缺省沿用 APP_DB_SERVER）
- 值缺失一律 fail-fast 报缺键，不设任何硬编码缺省
用法：本文件与各脚本同目录（`python scripts/xxx.py` 时脚本目录位于 sys.path[0]），
直接 `from drill_env import app_connect_str` 即可。
"""
from __future__ import annotations

import os
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
_ENV_LOADED = False


def load_repo_env() -> None:
    """读仓库根 .env 进 os.environ（已存在的进程环境变量优先；幂等）。"""
    global _ENV_LOADED
    if _ENV_LOADED:
        return
    _ENV_LOADED = True
    env_path = _REPO_ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


def _require(key: str) -> str:
    value = os.environ.get(key, "")
    if not value:
        raise SystemExit(f"[drill_env] 缺少连接信息：请在仓库根 .env（或进程环境）设置 {key}")
    return value


def _admin_server() -> str:
    load_repo_env()
    server = os.environ.get("MSSQL_ADMIN_SERVER") or os.environ.get("APP_DB_SERVER") or ""
    if not server:
        raise SystemExit("[drill_env] 缺少连接信息：MSSQL_ADMIN_SERVER 或 APP_DB_SERVER")
    return server


def _odbc_conn(server: str, database: str, uid: str, pwd: str) -> str:
    return (
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={server};DATABASE={database};UID={uid};PWD={pwd};"
        "Encrypt=no;TrustServerCertificate=yes;"
    )


def app_connect_str(database: str = "M10AIAgent") -> str:
    """平台自用库连接串（APP_DB_*；缺省库名 M10AIAgent）。"""
    load_repo_env()
    return _odbc_conn(
        _require("APP_DB_SERVER"),
        os.environ.get("APP_DB_DATABASE", database),
        _require("APP_DB_USER"),
        _require("APP_DB_PASSWORD"),
    )


def admin_connect_str(database: str) -> str:
    """业务库管理员连接串（MSSQL_ADMIN_*，演练 DDL 用）。"""
    return _odbc_conn(_admin_server(), database, *_admin_creds())


def admin_server() -> str:
    """sqlcmd -S 用服务器地址（同 admin_connect_str 的 SERVER 口径）。"""
    return _admin_server()


def _admin_creds() -> tuple[str, str]:
    load_repo_env()
    return _require("MSSQL_ADMIN_USER"), _require("MSSQL_ADMIN_PASSWORD")


def admin_creds() -> tuple[str, str]:
    """sqlcmd -U/-P 用管理员凭据。"""
    return _admin_creds()
