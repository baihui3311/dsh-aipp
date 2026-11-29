# -*- coding: utf-8 -*-
"""
M10 Agent 迭代 10 T01 spike 留档脚本（铁闸）
依据：《任务分解-迭代10.md》§5 / §5.13 / §8.2 / §9-T01 / 附录 B-1
七项验证：
  ① 009 DDL 两跑幂等（sqlcmd -f 65001，run1/run2 日志，错误模式扫描）
  ② RTM 语法自查：禁词 grep 0 命中 + compatibility_level 复核 + 实跑实证
  ③ 增量加列验证：4 处 COL_LENGTH 非空 + 既有行 NULL + 四表既有 SELECT 回归（TOP 1）
  ④ sys_user.dept_id 脏值复验（非 NULL 计数=0，D10-13）
  ⑤ FK 接线后 sys_user 冒烟：dept_id=NULL 写入正常 + 指向不存在部门被拒（547）
  ⑥ 008 五视图列名实测（INFORMATION_SCHEMA.COLUMNS）→ 范围列登记候选回填表（附录 B-1 定案依据）
  ⑦ 递归 CTE 子树展开冒烟（sys_dept 演示树临时行验证 §8.2 写法，验证后清理）
证据全部落 logs/spike_iter10_t01_*.log
"""
import os
import re
import subprocess
import sys
import datetime

import pyodbc

from drill_env import admin_creds, admin_server

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DDL_PATH = os.path.join(ROOT, "scripts", "ddl", "009_iter10_ddl.sql")
LOG_DIR = os.path.join(ROOT, "logs")
SERVER = admin_server()
UID, PWD = admin_creds()
DB_PLATFORM = "M10AIAgent"
DB_K3 = "AIS20260424143620"      # erp-k3 账套库（008 五视图所在）
DB_ERP_MAIN = "M10CloudBH"       # erp-main（v_agent_receive_tracking 所在）

BANNED = ["STRING_AGG", "TRIM(", "FOR JSON", "JSON_TABLE", "OPENJSON",
          "DROP IF EXISTS", "CREATE OR ALTER", "GRAPH", "NODE", "EDGE"]

NEW_TABLES_12 = ["sys_dept", "skill", "agent_skill_binding", "write_command",
                 "demo_write_target", "sys_config", "mcp_server", "api_key",
                 "plugin", "expert", "expert_skill", "user_data_scope",
                 "model_channel"]  # 12 新表 + 1 关联表 expert_skill 共 13 名

ADD_COLS = [("datasource_view", "scope_column_json"),
            ("agent", "channel_code"),
            ("llm_call_log", "channel_code"),
            ("chat_session", "expert_id")]

VIEWS_K3 = ["v_agent_po_progress", "v_agent_po_receive", "v_agent_po_instock",
            "v_agent_po_payable", "v_agent_po_paybill"]
VIEWS_ERP_MAIN = ["v_agent_receive_tracking"]

results = []


def log_line(msg):
    print(msg, flush=True)


def record(item, ok, detail):
    results.append((item, ok, detail))
    log_line("[%s] %s — %s" % ("PASS" if ok else "FAIL", item, detail))


def conn(db):
    c = pyodbc.connect(
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=%s;DATABASE=%s;"
        "UID=%s;PWD=%s;Encrypt=no;TrustServerCertificate=yes" % (SERVER, db, UID, PWD))
    return c


