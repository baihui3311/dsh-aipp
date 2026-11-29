"""部署包 MANIFEST 重生成（口径同 build_package.ps1，用于「复制上一版包 + 增量换血」的重打流程）。

用法：python deploy/gen_package_manifest.py <包目录> [--version 2.1.63]
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime
from pathlib import Path


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("package_dir")
    ap.add_argument("--version", default="")
    args = ap.parse_args()

    pkg = Path(args.package_dir).resolve()
    files = [p for p in pkg.rglob("*") if p.is_file() and p.name != "MANIFEST.txt"]
    total = sum(p.stat().st_size for p in files)

    grp: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for p in files:
        rel = p.relative_to(pkg)
        key = "(root)" if len(rel.parts) == 1 else str(rel.parent)
        grp[key][0] += 1
        grp[key][1] += p.stat().st_size

    def cnt(sub: str) -> int:
        d = pkg / sub
        return sum(1 for p in d.rglob("*") if p.is_file()) if d.exists() else 0

    lines = [
        "M10 Agent 离线安装包清单（MANIFEST）",
        f"生成时间：{datetime.now():%Y-%m-%d %H:%M:%S}",
        f"版本：{args.version}" if args.version else "版本：（未指定）",
        f"文件总数：{len(files) + 1}",
        f"总大小：{total:,} 字节（{total / 1024 / 1024:.1f} MB）",
        "",
        "== 分目录统计 ==",
    ]
    for k in sorted(grp, key=lambda x: (x != "(root)", x)):
        n, s = grp[k]
        lines.append(f"{k:<44}{n:>3} 个文件  {s / 1024 / 1024:.1f} MB")
    lines += [
        "",
        "== 关键物料核验 ==",
        f"backend/wheels 离线包：{cnt('backend/wheels')} 个",
        f"models/bge-m3 文件数：{cnt('models/bge-m3')}",
        f"scripts/ddl 脚本数：{cnt('scripts/ddl')}",
        f"scripts/seed 脚本数：{cnt('scripts/seed')}",
        f"client 桌面客户端安装包：{cnt('client')} 个",
        f"web/dist 文件数：{cnt('web/dist')}",
    ]
    (pkg / "MANIFEST.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"MANIFEST 已写入 {pkg / 'MANIFEST.txt'}  文件 {len(files) + 1} 项 / {total:,} 字节")


if __name__ == "__main__":
    main()
