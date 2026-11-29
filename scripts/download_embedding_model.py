# -*- coding: utf-8 -*-
"""bge-m3 嵌入模型运维下载脚本（迭代 7 / T06，R7-09；应用内不提供下载按钮——
2GB 下载是运维动作非用户动作）。

能力：
  ① ModelScope 镜像下载（BAAI/bge-m3，HuggingFace 直连不可靠的环境事实口径）
  ② 断点续传（modelscope snapshot_download 原生 .part 续传，中断重跑自动接续，
     T01 spike 已实证 logs/t01_spike_model_download_resume_2026-08-31.log）
  ③ sha256 完整性校验：下载完成后对全部文件计算 sha256 写清单
     <模型目录>.sha256.json；后续运行按清单逐文件复核，损坏文件自动重下
  ④ 幂等跳过：目录关键文件齐备且 sha256 清单复核全过 → 打印跳过并退出 0
    （R7-09「断网目录存在时幂等跳过」——跳过路径零网络访问）

用法：
    python scripts/download_embedding_model.py            # 幂等下载/校验
    python scripts/download_embedding_model.py --force    # 忽略清单强制重下
环境变量覆盖：KB_EMBEDDING_MODEL_DIR（默认 REPO_ROOT/models/bge-m3，与应用
    settings.kb_embedding_model_dir 同口径，D7-17④）
退出码：0=就绪（含幂等跳过）；1=下载/校验失败。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

REPO_ROOT = Path(__file__).resolve().parents[1]
MODEL_ID = "BAAI/bge-m3"
DEFAULT_DIR = REPO_ROOT / "models" / "bge-m3"

# 就绪关键文件（与 kb_embedding_service._files_complete 同口径，D7-17②）
_CONFIG_FILE = "config.json"
_TOKENIZER_FILES = ("tokenizer.json", "tokenizer_config.json")
_WEIGHT_FILES = ("model.safetensors", "pytorch_model.bin")


def log(line: str) -> None:
    print(line, flush=True)


def sha256_file(path: Path, chunk: int = 8 * 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def key_files_complete(directory: Path) -> bool:
    """关键文件齐备判定（与应用就绪探测同口径）。"""
    if not directory.is_dir():
        return False
    if not (directory / _CONFIG_FILE).is_file():
        return False
    if not any((directory / name).is_file() for name in _TOKENIZER_FILES):
        return False
    return any((directory / name).is_file() for name in _WEIGHT_FILES)


def build_manifest(directory: Path) -> dict:
    """全量文件 sha256 清单（相对路径 → hexdigest，目录自身文件，跳过清单文件）。"""
    manifest = {}
    for path in sorted(directory.rglob("*")):
        if path.is_file():
            rel = path.relative_to(directory).as_posix()
            manifest[rel] = sha256_file(path)
    return manifest


def verify_manifest(directory: Path, manifest: dict) -> list:
    """按清单复核，返回损坏/缺失文件相对路径列表（全过返回空）。"""
    bad = []
    for rel, expect in manifest.items():
        path = directory / rel
        if not path.is_file() or sha256_file(path) != expect:
            bad.append(rel)
    return bad


def main() -> int:
    parser = argparse.ArgumentParser(description="bge-m3 嵌入模型运维下载（R7-09）")
    parser.add_argument("--force", action="store_true", help="忽略清单强制重下")
    args = parser.parse_args()

    directory = Path(
        (os.environ.get("KB_EMBEDDING_MODEL_DIR") or "").strip() or str(DEFAULT_DIR))
    manifest_path = directory.parent / f"{directory.name}.sha256.json"
    log(f"目标目录：{directory}（清单 {manifest_path.name}）")

    # ---- 幂等跳过（零网络访问）----
    if not args.force and key_files_complete(directory) and manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        bad = verify_manifest(directory, manifest)
        if not bad:
            log(f"幂等跳过：关键文件齐备 + sha256 清单复核 {len(manifest)} 文件全过，退出 0")
            return 0
        log(f"清单复核 {len(bad)} 文件损坏/缺失（{bad[:3]}…），进入修复重下")

    # ---- ModelScope 镜像下载（断点续传）----
    try:
        from modelscope import snapshot_download
    except ImportError:
        log("[FATAL] venv 缺 modelscope（requirements 已锁定 modelscope==1.39.1）")
        return 1
    directory.mkdir(parents=True, exist_ok=True)
    started = time.time()
    log(f"开始下载 {MODEL_ID} → {directory}（断点续传，中断重跑自动接续）")
    try:
        snapshot_download(MODEL_ID, local_dir=str(directory))
    except Exception as exc:  # noqa: BLE001
        log(f"[FATAL] 下载失败：{type(exc).__name__}: {exc}（可直接重跑，已下部分保留续传）")
        return 1
    log(f"下载完成，用时 {time.time() - started:.0f}s")

    # ---- 关键文件核验 + sha256 清单落盘 ----
    if not key_files_complete(directory):
        log("[FATAL] 下载后关键文件仍不齐（config.json/tokenizer/权重文件）")
        return 1
    manifest = build_manifest(directory)
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    weight = next(
        (directory / name for name in _WEIGHT_FILES if (directory / name).is_file()), None)
    log(f"sha256 清单已落盘（{len(manifest)} 文件）；权重 {weight.name} "
        f"sha256={manifest[weight.name][:16]}…")
    log("模型就绪：应用 system/status knowledge.embedding_model 将探测为 ready")
    return 0


if __name__ == "__main__":
    sys.exit(main())
