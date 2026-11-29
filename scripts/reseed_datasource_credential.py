#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""预置数据源 erp-main 凭据重播种（迭代 3 / D3-10 配套运维脚本，R1 处置）。

适用场景：**全新部署 init_db 播种后**（init_db 由交互账户执行，密文为交互账户
加密，SYSTEM 服务进程不可解）或无人值守批量修复。
**运行中系统首选 API 重置路径**：admin 登录 → 数据源页 → 编辑 → 输入新密码保存
（服务进程在自身上下文重新加密）→ 点「测试」验证，无需本脚本（README §6.6）。

用途：当 DPAPI 加密的执行账户与 NSSM 服务 m10agent-api 运行账户不一致（或服务账户
变更）导致库内密文不可解时，用本脚本在**与服务相同的账户上下文**重新加密并回写。

行为：
  1. 只读加载仓库根 .env 的 ERP_*（绝不修改 .env）
  2. 组 conn JSON（host/port/database/auth_type/username/password）→
     DPAPI CurrentUser 加密（谁执行就用谁的 DPAPI 用户主密钥，任意账户可执行）
  3. UPDATE datasource 中 code='erp-main' 的行：
     conn_json_encrypted=新密文 + 明文列（host/port/database_name/username）同步 +
     status 复位 'untested'、懒心跳列清空（同 D3-11 配置变更语义）
  4. 进程内 unprotect 自校验（同上下文必可解），字段与 .env 一致性比对
  5. 打印结果与账户一致性提示；密码/密文原文永不输出、不落日志

红线：本脚本**必须**以与 m10agent-api 服务相同的账户执行（当前服务账户=LocalSystem，
请用 schtasks /ru SYSTEM 执行），否则加密出的密文服务进程仍不可解。

用法（主理人在 SYSTEM 上下文执行）：
  schtasks /create /tn m10agent-reseed /tr "<repo>\\m10agent-venv\\Scripts\\python.exe <repo>\\scripts\\reseed_datasource_credential.py" /sc once /st 00:00 /ru SYSTEM /f
  schtasks /run /tn m10agent-reseed & schtasks /delete /tn m10agent-reseed /f
