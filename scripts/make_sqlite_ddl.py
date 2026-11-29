# -*- coding: utf-8 -*-
"""make_sqlite_ddl：将 scripts/ddl + scripts/seed 的 T-SQL 离线转换为 SQLite 方言。

用法：python scripts/make_sqlite_ddl.py（在 m10agent-venv 中运行）
输出：scripts/ddl_sqlite/NNN_*.sql（与源文件同名），幂等可重复生成。
转换规则与运行时 script_statements 一致（导入 db_bridge2 复用），另含：
  - @变量在转换期求值内联（值均为常量表达式）
  - GO 批拼接为连续语句（SQLite 无 GO）
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
sys.path.insert(0, str(SCRIPT_DIR.parent / "backend"))

from db_bridge2 import script_statements, translate_sql  # noqa: E402

OUT_DIR = SCRIPT_DIR / "ddl_sqlite"


def collect_source_files() -> list:
    """按编号排序收集 ddl/seed 源文件（ddl 先于同号 seed，与 init_db 编排一致）。"""
    files = []
    for sub in ("ddl", "seed"):
        for f in sorted((SCRIPT_DIR / sub).glob("*.sql")):
            m = re.match(r"(\d+)", f.name)
            if not m:
                continue
            kind = 0 if sub == "ddl" else 1
            files.append((int(m.group(1)), kind, f))
    files.sort(key=lambda x: (x[0], x[1]))
    return [f for _, _, f in files]


def convert_text(sql_text: str) -> str:
    """T-SQL 文本 → SQLite 语句文本（; 分隔；@变量转换期求值内联）。"""
    stmts, _stats = script_statements(sql_text)
    parts = []
    variables: dict = {}
    scratch = __import__("sqlite3").connect(":memory:")
    for st in stmts:
        if st["kind"] == "var":
            for name, expr in st["assigns"]:
                e2 = re.sub(r"(?<![\w@])@(\w+)",
                            lambda mm: variables.get("@" + mm.group(1), "NULL"), expr)
                row = scratch.execute("SELECT " + translate_sql(e2)).fetchone()
                val = row[0] if row else None
                variables[name] = ("'" + str(val).replace("'", "''") + "'"
                                   if val is not None else "NULL")
            continue
        if st["kind"] != "sql":
            continue
        sql = re.sub(r"(?<![\w@])@(\w+)",
                     lambda mm: variables.get("@" + mm.group(1), "NULL"), st["sql"])
        parts.append(translate_sql(sql).rstrip(";"))
    scratch.close()
    return ";\n".join(parts) + ";\n" if parts else ""


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    import sqlite3
    scratch = sqlite3.connect(":memory:")
    scratch.create_function("REPLICATE", 2, lambda s, n: (s or "") * int(n))
    failures = []
    total = 0
    for f in collect_source_files():
        sql_text = f.read_text(encoding="utf-8-sig")
        try:
            stmts, _stats = script_statements(sql_text)
        except Exception as exc:  # noqa: BLE001
            failures.append((f.name, "TRANSFORM", str(exc)[:120]))
            continue
        parts = []
        variables: dict = {}
        ok = True
        for st in stmts:
            if st["kind"] == "var":
                for name, expr in st["assigns"]:
                    e2 = re.sub(r"(?<![\w@])@(\w+)",
                                lambda mm: variables.get("@" + mm.group(1), "NULL"), expr)
                    try:
                        row = scratch.execute("SELECT " + translate_sql(e2)).fetchone()
                    except Exception as exc:  # noqa: BLE001
                        failures.append((f.name, "VAR " + name, str(exc)[:100]))
                        variables[name] = "NULL"
                        continue
                    val = row[0] if row else None
                    variables[name] = ("'" + str(val).replace("'", "''") + "'"
                                       if val is not None else "NULL")
                continue
            if st["kind"] != "sql":
                continue
            sql = re.sub(r"(?<![\w@])@(\w+)",
                         lambda mm: variables.get("@" + mm.group(1), "NULL"), st["sql"])
            t = translate_sql(sql).rstrip(";")
            parts.append(t)
            try:
                scratch.execute(t)
            except Exception as exc:  # noqa: BLE001
                msg = str(exc)
                if any(k in msg for k in ("already exists", "duplicate column name",
                                          "UNIQUE constraint failed")):
                    continue
                ok = False
                failures.append((f.name, f"STMT {len(parts)}", msg[:100]))
                print(f"  [STMT-FAIL] {f.name} #{len(parts)}: {t[:260]}")
        if ok:
            converted = ";\n".join(parts) + ";\n" if parts else ""
            out = OUT_DIR / f.name
            out.write_text(converted, encoding="utf-8")
            total += 1
    for name, kind, msg in failures:
        print(f"[FAIL] {name} ({kind}): {msg}")
    print(f"转换完成：{total} 个文件 → {OUT_DIR}（失败 {len(failures)}）")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
