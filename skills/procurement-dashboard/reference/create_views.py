# -*- coding: utf-8 -*-
"""采购进度监控大屏 - ERP 口径视图部署脚本（部署动作留档，新环境可重跑）。

用法：
  set KINGDEE_HOST=192.168.0.28 & set KINGDEE_DB=AIS20230313212634 &
  set KINGDEE_USER=sa & set KINGDEE_PWD=... &
  python create_views.py            # 建视图 + 自验 4 视图行数

SQL 全文在 reference/sql_views.sql（本脚本逐段执行同文件）。
"""
import os
import sys

import pyodbc


def main() -> int:
    conn_str = (
        "DRIVER={ODBC Driver 17 for SQL Server};"
        "SERVER=%s,1433;DATABASE=%s;UID=%s;PWD=%s;"
        "Encrypt=no;TrustServerCertificate=yes" % (
            os.environ["KINGDEE_HOST"], os.environ["KINGDEE_DB"],
            os.environ["KINGDEE_USER"], os.environ["KINGDEE_PWD"])
    )
    sql_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sql_views.sql")
    batches = []
    with open(sql_file, encoding="utf-8") as fh:
        for raw in fh.read().split("\nGO"):
            text = raw.strip().rstrip(";").strip()
            if text:
                batches.append(text)

    conn = pyodbc.connect(conn_str, timeout=30)
    cur = conn.cursor()
    for batch in batches:
        cur.execute(batch)
        while cur.nextset():
            pass
    conn.commit()
    print("views created: %d batches" % len(batches))

    for view in ("v_agent_proc_dash_kpi", "v_agent_proc_dash_open",
                 "v_agent_proc_dash_instock", "v_agent_proc_dash_monthly"):
        cur.execute("SELECT COUNT(*) FROM dbo." + view)
        print("%s rows=%s" % (view, cur.fetchone()[0]))
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
