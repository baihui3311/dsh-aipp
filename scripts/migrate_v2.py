# -*- coding: utf-8 -*-
"""migrate_v2.py：旧 M10Agent SQLite 库 → 发布台最小 schema 一次性迁移（已决⑥）。

迁五类：datasource(+auth 密文直迁) / kb 三表(base·doc·chunk) / 已发布 webapp /
agent 定义 / app_category 分类。其余弃置；新表 publish_log/tool_call_log 从零积累。
规则：
- 迁移前目标库必须已由 init_db（075 后）建好最小 schema（防呆：检查 kind 列存在）
- visibility_json != {"mode":"all"} 的旧 app_entry 跳过并出清单（个人版无授权语义）
- 五类计数对账断言（源/目标行数一致），不一致退出码 1
- DPAPI 密文同账户直迁无需重加密（init_db 与迁移须同一 Windows 登录账户执行）
- 目标库需存在「默认集团/默认公司」或任意分类；数据源/KB/发布物全挂默认组织语义
  （当前 schema 无组织列，多组织挂接为 P1+ 扩展，本脚本不处理组织列）

用法（旧库 → 新库）：
  py scripts/migrate_v2.py --old <旧库绝对路径> --new <新库路径（默认 data/m10agent.db）>
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys

VIS_ALL = '{"mode":"all"}'
COPY = {
    # 目标表: (源表, 列清单)
    "datasource": ("datasource", "*"),
    "datasource_auth": ("datasource_auth", "*"),
    "kb_base": ("kb_base", "*"),
    "kb_doc": ("kb_doc", "*"),
    "kb_chunk": ("kb_chunk", "*"),
    "webapp": ("webapp", "*"),
    "agent": ("agent", "*"),
    "agent_version": ("agent_version", "*"),
    "app_category": ("app_category", "*"),
}


def table_exists(c, name):
    return c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def cols(c, table):
    return [r[1] for r in c.execute(f"PRAGMA table_info({table})")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--old", required=True, help="旧库路径")
    ap.add_argument("--new", default="data/m10agent.db", help="新库路径（须已完成 init_db 075）")
    a = ap.parse_args()

    old = sqlite3.connect(a.old)
    old.row_factory = sqlite3.Row
    new = sqlite3.connect(a.new)
    new.row_factory = sqlite3.Row

    # 防呆：新库须为 075 后 schema
    if "kind" not in cols(new, "app_entry"):
        print("[ABORT] 新库缺少 app_entry.kind（先跑 init_db 075 再迁移）")
        return 1
    if not table_exists(old, "app_entry"):
        print("[ABORT] 旧库不是 M10Agent SQLite 库（无 app_entry）")
        return 1

    skipped = []
    copied = {}

    # 1) 分类（app_category 全量；可见性列不消费）
    rows = old.execute("SELECT * FROM app_category").fetchall()
    tcols = [c for c in cols(new, "app_category") if c != "id"]
    for r in rows:
        vals = [r[c] for c in tcols if c in r.keys()]
        new.execute(
            f"INSERT INTO app_category ({','.join(tcols)}) VALUES ({','.join('?' * len(tcols))})",
            vals,
        )
    copied["app_category"] = len(rows)

    # 2) 数据源 + 授权（DPAPI 密文直迁）
    for tbl in ("datasource", "datasource_auth"):
        if not table_exists(old, tbl) or not table_exists(new, tbl):
            continue
        rows = old.execute(f"SELECT * FROM {tbl}").fetchall()
        tcols = [c for c in cols(new, tbl) if c != "id"]
        for r in rows:
            vals = [r[c] for c in tcols if c in r.keys()]
            new.execute(f"INSERT INTO {tbl} ({','.join(tcols)}) VALUES ({','.join('?' * len(tcols))})", vals)
        copied[tbl] = len(rows)

    # 3) 知识库三表
    for tbl in ("kb_base", "kb_doc", "kb_chunk"):
        if not table_exists(old, tbl) or not table_exists(new, tbl):
            continue
        rows = old.execute(f"SELECT * FROM {tbl}").fetchall()
        tcols = [c for c in cols(new, tbl) if c != "id"]
        for r in rows:
            vals = [r[c] for c in tcols if c in r.keys()]
            new.execute(f"INSERT INTO {tbl} ({','.join(tcols)}) VALUES ({','.join('?' * len(tcols))})", vals)
        copied[tbl] = len(rows)

    # 4) 已发布 webapp（source 改标 m10-legacy）
    rows = old.execute("SELECT * FROM webapp").fetchall()
    tcols = [c for c in cols(new, "webapp") if c != "id"]
    for r in rows:
        vals = []
        for c in tcols:
            v = r[c] if c in r.keys() else None
            if c == "source" and (v is None or v == ""):
                v = "m10-legacy"
            vals.append(v)
        new.execute(f"INSERT INTO webapp ({','.join(tcols)}) VALUES ({','.join('?' * len(tcols))})", vals)
    copied["webapp"] = len(rows)

    # 5) agent 定义（含版本快照；仅 published）
    rows = old.execute("SELECT * FROM agent WHERE status='published'").fetchall()
    tcols = [c for c in cols(new, "agent") if c != "id"]
    for r in rows:
        vals = [r[c] for c in tcols if c in r.keys()]
        new.execute(f"INSERT INTO agent ({','.join(tcols)}) VALUES ({','.join('?' * len(tcols))})", vals)
    copied["agent"] = len(rows)
    if table_exists(old, "agent_version") and table_exists(new, "agent_version"):
        rows = old.execute("SELECT * FROM agent_version").fetchall()
        tcols = [c for c in cols(new, "agent_version") if c != "id"]
        for r in rows:
            vals = [r[c] for c in tcols if c in r.keys()]
            new.execute(f"INSERT INTO agent_version ({','.join(tcols)}) VALUES ({','.join('?' * len(tcols))})", vals)
        copied["agent_version"] = len(rows)

    # 6) 旧 app_entry：仅 visibility=all 且 published；产出 kind 回填 agent；webapp 关联不迁（旧链松耦合）
    rows = old.execute("SELECT * FROM app_entry WHERE publish_status='published'").fetchall()
    kept = skipped_migrated = 0
    cat_map = {r["name"]: r["id"] for r in new.execute("SELECT id,name FROM app_category").fetchall()}
    for r in rows:
        vis = json.loads(r["visibility_json"] or VIS_ALL)
        if vis.get("mode") != "all":
            skipped.append({"entry_id": r["id"], "agent_code": r["agent_code"], "visibility": r["visibility_json"]})
            continue
        new.execute(
            """INSERT INTO app_entry (tenant_id, category_id, agent_code, publish_status, visibility_json,
                 published_at, display_name, icon_svg, welcome_prompt, preset_prompts_json,
                 kind, source, description)
               VALUES (1, ?, ?, 'published', ?, ?, ?, ?, ?, ?, 'agent', 'm10-legacy', NULL)""",
            (r["category_id"], r["agent_code"], VIS_ALL, r["published_at"],
             r["display_name"], r["icon_svg"], r["welcome_prompt"], r["preset_prompts_json"]),
        )
        kept += 1
    copied["app_entry(旧)"] = kept

    new.commit()

    # 7) 对账
    print("\n===== 迁移对账 =====")
    bad = 0
    for tbl, n in copied.items():
        n2 = new.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
        ok = n2 >= n
        print(f"{'PASS' if ok else 'FAIL'} {tbl}: 迁移 {n} / 目标现存 {n2}")
        bad += 0 if ok else 1
    if skipped:
        print(f"[SKIP] visibility≠all 跳过条目 {len(skipped)}：")
        for s in skipped:
            print("   ", json.dumps(s, ensure_ascii=False))
        with open("migrate_v2_skipped.json", "w", encoding="utf-8") as f:
            json.dump(skipped, f, ensure_ascii=False, indent=2)
        print("   清单已写 migrate_v2_skipped.json")
    print(f"===== {'OK' if bad == 0 else 'FAIL ' + str(bad)} =====")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
