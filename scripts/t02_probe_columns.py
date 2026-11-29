#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""T02 临时探查：AIS 五视图列元数据（columns_json 快照定稿依据）。

经 .env ERP_*（m10agent_ro 只读账号）连 AIS20260424143620，
查询 INFORMATION_SCHEMA.COLUMNS，输出五视图列名/类型/可空/序号。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pyodbc

REPO_ROOT = Path(__file__).resolve().parent.parent


def load_repo_env(env_path: Path) -> dict:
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
    env = load_repo_env(REPO_ROOT / ".env")
    database = os.environ.get("ERP_K3_DATABASE", "AIS20260424143620")
    conn_str = (
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={env.get('ERP_SERVER', 'localhost,1433')};"
        f"DATABASE={database};"
        f"UID={env.get('ERP_USER', '')};"
        f"PWD={env.get('ERP_PASSWORD', '')};"
        "Encrypt=no;TrustServerCertificate=yes;"
    )
    conn = pyodbc.connect(conn_str, autocommit=True, timeout=15)
    cursor = conn.cursor()
    views = [
        "v_agent_po_progress", "v_agent_po_receive", "v_agent_po_instock",
        "v_agent_po_payable", "v_agent_po_paybill",
    ]
    result: dict = {}
    for view in views:
        cursor.execute(
            "SELECT COLUMN_NAME, DATA_TYPE, IS_NULLABLE, ORDINAL_POSITION "
            "FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = N'dbo' AND TABLE_NAME = ? "
            "ORDER BY ORDINAL_POSITION",
            view,
        )
        cols = [
            {
                "name": row[0],
                "data_type": row[1],
                "is_nullable": row[2] == "YES",
                "ordinal": int(row[3]),
            }
            for row in cursor.fetchall()
        ]
        result[view] = cols
        print(f"== {view}（{len(cols)} 列）==")
        for col in cols:
            print(f"  {col['ordinal']:>2} {col['name']}  {col['data_type']}  nullable={col['is_nullable']}")
    out = REPO_ROOT / "logs" / "t02_view_columns.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已写入 {out}")
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
