"""知识库分块纯函数（迭代 7 / T03，D7-11）。

口径要点（D7-11 定稿）：
- token 标尺=平台统一 est_tokens（ceil(chars/2)，llm_gateway.py:122）——与
  assemble_context 截断/注入预算同一把尺，不用 bge-m3 tokenizer 精确计数
- chunk 上限=kb_chunk_tokens(512) est-token ≈1024 字符；重叠=kb_chunk_overlap(64)
  est-token ≈128 字符；切点优先落在解析单元边界（pdf 页/docx 段落/xlsx 行不分割），
  单单元超上限时按字符硬切；切点回退 128 字符作为下一块前缀重叠
- seq 从 1 起连续（leader 任务卡口径。【书面记录】007 DDL §5.4 注释与 models/kb.py
  docstring 写「0 起」，两处为同一「连续无缺」语义的序号起点表述偏差；本模块以
  任务卡「seq 从 1 连续」为准，UI「第 n 块」直接可读，pytest 按 1 起锁定）
- token_count=est 口径（存 est 值，书面记录与 bge-m3 真实 token 存在系统性偏差）
- meta 携带来源定位=块起始字符命中的首个解析单元 meta（pdf={"page":n} /
  docx={"para_start":n} / xlsx={"sheet":"…","row_start":n}）
- 纯函数：不触 DB/配置外的任何 IO，单测零依赖
"""
from __future__ import annotations

from typing import Any, Dict, List

from app.core.config import settings
from app.services.llm_gateway import est_tokens

__all__ = ["chunk_units"]


def chunk_units(
    units: List[Dict[str, Any]],
    max_tokens: int | None = None,
    overlap_tokens: int | None = None,
) -> List[Dict[str, Any]]:
    """解析单元序列 → chunk 序列（seq/content/token_count/meta）。

    参数 max_tokens/overlap_tokens 缺省取 settings.kb_chunk_tokens(512)/
    kb_chunk_overlap(64)（est 标尺；字符域换算 ×2：1024 字符窗、128 字符重叠、
    步进 896 字符）。返回元素：
      {"seq": n（1 起连续）, "content": str, "token_count": est, "meta": dict}
    """
    max_chars = (max_tokens if max_tokens is not None else settings.kb_chunk_tokens) * 2
    overlap_chars = (overlap_tokens if overlap_tokens is not None else settings.kb_chunk_overlap) * 2
    if not units or max_chars <= 0 or overlap_chars < 0 or overlap_chars >= max_chars:
        return []

    # 单元字符区间定位（单元间以单个换行拼接，与 kb_parsers.full_text 同口径）
    spans: List[tuple[int, int, Dict[str, Any]]] = []  # (start, end, meta)
    parts: List[str] = []
    pos = 0
    for unit in units:
        text = unit["text"]
        spans.append((pos, pos + len(text), unit["meta"]))
        parts.append(text)
        pos += len(text) + 1
    full_text = "\n".join(parts)
    total = len(full_text)
    unit_ends = [end for _, end, _ in spans]

    chunks: List[Dict[str, Any]] = []
    start = 0
    prev_end = 0
    seq = 1
    while start < total:
        limit = start + max_chars
        # 切点优先落单元边界：取 (start, limit] 内最大单元结束位置
        boundary = 0
        for end_pos in unit_ends:
            if end_pos > limit:
                break  # unit_ends 有序
            if end_pos > start:
                boundary = end_pos
        if boundary <= prev_end:
            # 无前进边界（单单元超上限/边界不回退越前块）→ 字符硬切，保证 end 严格前进
            end = min(limit, total)
        else:
            end = min(boundary, total)
        meta = next(m for _, unit_end, m in spans if unit_end > start)
        content = full_text[start:end]
        chunks.append({
            "seq": seq,
            "content": content,
            "token_count": est_tokens(content),
            "meta": dict(meta),
        })
        if end >= total:
            break
        prev_end = end
        start = end - overlap_chars  # 切点回退 128 字符作为下一块前缀重叠
        seq += 1
    return chunks
