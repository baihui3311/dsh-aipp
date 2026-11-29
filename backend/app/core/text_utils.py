"""token 估算工具（原 llm_gateway.est_tokens 迁出；会话域下线后仍有消费方）。"""
from __future__ import annotations

import math

__all__ = ["est_tokens"]


def est_tokens(text: str) -> int:
    """token 估算：est = ceil(unicode_chars / 2)（中文保守上界，D2-6）。"""
    return math.ceil(len(text) / 2)
