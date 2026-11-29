#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""DPAPI 密文跨账户迁移（A案数据面配套运维脚本）。

背景：NSSM 服务 m10agent-api 由 LocalSystem 改为 Administrator 运行（A案）。
库内密文为混合作用域（Administrator 原装 + LocalSystem v2.0 重装），切换服务
账户前必须统一为 Administrator 作用域，否则新服务进程不可解。

覆盖三张红线表：
  datasource.conn_json_encrypted / mcp_server.auth_json_encrypted / model_channel.key_encrypted

四段式（export 必须以 SYSTEM、probe/import/restore 以 Administrator 执行）：
  1) probe   (Administrator) 盘点三表密文，逐行试解分类（admin 可解 / 不可解），
             备份全部密文行到 JSON（只含密文，不含明文），产出需迁移清单
  2) export  (SYSTEM)        对需迁移清单逐行解出，明文 b64 写入 C:\\Windows\\Temp
             临时文件（icacls 收紧为 SYSTEM+Administrators），完成写 .done 标记
  3) import  (Administrator) 读临时明文，重加密回写 + 逐行自校验；全部成功才
             粉碎临时文件（覆写零后删除）；任一行失败保留现场以便重试
  4) restore (任意账户)      用 probe 产出的备份按行回写密文（回滚专用）

红线：
  - export 前必须已停 m10agent-api（避免服务读旧密文竞态）；import 同理
  - export 必须 schtasks /ru SYSTEM 执行；import 必须以 Administrator 执行
  - 明文只存在于 export→import 之间的临时文件；import 全部成功即粉碎
  - 密码/密钥原文永不打印、不落日志；备份文件只含密文

用法（<repo> 为新主线仓库根）：
  # 1) Administrator 上下文
  <repo>\\backend\\m10agent-venv\\Scripts\\python.exe <repo>\\scripts\\migrate_dpapi_to_admin.py probe --dir <备份目录>
  # 2) SYSTEM 上下文（schtasks 包装）
  schtasks /create /tn m10-dpapi-export /tr "\\"<python>\\" \\"<script>\\" export --need <need.json> --temp <temp.json>" /sc once /st 23:59 /ru SYSTEM /f
  schtasks /run /tn m10-dpapi-export & schtasks /delete /tn m10-dpapi-export /f
  # 3) Administrator 上下文
  ... migrate_dpapi_to_admin.py import --temp <temp.json>
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

import pyodbc

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent

sys.path.insert(0, str(REPO_ROOT / "backend"))
from app.core.dpapi import DpapiError, protect, unprotect  # noqa: E402

# (表名, 密文列, 标识列) —— 密文列为 None 值的行跳过（mcp_server 可空）
TARGETS = [
    ("datasource", "conn_json_encrypted", ["code"]),
    ("mcp_server", "auth_json_encrypted", ["code"]),
    ("model_channel", "key_encrypted", ["code"]),
]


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


def connect_db() -> pyodbc.Connection:
    env = load_repo_env(REPO_ROOT / ".env")
    connect_str = (
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={env.get('APP_DB_SERVER', 'localhost,1433')};"
        f"DATABASE={env.get('APP_DB_DATABASE', 'M10AIAgent')};"
        f"UID={env.get('APP_DB_USER', 'sa')};"
        f"PWD={env.get('APP_DB_PASSWORD', '')};"
        "Encrypt=no;TrustServerCertificate=yes;"
    )
    return pyodbc.connect(connect_str, autocommit=True, timeout=15)


def fetch_rows(cursor, table: str, col: str, label_cols: list) -> list:
    labels = ", ".join(f"[{c}]" for c in label_cols)
    cursor.execute(f"SELECT id, {labels}, [{col}] FROM dbo.[{table}] ORDER BY id")
    rows = []
    for row in cursor.fetchall():
        rid, *rest = row
        cipher = rest[-1]
        labels_map = dict(zip(label_cols, rest[:-1]))
        rows.append({"id": int(rid), "label": str(labels_map.get("code", labels_map.get("id"))), "cipher": cipher})
    return rows


