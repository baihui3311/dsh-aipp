"""网页小程序 schema（迭代 11）。

仅入参模型（出参由服务层组 dict，kb/skill 先例）；时间字段服务层 iso_z 转换。
"""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


class WebAppPublishIn(BaseModel):
    """发布请求（POST /webapps，来源=对话报告卡「发布」按钮）。"""

    artifact_id: int = Field(ge=1)
    title: Optional[str] = Field(default=None, max_length=200)
    description: Optional[str] = Field(default=None, max_length=500)


class WebAppUpdateIn(BaseModel):
    """更新请求（PUT /webapps/{id}，重命名/改描述）。"""

    title: Optional[str] = Field(default=None, max_length=200)
    description: Optional[str] = Field(default=None, max_length=500)
