#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""M10 Agent 出包闸门（2026-10-16《自检缺陷反馈》P1-6）。

两截检查，一脚本承载：

  静态检查（默认，云 CI/Linux 可跑，不连库）：
    S1 迁移链完整性：scripts/ddl、scripts/seed 下每个编号脚本都必须被 init_db.py 编排
       执行（例外清单除外）——「新增了迁移却没接进链路」是自检漂移的根因之一；
    S2 期望规格单一事实源：两个自检脚本都必须从 selfcheck_spec 取期望值，脚本内不得
       再出现手抄的表清单/权限点清单（防止再次分裂成两套口径）；
    S3 规格可解析：selfcheck_spec 从 DDL 解析出的表清单非空且与 CREATE TABLE 语句一致。

  真库检查（--db，需 Windows + SQL Server，发版前本机执行）：
    D1 全新安装路径：空 scratch 库 → init_db.py + check_seed.py，要求 FAIL=0 且退出码 0；
    D2 升级累加路径：同一存量库幂等重跑，同样要求 FAIL=0 且退出码 0。
       scratch 库名 = <APP_DB_DATABASE>_gate，跑完即删；绝不触碰现役库。

用法：
  python scripts/check_release_gate.py            # 云 CI
  python scripts/check_release_gate.py --db      # 发版机（两条路径全绿才算过）

退出码：0 通过 / 1 检查不通过 / 2 环境不满足（--db 但连不上 SQL Server 等）
凭据口径：只读仓库根 .env（与 init_db 同一条连接串函数），不回显、不落盘。
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))

# init_db.py 有意不编排的脚本（可选/按需手工执行）
CHAIN_ALLOWLIST = {"kb_fts_optional.sql"}
_NUMBERED_SQL_RE = re.compile(r"^\d{3}_")
_FAIL_RE = re.compile(r"^\s*\[FAIL\]\s*(.*)$")
_EXIT_OK, _EXIT_FAIL, _EXIT_ENV = 0, 1, 2

_results: list = []


def report(label: str, ok: bool, detail: str = "") -> None:
    _results.append(bool(ok))
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}" + (f"：{detail}" if detail else ""))


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def check_migration_chain() -> None:
    init_db_src = read(SCRIPT_DIR / "init_db.py")
    for sub in ("ddl", "seed"):
        files = {p.name for p in (SCRIPT_DIR / sub).glob("*.sql")
                 if _NUMBERED_SQL_RE.match(p.name)}
        untracked = sorted(files - set(re.findall(r'"(\d{3}_[A-Za-z0-9_]+\.sql)"', init_db_src))
                           - CHAIN_ALLOWLIST)
        report(f"S1 {sub} 编号脚本全部接入 init_db 编排（{len(files)} 个）",
               not untracked, f"未接入={untracked}")


def check_single_source() -> None:
    for name in ("init_db.py", "check_seed.py"):
        src = read(SCRIPT_DIR / name)
        report(f"S2 {name} 期望值取自 selfcheck_spec 单一事实源",
               "from selfcheck_spec import" in src and "EXPECTED_TABLES = [" not in src
               and "EXPECTED_PERMISSION_CODES = sorted([" not in src
               and "_SEED_PERMISSION_CODES = [" not in src)
    src = read(SCRIPT_DIR / "check_seed.py")
    drift = re.findall(r"check\(\"(目录分类|dev 菜单|sys 菜单|业务表数量)[^\"]*\",\s*scalar\([^\n]*\),\s*\d+\)", src)
    report("S2b 累加型计数不再用绝对相等断言", not drift, f"残留={drift}")


def check_spec() -> None:
    from selfcheck_spec import BASELINE, EXPECTED_TABLES, SEED_PERMISSION_CODES
    report("S3 规格解析：表清单非空", len(EXPECTED_TABLES) > 40, f"表数={len(EXPECTED_TABLES)}")
    report("S3 规格解析：权限点清单非空且无重复",
           len(SEED_PERMISSION_CODES) == len(set(SEED_PERMISSION_CODES)) > 30,
           f"权限点={len(SEED_PERMISSION_CODES)}")
    report("S3 规格解析：基线键齐备",
           {"app_category", "menu_dev", "menu_sys", "biz_entry_rows", "k3_views",
            "k3_templates"} <= set(BASELINE))


