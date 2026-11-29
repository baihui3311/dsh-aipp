"""MCP 服务器 schema（迭代 10 / 契约 §7.7，R10-10）。

红线（共享约定 15/16 顺延）：
- 请求侧 auth 只进不出（JSON 对象 → DPAPI 信封落库，D10-16）；
- 响应侧永远不含 auth / auth_json_encrypted，仅 has_auth 布尔；
- endpoint 仅允许 http:// / https://（schema 层即拦截，防 file:// 等协议面）。
"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

# code 规则（与全平台 code 传统一致，保存后不可改）
CODE_PATTERN = r"^[a-z0-9-]{2,50}$"


class McpAuthIn(BaseModel):
    """MCP 凭证（D10-16：本期支持 bearer token 头注入）。仅用于加密入库，永不回显。"""

    type: Literal["bearer"]
    token: str = Field(min_length=1, max_length=512)


def _validate_endpoint(value: str) -> str:
    if not (value.startswith("http://") or value.startswith("https://")):
        raise ValueError("endpoint 必须以 http:// 或 https:// 开头")
    return value


class McpServerIn(BaseModel):
    """新建 MCP 服务器请求。auth 缺省=无凭证。"""

    code: str = Field(pattern=CODE_PATTERN)
    name: str = Field(min_length=1, max_length=100)
    endpoint: str = Field(min_length=1, max_length=300)
    auth: Optional[McpAuthIn] = None
    # P1 定向下发（2026-10-05 / 046）：None=全量；{"user_ids":[...]}=仅名单内用户
    visibility: Optional[dict] = None

    _endpoint_check = field_validator("endpoint")(_validate_endpoint)


class McpServerUpdateIn(BaseModel):
    """编辑 MCP 服务器请求（code 不可改，传了也忽略）。

    auth 缺省=保持不变；显式 null=清除凭证；显式对象=整体重置（D5 同口径）。
    """

    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    endpoint: Optional[str] = Field(default=None, min_length=1, max_length=300)
    auth: Optional[McpAuthIn] = None
    visibility: Optional[dict] = None

    _endpoint_check = field_validator("endpoint")(_validate_endpoint)
