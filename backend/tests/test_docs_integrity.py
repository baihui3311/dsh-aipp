"""自校验测试①：docs 文档完整性（2.1.73，dsh-superagent 对照 P0）。

对照来源：dsh-superagent tests/docs.spec.ts（编号文档只能引用更早的、本地链接必须
解析）。本仓适配口径：docs/*.md 的本地相对链接（含图片）必须可解析——外部
http(s)/mailto/纯锚点跳过。文档断链=交付物漂移的早期信号。
"""
from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCS_DIR = REPO_ROOT / "docs"

_LINK_RE = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
_SKIP_PREFIXES = ("http://", "https://", "mailto:", "#")


def _iter_local_links() -> list:
    pairs = []
    for md in sorted(DOCS_DIR.glob("*.md")):
        for match in _LINK_RE.finditer(md.read_text(encoding="utf-8", errors="ignore")):
            target = match.group(1).strip()
            if target.startswith(_SKIP_PREFIXES):
                continue
            file_part = target.split("#")[0]
            if not file_part:
                continue  # 纯页内锚点
            pairs.append((md, file_part))
    return pairs


def test_docs_have_markdown_files():
    assert len(list(DOCS_DIR.glob("*.md"))) >= 10, "docs 目录应存在交付文档"


def test_docs_internal_links_resolve():
    pairs = _iter_local_links()
    assert pairs, "docs/*.md 应存在内部链接（否则本测试空转）"
    broken = [
        (md.name, target)
        for md, target in pairs
        if not (md.parent / target).exists()
    ]
    assert not broken, f"docs 断链 {len(broken)} 处：{broken[:20]}"
