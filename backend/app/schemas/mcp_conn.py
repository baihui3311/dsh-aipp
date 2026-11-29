"""MCP 连接 schema（043）。

红线：明文 Key 只在签发/轮换那一次出现在响应（api_key 字段），其余端点零回显；
config 端点只回配置片段（占位符），不回 Key。owner 代开仅持 mcpconn:manage 可用。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, field_validator

CODE_PATTERN = r"^[a-z0-9][a-z0-9_-]{1,63}$"
_CODE_RE = re.compile(CODE_PATTERN)


class McpScopeIn(BaseModel):
    """作用域白名单（生效集 = 本清单 ∩ 归属用户实时可见集，交集语义）。"""

    datasource_ids: List[int] = Field(default_factory=list)
    view_ids: List[int] = Field(default_factory=list)
    template_codes: List[str] = Field(default_factory=list)
    allow_table_direct: bool = False


class McpConnIn(BaseModel):
    """新建连接（管理面代开）。owner_user_id 必填（代开语义）。"""

    name: str = Field(min_length=1, max_length=64)
    code: str = Field(pattern=CODE_PATTERN)
    owner_user_id: int = Field(ge=1)
    scope: McpScopeIn = Field(default_factory=McpScopeIn)
    max_rows: int = Field(default=100, ge=1, le=1000)
    expire_days: Optional[int] = Field(default=None, ge=1, le=3650)
    note: Optional[str] = Field(default=None, max_length=500)


class McpConnSelfIn(BaseModel):
    """自助建连（owner 强制=当前用户；scope 服务端按可见集计算，只收名字与期限）。"""

    name: Optional[str] = Field(default=None, max_length=64)
    code: Optional[str] = Field(default=None, pattern=CODE_PATTERN)
    expire_days: Optional[int] = Field(default=None, ge=1, le=3650)


class McpConnUpdateIn(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=64)
    scope: Optional[McpScopeIn] = None
    max_rows: Optional[int] = Field(default=None, ge=1, le=1000)
    expire_days: Optional[int] = Field(default=None, ge=1, le=3650)
    note: Optional[str] = Field(default=None, max_length=500)


class McpConnOut(BaseModel):
    id: int
    code: str
    name: str
    owner_user_id: int
    owner_name: Optional[str] = None
    scope: Dict[str, Any] = Field(default_factory=dict)
    effective_view_count: int = 0
    max_rows: int
    allow_table_direct: bool
    status: str
    expire_at: Optional[str] = None
    created_source: str
    call_count: int
    last_used_at: Optional[str] = None
    note: Optional[str] = None
    has_key: bool = False
    endpoint: str
    updated_at: Optional[str] = None
