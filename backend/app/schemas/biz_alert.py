"""业务预警 schema（036）：列表过滤入参 / 新建入参 / 审核关闭入参。

口径：extra='forbid' 未声明字段由 validation_error_handler 统一 40001；
状态域与 036 DDL CHECK 同域（unaudited/audited、open/closed），越界 40001。
"""
from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field


class AlertItemIn(BaseModel):
    """表体明细行（content 必填；detail 可选长文本）。"""

    content: str = Field(min_length=1, max_length=500)
    detail: Optional[str] = Field(default=None, max_length=8000)


class AlertCreateIn(BaseModel):
    """POST /bizalerts 手工新建（source_type 固定 manual；单号服务层生成）。"""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    summary: Optional[str] = Field(default=None, max_length=500)
    items: List[AlertItemIn] = Field(min_length=1, max_length=100)
    remark: Optional[str] = Field(default=None, max_length=500)


class AlertAuditIn(BaseModel):
    """POST /bizalerts/{id}/audit（unaudited→audited 单向一次性）。"""

    model_config = ConfigDict(extra="forbid")

    remark: Optional[str] = Field(default=None, max_length=500)


class AlertCloseIn(BaseModel):
    """POST /bizalerts/{id}/close（须已审核；open→closed 单向）。"""

    model_config = ConfigDict(extra="forbid")

    remark: Optional[str] = Field(default=None, max_length=500)
