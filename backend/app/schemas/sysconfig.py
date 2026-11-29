"""系统设置 schema（迭代 10 / T04，契约 §7.6）：ConfigUpdateIn / ConfigCreateIn。

口径（D10-18/A3④）：
- value_type 域与 009 DDL CK_sys_config_vt 同域（string/int/bool/json，越界 → 40001）；
  cfg_value 与 value_type 的匹配校验在服务层（误值不进库不进缓存）
- extra='forbid'：未声明字段由既有 validation_error_handler 统一 40001（PolicyIn 先例）
"""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class ConfigUpdateIn(BaseModel):
    """PUT /configs/{group}/{key} 请求体（仅值可改；类型沿用行内 value_type）。"""

    model_config = ConfigDict(extra="forbid")

    cfg_value: str = Field(min_length=1)


class ConfigCreateIn(BaseModel):
    """POST /configs 请求体（新键创建；value_type 默认 string）。"""

    model_config = ConfigDict(extra="forbid")

    group_code: str = Field(min_length=1, max_length=50)
    cfg_key: str = Field(min_length=1, max_length=100)
    cfg_value: str = Field(min_length=1)
    value_type: str = Field(default="string", pattern="^(string|int|bool|json)$")
    description: Optional[str] = Field(default=None, max_length=300)
