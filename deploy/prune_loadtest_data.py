"""压测残留盘点 + 物理清理（仅清压测产生数据，不碰种子与业务数据）。

用法（cwd=backend，仓库根需临时 .env）：
  python ../deploy/prune_loadtest_data.py            # 只盘点，不删除
  python ../deploy/prune_loadtest_data.py --apply     # 删除压测残留行
  python ../deploy/prune_loadtest_data.py --apply --prune-demo 300  # demo 会话按时间序保留 300 条

判定口径（与压测脚本写入面严格对应，其它行不动）：
  chat_session    user=lt-u* 全部 + user=demo 且 title LIKE N'压测探针%'
  chat_message    上述会话的子查询
  chat_memory     user=lt-u* 全部（demo 记忆属产品功能数据，不清）
  audit_log       user_id=lt-u* 或 detail_json LIKE N'%压测探针%'
  sys_user        lt-u* 只停用不硬删（多处外键引用，见下）
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))

from sqlalchemy import text  # noqa: E402

from app.core.database import SessionLocal  # noqa: E402

COUNTS = {
    "lt 压测账号": "SELECT COUNT(*) FROM dbo.sys_user WHERE username LIKE 'lt-u%'",
    "lt 会话": "SELECT COUNT(*) FROM dbo.chat_session WHERE user_id IN "
              "(SELECT id FROM dbo.sys_user WHERE username LIKE 'lt-u%')",
    "lt 消息": "SELECT COUNT(*) FROM dbo.chat_message WHERE session_id IN "
               "(SELECT id FROM dbo.chat_session WHERE user_id IN "
               "(SELECT id FROM dbo.sys_user WHERE username LIKE 'lt-u%'))",
    "lt 记忆": "SELECT COUNT(*) FROM dbo.chat_memory WHERE user_id IN "
               "(SELECT id FROM dbo.sys_user WHERE username LIKE 'lt-u%')",
    "lt 审计": "SELECT COUNT(*) FROM dbo.audit_log WHERE user_id IN "
               "(SELECT id FROM dbo.sys_user WHERE username LIKE 'lt-u%')",
    "探针审计行": "SELECT COUNT(*) FROM dbo.audit_log WHERE detail_json LIKE N'%压测探针%'",
    "demo 会话总数": "SELECT COUNT(*) FROM dbo.chat_session WHERE user_id = 2",
    "demo 压测探针会话": "SELECT COUNT(*) FROM dbo.chat_session WHERE user_id = 2 AND title LIKE N'压测探针%'",
    "近 24h 审计 IP 种类": "SELECT COUNT(DISTINCT ip) FROM dbo.audit_log "
                          "WHERE created_at > DATEADD(HOUR, -24, SYSUTCDATETIME())",
    "近 24h 带端口审计 IP": "SELECT COUNT(DISTINCT ip) FROM dbo.audit_log "
                           "WHERE ip LIKE '%[:]%' AND created_at > DATEADD(HOUR, -24, SYSUTCDATETIME())",
}

LT_IDS = "SELECT id FROM dbo.sys_user WHERE username LIKE 'lt-u%'"
VICTIM_SESSIONS = (
    f"SELECT id FROM dbo.chat_session WHERE user_id IN ({LT_IDS}) "
    "UNION SELECT id FROM dbo.chat_session WHERE user_id = 2 AND title LIKE N'压测探针%'"
)
# chat_session 的子表外键不写死：从 sys.foreign_keys 现取，漏哪张就清不到哪张
CHILD_FK_SQL = (
    "SELECT OBJECT_NAME(fk.parent_object_id) AS tbl, COL_NAME(fkc.parent_object_id, fkc.parent_column_id) AS col "
    "FROM sys.foreign_keys fk "
    "JOIN sys.foreign_key_columns fkc ON fkc.constraint_object_id = fk.object_id "
    "WHERE fk.referenced_object_id = OBJECT_ID(N'dbo.chat_session')"
)


def purge(db):
    """先清 chat_session 的全部子表行，再清会话/记忆/审计（顺序不可换，外键无 CASCADE）。"""
    children = db.execute(text(CHILD_FK_SQL)).fetchall()
    for tbl, col in children:
        if tbl == "chat_session":  # 自引用（如父会话）留给下面的会话删除处理
            continue
        n = db.execute(
            text(f"DELETE FROM dbo.{tbl} WHERE {col} IN ({VICTIM_SESSIONS})")
        ).rowcount
        print(f"  {tbl}.{col}: 删除 {n} 行")
    print("  会话:", db.execute(
        text(f"DELETE FROM dbo.chat_session WHERE id IN ({VICTIM_SESSIONS})")
    ).rowcount)
    print("  记忆:", db.execute(
        text(f"DELETE FROM dbo.chat_memory WHERE user_id IN ({LT_IDS})")
    ).rowcount)
    print("  审计:", db.execute(
        text(f"DELETE FROM dbo.audit_log WHERE user_id IN ({LT_IDS}) OR detail_json LIKE N'%压测探针%'")
    ).rowcount)


# lt-u* 账号行本身不硬删：sys_user 被 audit_log/chat_session/jobs/artifact 等多处外键引用
# 且无 CASCADE，级联删除面太宽；收口口径按用户拍板=停用（PUT /users/{id} status=disabled）。


def scalar(db, sql):
    return db.execute(text(sql)).scalar()


def main() -> None:
    apply_ = "--apply" in sys.argv
    keep = None
    if "--prune-demo" in sys.argv:
        keep = int(sys.argv[sys.argv.index("--prune-demo") + 1])
    db = SessionLocal()
    print("== 盘点 ==")
    for label, sql in COUNTS.items():
        print(f"  {label}: {scalar(db, sql)}")
    if keep is not None:
        n = scalar(db, "SELECT COUNT(*) FROM dbo.chat_session WHERE user_id = 2")
        if n <= keep:
            print(f"demo 会话 {n} 条，未超保留数 {keep}，无需裁剪")
        else:
            victims = (
                "SELECT id FROM dbo.chat_session WHERE user_id = 2 AND id NOT IN "
                "(SELECT TOP (:k) id FROM dbo.chat_session WHERE user_id = 2 ORDER BY updated_at DESC)"
            )
            print(f"demo 会话裁剪：{n} -> {keep}")
            if apply_:
                print("  消息:", db.execute(
                    text(f"DELETE FROM dbo.chat_message WHERE session_id IN ({victims})"), {"k": keep}
                ).rowcount)
                print("  会话:", db.execute(
                    text(f"DELETE FROM dbo.chat_session WHERE id IN ({victims})"), {"k": keep}
                ).rowcount)
                db.commit()
            else:
                print(f"  dry-run：可裁 {n - keep} 条（加 --apply 生效）")
    if apply_:
        print("== 清理 ==")
        purge(db)
        db.commit()
        print("== 复核 ==")
        for label, sql in COUNTS.items():
            print(f"  {label}: {scalar(db, sql)}")
    else:
        print("（dry-run：加 --apply 才真正删除）")


if __name__ == "__main__":
    main()
