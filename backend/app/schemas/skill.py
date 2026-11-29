"""技能 schema（迭代 10 / T05，契约 §7.4）。

仅入参模型（出参由服务层组 dict，kb 先例）；时间字段服务层 iso_z 转换。
"""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


class SkillReviewIn(BaseModel):
    """审核请求（POST /skills/{id}/review）。"""

    action: str = Field(pattern="^(approve|reject)$")
    comment: Optional[str] = Field(default=None, max_length=500)


class SkillDraftFromMessageIn(BaseModel):
    """对话沉淀草稿请求（POST /skills/draft-from-message，R10-18 P1）。"""

    message_id: int = Field(ge=1)
    name: Optional[str] = Field(default=None, max_length=50)
    description: Optional[str] = Field(default=None, max_length=500)
