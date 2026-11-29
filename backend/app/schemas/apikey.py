"""API 密钥 schema（迭代 10 / 契约 §7.8，R10-14，D10-19）。

红线：ApiKeyCreatedOut.api_key 为明文唯一一次返回（签发响应，文档标注「仅本次展示」）；
ApiKeyOut 仅含 key_prefix（明文前 12 字符，脱敏展示+定位），key_hash/明文零回显。
时间字段：库内 DATETIME2(3) UTC naive → 输出 ISO 8601 带 Z（共享约定 2，iso_z 转换）。
"""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field


class ApiKeyIn(BaseModel):
    """签发请求。scope=权限点 code 数组（须为存在权限点且 ⊆ 创建人实时权限，否则 40001）。"""

    name: str = Field(min_length=1, max_length=100)
    scope: List[str] = Field(default_factory=list)
    expire_at: Optional[datetime] = None


class ApiKeyOut(BaseModel):
    """列表/吊销返回行（契约 §7.8 字段全集；哈希/明文零回显）。"""

    id: int
    name: str
    key_prefix: str
    scope: List[str]
    expire_at: Optional[str]
    status: str
    last_used_at: Optional[str]
    call_count: int
    created_at: str


class ApiKeyCreatedOut(BaseModel):
    """签发响应：api_key 明文仅本次返回（D10-19），此后任何接口不再回显。"""

    id: int
    api_key: str
