# -*- coding: utf-8 -*-
"""db_bridge2：init_db / check_seed 的方言桥（本机化 2026-11-28，v2 稳定版）。

mssql：原样 pyodbc；sqlite：sqlite3 包装 + 两层转译
（语句级 translate_sql 幂等归一 + 脚本级 script_statements 结构改写）。
"""
from __future__ import annotations

import datetime as _dt
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import pyodbc  # noqa: F401
except ImportError:  # pragma: no cover
    pyodbc = None  # type: ignore

sqlite3.register_adapter(_dt.datetime, lambda v: v.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3])
sqlite3.register_adapter(_dt.date, lambda v: v.isoformat())

_TRANS = [
    (re.compile(r"\bSYSUTCDATETIME\s*\(\s*\)"), "CURRENT_TIMESTAMP"),
    (re.compile(r"\bSYSDATETIME\s*\(\s*\)"), "CURRENT_TIMESTAMP"),
    (re.compile(r"\bGETDATE\s*\(\s*\)"), "CURRENT_TIMESTAMP"),
    (re.compile(r"\bGETUTCDATE\s*\(\s*\)"), "CURRENT_TIMESTAMP"),
    (re.compile(r"\bSCOPE_IDENTITY\s*\(\s*\)"), "last_insert_rowid()"),
    (re.compile(r"\bIDENT_CURRENT\s*\(\s*[^)]*\)"), "last_insert_rowid()"),
    (re.compile(r"\bISJSON\s*\("), "json_valid("),
    (re.compile(r"\bLEN\s*\("), "length("),
    (re.compile(r"\bCHARINDEX\s*\(\s*([^,()]+)\s*,\s*([^,()]+)\s*\)"), r"instr(\2, \1)"),
    (re.compile(r"\bNCHAR\s*\(\s*(\d+)\s*\)"), "char(\\1)"),
    (re.compile(r"\bCONVERT\s*\(\s*date\s*,\s*SYSUTCDATETIME\s*\(\s*\)\s*\)"), "date('now')"),
]


def translate_sql(sql: str) -> str:
    """语句级方言转译（幂等）。"""
    out = sql
    for pat, rep in _TRANS:
        out = pat.sub(rep, out)
    out = re.sub(r"(?<![\w])N(?=')", "", out)
    out = re.sub(r"\bdbo\.(?=[\w\[])", "", out)
    out = re.sub(r"(UPDATE\s+\w+\s+SET\s+)\1\.", r"\1", out, flags=re.IGNORECASE)
    out = _rewrite_update_from(out)
    # 兜底：未拆尽的 BEGIN 块壳剥头（END 由 ELSE/END 丢弃规则处理）
    out = re.sub(r"^\s*BEGIN\s+", "", out, count=1, flags=re.IGNORECASE)
    return out


# ---------------------------------------------------------------------------
# UPDATE…FROM 结构改写（配对解析）
_JOIN_HEAD = re.compile(
    r"^(CROSS\s+|INNER\s+|LEFT\s+(?:OUTER\s+)?|RIGHT\s+(?:OUTER\s+)?)?JOIN\s+", re.IGNORECASE)
_PAIR = re.compile(r"(\w+)(?:\s+AS\s+)?\s+(\w+)\s*", re.IGNORECASE)


def _rewrite_update_from(out: str) -> str:
    m = re.search(r"\UPDATE\s+(\w+)(?:\s+AS\s+(\w+))?\s+SET\s+", out, re.IGNORECASE)
    if not m: return out
    upd_name = m.group(1)
    upd_alias = m.group(2)
    i, depth, in_str, from_idx = m.end(), 0, False, -1
    while i < len(out):
        ch = out[i]
        if in_str:
            if ch == "":
                if i + 1 < len(out) and out[i + 1] == "": i += 1
                else: in_str = False
        elif ch == "": in_str = True
        elif ch == "(": depth += 1
        elif ch == ")": depth -= 1
        elif depth == 0 and re.match("\FROM\s", out[i:i + 5], re.IGNORECASE): from_idx = i; break
        i += 1
    if from_idx == -1: return out
    set_part = out[m.end():from_idx].strip()
    prefix = out[:m.start()]
    from_clause = out[from_idx + 5:].strip()
    tail_ls = re.sub(r"^(CROSS\s+|INNER\s+|LEFT\s+(?:OUTER\s+)?|RIGHT\s+(?:OUTER\s+)?)?JOIN\s+", "", from_clause.lstrip(), flags=re.IGNORECASE)
    fm = re.match(r"(\w+)[\s\n]+(\w+)([\s\S]*)$", tail_ls)
    alias = upd_alias
    sets2 = re.sub(r"\b" + re.escape(alias or upd_name) + r"\.", "", set_part)
    if not fm:
        return prefix + "UPDATE " + upd_name + " SET " + set_part + " FROM " + tail_ls
    f_table, f_alias, f_tail = fm.group(1), fm.group(2), fm.group(3)
    self_join = f_table.lower() == target_table.lower()
    if self_join and other_ref:
        return prefix + "UPDATE " + target_table + " AS " + (target_alias or alias) + " SET " + set_part + " FROM " + tail_ls
    if self_join:
    tail2 = re.sub(r"\b(\w+)\s+(\w+)\s+ON\b", r"\1 AS \2 WHERE", f_tail.lstrip(), flags=re.IGNORECASE)
        onm = re.match("\^ON\s+", f_tail2.lstrip(), re.IGNORECASE)
        if onm:
            return prefix + "UPDATE " + f_table + " AS " + f_alias + " SET " + sets2 + " FROM " + f_table + " AS " + f_alias + " WHERE " + f_tail2.lstrip()[3:]
        return prefix + "UPDATE " + f_table + " AS " + f_alias + " SET " + sets2 + " WHERE " + f_alias + ".rowid IN (SELECT " + f_alias + ".rowid FROM " + f_table + " AS " + f_alias + " " + f_tail2 + ")"
    tail2 = re.sub("\^(\w+)\s+(\w+)\s+ON", "\ AS  WHERE", f_tail.lstrip(), flags=re.IGNORECASE)
    return prefix + "UPDATE " + f_table + " AS " + f_alias + " SET " + sets2 + " FROM " + tail2
