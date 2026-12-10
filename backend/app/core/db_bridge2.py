# -*- coding: utf-8 -*-
"""app.core.db_bridge2：init_db / check_seed 的方言桥（本机化 2026-11-28）。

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

# 6 位微秒：SQLAlchemy DATETIME2 读回按 %H:%M:%S.%f 解析，3 位毫秒会导致反序列化失败留字符串
sqlite3.register_adapter(_dt.datetime, lambda v: v.strftime("%Y-%m-%d %H:%M:%S.%f"))
sqlite3.register_adapter(_dt.date, lambda v: v.isoformat())

_TRANS = [
    (re.compile(r"\bSYSUTCDATETIME\s*\(\s*\)"), "CURRENT_TIMESTAMP"),
    (re.compile(r"\bSYSDATETIME\s*\(\s*\)"), "CURRENT_TIMESTAMP"),
    (re.compile(r"\bGETDATE\s*\(\s*\)"), "CURRENT_TIMESTAMP"),
    (re.compile(r"\bGETUTCDATE\s*\(\s*\)"), "CURRENT_TIMESTAMP"),
    (re.compile(r"\bSCOPE_IDENTITY\s*\(\s*\)"), "last_insert_rowid()"),
    (re.compile(r"\bIDENT_CURRENT\s*\(\s*[^)]*\)"), "last_insert_rowid()"),
    (re.compile(r"\bISJSON\s*\("), "json_valid("),
    (re.compile(r"\bJSON_VALUE\s*\(", re.IGNORECASE), "json_extract("),
    (re.compile(r"\bDATEADD\s*\(\s*SECOND\s*,\s*(-?\d+)\s*,\s*"
                r"(?:GETUTCDATE|SYSUTCDATETIME|GETDATE|CURRENT_TIMESTAMP)\s*\)",
                re.IGNORECASE),
     r"datetime('now', '\1 seconds')"),
    (re.compile(r"\bISNULL\s*\("), "ifnull("),
    (re.compile(r"\bCOL_LENGTH\s*\(\s*N?'(?:dbo\.)?([\w]+)'\s*,\s*N?'(\w+)'\s*\)",
                re.IGNORECASE),
     r"EXISTS (SELECT 1 FROM pragma_table_info('\1') WHERE name='\2')"),
    # MSSQL 目录视图 / OPENJSON → SQLite 等价（check_seed 断言用）
    (re.compile(r"\bAND\s+schema_id\s*=\s*SCHEMA_ID\s*\(\s*N?'dbo'\s*\)",
                re.IGNORECASE), ""),
    (re.compile(r"\bsys\.tables\s+WHERE\s+schema_id\s*=\s*SCHEMA_ID\s*\(\s*N?'dbo'\s*\)",
                re.IGNORECASE), "sqlite_master WHERE type='table'"),
    (re.compile(r"\bsys\.tables\b", re.IGNORECASE),
     "(SELECT name FROM sqlite_master WHERE type='table')"),
    (re.compile(r"\bsys\.indexes\s+WHERE\s+name\s*=\s*N?'(\w+)'\s+AND\s+"
                r"object_id\s*=\s*OBJECT_ID\s*\(\s*N?'(?:dbo\.)?(\w+)'\s*\)\s+AND\s+"
                r"has_filter\s*=\s*1", re.IGNORECASE),
     r"sqlite_master WHERE type='index' AND name='\1' AND tbl_name='\2' "
     r"AND sql LIKE '%WHERE%'"),
    (re.compile(r"\bsys\.indexes\s+WHERE\s+name\s*=\s*N?'(\w+)'\s+AND\s+"
                r"object_id\s*=\s*OBJECT_ID\s*\(\s*N?'(?:dbo\.)?(\w+)'\s*\)",
                re.IGNORECASE),
     r"sqlite_master WHERE type='index' AND name='\1' AND tbl_name='\2'"),
    (re.compile(r"\bsys\.foreign_keys\s+WHERE\s+parent_object_id\s*=\s*"
                r"OBJECT_ID\s*\(\s*N?'(?:dbo\.)?(\w+)'\s*\)", re.IGNORECASE),
     r"sqlite_master WHERE 1=0"),
    (re.compile(r"sys\.key_constraints\s+WHERE\s+name\s*=\s*N?'(\w+)'\s+AND\s+"
                r"parent_object_id\s*=\s*OBJECT_ID\s*\(\s*N?'(?:dbo\.)?(\w+)'\s*\)",
                re.IGNORECASE),
     r"sqlite_master WHERE type='table' AND tbl_name='\2' AND sql LIKE '%\1%'"),
    (re.compile(r"\(\s*SELECT\s+COUNT\s*\(\s*\*\s*\)\s+FROM\s+OPENJSON\s*\(\s*"
                r"([\w.\[\]]+)\s*\)\s*\)\s*=\s*(\d+)", re.IGNORECASE),
     r"json_array_length(\1) = \2"),
    # SQLite 无独立命名 CHECK 目录（内联于 DDL）→ check_constraints 恒空集：
    # 「IF NOT EXISTS(约束) ADD CONSTRAINT」守卫恒真放行，由 rebuild_check 完成白名单升级
    (re.compile(r"sys\.check_constraints\s+WHERE\s+name\s+IN\s*\(([^)]*)\)",
                re.IGNORECASE), "sqlite_master WHERE 1=0"),
    (re.compile(r"sys\.check_constraints\s+WHERE\s+name\s*=\s*N?'(\w+)'", re.IGNORECASE),
     "sqlite_master WHERE 1=0"),
    (re.compile(r"\bLEN\s*\("), "length("),
    (re.compile(r"\bCHARINDEX\s*\(\s*([^,()]+)\s*,\s*([^,()]+)\s*\)"), r"instr(\2, \1)"),
    (re.compile(r"\bNCHAR\s*\(\s*(\d+)\s*\)"), "char(\\1)"),
    (re.compile(r"\bCONVERT\s*\(\s*date\s*,\s*SYSUTCDATETIME\s*\(\s*\)\s*\)"), "date('now')"),
]


def _strip_dbo(s: str) -> str:
    """剥 dbo. 前缀（SQLite 单库无 schema）。字符串字面量内不剥——视图名/连接串等数据保留。"""
    out = []
    i, n, in_str = 0, len(s), False
    while i < n:
        ch = s[i]
        if in_str:
            out.append(ch)
            if ch == "'":
                if i + 1 < n and s[i + 1] == "'":
                    out.append("'")
                    i += 1
                else:
                    in_str = False
            i += 1
            continue
        if ch == "'":
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch in "dD" and s[i:i + 4].lower() == "dbo." and \
                (i == 0 or not (s[i - 1].isalnum() or s[i - 1] in "_@#")) and \
                i + 4 < n and (s[i + 4].isalnum() or s[i + 4] in "_["):
            i += 4
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _rewrite_delete_from(out: str) -> str:
    """T-SQL「DELETE 别名 FROM 表 别名 JOIN/WHERE …」→ rowid IN 子查询（FROM 尾原样保留）。"""
    if re.search(r"rowid\s+IN\s*\(SELECT\s", out, re.IGNORECASE):
        return out
    m = re.search(r"\bDELETE\s+(\w+)\s+FROM\s+", out, re.IGNORECASE)
    if not m:
        return out
    alias = m.group(1)
    tail = out[m.end():].strip().rstrip(";").rstrip()
    words = tail.split()
    if len(words) < 2:
        return out
    table = words[0]
    # DELETE 目标无别名：子查询里用 DELETE 别名限定 rowid（表名限定在带别名上下文
    # 会退化成全表新实例，曾误删全部授权行——详见审计抓包记录）
    return (f"DELETE FROM {table} WHERE rowid IN "
            f"(SELECT {alias}.rowid FROM {tail})")


def _has_top_level_comma(s: str) -> bool:
    """括号内（深度 0）是否存在顶层逗号（引号内的逗号不计数）。"""
    depth = 0
    quote = ""
    for ch in s:
        if quote:
            if ch == quote:
                quote = ""
            continue
        if ch in ("'", '"'):
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "," and depth == 0:
            return True
    return False


def _flatten_insert_select_rowvalue(sql: str) -> str:
    r"""INSERT…SELECT (行值投影) WHERE… → 去掉投影外层括号。

    SQLite 与 T-SQL 均不接受 INSERT…SELECT 投影中的行值元组（row value misused；
    现场 zhang 机器 init_db 实测，报告 M10-PUB-FIX-20261209 §1.3——种子 008 的
    行值写法 + 守卫合并运行时生成的同形态）。
    三重防误伤（与现场补丁语义一致）：
      ① 括号内首词为 SELECT/VALUES → 是子查询/包装，不动；
      ② 元组内部无顶层逗号 → 标量括号表达式，不动；
      ③ 右括号后非 WHERE / ; / 串尾 → 不是 INSERT…SELECT…WHERE 形态，不动。
    """
    pat = re.compile(
        r"(\bINSERT\s+INTO\s+[^\s(]+\s*\([^)]*\)\s*SELECT\s*)\(",
        re.IGNORECASE)
    m = pat.search(sql)
    if not m:
        return sql
    op = m.end() - 1   # "(" 的位置
    cl = _match_paren(sql, op)
    if cl == -1:
        return sql
    inner = sql[op + 1:cl]
    after = sql[cl + 1:].lstrip()
    low = inner.lstrip().lower()
    # ① 子查询 / VALUES 包装 → 不动
    if low.startswith(("select", "values")):
        return sql
    # ② 无顶层逗号 → 标量括号表达式，不动
    if not _has_top_level_comma(inner):
        return sql
    # ③ 右括号后必须是 WHERE / ; / 串尾
    if after and not (after.startswith("WHERE") or after.startswith(";")):
        return sql
    return sql[:op] + inner + sql[cl + 1:]


def translate_sql(sql: str) -> str:
    """语句级方言转译（幂等）。"""
    out = sql
    for pat, rep in _TRANS:
        out = pat.sub(rep, out)
    out = re.sub(r"(?<![\w])N(?=')", "", out)
    out = _strip_dbo(out)
    out = re.sub(r"(UPDATE\s+\w+\s+SET\s+)\1\.", r"\1", out, flags=re.IGNORECASE)
    out = _rewrite_update_from(out)
    out = _rewrite_delete_from(out)
    out = _flatten_insert_select_rowvalue(out)
    return out


# ---------------------------------------------------------------------------
# UPDATE…FROM 结构改写（配对解析）
_JOIN_HEAD = re.compile(
    r"^(CROSS\s+|INNER\s+|LEFT\s+(?:OUTER\s+)?|RIGHT\s+(?:OUTER\s+)?)?JOIN\s+", re.IGNORECASE)
_PAIR = re.compile(r"(\w+)(?:\s+AS\s+)?\s+(\w+)\s*", re.IGNORECASE)


def _rewrite_update_from(out: str) -> str:
    # 幂等护栏：已是改写产物（rowid IN 子查询 / __t.rowid 配对）则跳过
    if re.search(r"rowid\s+IN\s*\(SELECT\s", out, re.IGNORECASE) or \
            re.search(r"__t\.rowid\s*=", out, re.IGNORECASE):
        return out
    m = re.search(r"\bUPDATE\s+(\w+)(?:\s+AS\s+(\w+))?\s+SET\s+", out, re.IGNORECASE)
    if not m:
        return out
    upd_name = m.group(1)
    upd_alias = m.group(2)
    i, depth, in_str, from_idx = m.end(), 0, False, -1
    while i < len(out):
        ch = out[i]
        if in_str:
            if ch == "'":
                in_str = False
        elif ch == "'":
            in_str = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif depth == 0 and re.match(r"FROM\s", out[i:i + 5], re.IGNORECASE):
            from_idx = i
            break
        i += 1
    if from_idx == -1:
        return out
    set_part = out[m.end():from_idx].strip()
    prefix = out[:m.start()]
    from_clause = out[from_idx + 5:].strip()
    from_clause = from_clause.rstrip(";").rstrip()
    words = from_clause.split()
    if len(words) < 2:
        return out
    _kw = ("join", "cross", "inner", "left", "right", "outer", "on", "where", "as")
    from_table = words[0]
    if words[1].lower() not in _kw:
        from_alias = words[1]
    elif words[1].lower() == "as" and len(words) > 2:
        from_alias = words[2]
    else:
        from_alias = None
    self_join = from_alias is not None and upd_name.lower() == from_alias.lower()
    if self_join:
        # 保留完整 FROM 尾（FROM 首对是目标第二实例，JOIN/ON/WHERE 全部有效）
        target_table, target_alias, rest = from_table, "__t", list(words)
    else:
        target_table, target_alias, rest = upd_name, (upd_alias or upd_name), list(words)
    rest_tail = " ".join(rest)
    aliases = set()
    if from_alias:
        aliases.add(from_alias.lower())
    for jm in re.finditer(r"\bJOIN\s+[\w.\[\]]+(?:\s+AS\s+|\s+)(\w+)", rest_tail, re.IGNORECASE):
        if jm.group(1).lower() not in _kw:
            aliases.add(jm.group(1).lower())
    refs_other = False
    for mm2 in re.finditer(r"(\w+)\s*\.", set_part):
        w = mm2.group(1).lower()
        if w in aliases and w != target_alias.lower():
            refs_other = True
            break
    if not self_join:
        sets2 = re.sub(r"\b" + re.escape(target_alias) + r"\s*\.", "", set_part)
    if refs_other or self_join:
        # 直译形态：SET 引用 FROM 他别名（自连接第二实例）→ 目标用 __t 别名 + rowid 配对
        if self_join:
            sets2 = re.sub(r"\b" + re.escape(upd_name) + r"\s*\.", "__t.", set_part)
        else:
            # 目标带 __t 别名后，尾段中以目标表名限定的列改指 __t
            rest_tail = re.sub(r"\b" + re.escape(upd_name) + r"\s*\.", "__t.", rest_tail)
        # SET 赋值左侧列不允许别名限定（SQLite 语法），剥「alias.」只留裸列名（含 [列]）
        sets2 = re.sub(r"\b\w+\s*\.\s*(\[?\w+\]?\s*=)", r"\1", sets2)
        corr = "__t.rowid = %s.rowid" % from_alias
        j = _scan_top_where(rest_tail)
        if j >= 0:
            rest_tail = rest_tail + " AND " + corr
        else:
            rest_tail = rest_tail + " WHERE " + corr
        return (prefix + "UPDATE " + target_table + " AS __t SET " + sets2 +
                " FROM " + rest_tail)
    # rowid IN 子查询形态（FROM 尾原样保留，JOIN/ON/WHERE 不动）
    return (prefix + "UPDATE " + target_table + " AS " + target_alias + " SET " + sets2 +
            " WHERE " + target_alias + ".rowid IN (SELECT " + target_alias +
            ".rowid FROM " + target_table + " AS " + target_alias + " " + rest_tail + ")")


def _scan_top_where(s: str) -> int:
    """返回顶层（括号/字符串外）最后一个 WHERE 关键字下标，无则 -1。"""
    depth, in_str = 0, False
    i, last = 0, -1
    while i < len(s):
        ch = s[i]
        if in_str:
            if ch == "'":
                in_str = False
        elif ch == "'":
            in_str = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif depth == 0 and re.match(r"WHERE\s", s[i:i + 6], re.IGNORECASE):
            last = i
        i += 1
    return last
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
    r"(CAST\s*\((?:[^()]|\([^()]*\))*\)|\w+|N?'(?:[^']|'')*')\s*\+\s*"
    r"(?=N?'(?:[^']|'')*'|@\w+|CHAR\s*\(\s*\d+\s*\)|NCHAR\s*\(\s*\d+\s*\)|"
    r"CAST\s*\(\s*[@\w.\[\]]+\s+AS\s)", re.IGNORECASE)


def _pre(stmt: str) -> str:
    """条目级预变换：IDENTITY/MAX 归一 + 权限域并集 + 动态默认去除 + 串接/TOP。"""
    st = stmt
    st = re.sub(r"\bCREATE\s+(?:UNIQUE\s+)?(?:NONCLUSTERED\s+|CLUSTERED\s+)",
                lambda m: "CREATE " + ("UNIQUE " if re.search("UNIQUE", m.group(0), re.IGNORECASE) else ""),
                st, flags=re.IGNORECASE)
    if re.match(r"^\s*BEGIN\b", st, re.IGNORECASE) and \
            not re.match(r"^\s*BEGIN\s+(?:TRAN|TRANSACTION|DISTRIBUTED)\b", st, re.IGNORECASE):
        st = re.sub(r"^\s*BEGIN\s+", "", st, flags=re.IGNORECASE)
        st = re.sub(r"\s*\bEND\s*$", "", st, flags=re.IGNORECASE)
    st = re.sub(r"\bCONSTRAINT\s+\w+\s+DEFAULT\s*", "DEFAULT ", st, flags=re.IGNORECASE)
    st = re.sub(r"\bDEFAULT\s*\(\s*CONVERT\s*\(\s*date\s*,\s*(?:SYSUTCDATETIME\s*\(\s*\)|SYSDATETIME\s*\(\s*\)|GETDATE\s*\(\s*\)|GETUTCDATE\s*\(\s*\))\s*\)\s*\)",
                "DEFAULT CURRENT_DATE", st, flags=re.IGNORECASE)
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
    """IF [conds] NOT EXISTS (<subq>) + INSERT → INSERT … SELECT … WHERE NOT EXISTS (<subq>)。

    conds（如 @var IS NOT NULL AND）原样并入 WHERE，保证变量为 NULL 时整条 INSERT 跳过
    （否则数据源行缺失时 INSERT 带 NULL 执行 → 非空约束炸，2026-12-09）。
    """
    not_exists_at = guard.upper().index("NOT EXISTS")
    op = guard.find("(", not_exists_at)
    cl = _match_paren(guard, op)
    subq = guard[op + 1:cl].strip()
    conds = guard[:not_exists_at].strip()
    conds = conds[3:].strip() if conds.upper() == "IF" else conds              # 恰为 "IF"（无变量条件）
    conds = conds[3:].strip() if conds.upper().startswith("IF ") else conds    # 去掉 "IF "
    conds = conds[:-4].strip() if conds.upper().endswith("AND") else conds    # 去掉尾部 "AND"
    prefix = (conds + " AND ") if conds else ""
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
                    + " WHERE " + prefix + "NOT EXISTS (" + subq + ")")
        return ("INSERT INTO " + target + " (" + cols + ") SELECT * FROM (" + selects
                + ") WHERE " + prefix + "NOT EXISTS (" + subq + ")")
    if re.search(r"\bGROUP\s+BY\b|\bORDER\s+BY\b|\bHAVING\b", tail, re.IGNORECASE):
        return ("INSERT INTO " + target + " (" + cols + ") SELECT * FROM (SELECT " + tail
                + ") AS _seed WHERE " + prefix + "NOT EXISTS (" + subq + ")")
    if re.search(r"\bWHERE\b", tail, re.IGNORECASE):
        return ("INSERT INTO " + target + " (" + cols + ") SELECT " + tail
                + " AND " + prefix + "NOT EXISTS (" + subq + ")")
    return ("INSERT INTO " + target + " (" + cols + ") SELECT " + tail
            + " WHERE " + prefix + "NOT EXISTS (" + subq + ")")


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
    raw: List[Any] = []
    for batch in batches:
        if "sys.databases" in batch or "compatibility_level" in batch:
            stats["dropped"] += 1
            continue
        gvm = re.search(r"\bIF\s+@(\w+)\s+IS\s+NOT\s+NULL\b[\s\S]*?\bBEGIN\b",
                        batch, re.IGNORECASE)
        if gvm:
            # IF @var IS NOT NULL BEGIN … END → 运行期守卫（由 run_script 求值后递归执行）；
            # pre = IF 前导段（DECLARE 等，先行求值共享 variables）
            raw.append({"kind": "var_guard", "var": gvm.group(1),
                        "pre": batch[:gvm.start()],
                        "body": batch[gvm.end():]})
            continue
        raw.extend(_split_top_level(batch))

    stmts: List[Any] = []
    for st in raw:
        if isinstance(st, dict):
            stmts.append(st)
            continue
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
            # 守卫 = IF 行 + 多行 AND 条件（至 BEGIN 前）；host = BEGIN 之后的执行体
            bm0 = re.search(r"(?im)^\s*BEGIN\b", effective)
            if bm0:
                guard = effective[:bm0.start()].strip()
                host = effective[bm0.end():].strip()
            else:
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

    # TABLE 变量（DECLARE @x TABLE …）→ temp 表（SQLite 无表变量）
    table_vars: Dict[str, str] = {}
    staged: List[Any] = []
    for st in stmts:
        if isinstance(st, dict):
            staged.append(st)
            continue
        eff0 = _strip_comments(st).strip()
        dm2 = re.match(r"^DECLARE\s+@(\w+)\s+TABLE\s*\(", eff0, re.IGNORECASE)
        if dm2:
            tn = "__" + dm2.group(1).lower()
            table_vars["@" + dm2.group(1)] = "temp." + tn
            close = _match_paren(eff0, dm2.end() - 1)
            cols = eff0[dm2.end():close].strip() if close != -1 else ""
            staged.append("DROP TABLE IF EXISTS temp.%s" % tn)
            staged.append("CREATE TABLE temp.%s (%s)" % (tn, cols))
            continue
        staged.append(st)
    if table_vars:
        stmts = []
        for st in staged:
            for v, tn in table_vars.items():
                st = re.sub(r"@" + re.escape(v[1:]) + r"\b", tn, st)
            stmts.append(st)

    i = 0
    out: List[Dict[str, str]] = []
    while i < len(stmts):
        st = stmts[i]
        if isinstance(st, dict):
            out.append(st)
            i += 1
            continue
        st = st.strip()
        if not st or st.startswith("--"):
            i += 1
            continue
        eff = _strip_comments(st).strip()
        if not eff:
            i += 1
            continue
        if re.match(r"^\s*(ELSE|END)\b", eff, re.IGNORECASE):
            em = re.match(r"^\s*ELSE\s+BEGIN\b(.*)$", eff, re.IGNORECASE | re.DOTALL)
            if em:
                # ELSE BEGIN <可执行体>（分号切分残块）→ 提取体内语句重新入队
                body = em.group(1).strip()
                body = re.sub(r"(?i)(?:\bEND\b\s*)+$", "", body).strip()
                if body:
                    stmts[i:i + 1] = _split_top_level(body)
                    continue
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
        cim = re.match(
            r"^\s*IF\s+((?:@\w+\s+IS\s+NOT\s+NULL\s+AND\s+)+)NOT\s+EXISTS\s*\(",
            eff, re.IGNORECASE)
        if re.match(r"^\s*IF\s+@\w+\s+IS\s+NULL\b", eff, re.IGNORECASE):
            # IF @var IS NULL PRINT 警告提示语句 → 丢弃
            stats["dropped"] += 1
            i += 1
            continue
        if cim:
            # IF @var… IS NOT NULL AND NOT EXISTS (subq) INSERT … → 幂等 merge。
            # 注意：变量非空条件必须并入 WHERE——数据源行缺失时 @var 为 NULL，
            # 只留 NOT EXISTS 会让 INSERT 带着 NULL 执行（干净机器安装实测炸
            # datasource_view.datasource_id 非空约束，2026-12-09）。
            open_idx = cim.end() - 1
            close2 = _match_paren(eff, open_idx)
            if close2 != -1:
                subq = eff[open_idx:close2 + 1]
                rest = eff[close2 + 1:].strip()
                if re.match(r"INSERT\s+INTO\b", rest, re.IGNORECASE):
                    var_conds = cim.group(1).strip()
                    out.append({"kind": "sql",
                                "sql": translate_sql(
                                    _merge_if_not_exists_insert(
                                        "IF " + var_conds + "NOT EXISTS " + subq, rest))})
                    stats["merged_guards"] += 1
                    i += 1
                    continue
        if re.match(r"^\s*IF\s+@(\w+)\s+IS\s+NOT\s+NULL\b", eff, re.IGNORECASE):
            im = re.match(r"^\s*IF\s+@\w+\s+IS\s+NOT\s+NULL\b", eff, re.IGNORECASE)
            rest2 = eff[im.end():].strip()
            if re.match(r"INSERT\s+INTO\b", rest2, re.IGNORECASE):
                # IF @var IS NOT NULL INSERT … → 直接执行（数据源行由 ensure 播种保证）
                out.append({"kind": "sql", "sql": translate_sql(rest2)})
                stats["dropped"] += 1
                i += 1
                continue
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
        ckm = re.match(r"^\s*ALTER\s+TABLE\s+([\w.\[\]]+)\s+(?:WITH\s+CHECK\s+)?ADD\s+CONSTRAINT\s+"
                       r"(\w+)\s+CHECK\s*\(\s*(\w+)\s+IN\s*\(([^)]*)\)\s*\)",
                       eff, re.IGNORECASE | re.DOTALL)
        if ckm:
            # CHECK 白名单增补（MSSQL DROP+ADD CONSTRAINT）→ SQLite 表重建（可变触发）
            out.append({"kind": "rebuild_check", "table": ckm.group(1), "ck": ckm.group(2),
                        "col": ckm.group(3), "values": ckm.group(4).strip()})
            stats["alters_dropped"] += 1
            i += 1
            continue
        acm = re.match(r"^\s*ALTER\s+TABLE\s+([\w.\[\]]+)\s+ALTER\s+COLUMN\s+(\w+)\s+"
                       r"[\w()\[\], ]+?\s+(NOT\s+NULL|NULL)\s*;?\s*$",
                       eff, re.IGNORECASE)
        if acm:
            # MSSQL ALTER COLUMN 空值性调整 → SQLite 表重建（列定义改写）
            out.append({"kind": "rebuild_column_null", "table": acm.group(1),
                        "col": acm.group(2),
                        "nullable": acm.group(3).upper() == "NULL"})
            stats["alters_dropped"] += 1
            i += 1
            continue
        if re.match(r"^\s*ALTER\s+TABLE\s+\S+\s+(WITH\s+CHECK\s+)?ADD\s+CONSTRAINT\b",
                    eff, re.IGNORECASE) or \
           re.match(r"^\s*ALTER\s+TABLE\s+\S+\s+(DROP|CHECK)\s+CONSTRAINT\b", eff, re.IGNORECASE):
            stats["alters_dropped"] += 1
            i += 1
            continue
        if re.match(r"^\s*IF\b", eff, re.IGNORECASE):
            iem = re.match(r"^\s*IF\s+EXISTS\s*\(", eff, re.IGNORECASE)
            if iem and re.search(r"sys\.columns", eff, re.IGNORECASE):
                # IF EXISTS(sys.columns…) BEGIN ALTER COLUMN … END → 守卫丢弃、host 放行
                bm1 = re.search(r"BEGIN\s+(.*END)\s*;?\s*$", eff,
                                re.IGNORECASE | re.DOTALL)
                if bm1:
                    host1 = bm1.group(1)
                    host1 = re.sub(r"(?i)\bEND\s*$", "", host1).strip()
                    stmts[i:i + 1] = [host1]
                    continue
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
            if re.match(r"^\s*IF\s+@@", eff, re.IGNORECASE):
                # IF @@ROWCOUNT/@@TRANCOUNT … 均为提示/事务提示语句，丢弃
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

    def execute(self, sql: str, *params: Any) -> "BridgeCursor":
        translated = translate_sql(sql)
        if re.match(r"^\s*IF\s+@@TRANCOUNT", translated, re.IGNORECASE):
            self.description = None
            return self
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
        return self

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

        def _charindex(*a):
            sub, s = a[0], a[1]
            start = int(a[2]) - 1 if len(a) > 2 else 0
            return (s or "").find(sub or "", max(0, start)) + 1

        self._raw.create_function("CHARINDEX", -1, _charindex)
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


def _rebuild_table_column_null(cursor, table: str, col: str, nullable: bool) -> None:
    """SQLite 改列空值性同样需要重建表：NOT NULL 化要求存量行无 NULL，先校验再改写。"""
    table = table.replace("dbo.", "").strip("[]")
    raw = cursor._raw
    row = raw.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                      (table,)).fetchone()
    if row is None:
        return
    ddl = row[0]
    col_re = re.compile(r"(\b" + re.escape(col) + r"\s+[A-Za-z][\w ]*(?:\([^)]*\))?)"
                        r"(\s+NOT\s+NULL)", re.IGNORECASE)
    if nullable:
        if not col_re.search(ddl):
            return
        new_ddl = col_re.sub(r"\1", ddl, count=1)
    else:
        if "NOT NULL" in (col_re.search(ddl).group(0) if col_re.search(ddl) else ""):
            return
        m0 = re.search(r"(\b" + re.escape(col) + r"\s+[A-Za-z][\w ]*(?:\([^)]*\))?)(\s+DEFAULT\b|\s+REFERENCES\b|,|\))",
                       ddl, re.IGNORECASE)
        if not m0:
            return
        new_ddl = ddl[:m0.end(1)] + " NOT NULL" + ddl[m0.end(1):]
    bad = None
    if not nullable:
        bad = raw.execute('SELECT COUNT(*) FROM "' + table + '" WHERE "' + col + '" IS NULL',
                          ()).fetchone()[0]
        if bad:
            raise ValueError("NOT NULL 化失败：%s.%s 存量 NULL 行 %d" % (table, col, bad))
    _rebuild_table_from_ddl(raw, table, new_ddl)


def _rebuild_table_from_ddl(raw, table: str, new_ddl: str) -> None:
    """按替换后的建表 DDL 重建表并回拷数据（索引随迁），显式事务保护。"""
    new_name = "__rebuild_" + table
    new_ddl = new_ddl.replace('CREATE TABLE "' + table + '"', 'CREATE TABLE "' + new_name + '"', 1)
    new_ddl = new_ddl.replace("CREATE TABLE " + table, "CREATE TABLE " + new_name, 1)
    idx_rows = raw.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='index' AND tbl_name=? "
        "AND sql IS NOT NULL", (table,)).fetchall()
    raw.execute("PRAGMA foreign_keys=OFF")
    raw.execute("BEGIN IMMEDIATE")
    try:
        raw.execute("DROP TABLE IF EXISTS " + new_name)
        raw.execute(new_ddl)
        cols = [r[1] for r in raw.execute("PRAGMA table_info(" + table + ")").fetchall()]
        col_csv = ", ".join('"' + c + '"' for c in cols)
        raw.execute('INSERT INTO "' + new_name + '" (' + col_csv + ") SELECT " + col_csv +
                    ' FROM "' + table + '"')
        raw.execute('DROP TABLE "' + table + '"')
        raw.execute('ALTER TABLE "' + new_name + '" RENAME TO "' + table + '"')
        for _n, isql in idx_rows:
            raw.execute(isql)
        raw.execute("COMMIT")
    except Exception:
        raw.execute("ROLLBACK")
        raise
    raw.execute("PRAGMA foreign_keys=ON")
    raw.connection.commit()


def _rebuild_table_check(cursor, table: str, ck_name: str, col: str, values: str) -> None:
    """SQLite 改 CHECK 必须重建表：替换建表 DDL 里指定 CK 的 IN 白名单后重建并回拷数据。"""
    table = table.replace("dbo.", "").strip("[]")
    values = re.sub(r"(?<![\w])N(?=')", "", values)
    raw = cursor._raw
    row = raw.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                      (table,)).fetchone()
    if row is None:
        return
    ddl = row[0]
    pat = re.compile(re.escape(ck_name) + r"\s+CHECK\s*\(\s*" + re.escape(col) +
                     r"\s+IN\s*\([^)]*\)", re.IGNORECASE)
    if not pat.search(ddl):
        return  # 约束不存在（建表形态差异）——跳过重建
    # sub 文本只闭合到 IN 的右括号，CHECK 外层右括号由原文保留
    new_ddl = pat.sub(ck_name + " CHECK (" + col + " IN (" + values + ")", ddl, count=1)
    new_name = "__rebuild_" + table
    new_ddl = new_ddl.replace('CREATE TABLE "' + table + '"', 'CREATE TABLE "' + new_name + '"', 1)
    new_ddl = new_ddl.replace("CREATE TABLE " + table, "CREATE TABLE " + new_name, 1)
    idx_rows = raw.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='index' AND tbl_name=? "
        "AND sql IS NOT NULL", (table,)).fetchall()
    raw.execute("PRAGMA foreign_keys=OFF")
    raw.execute("BEGIN IMMEDIATE")
    try:
        raw.execute("DROP TABLE IF EXISTS " + new_name)
        raw.execute(new_ddl)
        cols = [r[1] for r in raw.execute("PRAGMA table_info(" + table + ")").fetchall()]
        col_csv = ", ".join('"' + c + '"' for c in cols)
        raw.execute('INSERT INTO "' + new_name + '" (' + col_csv + ") SELECT " + col_csv +
                    ' FROM "' + table + '"')
        raw.execute('DROP TABLE "' + table + '"')
        raw.execute('ALTER TABLE "' + new_name + '" RENAME TO "' + table + '"')
        for _n, isql in idx_rows:
            raw.execute(isql)
        raw.execute("COMMIT")
    except Exception:
        raw.execute("ROLLBACK")
        raise
    raw.execute("PRAGMA foreign_keys=ON")
    raw.connection.commit()


def run_script(cursor, sql_text: str, label: str,
               show_results: bool = False,
               variables: Optional[Dict[str, str]] = None) -> Dict[str, int]:
    """GO 脚本执行器：@变量求值 + 容错重跑。"""
    stmts, stats = script_statements(sql_text)
    variables = {} if variables is None else variables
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
            if st["kind"] == "var_guard":
                if st.get("pre", "").strip():
                    run_script(cursor, st["pre"], label, show_results, variables)
                cond_val = variables.get("@" + st["var"], "NULL")
                if cond_val != "NULL":
                    run_script(cursor, st["body"], label, show_results, variables)
                else:
                    stats["dropped"] += 1
                continue
            if st["kind"] == "rebuild_check":
                _rebuild_table_check(cursor, st["table"], st["ck"], st["col"], st["values"])
                continue
            if st["kind"] == "rebuild_column_null":
                _rebuild_table_column_null(cursor, st["table"], st["col"],
                                           nullable=st["nullable"])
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
            snippet = " ".join(str(st.get("sql", st)).split())[:400]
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