def run_ddl(tag):
    """执行一次 009 DDL，返回 (returncode, error_lines, log_path)"""
    log_path = os.path.join(LOG_DIR, "spike_iter10_t01_ddl_%s.log" % tag)
    with open(log_path, "wb") as f:
        p = subprocess.run(
            ["sqlcmd", "-S", SERVER, "-U", UID, "-P", PWD, "-d", DB_PLATFORM,
             "-f", "65001", "-i", DDL_PATH],
            stdout=f, stderr=subprocess.STDOUT)
    with open(log_path, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()
    errs = re.findall(r"^消息 \d+，级别 1[1-9].*$", text, flags=re.M)
    return p.returncode, errs, log_path


def main():
    os.makedirs(LOG_DIR, exist_ok=True)
    log_line("==== 迭代 10 T01 spike 七项验证 %s ====" % datetime.datetime.now().isoformat())

    # ① 009 DDL 两跑幂等
    rc1, errs1, lp1 = run_ddl("run1")
    rc2, errs2, lp2 = run_ddl("run2")
    ok = (rc1 == 0 and rc2 == 0 and not errs1 and not errs2)
    record("① 009 DDL 两跑幂等", ok,
           "run1 rc=%d err=%d (%s)；run2 rc=%d err=%d (%s)%s"
           % (rc1, len(errs1), lp1, rc2, len(errs2), lp2,
              ("；首错：" + errs1[0]) if errs1 else ""))

    c = conn(DB_PLATFORM)
    cur = c.cursor()
    tables = {r[0] for r in cur.execute("SELECT name FROM sys.tables")}
    missing = [t for t in NEW_TABLES_12 if t not in tables]
    record("①-补 表数与 12 新表核对", len(tables) == 40 and not missing,
           "当前表数=%d（基线 27→40）；缺失=%s" % (len(tables), missing or "无"))

    # ② RTM 语法自查
    with open(DDL_PATH, "r", encoding="utf-8") as f:
        ddl_text = f.read()
    hits = [w for w in BANNED if w in ddl_text.upper()]
    compat = cur.execute(
        "SELECT compatibility_level FROM sys.databases WHERE name=?", DB_PLATFORM).fetchone()[0]
    record("② RTM 自查", not hits and compat == 130 and rc2 == 0,
           "禁词命中=%s；compatibility_level=%d（2016 RTM=130）；实跑 rc2=%d"
           % (hits or "无", compat, rc2))

    # ③ 增量加列验证
    detail3 = []
    ok3 = True
    for tbl, col in ADD_COLS:
        cl = cur.execute("SELECT COL_LENGTH(?, ?)", "dbo." + tbl, col).fetchone()[0]
        nonnull = cur.execute(
            "SELECT COUNT(*) FROM dbo.%s WHERE %s IS NOT NULL" % (tbl, col)).fetchone()[0]
        try:
            row = cur.execute("SELECT TOP 1 * FROM dbo.%s" % tbl).fetchone()
            reg = "OK cols=%d" % (len(row.cursor_description) if row else -1)
        except Exception as e:  # noqa
            reg = "FAIL %s" % e
            ok3 = False
        if cl is None or nonnull != 0 or reg.startswith("FAIL"):
            ok3 = False
        detail3.append("%s.%s COL_LENGTH=%s 非NULL行=%d 回归=%s"
                       % (tbl, col, cl, nonnull, reg))
    record("③ 增量加列验证（4 处）", ok3, "；".join(detail3))

    # ④ dept_id 脏值复验
    dirty = cur.execute("SELECT COUNT(*) FROM dbo.sys_user WHERE dept_id IS NOT NULL").fetchone()[0]
    record("④ dept_id 脏值复验（D10-13）", dirty == 0, "非 NULL 计数=%d（须=0 方可 WITH CHECK）" % dirty)

    # ⑤ FK 冒烟（显式事务+回滚，零残留）
    ok5a = ok5b = False
    d5 = ""
    try:
        cur.execute("BEGIN TRAN")
        cur.execute("INSERT INTO dbo.sys_user (username, name, pwd_hash, dept_id) "
                    "VALUES (N'spike-t01-fknull', N'spike', N'x', NULL)")
        ok5a = True
        try:
            cur.execute("SAVE TRANSACTION sp5")
            cur.execute("INSERT INTO dbo.sys_user (username, name, pwd_hash, dept_id) "
                        "VALUES (N'spike-t01-fkbad', N'spike', N'x', 999999)")
            d5 = "坏值未被拒（严重）"
        except pyodbc.Error as e:
            ok5b = "547" in str(e) or "外键" in str(e) or "FOREIGN KEY" in str(e).upper()
            d5 = "坏值被拒 err=%s" % str(e).split("]")[-1][:80]
        cur.execute("ROLLBACK")
    except pyodbc.Error as e:  # noqa
        d5 = "NULL 写入失败：" + str(e)[:120]
        try:
            cur.execute("IF @@TRANCOUNT>0 ROLLBACK")
        except Exception:
            pass
    record("⑤ FK 冒烟（NULL 可写/坏值被拒）", ok5a and ok5b,
           "NULL 写入=%s；%s" % ("OK" if ok5a else "FAIL", d5))

    # ⑥ 008 五视图列名实测 → 回填表
    lines6 = []
    lines6.append("视图,所在库,列数,含[仓库],部门类列,范围列登记建议")
    backfill = {}
    for db, views in ((DB_K3, VIEWS_K3), (DB_ERP_MAIN, VIEWS_ERP_MAIN)):
        cc = conn(db).cursor()
        for v in views:
            cols = [r[0] for r in cc.execute(
                "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                "WHERE TABLE_NAME=? ORDER BY ORDINAL_POSITION", v)]
            has_stock = "仓库" in cols
            dept_like = [x for x in cols if ("部门" in x or "采购员" in x or "职员" in x)]
            if v == "v_agent_receive_tracking":
                sug = "不登记（D10-15 回归断言）"
            elif has_stock:
                sug = '登记 {"stock":"仓库"}'
            elif dept_like:
                sug = '降级候选：登记 dept={"dept":"%s"}' % dept_like[0]
            else:
                sug = "无范围列候选，不登记"
            backfill[v] = (db, cols, has_stock, dept_like, sug)
            lines6.append("%s,%s,%d,%s,%s,%s" % (
                v, db, len(cols), "是" if has_stock else "否",
                "|".join(dept_like) if dept_like else "无", sug))
            lines6.append("  列清单: %s" % " / ".join(cols))
    bp = os.path.join(LOG_DIR, "spike_iter10_t01_view_columns_backfill.log")
    with open(bp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines6))
    stock_views = [v for v in VIEWS_K3 if backfill[v][2]]
    record("⑥ 五视图列名实测（回填表 %s）" % bp, True,
           "含[仓库]列视图=%s；v_agent_po_progress 含[仓库]=%s"
           % (stock_views or "无", "是" if backfill["v_agent_po_progress"][2] else "否"))

    # ⑦ 递归 CTE 子树展开冒烟（临时行 + 清理）
    ok7 = False
    d7 = ""
    try:
        cur.execute("INSERT INTO dbo.sys_dept (code, name, parent_id) VALUES (N'spike-t01-root', N'spike根', NULL)")
        root_id = cur.execute("SELECT id FROM dbo.sys_dept WHERE code=N'spike-t01-root'").fetchone()[0]
        cur.execute("INSERT INTO dbo.sys_dept (code, name, parent_id) VALUES (N'spike-t01-c1', N'spike子1', ?)", root_id)
        c1_id = cur.execute("SELECT id FROM dbo.sys_dept WHERE code=N'spike-t01-c1'").fetchone()[0]
        cur.execute("INSERT INTO dbo.sys_dept (code, name, parent_id) VALUES (N'spike-t01-g1', N'spike孙1', ?)", c1_id)
        rows = cur.execute(
            "WITH sub AS ("
            "  SELECT id FROM dbo.sys_dept WHERE id IN (?)"
            "  UNION ALL"
            "  SELECT d.id FROM dbo.sys_dept d JOIN sub s ON d.parent_id = s.id"
            ") SELECT id FROM sub", root_id).fetchall()
        ok7 = len(rows) == 3
        d7 = "子树展开行数=%d（期望 3=根+子+孙）" % len(rows)
        cur.execute("DELETE FROM dbo.sys_dept WHERE code LIKE N'spike-t01-%'")
        c.commit()
        left = cur.execute("SELECT COUNT(*) FROM dbo.sys_dept WHERE code LIKE N'spike-t01-%'").fetchone()[0]
        d7 += "；清理后残留=%d" % left
        ok7 = ok7 and left == 0
    except pyodbc.Error as e:  # noqa
        d7 = "异常：" + str(e)[:150]
        try:
            cur.execute("DELETE FROM dbo.sys_dept WHERE code LIKE N'spike-t01-%'")
            c.commit()
        except Exception:
            pass
    record("⑦ 递归 CTE 子树展开冒烟", ok7, d7)

    c.close()

    log_line("==== 汇总 ====")
    fails = [r for r in results if not r[1]]
    for item, ok, detail in results:
        log_line("%s %s" % ("PASS" if ok else "FAIL", item))
    log_line("总评：%s（FAIL=%d）" % ("铁闸通过" if not fails else "铁闸命中——停止后续", len(fails)))

    sp = os.path.join(LOG_DIR, "spike_iter10_t01_summary.log")
    with open(sp, "w", encoding="utf-8") as f:
        f.write("迭代 10 T01 spike 汇总 %s\n" % datetime.datetime.now().isoformat())
        for item, ok, detail in results:
            f.write("%s %s — %s\n" % ("PASS" if ok else "FAIL", item, detail))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