class BridgeCursor:
    def __init__(self, raw: sqlite3.Cursor):
        self._raw = raw
        self.description = None

    @property
    def rowcount(self) -> int:
        return self._raw.rowcount

    def execute(self, sql: str, *params: Any) -> None:
        translated = translate_sql(sql)
        if re.match(r"^\s*IF\s+@@TRANCOUNT", translated, re.IGNORECASE):
            self.description = None
            return
        stmts, _ = script_statements(translated)
        remaining = list(params)
        executed = False
        for st in stmts:
            if st["kind"] != "sql":
                continue
            p = st["sql"]
            n = p.count("?")
            if "system_prompt" in p and p.startswith("UPDATE"):
                print("DBG-FINAL:" + repr(p[:220]))
            self._raw.execute(p, tuple(remaining[:n]) if n else ())
            if n:
                remaining = remaining[n:]
            executed = True
        self.description = self._raw.description if executed else None

    def fetchone(self):
        return self._raw.fetchone()

    def fetchall(self):
        return self._raw.fetchall()

    def nextset(self) -> bool:
        return False

    def close(self) -> None:
        self._raw.close()


class BridgeConn:
    """pyodbc 风格 sqlite 连接（autocommit 等效）。"""

    def __init__(self, db_file: Path):
        db_file = Path(db_file)
        db_file.parent.mkdir(parents=True, exist_ok=True)
        self.db_file = db_file
        self._raw = sqlite3.connect(str(db_file), timeout=15, isolation_level=None)
        self._raw.create_function("REPLICATE", 2, lambda s, n: (s or "") * int(n))
        cur = self._raw.cursor()
        for pragma in ("journal_mode=WAL", "synchronous=NORMAL", "busy_timeout=5000",
                       "foreign_keys=ON"):
            cur.execute("PRAGMA " + pragma)
        cur.close()

    def cursor(self) -> BridgeCursor:
        return BridgeCursor(self._raw.cursor())

    def commit(self) -> None:
        self._raw.commit()

    def rollback(self) -> None:
        pass

    def close(self) -> None:
        self._raw.close()


def run_script(cursor: BridgeCursor, sql_text: str, label: str,
               show_results: bool = False) -> Dict[str, int]:
    """GO 脚本执行器：@变量求值 + 容错重跑。"""
    stmts, stats = script_statements(sql_text)
    variables: Dict[str, str] = {}
    tolerated = 0
    for idx, st in enumerate(stmts, 1):
        try:
            if st["kind"] == "var":
                for name, expr in st["assigns"]:
                    expr2 = re.sub(r"(?<![\w@])@(\w+)",
                                   lambda mm: variables.get("@" + mm.group(1), "NULL"), expr)
                    cur = cursor._raw.execute("SELECT " + translate_sql(expr2))
                    row = cur.fetchone()
                    val = row[0] if row else None
                    variables[name] = ("'" + str(val).replace("'", "''") + "'"
                                       if val is not None else "NULL")
                continue
            if st["kind"] != "sql":
                continue
            sql = re.sub(r"(?<![\w@])@(\w+)",
                         lambda m: variables.get("@" + m.group(1), "NULL"), st["sql"])
            cursor.execute(sql)
            if show_results and cursor.description is not None:
                cols = [c[0] for c in cursor.description]
                rows = cursor.fetchall()
                if rows:
                    print("  [" + label + "] 语句 " + str(idx) + " 结果集 "
                          + str(len(rows)) + " 行（列：" + ", ".join(cols) + "）")
        except sqlite3.Error as exc:
            msg = str(exc)
            if any(t in msg for t in ("already exists", "duplicate column name",
                                      "UNIQUE constraint failed")):
                tolerated += 1
                continue
            snippet = " ".join(st["sql"].split())[:400]
            print("  [" + label + "] 第 " + str(idx) + " 语句执行失败：" + msg)
            print("  出错语句片段：" + snippet)
            raise
    stats["tolerated"] = tolerated
    print("  [" + label + "] 语句流执行完成（合并守卫 " + str(stats["merged_guards"])
          + " / 丢弃 " + str(stats["dropped"]) + " / 后置约束 "
          + str(stats["alters_dropped"]) + " / 容错重跑 " + str(tolerated) + "）")
    return stats


def open_connection(dialect: str, env: dict, repo_root: Path):
    """按方言打开 init_db/check_seed 用连接。"""
    if dialect == "mssql":
        if pyodbc is None:
            raise RuntimeError("APP_DB_KIND=mssql 需要 pyodbc")
        from init_db import build_connect_str  # 复用既有拼串口径
        return pyodbc.connect(build_connect_str(env), autocommit=True, timeout=15)
    path = env.get("APP_DB_PATH", "data/m10agent.db")
    p = Path(path)
    if not p.is_absolute():
        p = repo_root / p
    return BridgeConn(p)
