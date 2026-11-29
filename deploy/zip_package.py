"""部署包压 zip（UTF-8 文件名安全）。

Windows 自带 bsdtar（tar.exe --format=zip）会把中文条目名按 CP437 写入且不打
UTF-8 标志，解压后端文件变乱码名——本仓交付物含 docs/部署手册.md 等中文名，
必须走 zipfile（自动打 0x800 UTF-8 标志）。

用法：python deploy/zip_package.py <包目录> [输出zip]
"""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path


def main() -> None:
    src = Path(sys.argv[1]).resolve()
    if not src.is_dir():
        raise SystemExit(f"不是目录：{src}")
    out = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else src.with_suffix(".zip")
    files = sorted(p for p in src.rglob("*") if p.is_file())
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for p in files:
            zf.write(p, str(p.relative_to(src.parent)).replace("\\", "/"))
    print(f"已压 {out}  条目 {len(files)}  {out.stat().st_size:,} B")
    with zipfile.ZipFile(out) as chk:
        bad = [n for n in chk.namelist() if not chk.getinfo(n).flag_bits & 0x800
               and any(ord(c) > 127 for c in n)]
        print("非 ASCII 条目缺 UTF-8 标志：", bad or "无")
        print("CRC 抽检：", chk.testzip() or "全通过")


if __name__ == "__main__":
    main()
