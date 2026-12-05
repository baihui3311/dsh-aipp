"""warehouse 落库层（2026-12-05 API 连接与数据落库）。

职责：
- warehouse 库 engine（独立于应用库：不带 dbtranslate 钩子，动态 SQL 原样执行）；
- 标识符白名单（表名小写严格、列名保留 ERP 大小写风格）与双引号包裹；
- JSON 行集 → 列定义推断（整批采样、类型合并序 INTEGER→REAL→TEXT、datetime/json/mixed 标注）；
- 目标表 DDL 对齐（不存在建表；源新增列 ALTER ADD COLUMN；源缺列保留旧列读为 NULL）；
- 四种写入模式落库（replace / append / upsert / incremental=upsert 语义）；
- 表清单统计与分页浏览（数据浏览器用）。

红线：
- 动态表绝不走 ORM 建表（本仓 mssql 方言列类型在 SQLite 编译抛 CompileError）；
- 表名/列名无法参数化 → 一律先白名单校验再双引号拼接，违规即拒（不静默改名）；
- 保留列 _m10_synced_at / _m10_run_id / _m10_hash 由本层写入，作业不可占用。
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine

from app.core.config import settings

TABLE_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
COL_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?$")
META_COLS: Tuple[Tuple[str, str], ...] = (
    ("_m10_synced_at", "TEXT"),
    ("_m10_run_id", "INTEGER"),
    ("_m10_hash", "TEXT"),
)
INSERT_BATCH = 500

_engine: Optional[Engine] = None
_engine_lock = threading.Lock()


def warehouse() -> Engine:
    """warehouse 库 engine（进程内单例；WAL + busy_timeout 与应用库同口径）。"""
    global _engine
    if _engine is not None:
        return _engine
    with _engine_lock:
        if _engine is None:
            settings.warehouse_db_file.parent.mkdir(parents=True, exist_ok=True)
            eng = create_engine(
                settings.warehouse_url,
                connect_args={"check_same_thread": False, "timeout": 15},
            )

            @event.listens_for(eng, "connect")
            def _on_connect(dbapi_conn, _record) -> None:  # noqa: ANN001, ANN202
                cur = dbapi_conn.cursor()
                cur.execute("PRAGMA journal_mode=WAL")
                cur.execute("PRAGMA synchronous=NORMAL")
                cur.execute("PRAGMA busy_timeout=5000")
                cur.close()

            _engine = eng
    return _engine


def reset_engine() -> None:
    """测试/换库时释放单例。"""
    global _engine
    with _engine_lock:
        if _engine is not None:
            _engine.dispose()
        _engine = None


def check_table(name: str) -> str:
    if not TABLE_RE.fullmatch(name or ""):
        raise ValueError(f"表名不合法：{name!r}（仅允许小写字母开头的字母数字下划线，2~64 位）")
    if name.startswith("_m10_"):
        raise ValueError(f"表名不得以保留前缀 _m10_ 开头：{name!r}")
    return name


def check_column(name: str) -> str:
    if not COL_RE.fullmatch(name or ""):
        raise ValueError(f"列名不合法：{name!r}（仅允许字母或下划线开头，长度 ≤64，无空格与引号）")
    if name.lower() in {"index", "order", "group", "table", "select", "from", "where"}:
        raise ValueError(f"列名 {name!r} 为 SQL 关键字，请在列映射中改名")
    return name


def q(ident: str) -> str:
    """标识符双引号包裹（调用前必须已过 check_*）。"""
    return '"' + ident.replace('"', '""') + '"'


# ---------------------------------------------------------------------------
# 类型推断
# ---------------------------------------------------------------------------


def _obs(value: Any) -> str:
    """单值观测类型：int / real / bool / str / obj / arr / null / other。"""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "real"
    if isinstance(value, str):
        return "str"
    if isinstance(value, dict):
        return "obj"
    if isinstance(value, (list, tuple)):
        return "arr"
    return "other"


_MERGE = {"int": 0, "real": 1, "bool": 2, "str": 3, "other": 3, "obj": 4, "arr": 4}
_SQL_TYPE = {0: "INTEGER", 1: "REAL", 2: "INTEGER", 3: "TEXT", 4: "TEXT"}


def infer_columns(
    rows: List[Any],
    *,
    sample_limit: int = 50000,
    max_cell_chars: Optional[int] = None,
    flatten: bool = False,
) -> List[Dict[str, Any]]:
    """行集 → 列定义（整批扫描取键并集，首行优先；非字典项包 {"value": …}）。

    每列产出 {src, dst, type, kind, nonnull, total, sample, conflicts, drop}；
    kind ∈ int/real/bool/datetime/json/mixed/truncated_text/all_null。
    """
    cap = max_cell_chars if max_cell_chars is not None else settings.api_max_cell_chars
    norm: List[Dict[str, Any]] = []
    for item in rows[:sample_limit]:
        if isinstance(item, dict):
            row = dict(item)
            if flatten:
                for key in [k for k, v in row.items() if isinstance(v, dict)]:
                    for sub, val in row[key].items():
                        row[f"{key}_{sub}"] = val
                    row.pop(key, None)
            norm.append(row)
        else:
            norm.append({"value": item})

    order: List[str] = []
    seen = set()
    for row in norm[:50]:
        for key in row.keys():
            if key not in seen:
                seen.add(key)
                order.append(key)
    for row in norm:
        for key in row.keys():
            if key not in seen:
                seen.add(key)
                order.append(key)

    cols: List[Dict[str, Any]] = []
    for key in order:
        ranks = set()
        nonnull = 0
        iso_hits = 0
        str_len_max = 0
        sample: Any = None
        for row in norm:
            val = row.get(key)
            kind = _obs(val)
            ranks.add(_MERGE[kind] if kind != "null" else -1)
            if val is None:
                continue
            nonnull += 1
            if sample is None:
                sample = val
            if kind == "str":
                str_len_max = max(str_len_max, len(val))
                if ISO_RE.match(val.strip()):
                    iso_hits += 1
        total = len(norm)
        observed = {r for r in ranks if r >= 0}
        top = max(observed) if observed else -1
        if top < 0:
            sql_type, col_kind = "TEXT", "all_null"
        elif top == 4:
            sql_type, col_kind = "TEXT", "json"
        elif top == 0:
            sql_type, col_kind = "INTEGER", "int"
        elif top == 1:
            sql_type, col_kind = "REAL", "real"
        elif top == 2:
            sql_type, col_kind = "INTEGER", "bool"
        else:
            sql_type = "TEXT"
            col_kind = "datetime" if nonnull and iso_hits >= nonnull else "str"
        # 整数与小数并存属正常收敛（→REAL），不计冲突；只有被迫拓宽到 TEXT/JSON 才算
        conflicts = 0 if (top < 0 or top <= 2 or observed <= {0, 1}) else len(observed - {top})
        if col_kind == "str" and str_len_max > cap:
            col_kind = "truncated_text"
        cols.append({
            "src": key,
            "dst": key,
            "type": sql_type,
            "kind": col_kind,
            "nonnull": nonnull,
            "total": total,
            "sample": _preview(sample, cap),
            "conflicts": conflicts,
            "drop": False,
        })
    return cols


def _preview(val: Any, cap: int) -> Any:
    if isinstance(val, (dict, list)):
        text = json.dumps(val, ensure_ascii=False)
    else:
        text = str(val)
    return text[: min(cap, 120)]


def normalize_mapping(cols: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """校验并规整用户提交的列映射（列名合法化 + 重名消解 + 至少保留一列）。"""
    out: List[Dict[str, Any]] = []
    used = set()
    for c in cols:
        if c.get("drop"):
            continue
        dst = str(c.get("dst") or c.get("src") or "")
        try:
            check_column(dst)
        except ValueError:
            dst = re.sub(r"[^A-Za-z0-9_]", "_", dst)[:64]
            dst = dst if COL_RE.fullmatch(dst) else f"c_{len(used)}"
        while dst.lower() in used:
            dst = f"{dst}_1"[:64]
        used.add(dst.lower())
        out.append({
            "src": str(c.get("src")),
            "dst": dst,
            "type": str(c.get("type") or "TEXT").upper(),
            "kind": str(c.get("kind") or "str"),
            "drop": False,
        })
    if not out:
        raise ValueError("列映射为空：至少保留一列")
    return out


# ---------------------------------------------------------------------------
# DDL 对齐
# ---------------------------------------------------------------------------


def existing_columns(conn, table: str) -> List[str]:
    rows = conn.exec_driver_sql(f"PRAGMA table_info({q(check_table(table))})").fetchall()
    return [str(r[1]) for r in rows]


def table_exists(conn, table: str) -> bool:
    hit = conn.exec_driver_sql(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? LIMIT 1", (table,)
    ).fetchone()
    return hit is not None


def plan_ddl(table: str, cols: List[Dict[str, Any]], have: List[str]) -> Dict[str, Any]:
    """目标列 vs 现存列 → 建表语句 / 需新增列 / 源已不提供的旧列 / 漂移说明。"""
    names = [c["dst"] for c in cols]
    meta = [m for m, _ in META_COLS]
    if not have:
        body = ", ".join(f"{q(n)} {c['type']}" for n, c in zip(names, cols))
        meta_body = ", ".join(f"{q(n)} {t}" for n, t in META_COLS)
        create = f"CREATE TABLE IF NOT EXISTS {q(table)} ({body}, {meta_body})"
        return {"create": create, "add": [], "orphan": [], "drift": ""}
    want = [n for n in names if n not in have]
    add_types = {c["dst"]: c["type"] for c in cols}
    add = [f'ALTER TABLE {q(table)} ADD COLUMN {q(n)} {add_types[n]}' for n in want]
    orphan = [h for h in have if h not in names and h not in meta]
    parts = []
    if want:
        parts.append(f"新增 {len(want)} 列：{', '.join(want[:8])}{'…' if len(want) > 8 else ''}")
    if orphan:
        parts.append(f"源已不提供 {len(orphan)} 列（保留为 NULL）：{', '.join(orphan[:8])}")
    return {"create": None, "add": add, "orphan": orphan, "drift": "；".join(parts)}


def align_table(conn, table: str, cols: List[Dict[str, Any]]) -> Dict[str, Any]:
    """建表 + 加列（同一事务内由调用方提交）。"""
    plan = plan_ddl(table, cols, existing_columns(conn, table))
    if plan["create"]:
        conn.exec_driver_sql(plan["create"])
    for stmt in plan["add"]:
        conn.exec_driver_sql(stmt)
    return plan


def ensure_pk_index(conn, table: str, pk: Optional[List[str]]) -> None:
    """upsert / incremental 依赖冲突目标上的唯一索引，缺失即建（SQLite ON CONFLICT 硬要求）。"""
    if not pk:
        return
    cols = {c.lower() for c in existing_columns(conn, table)}
    target = [p for p in pk if p.lower() in cols]
    if len(target) != len(pk):
        raise ValueError(f"主键列在目标表中不存在：{', '.join(set(pk) - set(target))}")
    conn.exec_driver_sql(
        f'CREATE UNIQUE INDEX IF NOT EXISTS {q("ux_" + table + "_pk")} ON {q(table)} '
        f"({', '.join(q(p) for p in target)})"
    )


# ---------------------------------------------------------------------------
# 写入
# ---------------------------------------------------------------------------


def coerce(val: Any, col: Dict[str, Any], cap: int) -> Any:
    """单元格规整：bool→0/1，对象/数组→JSON 串，超长文本截断，日期对象→ISO。"""
    if val is None:
        return None
    if isinstance(val, bool):
        return 1 if val else 0
    if isinstance(val, (int, float)):
        return val
    if isinstance(val, datetime):
        return val.isoformat()
    if isinstance(val, (dict, list, tuple)):
        return json.dumps(val, ensure_ascii=False)
    text = val if isinstance(val, str) else str(val)
    return text[:cap] if len(text) > cap else text


def _row_hash(row: Dict[str, Any]) -> str:
    return hashlib.md5(
        json.dumps(row, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    ).hexdigest()[:16]


def write_rows(
    conn,
    table: str,
    cols: List[Dict[str, Any]],
    rows: List[Any],
    *,
    mode: str,
    pk: Optional[List[str]] = None,
    synced_at: str,
    run_id: int,
) -> int:
    """按写入模式落库（调用方负责事务提交；批量 500 行一条 executemany）。"""
    cap = settings.api_max_cell_chars
    names = [c["dst"] for c in cols]
    all_cols = names + [m for m, _ in META_COLS]
    placeholders = ", ".join("?" for _ in all_cols)
    insert = f"INSERT INTO {q(table)} ({', '.join(q(n) for n in all_cols)}) VALUES ({placeholders})"
    if mode in ("upsert", "incremental"):
        if not pk:
            raise ValueError("upsert / incremental 模式必须指定主键列")
        missing = [p for p in pk if p.lower() not in {n.lower() for n in names}]
        if missing:
            raise ValueError(f"主键列不在列映射中：{', '.join(missing)}")
        # 冲突更新必须带上三个保留列：否则老行的 _m10_synced_at/_m10_run_id 停在首次写入，
        # 表级「最近同步」（MAX(_m10_synced_at)）与行级溯源都会失真（2026-12-05 实测复现）
        upd = [n for n in all_cols if n.lower() not in {p.lower() for p in pk}]
        set_clause = ", ".join(f"{q(n)}=excluded.{q(n)}" for n in upd)
        action = f"UPDATE SET {set_clause}" if set_clause else "NOTHING"
        insert += f" ON CONFLICT({', '.join(q(p) for p in pk)}) DO {action}"

    params: List[tuple] = []
    for raw in rows:
        row = raw if isinstance(raw, dict) else {"value": raw}
        vals = [coerce(row.get(c["src"]), c, cap) for c in cols]
        vals.extend([synced_at, run_id, _row_hash(row)])
        params.append(tuple(vals))

    if mode == "replace":
        conn.exec_driver_sql(f"DELETE FROM {q(table)}")
    # exec_driver_sql 走原生 qmark 参数（不经 SQLAlchemy 编译，避开应用库的 SQL 转译钩子）
    for i in range(0, len(params), INSERT_BATCH):
        conn.exec_driver_sql(insert, params[i:i + INSERT_BATCH])
    return len(params)


# ---------------------------------------------------------------------------
# 浏览与统计
# ---------------------------------------------------------------------------


def list_tables() -> Dict[str, Any]:
    """warehouse 概览：表清单（列数/行数/数据字节/最近同步）+ 库文件占用。"""
    eng = warehouse()
    out: List[Dict[str, Any]] = []
    with eng.connect() as conn:
        names = [
            str(r[0]) for r in conn.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        page_size = int(conn.exec_driver_sql("PRAGMA page_size").fetchone()[0])
        db_pages = int(conn.exec_driver_sql("PRAGMA page_count").fetchone()[0])
        total_bytes = page_size * db_pages
        for name in names:
            cols = existing_columns(conn, name)
            rows = int(conn.exec_driver_sql(f"SELECT COUNT(*) FROM {q(name)}").fetchone()[0])
            size_expr = " + ".join(
                f"COALESCE(SUM(LENGTH(CAST({q(c)} AS TEXT))),0)" for c in cols
            ) or "0"
            data_bytes = int(conn.exec_driver_sql(f"SELECT {size_expr} FROM {q(name)}").fetchone()[0] or 0)
            last = None
            if "_m10_synced_at" in cols:
                last = conn.exec_driver_sql(
                    f"SELECT MAX({q('_m10_synced_at')}) FROM {q(name)}"
                ).fetchone()[0]
            out.append({
                "table": name,
                "columns": len([c for c in cols if not c.startswith("_m10_")]),
                "rows": rows,
                "data_bytes": data_bytes,
                "last_synced_at": last,
            })
    return {"items": out, "db_bytes": total_bytes, "db_path": str(settings.warehouse_db_file)}  # type: ignore[return-value]


def table_detail(table: str, *, limit: int = 2000) -> Dict[str, Any]:
    """单表列定义与样本（列映射编辑器用）。"""
    eng = warehouse()
    with eng.connect() as conn:
        if not table_exists(conn, table):
            raise KeyError(table)
        info = conn.exec_driver_sql(f"PRAGMA table_info({q(check_table(table))})").fetchall()
        cols = [{"name": str(r[1]), "type": str(r[2] or "TEXT"), "pk": int(r[5] or 0)} for r in info]
        sel = ", ".join(q(c["name"]) for c in cols)
        rows = conn.exec_driver_sql(
            f"SELECT {sel} FROM {q(table)} ORDER BY rowid DESC LIMIT ?", (min(limit, 200),)
        ).fetchall()
        total = int(conn.exec_driver_sql(f"SELECT COUNT(*) FROM {q(table)}").fetchone()[0])
    return {"table": table, "columns": cols, "rows": [_jsonable(r) for r in rows], "total": total}


def browse(table: str, *, page: int = 1, size: int = 50, keyword: str = "") -> Dict[str, Any]:
    """数据浏览器分页（只读，keyword 走参数化 LIKE 命中任一文本列）。"""
    eng = warehouse()
    page = max(1, int(page))
    size = max(1, min(int(size), 200))
    with eng.connect() as conn:
        if not table_exists(conn, table):
            raise KeyError(table)
        cols = [c for c in existing_columns(conn, table)]
        sel = ", ".join(q(c) for c in cols)
        where, params = "", []
        kw = (keyword or "").strip()
        if kw:
            text_cols = [c for c in cols if not c.startswith("_m10_")]
            if text_cols:
                where = "WHERE " + " OR ".join(f"CAST({q(c)} AS TEXT) LIKE ?" for c in text_cols)
                params = [f"%{kw}%"] * len(text_cols)
        total = int(conn.exec_driver_sql(f"SELECT COUNT(*) FROM {q(table)} {where}", tuple(params)).fetchone()[0])
        rows = conn.exec_driver_sql(
            f"SELECT {sel} FROM {q(table)} {where} ORDER BY rowid LIMIT ? OFFSET ?",
            tuple(params) + (size, (page - 1) * size),
        ).fetchall()
    return {"table": table, "columns": cols, "rows": [_jsonable(r) for r in rows],
            "total": total, "page": page, "size": size}


def drop_table(table: str) -> None:
    eng = warehouse()
    with eng.connect() as conn:
        if table_exists(conn, table):
            conn.exec_driver_sql(f"DROP TABLE {q(check_table(table))}")
        conn.commit()


def _jsonable(row: tuple) -> List[Any]:
    out = []
    for v in row:
        if isinstance(v, (bytes, bytearray)):
            out.append(v.decode("utf-8", "replace"))
        elif isinstance(v, datetime):
            out.append(v.isoformat())
        else:
            out.append(v)
    return out


jsonable = _jsonable  # 对外别名（服务层跨模块调用用）
