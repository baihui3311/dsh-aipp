"""数据 API schema（043）。

红线：无密码类字段；params_json 服务端派生（视图列白名单 / 模板 params_json 快照），
入参只收参数声明子集；code 保存后不可改（UpdateIn 无 code 字段）。
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, field_validator

CODE_PATTERN = r"^[a-z0-9][a-z0-9_-]{1,63}$"
_CODE_RE = re.compile(CODE_PATTERN)
_MAX_ROWS_HARD_CAP = 1000


class DataApiParamIn(BaseModel):
    """参数声明（open 端点入参契约的最小集）。"""

    name: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    type: str = Field(default="string")          # string | int | float | bool | date
    required: bool = False
    desc: Optional[str] = Field(default=None, max_length=200)
    from_column: Optional[str] = Field(default=None, max_length=200)  # 视图列过滤白名单来源列


class DataApiIn(BaseModel):
    """新建数据 API（管理面手工新建与 save_data_api 工具同一服务函数）。"""

    name: str = Field(min_length=1, max_length=64)
    code: str = Field(pattern=CODE_PATTERN)
    description: Optional[str] = Field(default=None, max_length=500)
    source_type: str  # view | template
    datasource_id: int = Field(ge=1)
    view_id: Optional[int] = Field(default=None, ge=1)
    template_id: Optional[int] = Field(default=None, ge=1)
    template_code: Optional[str] = Field(default=None, max_length=64)  # 工具入参侧按 code 定位模板
    params: List[DataApiParamIn] = Field(default_factory=list)
    method: str = "GET"
    max_rows: int = Field(default=100, ge=1, le=_MAX_ROWS_HARD_CAP)
    expire_at: Optional[datetime] = None

    @field_validator("source_type")
    @classmethod
    def _check_source(cls, v: str) -> str:
        if v not in ("view", "template"):
            raise ValueError("source_type 仅允许 view/template")
        return v

    @field_validator("method")
    @classmethod
    def _check_method(cls, v: str) -> str:
        if v not in ("GET", "POST"):
            raise ValueError("method 仅允许 GET/POST")
        return v


class DataApiUpdateIn(BaseModel):
    """编辑（code/source_type/绑定对象不可改；参数声明变更 → 服务层回 pending）。"""

    name: Optional[str] = Field(default=None, min_length=1, max_length=64)
    description: Optional[str] = Field(default=None, max_length=500)
    params: Optional[List[DataApiParamIn]] = None
    method: Optional[str] = None
    max_rows: Optional[int] = Field(default=None, ge=1, le=_MAX_ROWS_HARD_CAP)
    expire_at: Optional[datetime] = None

    @field_validator("method")
    @classmethod
    def _check_method(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in ("GET", "POST"):
            raise ValueError("method 仅允许 GET/POST")
        return v


class DataApiReviewIn(BaseModel):
    """审核（字段名 action，与技能审核同口径）。"""

    action: str
    note: Optional[str] = Field(default=None, max_length=500)

    @field_validator("action")
    @classmethod
    def _check_action(cls, v: str) -> str:
        if v not in ("approve", "reject"):
            raise ValueError("action 仅允许 approve/reject")
        return v


class DataApiGrantsIn(BaseModel):
    """授权用户全量覆盖（空数组=清空）。"""

    user_ids: List[int] = Field(default_factory=list)


class DataApiOut(BaseModel):
    id: int
    code: str
    name: str
    description: Optional[str] = None
    source_type: str
    datasource_id: int
    datasource_name: Optional[str] = None
    view_id: Optional[int] = None
    view_name: Optional[str] = None
    template_id: Optional[int] = None
    template_code: Optional[str] = None
    params: List[Dict[str, Any]] = Field(default_factory=list)
    method: str
    max_rows: int
    status: str
    review_note: Optional[str] = None
    created_source: str
    expire_at: Optional[str] = None
    invoke_count: int
    last_invoked_at: Optional[str] = None
    grant_count: int = 0
    endpoint: str
    created_by: Optional[int] = None
    updated_at: Optional[str] = None
