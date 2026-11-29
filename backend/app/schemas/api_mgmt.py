"""API 管理 schema（迭代 13 / 020）。

红线：请求侧 password 只进不出；响应侧 Out 模型永远不含 password_enc 字段。
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, field_validator

CODE_PATTERN = r"^[a-z0-9-]{2,64}$"


AUTH_MODES = ("k3cloud", "m10cloud")


class ConnectorIn(BaseModel):
    """新建接入程序。password 可选（留空后补），填了即 DPAPI 加密入库。"""

    name: str = Field(min_length=1, max_length=100)
    code: str = Field(pattern=CODE_PATTERN)
    base_url: str = Field(min_length=1, max_length=500)
    auth_mode: str = Field(default="k3cloud")
    acct_id: Optional[str] = Field(default=None, max_length=100)
    username: Optional[str] = Field(default=None, max_length=128)
    password: Optional[str] = Field(default=None, max_length=128)
    description: Optional[str] = Field(default=None, max_length=500)
    enabled: bool = True

    @field_validator("auth_mode")
    @classmethod
    def _check_auth_mode(cls, v: str) -> str:
        if v not in AUTH_MODES:
            raise ValueError(f"auth_mode 仅允许 {'/'.join(AUTH_MODES)}")
        return v

    @field_validator("base_url")
    @classmethod
    def _check_base_url(cls, v: str) -> str:
        if not v.lower().startswith(("http://", "https://")):
            raise ValueError("base_url 必须以 http:// 或 https:// 开头")
        return v.rstrip("/")


class ConnectorUpdateIn(BaseModel):
    """编辑接入程序（无 code；password 留空=保持不变，非空=重置，同 datasource D5 口径）。"""

    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    base_url: Optional[str] = Field(default=None, min_length=1, max_length=500)
    auth_mode: Optional[str] = None
    acct_id: Optional[str] = Field(default=None, max_length=100)
    username: Optional[str] = Field(default=None, max_length=128)
    password: Optional[str] = Field(default=None, max_length=128)
    description: Optional[str] = Field(default=None, max_length=500)
    enabled: Optional[bool] = None

    @field_validator("base_url")
    @classmethod
    def _check_base_url(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        if not v.lower().startswith(("http://", "https://")):
            raise ValueError("base_url 必须以 http:// 或 https:// 开头")
        return v.rstrip("/")

    @field_validator("auth_mode")
    @classmethod
    def _check_auth_mode(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        if v not in AUTH_MODES:
            raise ValueError(f"auth_mode 仅允许 {'/'.join(AUTH_MODES)}")
        return v


class EndpointIn(BaseModel):
    """新建接口调用定义。params_json 合法 JSON：k3cloud=位置参数数组；m10cloud=JSON 对象模板。"""

    connector_id: int
    name: str = Field(min_length=1, max_length=100)
    path: str = Field(min_length=1, max_length=500)
    params_json: Optional[str] = Field(default=None, max_length=8000)
    description: Optional[str] = Field(default=None, max_length=500)
    enabled: bool = True

    @field_validator("params_json")
    @classmethod
    def _check_params_json(cls, v: Optional[str]) -> Optional[str]:
        if v is None or v == "":
            return v
        try:
            parsed = json.loads(v)
        except Exception as exc:
            raise ValueError("params_json 不是合法 JSON") from exc
        if not isinstance(parsed, (list, dict)):
            raise ValueError("params_json 必须是 JSON 数组（kdsvc 位置参数）或 JSON 对象（m10cloud 模板）")
        return v


class EndpointUpdateIn(BaseModel):
    """编辑接口调用定义（无 connector_id；变更走 PUT 全字段可选）。"""

    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    path: Optional[str] = Field(default=None, min_length=1, max_length=500)
    params_json: Optional[str] = Field(default=None, max_length=8000)
    description: Optional[str] = Field(default=None, max_length=500)
    enabled: Optional[bool] = None

    @field_validator("params_json")
    @classmethod
    def _check_params_json(cls, v: Optional[str]) -> Optional[str]:
        if v is None or v == "":
            return v
        try:
            parsed = json.loads(v)
        except Exception as exc:
            raise ValueError("params_json 不是合法 JSON") from exc
        if not isinstance(parsed, (list, dict)):
            raise ValueError("params_json 必须是 JSON 数组（kdsvc 位置参数）或 JSON 对象（m10cloud 模板）")
        return v


class GrantIn(BaseModel):
    """用户-接口授权绑定。"""

    user_id: int
    endpoint_id: int


class ExecuteIn(BaseModel):
    """执行接口请求。overrides：{{占位符}} → 值 替换表（值全部字符串化）。"""

    overrides: Optional[Dict[str, str]] = None


class ConnectorOut(BaseModel):
    """接入程序响应（红线：无 password_enc）。"""

    id: int
    name: str
    code: str
    base_url: str
    auth_mode: str = "k3cloud"
    acct_id: Optional[str] = None
    username: Optional[str] = None
    has_password: bool = False
    description: Optional[str] = None
    enabled: bool = True
    endpoint_count: int = 0
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class EndpointOut(BaseModel):
    """接口定义响应（含所属接入程序摘要）。"""

    id: int
    connector_id: int
    connector_name: Optional[str] = None
    name: str
    path: str
    params_json: Optional[str] = None
    description: Optional[str] = None
    enabled: bool = True
    grant_count: int = 0
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class GrantOut(BaseModel):
    """授权行响应。"""

    id: int
    user_id: int
    username: Optional[str] = None
    endpoint_id: int
    endpoint_name: Optional[str] = None
    created_at: Optional[str] = None


class ExecuteOut(BaseModel):
    """执行响应：success=星空业务层 IsSuccess；data 原样透出（列表查询为二维数组）。"""

    success: bool
    latency_ms: int = 0
    message: Optional[str] = None
    data: Optional[Any] = None
