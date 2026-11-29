"""源码包白名单打包（2.1.63 起脚本化，口径同 2.1.55-2.1.61 手工批次）。

排除：依赖与运行时（node_modules/venv/desktop/pytools 内嵌 Python）、构建产物
（web/dist、backend/wheels、deploy/output、desktop/release*）、仓库根 models/logs、
docs 过程证据与项目记忆、本地密钥（.env）、字节码与备份（__pycache__/*.pyc/*.bak）。
注意 backend/app/models 是 ORM，只剪仓库根的同名模型目录。

用法：python deploy/build_source_zip.py [--version 2.1.63] [--out DIR] [--dry-run]
"""
from __future__ import annotations

import argparse
import fnmatch
import os
import re
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

# 任意层级剪枝：依赖、运行时、构建产物、缓存
ANY_DIR = {".git", "__pycache__", "node_modules", "venv", ".venv", ".pytest_cache",
           ".ruff_cache", "dist", "output", "wheels", "pytools"}
# 仅仓库根剪枝：模型与日志（backend/app/models 是 ORM，绝不能剪）
ROOT_DIR = {"models", "logs"}
EXCLUDE_FILE_PATTERNS = ("*.bak", "*.pyc", "*.pyo", "*.log", "*.tmp")
# .env 一律不入包（本机密钥/口令位）；.env.example/.env.development/.env.production 保留
EXCLUDE_FILES = {".env"}


def collect() -> list[Path]:
    """自顶向下剪枝遍历——不 rglob 整棵树（node_modules/models 会把扫描拖成分钟级）。"""
    out: list[Path] = []
    for root, dirs, names in os.walk(REPO):
        rel_root = Path(root).relative_to(REPO)
        at_root = rel_root == Path(".")
        dirs[:] = [d for d in dirs if not _skip_dir(rel_root, at_root, d)]
        for n in names:
            if n in EXCLUDE_FILES:
                continue
            if any(fnmatch.fnmatch(n, pat) for pat in EXCLUDE_FILE_PATTERNS):
                continue
            out.append(rel_root / n)
    return sorted(REPO / rel for rel in out)


def _skip_dir(rel_root: Path, at_root: bool, name: str) -> bool:
    if name in ANY_DIR or name.startswith("release"):
        return True
    if at_root and name in ROOT_DIR:
        return True
    # docs 下的过程证据与项目记忆不随源码包交付（口径同 2.1.55-2.1.61 手工批次）
    if rel_root == Path("docs") and (name.endswith("-evidence") or name == "项目记忆"):
        return True
    return False


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default=None)
    ap.add_argument("--out", default=str(REPO.parent / "资源库"))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--compare", default=None, help="与既有 zip 对照片名差异")
    args = ap.parse_args()

    ver = args.version or re.search(
        r'app_version[^=]*=\s*["\']([\d.]+)',
        (REPO / "backend/app/core/config.py").read_text(encoding="utf-8"),
    ).group(1)
    name = f"M10Agent-SourceCode-{_today()}-{ver}.zip"
    files = collect()

    if args.compare:
        old = set(zipfile.ZipFile(args.compare).namelist())
        new = {str(p.relative_to(REPO)).replace("\\", "/") for p in files}
        print(f"对照 {Path(args.compare).name}：旧 {len(old)} / 新 {len(new)}")
        for label, diff in (("新增", sorted(new - old)), ("缺失", sorted(old - new))):
            print(f"== {label} {len(diff)} ==")
            for d in diff[:60]:
                print("   ", d)

    if args.dry_run:
        print(f"dry-run：{len(files)} 个文件，不写包")
        return

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / name
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for p in files:
            zf.write(p, str(p.relative_to(REPO)).replace("\\", "/"))
    print(f"已生成 {target}  文件 {len(files)} 个  {target.stat().st_size:,} B")


def _today() -> str:
    from datetime import datetime
    return datetime.now().strftime("%Y%m%d")


if __name__ == "__main__":
    main()