"""
from __future__ import annotations

import getpass
import json
import os
import sys
from pathlib import Path

import pyodbc

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent

# DPAPI 封装（ctypes crypt32，CurrentUser 作用域，D3-2）
sys.path.insert(0, str(REPO_ROOT / "backend"))
from app.core.dpapi import DpapiError  # noqa: E402
from app.core.dpapi import protect, unprotect  # noqa: E402


def load_repo_env(env_path: Path) -> dict:
    """解析仓库根 .env（KEY=VALUE）。只读，不修改文件；环境变量优先。"""
    values: dict = {}
    if env_path.exists():
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip('"').strip("'")
    for key in list(values.keys()):
        if key in os.environ:
            values[key] = os.environ[key]
    return values


def split_server(server: str) -> tuple:
    """拆分 ERP_SERVER 为 (host, port)。支持 'host,port' / 'host:port' / 'host'（默认 1433）。"""
    text = server.strip()
    for sep in (",", ":"):
        if sep in text:
            host, _, port_text = text.rpartition(sep)
            host = host.strip()
            try:
                port = int(port_text.strip())
            except ValueError:
                return text, 1433
            if 1 <= port <= 65535 and host:
                return host, port
            return text, 1433
    return text, 1433


def main() -> int:
    print("=" * 68)
    print("预置数据源 erp-main 凭据重播种（DPAPI CurrentUser，R1 处置）")
    print("=" * 68)
    current_account = getpass.getuser()
    print(f"当前执行账户：{current_account}")

    env = load_repo_env(REPO_ROOT / ".env")
    erp_server = env.get("ERP_SERVER", "").strip()
    erp_database = env.get("ERP_DATABASE", "").strip()
    erp_user = env.get("ERP_USER", "").strip()
    erp_password = env.get("ERP_PASSWORD", "")
    if not erp_server or not erp_database or not erp_password:
        print("缺少 ERP_SERVER / ERP_DATABASE / ERP_PASSWORD，无法重播种。")
        return 1

    connect_str = (
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={env.get('APP_DB_SERVER', 'localhost,1433')};"
        f"DATABASE={env.get('APP_DB_DATABASE', 'M10AIAgent')};"
        f"UID={env.get('APP_DB_USER', 'sa')};"
        f"PWD={env.get('APP_DB_PASSWORD', '')};"
        "Encrypt=no;TrustServerCertificate=yes;"
    )
    try:
        conn = pyodbc.connect(connect_str, autocommit=True, timeout=15)
    except pyodbc.Error as exc:
        print(f"连接 SQL Server 失败：{exc}")
        return 1
    cursor = conn.cursor()

    print("[1/4] 校验 erp-main 行存在…")
    cursor.execute(
        "SELECT id FROM dbo.datasource WHERE tenant_id = 1 AND code = N'erp-main'"
    )
    row = cursor.fetchone()
    if row is None:
        print("  erp-main 不存在：请先执行 python scripts/init_db.py 完成播种后再重播种。")
        conn.close()
        return 1
    ds_id = row[0]
    print(f"  erp-main 存在（id={ds_id}）")

    print("[2/4] 组 conn JSON 并以当前账户 DPAPI CurrentUser 加密…")
    host, port = split_server(erp_server)
    conn_json = json.dumps(
        {
            "host": host,
            "port": port,
            "database": erp_database,
            "auth_type": "sql",
            "username": erp_user,
            "password": erp_password,
        },
        ensure_ascii=False,
    )
    try:
        encrypted = protect(conn_json.encode("utf-8"))
    except DpapiError as exc:
        print(f"  DPAPI 加密失败（{exc}）")
        conn.close()
        return 1
    finally:
        conn_json = ""  # 明文尽快失效，不打印不落盘
    print(f"  加密完成（密文 {len(encrypted)} 字符，账户={current_account}）")

    print("[3/4] 回写 conn_json_encrypted + 明文列同步 + status 复位 untested…")
    cursor.execute(
        "UPDATE dbo.datasource SET conn_json_encrypted = ?, "
        "host = ?, port = ?, database_name = ?, auth_type = N'sql', username = ?, "
        "status = N'untested', last_test_at = NULL, last_test_reason = NULL, "
        "updated_at = SYSUTCDATETIME() "
        "WHERE tenant_id = 1 AND code = N'erp-main'",
        encrypted, host, port, erp_database, erp_user or None,
    )
    if cursor.rowcount != 1:
        print(f"  回写行数异常（{cursor.rowcount}），中止。")
        conn.close()
        return 1
    print(f"  回写成功（host={host} port={port} database={erp_database} username={erp_user}；密码仅存在于密文内部）")

    print("[4/4] 进程内解密自校验（同上下文必可解）与字段一致性比对…")
    try:
        plain = unprotect(encrypted)
        info = json.loads(plain.decode("utf-8"))
        plain = b""
        ok = (
            info.get("host") == host
            and info.get("port") == port
            and info.get("database") == erp_database
            and info.get("username") == erp_user
            and info.get("password") == erp_password  # 仅比对相等性，不输出
        )
        info.clear()
    except DpapiError as exc:
        print(f"  自校验解密失败（{exc}）")
        conn.close()
        return 1
    if not ok:
        print("  自校验字段比对不一致，中止。")
        conn.close()
        return 1
    print("  自校验通过：密文可解且字段与 .env 一致（password 仅比对相等性，未输出）")
    conn.close()

    print("=" * 68)
    print("重播种完成。下一步：以同账户重启服务后调 POST /datasources/{id}/test 验证。")
    print("请确保本脚本与 m10agent-api 服务账户一致"
          "（当前服务账户=LocalSystem，请用 schtasks /ru SYSTEM 执行本脚本）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
