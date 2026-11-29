# -*- coding: utf-8 -*-
"""db_bridge：init_db / check_seed 的方言桥（本机化 2026-11-28）。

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

_DQ = '"'


def translate_sql(sql: str) -> str:
    """语句级方言转译（幂等：已转译语句二次进入不变）。"""
    out = sql
    for pat, rep in _TRANS:
        out = pat.sub(rep, out)
    out = re.sub(r"(?<![\w])N(?=')", "", out)
    out = re.sub(r"\bdbo\.(?=[\w\[])", "", out)
    out = re.sub(r"(UPDATE\s+\w+\s+SET\s+)\1\.", r"\1", out, flags=re.IGNORECASE)
    out = _rewrite_update_from(out)
    return out


# ---------------------------------------------------------------------------
# UPDATE…FROM 结构改写（配对解析）
_JOIN_HEAD = re.compile(
    r"^(CROSS\s+|INNER\s+|LEFT\s+(?:OUTER\s+)?|RIGHT\s+(?:OUTER\s+)?)?JOIN\s+", re.IGNORECASE)
_PAIR = re.compile(r"(\w+)(?:\s+AS\s+)?\s+(\w+)\s*", re.IGNORECASE)


def _rewrite_update_from(out: str) -> str:
    """T-SQL UPDATE-FROM（别名/自连接/ON/CROSS）-> SQLite 等价改写。"""
    m = re.search(r"\bUPDATE\s+(\w+)(?:\s+AS\s+(\w+))?\s+SET\s+", out, re.IGNORECASE)
    if not m:
        return out
    upd_name = m.group(1)
    upd_alias = m.group(2)
    i, depth, in_str, from_idx = m.end(), 0, False, -1
    while i < len(out):
        ch = out[i]
        if in_str:
            if ch == '':
                if i + 1 < len(out) and out[i + 1] == '': i += 1
                else: in_str = False
        elif ch == '': in_str = True
        elif ch == "(": depth += 1
        elif ch == ")": depth -= 1
        elif depth == 0 and re.match(r"FROM\s", out[i:i + 5], re.IGNORECASE): from_idx = i; break
        i += 1
    if from_idx == -1: return out
    set_part = out[m.end():from_idx].strip()
    prefix = out[:m.start()]
    from_clause = out[from_idx + 5:].strip()
    tail_ls = re.sub(r"\^(CROSS\s+|INNER\s+|LEFT\s+(?:OUTER\s+)?|RIGHT\s+(?:OUTER\s+)?)?JOIN\s+", "", from_clause.lstrip(), flags=re.IGNORECASE)
    fm = re.match(r"\(\w+)[\s
]+(\w+)([\s\S]*)$", tail_ls)
    alias = upd_alias
    sets2 = re.sub(r"\b" + re.escape(alias or upd_name) + "\.", "", set_part)
    if not fm:
        return prefix + "UPDATE " + upd_name + " SET " + set_part + " FROM " + tail_ls
    f_table, f_alias, f_tail = fm.group(1), fm.group(2), fm.group(3)
    if f_table.lower() == upd_name.lower() and (alias is None or f_alias.lower() == alias.lower()):
        return (prefix + "UPDATE " + f_table + " AS " + (alias or f_alias) + " SET " + sets2
                + " WHERE " + (alias or f_alias) + ".rowid IN (SELECT " + (alias or f_alias) + ".rowid FROM " + f_table + " AS " + (alias or f_alias) + " " + f_tail + ")")
    if f_table.lower() != upd_name.lower():
        tail2 = re.sub(r"\^(\w+)\s+(\w+)\s+ON", r"\ AS  WHERE", f_tail.lstrip(), flags=re.IGNORECASE)
        return prefix + "UPDATE " + f_table + " AS " + f_alias + " SET " + sets2 + " FROM " + tail2
    return prefix + "UPDATE " + f_table + " AS " + f_alias + " SET " + sets2 + " FROM " + f_tail
def _strip_comments(text: str) -> str:
    """剥离 -- 注释（感知字符串，`<!--…-->` 类标记不受影响）。"""
    out, i, n, in_str = [], 0, len(text), False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "'":
                if i + 1 < n and text[i + 1] == "'":
                    out.append("'")
                    i += 1
                else:
                    in_str = False
        elif ch == "'":
            in_str = True
            out.append(ch)
        elif ch == "-" and i + 1 < n and text[i + 1] == "-":
            while i < n and text[i] != "\n":
                i += 1
            continue
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _split_top_level(stmt: str) -> List[str]:
    """顶层按语句分号切分（感知 N'…'/'' 转义字符串）。"""
    parts, buf, i, n = [], [], 0, len(stmt)
    in_str = False
    while i < n:
        ch = stmt[i]
        if in_str:
            buf.append(ch)
            if ch == "'":
                if i + 1 < n and stmt[i + 1] == "'":
                    buf.append("'")
                    i += 1
                else:
                    in_str = False
        else:
            if ch == "'":
                in_str = True
                buf.append(ch)
            elif ch == ";":
                parts.append("".join(buf).strip())
                buf = []
            else:
                buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return [p.strip() for p in parts if p.strip()]


def _match_paren(text: str, open_idx: int) -> int:
    """返回与 open_idx 匹配的闭括号下标（感知字符串）；找不到返回 -1。"""
    depth, i, n, in_str = 0, open_idx, len(text), False
    while i < n:
        ch = text[i]
        if in_str:
            if ch == "'":
                if i + 1 < n and text[i + 1] == "'":
                    i += 1
                else:
                    in_str = False
        elif ch == "'":
            in_str = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


# ---------------------------------------------------------------------------
# 脚本级变换
_DROP_LINE = re.compile(
    r"^\s*(SET\s+(NOCOUNT|ANSI_NULLS|QUOTED_IDENTIFIER|XACT_ABORT|ANSI_PADDING|ANSI_WARNINGS)\b|"
    r"BEGIN\s+(TRAN|TRANSACTION)?\s*$|BEGIN\s+TRAN|COMMIT\b|ROLLBACK\b|PRINT\b|USE\b|END\b)",
    re.IGNORECASE,
)
_IDENTITY1 = re.compile(
    r"\b(?:INT|INTEGER|BIGINT)\s+IDENTITY\s*\(\s*1\s*,\s*1\s*\)\s+NOT\s+NULL\s+"
    r"CONSTRAINT\s+\w+\s+PRIMARY\s+KEY", re.IGNORECASE)
_IDENTITY2 = re.compile(
    r"\b(?:INT|INTEGER|BIGINT)\s+IDENTITY\s*\(\s*1\s*,\s*1\s*\)\s+NOT\s+NULL\s+PRIMARY\s+KEY",
    re.IGNORECASE)
_IDENTITY3 = re.compile(r"\b(?:INT|INTEGER|BIGINT)\s+IDENTITY\s*\(\s*1\s*,\s*1\s*\)", re.IGNORECASE)
_OBJ_GUARD = re.compile(
    r"^\s*IF\s+OBJECT_ID\s*\(\s*N?'[^']+'\s*,?\s*N?'[^']*'?\s*\)\s+IS\s+NOT\s+NULL\s*$",
    re.IGNORECASE)
_OBJ_GUARD_NULL = re.compile(
    r"^\s*IF\s+OBJECT_ID\s*\(\s*N?'([^']+)'[^)]*\)\s+IS\s+NULL\s*$", re.IGNORECASE)
_COL_GUARD = re.compile(r"^\s*IF\s+COL_LENGTH\s*\(", re.IGNORECASE)
_IF_NOT_EXISTS = re.compile(r"^\s*IF\s+NOT\s+EXISTS\s*\(", re.IGNORECASE)
_MAXTYPE = re.compile(r"\b(NVARCHAR|VARCHAR|CHAR)\s*\(\s*MAX\s*\)", re.IGNORECASE)
_VARBIN_MAX = re.compile(r"\bVARBINARY\s*\(\s*MAX\s*\)", re.IGNORECASE)
_PERM_OLD = re.compile(
    r"IN\s*\(\s*'menu'\s*,\s*'agent'\s*,\s*'skill'\s*,\s*'datasource'\s*,\s*'write'\s*\)",
    re.IGNORECASE)
_CONV_DATE_DEF = re.compile(
    r"CONSTRAINT\s+\w+\s+DEFAULT\s*\(\s*CONVERT\s*\(\s*date\s*,\s*"
    r"(?:SYSUTCDATETIME\s*\(\s*\)|CURRENT_TIMESTAMP)\s*\)\s*\)", re.IGNORECASE)
_TOPSEL = re.compile(r"\bSELECT\s+TOP\s*\(?\s*([\w:]+)\s*\)?\s+", re.IGNORECASE)
_PK_TBL = re.compile(
    r"CONSTRAINT\s+(\w+)\s+PRIMARY\s+KEY(?:\s+CLUSTERED)?\s*\(\s*([\w\[\]]+)\s*\)", re.IGNORECASE)
_STRJOIN = re.compile(
    r"(\w+|N?'(?:[^']|'')*')\s*\+\s*"
    r"(?=N?'(?:[^']|'')*'|@\w+|CHAR\s*\(\s*\d+\s*\)|NCHAR\s*\(\s*\d+\s*\))", re.IGNORECASE)


def _pre(stmt: str) -> str:
    """条目级预变换：IDENTITY/MAX 归一 + 权限域并集 + 动态默认去除 + 串接/TOP。"""
    st = stmt
    st = _IDENTITY1.sub("INTEGER PRIMARY KEY AUTOINCREMENT", st)
    st = _IDENTITY2.sub("INTEGER PRIMARY KEY AUTOINCREMENT", st)
    st = _IDENTITY3.sub("INTEGER NOT NULL", st)
    st = _VARBIN_MAX.sub("BLOB", st)
    st = _MAXTYPE.sub("TEXT", st)
    st = _PERM_OLD.sub("IN ('menu', 'agent', 'skill', 'datasource', 'write', 'task')", st)
    st = _CONV_DATE_DEF.sub("", st)
    st = _fix_single_col_pk(st)
    st = _strjoin(st)
    st = _fix_select_top(st)
    return st


def _fix_single_col_pk(stmt: str) -> str:
    """表级单列 PK + IDENTITY 列 → 列内联 INTEGER PRIMARY KEY AUTOINCREMENT。"""
    m = _PK_TBL.search(stmt)
    if not m:
        return stmt
    col = m.group(2).strip("[]")
    col_re = re.compile(r"\b" + re.escape(col) + r"\b\s+(?:BIGINT|INT|INTEGER)\s+NOT\s+NULL",
                        re.IGNORECASE)
    if not col_re.search(stmt):
        return stmt
    stmt = col_re.sub(col + " INTEGER PRIMARY KEY AUTOINCREMENT", stmt, count=1)
    stmt = re.sub(r",?\s*CONSTRAINT\s+" + re.escape(m.group(1)) +
                  r"\s+PRIMARY\s+KEY(?:\s+CLUSTERED)?\s*\(\s*" + re.escape(col) + r"\s*\)",
                  "", stmt, flags=re.IGNORECASE)
    return stmt


def _strjoin(stmt: str) -> str:
    """字符串拼接 + → ||（右侧限定字符串字面量/@变量/CHAR 码点）。"""
    for _ in range(3):
        new = _STRJOIN.sub(r"\1||", stmt)
        if new == stmt:
            break
        stmt = new
    return stmt


def _fix_select_top(stmt: str) -> str:
    """SELECT TOP n … → 语句/子查询尾 LIMIT n（括号感知）。"""
    while True:
        m = _TOPSEL.search(stmt)
        if not m:
            return stmt
        lim = m.group(1)
        open_idx = stmt.rfind("(", 0, m.start())
        close = _match_paren(stmt, open_idx) if open_idx != -1 else -1
        if close == -1:
            return stmt[:m.start()] + "SELECT " + stmt[m.end():] + " LIMIT " + lim
        stmt = (stmt[:m.start()] + "SELECT " + stmt[m.end():close]
                + " LIMIT " + lim + stmt[close:])


def _unwrap_begin(host: str) -> List[str]:
    """BEGIN…END 解包；ELSE 尾巴丢弃；非块语句原样。"""
    host = host.strip()
    hm = re.match(r"^BEGIN\b(.*)\bEND\b", host, re.IGNORECASE | re.DOTALL)
    if hm is None or ";" not in hm.group(1):
        return [host]
    out = _split_top_level(hm.group(1))
    tail = host[hm.end():].strip()
    if tail and not tail.lower().startswith("else"):
        out.append(tail)
    return out


_INSERT_INTO = re.compile(r"\bINSERT\s+INTO\s+", re.IGNORECASE)


def _merge_if_not_exists_insert(guard: str, insert: str) -> str:
    """IF NOT EXISTS (<subq>) + INSERT → INSERT … SELECT … WHERE NOT EXISTS (<subq>)。"""
    op = guard.find("(")
    cl = _match_paren(guard, op)
    subq = guard[op + 1:cl].strip()
    im = re.match(r"^\s*INSERT\s+INTO\s+([^\s(]+)\s*(\(([^)]*)\))?\s*(VALUES|SELECT)(.*)$",
                  insert, re.IGNORECASE | re.DOTALL)
    if not im:
        raise ValueError("IF NOT EXISTS 守卫后不是可识别的 INSERT：" + insert[:120])
    target = im.group(1)
    cols = im.group(3) or ""
    verb = im.group(4).upper()
    tail = re.sub(r";\s*$", "", im.group(5).strip())
    if verb == "VALUES":
        segs = [s.strip() for s in re.split(r"\)\s*,\s*\(", tail.strip()) if s.strip()]
        bodies = []
        for idx, seg in enumerate(segs):
            body = seg
            if idx == 0 and body.startswith("("):
                body = body[1:]
            if idx == len(segs) - 1 and body.endswith(")"):
                body = body[:-1]
            bodies.append(body.strip())
        selects = ", ".join("SELECT " + b for b in bodies)
        if len(bodies) == 1:
            return ("INSERT INTO " + target + " (" + cols + ") SELECT " + bodies[0]
                    + " WHERE NOT EXISTS (" + subq + ")")
        return ("INSERT INTO " + target + " (" + cols + ") SELECT * FROM (" + selects
                + ") WHERE NOT EXISTS (" + subq + ")")
    if re.search(r"\bGROUP\s+BY\b|\bORDER\s+BY\b|\bHAVING\b", tail, re.IGNORECASE):
        return ("INSERT INTO " + target + " (" + cols + ") SELECT * FROM (SELECT " + tail
                + ") AS _seed WHERE NOT EXISTS (" + subq + ")")
    if re.search(r"\bWHERE\b", tail, re.IGNORECASE):
        return ("INSERT INTO " + target + " (" + cols + ") SELECT " + tail
                + " AND NOT EXISTS (" + subq + ")")
    return ("INSERT INTO " + target + " (" + cols + ") SELECT " + tail
            + " WHERE NOT EXISTS (" + subq + ")")


_JOIN_KW = re.compile(
    r"^(CROSS\s+|INNER\s+|LEFT\s+(?:OUTER\s+)?|RIGHT\s+(?:OUTER\s+)?)?JOIN\b", re.IGNORECASE)


def _rewrite_create_if_guard(stmt: str) -> Tuple[str, Dict[str, Any]]:
    """OBJECT_ID IS NULL 守卫 + CREATE 语句 → CREATE IF NOT EXISTS。"""
    mm = re.match(r"^\s*CREATE\s+(TABLE|INDEX|UNIQUE\s+INDEX|VIEW)\b(.*)$",
                  stmt, re.IGNORECASE | re.DOTALL)
    if not mm:
        return stmt, {}
    kind = mm.group(1).upper().replace(" ", "")
    head = "CREATE " + kind + " IF NOT EXISTS"
    return head + mm.group(2), {"guarded": kind.lower()}


def _split_top_commas(seg: str) -> List[str]:
    """顶层逗号切分（感知括号与字符串）——ALTER TABLE ADD 多列拆分用。"""
    parts, buf, depth, in_str = [], [], 0, False
    for ch in seg:
        if in_str:
            buf.append(ch)
            if ch == "'":
                in_str = False
        elif ch == "'":
            in_str = True
            buf.append(ch)
        elif ch == "(":
            depth += 1
            buf.append(ch)
        elif ch == ")":
            depth -= 1
            buf.append(ch)
        elif ch == "," and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return [p for p in parts if p]


def script_statements(sql_text: str) -> Tuple[List[Dict[str, str]], Dict[str, int]]:
    """GO 脚本 → SQLite 语句流。"""
    stats: Dict[str, int] = {"dropped": 0, "alters_dropped": 0, "merged_guards": 0}
    batches = [b.strip() for b in re.split(r"(?im)^\s*GO\s*$", sql_text) if b.strip()]
    raw: List[str] = []
    for batch in batches:
        if "sys.databases" in batch or "compatibility_level" in batch:
            stats["dropped"] += 1
            continue
        if re.search(r"\bIF\s+@\w+[\s\S]*\bBEGIN\b", batch, re.IGNORECASE):
            stats["dropped"] += 1
            continue
        raw.extend(_split_top_level(batch))

    stmts: List[str] = []
    for st in raw:
        st = _pre(st)
        effective = _strip_comments(st).strip()
        if not effective:
            stats["dropped"] += 1
            continue
        effm = re.match(r"^\s*IF\s+(NOT\s+EXISTS|EXISTS)\s*\(", effective, re.IGNORECASE)
        om = re.match(r"^\s*IF\s+(OBJECT_ID|COL_LENGTH)\s*\(", effective, re.IGNORECASE)
        parts_out: List[str] = []
        if effm:
            close = _match_paren(effective, effm.end() - 1)
            if close == -1:
                raise ValueError("IF 守卫括号失配：" + " ".join(st.split())[:160])
            seg = effective[close + 1:]
            bm = re.search(r"(?im)^\s*BEGIN\s*$", seg)
            guard = (effective[:close + 1] + seg[:bm.start()]).strip() if bm \
                else effective[:close + 1]
            host = seg[bm.end():].strip() if bm else seg.strip()
            if guard:
                parts_out.append(guard)
            if host:
                if re.match(r"^BEGIN\b", host, re.IGNORECASE):
                    parts_out.extend(_unwrap_begin(host))
                else:
                    parts_out.append(host)
        elif om:
            eff_lines = effective.split("\n")
            guard = eff_lines[0].strip()
            host = "\n".join(eff_lines[1:]).strip()
            if guard:
                parts_out.append(guard)
            if host:
                if re.match(r"^BEGIN\b", host.strip(), re.IGNORECASE):
                    parts_out.extend(_unwrap_begin(host))
                else:
                    parts_out.append(host)
        else:
            parts_out.extend(_unwrap_begin(effective))
        stmts.extend(parts_out)

    i = 0
    out: List[Dict[str, str]] = []
    while i < len(stmts):
        st = stmts[i].strip()
        if not st or st.startswith("--"):
            i += 1
            continue
        eff = _strip_comments(st).strip()
        if not eff:
            i += 1
            continue
        if re.match(r"^\s*(ELSE|END)\b", eff, re.IGNORECASE):
            stats["dropped"] += 1
            i += 1
            continue
        if _DROP_LINE.match(eff.split("\n")[0]) and len(eff.splitlines()) == 1:
            stats["dropped"] += 1
            i += 1
            continue
        if _OBJ_GUARD.match(st) and i + 1 < len(stmts):
            nxt = stmts[i + 1].strip()
            dm = re.match(r"^\s*DROP\s+(TABLE|VIEW|INDEX|PROCEDURE)\s+([^;\s]+)",
                          nxt, re.IGNORECASE)
            if dm:
                out.append({"kind": "sql", "sql": translate_sql(
                    "DROP " + dm.group(1) + " IF EXISTS " + dm.group(2))})
                stats["dropped"] += 1
                i += 2
                continue
        gm = _OBJ_GUARD_NULL.match(st)
        if gm and i + 1 < len(stmts):
            nxt = stmts[i + 1].strip()
            if re.match(r"^\s*CREATE\s+", nxt, re.IGNORECASE):
                new, meta = _rewrite_create_if_guard(nxt)
                out.append({"kind": "sql", "sql": translate_sql(new)})
                stats["dropped"] += 1
                i += 2
                continue
        if _COL_GUARD.match(st) and i + 1 < len(stmts):
            nxt = stmts[i + 1].strip()
            if re.match(r"^\s*ALTER\s+TABLE\s+", nxt, re.IGNORECASE):
                out.append({"kind": "sql", "sql": translate_sql(nxt)})
                stats["dropped"] += 1
                i += 2
                continue
        if _IF_NOT_EXISTS.match(st) and i + 1 < len(stmts):
            nxt = stmts[i + 1].strip()
            if re.search(r"\bINSERT\s+INTO\s+", nxt, re.IGNORECASE):
                out.append({"kind": "sql",
                            "sql": translate_sql(_merge_if_not_exists_insert(st, nxt))})
                stats["merged_guards"] += 1
                i += 2
                continue
            if re.match(r"^\s*CREATE\s+(UNIQUE\s+)?INDEX\b", nxt, re.IGNORECASE):
                new = re.sub(r"\bCREATE\s+(UNIQUE\s+)?INDEX\s+",
                             lambda mm: "CREATE " + (mm.group(1) or "") + "INDEX IF NOT EXISTS ",
                             nxt, count=1, flags=re.IGNORECASE)
                new = re.sub(r"\bON\s+dbo\.", "ON ", new, flags=re.IGNORECASE)
                out.append({"kind": "sql", "sql": translate_sql(new)})
                stats["dropped"] += 1
                i += 2
                continue
        if re.match(r"^\s*IF\s+@", eff, re.IGNORECASE):
            stats["dropped"] += 1
            i += 1
            continue
        am = re.match(r"^\s*ALTER\s+TABLE\s+(\S+)\s+ADD\s+(.+)$", eff,
                      re.IGNORECASE | re.DOTALL)
        if am and not re.match(r"^\s*CONSTRAINT\b", am.group(2).strip(), re.IGNORECASE):
            cols = _split_top_commas(am.group(2).rstrip(";"))
            if len(cols) > 1:
                for c in cols:
                    c = c.strip().rstrip(";")
                    if c:
                        out.append({"kind": "sql",
                                    "sql": translate_sql("ALTER TABLE "
                                                         + am.group(1) + " ADD " + c)})
                i += 1
                continue
        if re.match(r"^\s*ALTER\s+TABLE\s+\S+\s+(WITH\s+CHECK\s+)?ADD\s+CONSTRAINT\b",
                    eff, re.IGNORECASE) or \
           re.match(r"^\s*ALTER\s+TABLE\s+\S+\s+(DROP|CHECK)\s+CONSTRAINT\b", eff, re.IGNORECASE):
            stats["alters_dropped"] += 1
            i += 1
            continue
        if re.match(r"^\s*IF\b", eff, re.IGNORECASE):
            if re.search(r"sys\.|OBJECT_ID|COL_LENGTH", eff, re.IGNORECASE):
                stats["dropped"] += 1
                i += 1
                continue
            effm2 = re.match(r"^\s*IF\s+(NOT\s+EXISTS|EXISTS)\s*\(", eff, re.IGNORECASE)
            if effm2:
                close = _match_paren(eff, effm2.end() - 1)
                if close == -1:
                    raise ValueError("IF 守卫括号失配：" + " ".join(st.split())[:160])
                rest2 = eff[close + 1:].strip()
                if rest2:
                    stmts[i:i + 1] = [eff[:close + 1], rest2]
                    continue
                stats["dropped"] += 1
                i += 1
                continue
            raise ValueError("未支持的 T-SQL 条件语句：" + " ".join(st.split())[:160])
        vm = re.match(r"^\s*DECLARE\s+(@\w+)\s+[\w()]+\s*=\s*(.+)$", st,
                      re.IGNORECASE | re.DOTALL)
        if vm:
            out.append({"kind": "var", "assigns": [(vm.group(1), vm.group(2).rstrip(";"))]})
            i += 1
            continue
        if re.match(r"^\s*DECLARE\s+@\w+\s+\w+", st, re.IGNORECASE):
            i += 1  # 纯声明（值由后续 SELECT @v= 赋）
            continue
        sm = re.match(r"^\s*SELECT\s+((?:@\w+\s*=\s*[^,]+|@\w+\s*=\s*\([^)]*\))"
                      r"(?:\s*,\s*@\w+\s*=\s*[^,]+)*)\s+FROM\s+(.+)$",
                      st, re.IGNORECASE | re.DOTALL)
        if sm:
            names = re.findall(r"(@\w+)\s*=", sm.group(1))
            assigns = re.findall(r"@\w+\s*=\s*([^,]+(?:\([^)]*\))?[^,]*)", sm.group(1))
            pairs = list(zip(names, [a.strip() for a in assigns]))
            out.append({"kind": "var",
                        "assigns": [(n, a + " FROM " + sm.group(2)) for n, a in pairs]})
            i += 1
            continue
        if re.match(r"^\s*SET\s+@(\w+)\s*=", st, re.IGNORECASE):
            mm2 = re.match(r"^\s*SET\s+(@\w+)\s*=\s*(.+)$", st, re.IGNORECASE | re.DOTALL)
            out.append({"kind": "var", "assigns": [tuple(mm2.groups())]})
            i += 1
            continue
        out.append({"kind": "sql", "sql": translate_sql(eff)})
        i += 1
    return out, stats


# ---------------------------------------------------------------------------
# sqlite3 桥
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
