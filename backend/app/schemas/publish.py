"""发布台 schema（gallery / publish-entries / publish-logs）。"""
from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field


class PublishIn(BaseModel):
    """app_publish 入参（MCP 工具与 HTTP 共用）。"""

    kind: str = Field(..., description="agent/webapp/app/board")
    title: str
    description: Optional[str] = None
    category_code: Optional[str] = None
    html: Optional[str] = None
    prompt_preset: Optional[List[str]] = None
    welcome_prompt: Optional[str] = None
    icon_svg: Optional[str] = None


class PublishUpdateIn(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    kind: Optional[str] = Field(None, description="类别（agent/webapp/app/board），改的是分类口径，不动 agent_code/webapp_id 产物关联")
    category_code: Optional[str] = None
    icon_svg: Optional[str] = None
    sort: Optional[int] = None
    html: Optional[str] = None
    status: Optional[str] = None
