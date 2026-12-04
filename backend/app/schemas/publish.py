"""发布台 schema（gallery / publish-entries / publish-logs）。"""
from __future__ import annotations

from typing import Any, List, Optional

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
    data: Optional[Any] = Field(None, description="数据快照（JSON，≤1MB）；kind≠agent 时有效，写 webapp_file[data]，页面经 /latest+/files/data 消费")


class PublishUpdateIn(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    kind: Optional[str] = Field(None, description="类别（agent/webapp/app/board），改的是分类口径，不动 agent_code/webapp_id 产物关联")
    category_code: Optional[str] = None
    icon_svg: Optional[str] = None
    sort: Optional[int] = None
    html: Optional[str] = None
    data: Optional[Any] = Field(None, description="数据快照（JSON，≤1MB）；仅 webapp/app/board 有 webapp_id 时有效，只刷数据不动 HTML")
    status: Optional[str] = None
