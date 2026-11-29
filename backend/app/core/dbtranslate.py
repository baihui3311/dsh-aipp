# -*- coding: utf-8 -*-
"""SQLite 中央 SQL 转译（本机化 2026-11-28）。

在 sqlite engine 的 before_cursor_execute 上挂接，服务层既有 text() 原生 SQL 的
标量方言（SYSUTCDATETIME/GETDATE/N''/ISJSON/SCOPE_IDENTITY/CHARINDEX/LEN/NCHAR）与
UPDATE…FROM 结构全库自动归一。

scripts/db_bridge.py 保留一份等价副本（脚本进程独立运行，不依赖 backend 包）。
"""
from __future__ import annotations

import re

_TRANS = [
    (re.compile(r"\bSYSUTCDATETIME\s*\(\s*\)"), "CURRENT_TIMESTAMP"),
    (re.compile(r"\bSYSDATETIME\s*\(\s*\)"), "CURRENT_TIMESTAMP"),
    (re.compile(r"\bGETDATE\s*\(\s*\)"), "CURRENT_TIMESTAMP"),
    (re.compile(r"\bGETUTCDATE\s*\(\s*\)"), "CURRENT_TIMESTAMP"),
    (re.compile(r"\bSCOPE_IDENTITY\s*\(\s*\)"), "last_insert_rowid()"),
    (re.compile(r"\bIDENT_CURRENT\s*\(\s*[^)]*\)"), "last_insert_rowid()"),
    (re.compile(r"\bISJSON\s*\("), "json_valid("),
    (re.compile(r"\bJSON_VALUE\s*\(", re.IGNORECASE), "json_extract("),
    (re.compile(r"\bISNULL\s*\(", re.IGNORECASE), "ifnull("),
    (re.compile(r"\bDATALENGTH\s*\(", re.IGNORECASE), "length("),
    # CAST(col AS DATE) → date(col)（SQLite 的 CAST AS DATE 无截断语义且 NULL 处理异常）
    (re.compile(r"\bCAST\s*\(\s*([\w.\[\]]+)\s+AS\s+DATE\s*\)", re.IGNORECASE), r"date(\1)"),
    (re.compile(r"\bCONVERT\s*\(\s*date\s*,\s*([\w.\[\]]+)\s*\)", re.IGNORECASE), r"date(\1)"),
    (re.compile(r"\bDATEADD\s*\(\s*SECOND\s*,\s*(-?\d+)\s*,\s*"
                r"(?:GETUTCDATE|SYSUTCDATETIME|GETDATE|CURRENT_TIMESTAMP)\s*\)",
                re.IGNORECASE),
     r"datetime('now', '\1 seconds')"),
    # CAST(x AS datetime2) → x（SQLite 直接绑字符串日期）
    (re.compile(r"\bCAST\s*\(\s*([^()]+?)\s+AS\s+datetime2\s*\)", re.IGNORECASE), r"\1"),
    # 通用 DATEADD(unit, ±n, X) → datetime(X, '±n units')
    (re.compile(r"\bDATEADD\s*\(\s*(day|hour|minute|second|month|year)\s*,\s*(-?\d+)\s*,\s*(.+?)\s*\)",
                re.IGNORECASE),
     lambda m: "datetime(%s, '%s %ss')" % (m.group(3).strip(), m.group(2),
                                           {"day": "day", "hour": "hour", "minute": "minute",
                                            "second": "second", "month": "month",
                                            "year": "year"}[m.group(1).lower()])),
    (re.compile(r"\bLEN\s*\("), "length("),
    (re.compile(r"\bCHARINDEX\s*\(\s*([^,()]+)\s*,\s*([^,()]+)\s*\)"), r"instr(\2, \1)"),
    (re.compile(r"\bNCHAR\s*\(\s*(\d+)\s*\)"), "char(\\1)"),
    (re.compile(r"\bCONVERT\s*\(\s*date\s*,\s*SYSUTCDATETIME\s*\(\s*\)\s*\)", re.IGNORECASE),
     "date('now')"),
]


def translate_sql(sql: str) -> str:
    out = sql
    for pat, rep in _TRANS:
        out = pat.sub(rep, out)
    # SET NOCOUNT ON; 等 pyodbc 批次前缀剥离（多语句模板经 sqlite 执行前清理）
    out = re.sub(r"(?i)\bSET\s+NOCOUNT\s+ON\s*;?\s*", "", out)
    # pyodbc 双语句取 id 模板：「INSERT …; SELECT CAST(last_insert_rowid() AS INT)」
    # →「INSERT … RETURNING rowid」（sqlite3 单语句限制；rowid 与 INTEGER PK 等值）
    m_last = re.search(r";\s*SELECT\s+(?:CAST\s*\(\s*)?last_insert_rowid\(\)\s*(?:AS\s+INT\s*\))?\s*;?\s*$",
                       out, re.IGNORECASE)
    if m_last:
        out = out[:m_last.start()].rstrip()
        if " RETURNING " not in out.upper():
            out += " RETURNING rowid"
    # 「SELECT TOP n …」→「SELECT … LIMIT n」（LIMIT 置语句尾；嵌套 TOP 少见不展开）
    m_top = re.search(r"\bSELECT\s+TOP\s*\(?\s*(\d+)\s*\)?\s+", out, re.IGNORECASE)
    if m_top:
        out = out[:m_top.start()] + "SELECT " + out[m_top.end():]
        out = out.rstrip().rstrip(";") + f" LIMIT {m_top.group(1)}"
    # 「INSERT … OUTPUT INSERTED.<col> VALUES …」→「INSERT … VALUES … RETURNING <col>」
    m_out = re.search(r"\bOUTPUT\s+INSERTED\.(\w+)\b", out, re.IGNORECASE)
    if m_out:
        out = re.sub(r"\bOUTPUT\s+INSERTED\.\w+\s+", "", out, count=1, flags=re.IGNORECASE)
        out = out.rstrip().rstrip(";") + " RETURNING " + m_out.group(1)
    # N'…' → '…'（N 紧贴引号才剥，避免误伤标识符）
    out = re.sub(r"(?<![\w])N(?=')", "", out)
    # dbo. 前缀剥离（字符串字面量内不剥——视图名/连接串等数据保留）
    from app.core.db_bridge2 import _strip_dbo, _rewrite_update_from, _rewrite_delete_from
    out = _strip_dbo(out)
    # UPDATE…FROM / DELETE…FROM 三形态改写（与脚本桥同一实现，含幂等护栏）
    out = _rewrite_update_from(out)
    out = _rewrite_delete_from(out)
    return out
