#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""迭代 3 / T01 验收 3：DPAPI 服务上下文解密往返验证（R1 风险缓释垂直切片）。

验证目标（D3-2 / 验收 A1⑤ 前置）：
  1. 读取库内预置数据源 erp-main 的 conn_json_encrypted（init_db.py 播种密文）
  2. 在当前进程上下文（须与 NSSM 服务 m10agent-api 同账户 = 本机 Administrator 会话）
     执行 dpapi.unprotect 解密 → 解析 conn JSON
  3. 比对字段与仓库根 .env ERP_* 一致（host/port/database/username 打印明文值；
     password 仅比对相等性，打印 PASS/FAIL，永不输出内容）
  4. 另做一次 protect → unprotect 现场往返

红线：密码明文/密文原文不打印、不落盘、不进日志。

用法：python scripts/verify_dpapi_roundtrip.py（在 m10agent-venv 中运行，
      且必须与 NSSM 服务 m10agent-api 同账户执行）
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

sys.path.insert(0, str(REPO_ROOT / "backend"))
from app.core.dpapi import DpapiError  # noqa: E402
from app.core.dpapi import protect, unprotect  # noqa: E402

PASS = "PASS"
FAIL = "FAIL"
_results: list = []


def check(label: str, ok: bool, detail: str = "") -> None:
    _results.append(bool(ok))
    suffix = f"（{detail}）" if detail else ""
    print(f"  [{PASS if ok else FAIL}] {label}{suffix}")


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


def main() -> int:
    print("=" * 68)
    print("迭代 3 / T01：DPAPI 服务上下文解密往返验证")
    print("=" * 68)
    print(f"当前执行账户：{getpass.getuser()}（须与 NSSM 服务 m10agent-api 账户一致）")

    env = load_repo_env(REPO_ROOT / ".env")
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

    print("[1] 读取 erp-main 播种密文并解密（CurrentUser 作用域）")
    cursor.execute(
        "SELECT conn_json_encrypted FROM dbo.datasource "
        "WHERE tenant_id = 1 AND code = N'erp-main'"
    )
    row = cursor.fetchone()
    check("erp-main 密文行存在", row is not None and bool(row[0]))
    if not row:
        conn.close()
        print("未找到 erp-main，请先执行 python scripts/init_db.py 完成播种。")
        return 1

    try:
        plain_bytes = unprotect(row[0])
        check("unprotect 解密成功（服务上下文可解，A1⑤ 前置）", True)
    except DpapiError as exc:
        check("unprotect 解密成功（服务上下文可解，A1⑤ 前置）", False,
              f"{exc}——疑似账户上下文失配（R1），须以 NSSM 服务同账户重跑 init_db.py")
        conn.close()
        return 1

    print("[2] conn JSON 字段与 .env ERP_* 一致性比对")
    try:
        conn_info = json.loads(plain_bytes.decode("utf-8"))
        check("密文内为合法 JSON", True)
    except (ValueError, UnicodeDecodeError):
        check("密文内为合法 JSON", False)
        conn.close()
        return 1
    finally:
        plain_bytes = b""  # 明文尽快失效

    expected_host = env.get("ERP_SERVER", "localhost,1433").split(",")[0].strip()
    check("host 与 .env 一致", conn_info.get("host") == expected_host,
          f"值={conn_info.get('host')}")
    check("port 与 .env 一致", conn_info.get("port") == 1433, f"值={conn_info.get('port')}")
    check("database 与 .env 一致", conn_info.get("database") == env.get("ERP_DATABASE", ""),
          f"值={conn_info.get('database')}")
    check("auth_type = sql", conn_info.get("auth_type") == "sql")
    check("username 与 .env 一致", conn_info.get("username") == env.get("ERP_USER", ""),
          f"值={conn_info.get('username')}")
    # 密码仅比对相等性，永不输出内容
    check("password 与 .env 一致（仅比对相等性，不输出）",
          conn_info.get("password") == env.get("ERP_PASSWORD", ""))
    conn_info.clear()

    print("[3] 现场 protect → unprotect 往返")
    probe = "service-context-probe".encode("utf-8")
    ok = unprotect(protect(probe)) == probe
    check("当前进程上下文往返一致", ok)

    conn.close()
    print("=" * 68)
    passed = sum(1 for r in _results if r)
    total = len(_results)
    print(f"验证结果：{passed}/{total} 通过")
    if passed == total:
        print("DPAPI 服务上下文解密往返验证通过：播种密文可解、字段与 .env 一致（重启可解）。")
        return 0
    print("存在 FAIL 项：若是解密失败，立即停手上报（R1），不得改用机器存储绕关。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