def cmd_probe(backup_dir: Path) -> int:
    import getpass

    account = getpass.getuser()
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    backup_file = backup_dir / f"dpapi-backup-{stamp}.json"
    need_file = backup_dir / f"need-export-{stamp}.json"
    report_file = backup_dir / f"probe-report-{stamp}.json"

    conn = connect_db()
    cursor = conn.cursor()

    backup = {"taken_at": stamp, "account": account, "tables": {}}
    decryptable, need_export, unrecoverable = [], [], []
    print(f"执行账户：{account}")
    print(f"{'表':<16}{'id':<6}{'标识':<24}{'密文长度':<10}{'Admin可解'}")
    for table, col, label_cols in TARGETS:
        rows = fetch_rows(cursor, table, col, label_cols)
        backup["tables"][table] = [
            {**{k: r[k] for k in ("id", "label")}, col: r["cipher"]} for r in rows
        ]
        for r in rows:
            if r["cipher"] is None:
                print(f"{table:<16}{r['id']:<6}{r['label']:<24}{'(空)':<10}跳过")
                continue
            try:
                unprotect(r["cipher"])
                ok = True
            except DpapiError:
                ok = False
            mark = "是" if ok else "否"
            print(f"{table:<16}{r['id']:<6}{r['label']:<24}{len(r['cipher']):<10}{mark}")
            (decryptable if ok else need_export).append({"table": table, "col": col, "id": r["id"], "label": r["label"]})
    conn.close()

    backup_file.write_text(json.dumps(backup, ensure_ascii=False, indent=2), encoding="utf-8")
    need_file.write_text(json.dumps(need_export, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {
        "account": account,
        "admin_decryptable": len(decryptable),
        "need_export": len(need_export),
        "need_export_rows": need_export,
        "backup": str(backup_file),
        "need_file": str(need_file),
    }
    report_file.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print("-" * 68)
    print(f"Admin 可解：{len(decryptable)} 行；需迁移（当前账户不可解）：{len(need_export)} 行")
    if need_export:
        print(f"需迁移清单：{need_file}")
        print(f"下一步：以 SYSTEM 执行 export --need {need_file} --temp <C:\\Windows\\Temp\\xxx.json>")
    print(f"密文备份（回滚用，不含明文）：{backup_file}")
    return 0


def cmd_export(need_path: Path, temp_path: Path) -> int:
    import getpass

    account = getpass.getuser()
    done_marker = temp_path.with_suffix(temp_path.suffix + ".done")
    err_marker = temp_path.with_suffix(temp_path.suffix + ".err")
    for m in (done_marker, err_marker):
        if m.exists():
            m.unlink()
    try:
        need = json.loads(need_path.read_text(encoding="utf-8"))
        conn = connect_db()
        cursor = conn.cursor()
        entries, failures = [], []
        for item in need:
            cursor.execute(
                f"SELECT [{item['col']}] FROM dbo.[{item['table']}] WHERE id = ?", item["id"]
            )
            row = cursor.fetchone()
            if row is None or row[0] is None:
                failures.append({**item, "reason": "行不存在或密文为空"})
                continue
            try:
                plain = unprotect(row[0])
            except DpapiError as exc:
                failures.append({**item, "reason": f"当前账户不可解：{exc}"})
                continue
            entries.append({**item, "plain_b64": base64.b64encode(plain).decode("ascii")})
        conn.close()
        temp_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path.write_text(json.dumps(entries, ensure_ascii=False), encoding="utf-8")
        subprocess.run(
            ["icacls", str(temp_path), "/inheritance:r", "/grant:r", "SYSTEM:F", "Administrators:F"],
            check=True, capture_output=True,
        )
        done_marker.write_text(
            json.dumps({"account": account, "exported": len(entries), "failures": failures},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return 0
    except Exception:
        err_marker.write_text(traceback.format_exc(), encoding="utf-8")
        return 1


def shred(path: Path) -> None:
    if not path.exists():
        return
    size = path.stat().st_size
    with open(path, "r+b") as f:
        f.write(b"\x00" * size)
        f.flush()
        os.fsync(f.fileno())
    path.unlink()


def cmd_import(temp_path: Path) -> int:
    import getpass

    account = getpass.getuser()
    entries = json.loads(temp_path.read_text(encoding="utf-8"))
    conn = connect_db()
    cursor = conn.cursor()
    ok_rows, failed = 0, []
    for e in entries:
        plain = base64.b64decode(e["plain_b64"])
        try:
            new_cipher = protect(plain)
            if unprotect(new_cipher) != plain:
                raise DpapiError("自校验不一致")
        except DpapiError as exc:
            failed.append({**e, "reason": f"重加密/自校验失败：{exc}"})
            continue
        cursor.execute(
            f"UPDATE dbo.[{e['table']}] SET [{e['col']}] = ? WHERE id = ?",
            new_cipher, e["id"],
        )
        if cursor.rowcount != 1:
            failed.append({**e, "reason": f"回写行数异常（{cursor.rowcount}）"})
            continue
        ok_rows += 1
    conn.close()

    if failed:
        print(f"迁移失败 {len(failed)} 行（临时明文保留以便重试，勿泄）：")
        for f in failed:
            print(f"  {f['table']}#{f['id']}({f['label']}): {f['reason']}")
        return 1
    shred(temp_path)
    temp_path.with_suffix(temp_path.suffix + ".done").unlink(missing_ok=True)
    print(f"迁移完成：{ok_rows} 行已重加密为 {account} 作用域并回写 + 逐行自校验通过；临时明文已粉碎。")
    return 0


def cmd_restore(backup_path: Path) -> int:
    backup = json.loads(backup_path.read_text(encoding="utf-8"))
    conn = connect_db()
    cursor = conn.cursor()
    total = 0
    for table, rows in backup["tables"].items():
        for r in rows:
            col = next(c for t, c, _ in TARGETS if t == table)
            cipher = r[col]
            if cipher is None:
                cursor.execute(f"UPDATE dbo.[{table}] SET [{col}] = NULL WHERE id = ?", r["id"])
            else:
                cursor.execute(f"UPDATE dbo.[{table}] SET [{col}] = ? WHERE id = ?", cipher, r["id"])
            total += 1
    conn.close()
    print(f"已按备份回写 {total} 行密文（备份时间：{backup.get('taken_at')}）。")
    return 0


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    cmd = sys.argv[1]
    args = sys.argv[2:]

    def opt(name: str, default: str | None = None) -> str | None:
        return args[args.index(name) + 1] if name in args else default

    if cmd == "probe":
        return cmd_probe(Path(opt("--dir", str(REPO_ROOT / "backups"))))
    if cmd == "export":
        return cmd_export(Path(opt("--need", "")), Path(opt("--temp", "")))
    if cmd == "import":
        return cmd_import(Path(opt("--temp", "")))
    if cmd == "restore":
        return cmd_restore(Path(opt("--backup", "")))
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main())