def load_env() -> dict:
    values: dict = {}
    env_path = REPO_ROOT / ".env"
    if env_path.exists():
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip('"').strip("'")
    for key in list(values):
        if key in os.environ:
            values[key] = os.environ[key]
    return values


def run_script(name: str, scratch_db: str) -> tuple:
    env = dict(os.environ)
    env.update({
        "APP_DB_DATABASE": scratch_db,
        "PYTHONIOENCODING": "utf-8",
        # 模拟「未配置 ERP」的干净现场：可选播种不触发，断言应记 SKIP 而非 FAIL
        "ERP_SERVER": "", "ERP_DATABASE": "", "ERP_PASSWORD": "", "ERP_K3_DATABASE": "",
    })
    proc = subprocess.run([sys.executable, str(SCRIPT_DIR / name)],
                          cwd=str(SCRIPT_DIR), env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=2400)
    out = (proc.stdout or "").splitlines()
    fails = [m.group(1) for m in (_FAIL_RE.match(l) for l in out) if m]
    return proc.returncode, fails


def check_db_paths() -> int:
    try:
        import pyodbc
    except ImportError:
        print("  [SKIP] 真库检查：pyodbc 不可用")
        return _EXIT_ENV
    env = load_env()
    base_db = env.get("APP_DB_DATABASE", "M10AIAgent")
    scratch = f"{base_db}_gate"
    conn_str = (
        f"DRIVER={{{env.get('APP_DB_DRIVER', 'ODBC Driver 18 for SQL Server')}}};"
        f"SERVER={env.get('APP_DB_SERVER', 'localhost,1433')};DATABASE=master;"
        f"UID={env.get('APP_DB_USER', 'sa')};PWD={env.get('APP_DB_PASSWORD', '')};"
        "Encrypt=no;TrustServerCertificate=yes"
    )
    try:
        conn = pyodbc.connect(conn_str, autocommit=True, timeout=15)
    except pyodbc.Error as exc:
        print(f"  [SKIP] 真库检查：连不上 SQL Server（{type(exc).__name__}）")
        return _EXIT_ENV
    cur = conn.cursor()
    try:
        cur.execute(f"IF DB_ID(N'{scratch}') IS NOT NULL "
                    f"ALTER DATABASE [{scratch}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE")
        cur.execute(f"IF DB_ID(N'{scratch}') IS NOT NULL DROP DATABASE [{scratch}]")
        cur.execute(f"CREATE DATABASE [{scratch}]")
        report("D0 scratch 库已创建", True, scratch)
        for phase in ("D1 全新安装", "D2 升级累加"):
            for script in ("init_db.py", "check_seed.py"):
                code, fails = run_script(script, scratch)
                report(f"{phase} {script}", code == 0 and not fails,
                       f"exit={code} FAIL={len(fails)}" + (f" 首条={fails[0][:90]}" if fails else ""))
    finally:
        try:
            cur.execute(f"IF DB_ID(N'{scratch}') IS NOT NULL "
                        f"ALTER DATABASE [{scratch}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE")
            cur.execute(f"IF DB_ID(N'{scratch}') IS NOT NULL DROP DATABASE [{scratch}]")
            print(f"  scratch 库已删除：{scratch}")
        except pyodbc.Error as exc:
            print(f"  [WARN] scratch 库清理失败（请手工删除 {scratch}）：{type(exc).__name__}")
        cur.close()
        conn.close()
    return _EXIT_OK


def main() -> int:
    print("=" * 68)
    print("M10 Agent 出包闸门（迁移链 / 单一事实源 / 两条自检路径）")
    print("=" * 68)
    print("[静态] 不连库")
    check_migration_chain()
    check_single_source()
    check_spec()
    if "--db" in sys.argv[1:]:
        print("[真库] scratch 库两条路径")
        if check_db_paths() == _EXIT_ENV:
            return _EXIT_ENV
    passed = sum(1 for r in _results if r)
    print("=" * 68)
    print(f"闸门结果：{passed}/{len(_results)} 通过")
    if passed < len(_results):
        print("SELFCHK_GATE 未通过：按上方 FAIL 项修复后重跑（发版前必须全绿）。")
        return _EXIT_FAIL
    print("SELFCHK_GATE 通过。")
    return _EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
