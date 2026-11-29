"""同步方案 Pydantic 模型（迭代 15 改版 / 030）。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class SyncSchemeCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    code: str = Field(min_length=2, max_length=64)
    description: Optional[str] = Field(default=None, max_length=500)
    source_type: str = Field(min_length=1, max_length=20)
    datasource_id: Optional[int] = None
    object_name: Optional[str] = Field(default=None, max_length=200)
    column_map: Optional[Dict[str, Any]] = None
    enabled: bool = True


class SyncSchemeUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    code: Optional[str] = Field(default=None, min_length=2, max_length=64)
    description: Optional[str] = Field(default=None, max_length=500)
    datasource_id: Optional[int] = None
    object_name: Optional[str] = Field(default=None, max_length=200)
    column_map: Optional[Dict[str, Any]] = None
    enabled: Optional[bool] = None


class SyncSchemeRun(BaseModel):
    usernames: List[str] = Field(min_length=1)


class DataPermSchemeCreate(BaseModel):
    """数据权限同步方案新建（032）：datasource 型 code 必须与既有用户同步方案对齐。"""

    name: str = Field(min_length=1, max_length=100)
    code: str = Field(min_length=2, max_length=64)
    description: Optional[str] = Field(default=None, max_length=500)
    source_type: str = Field(min_length=1, max_length=20)
    datasource_id: Optional[int] = None
    enabled: bool = True


class DataPermSchemeUpdate(BaseModel):
    code: Optional[str] = Field(default=None, min_length=2, max_length=64)
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    description: Optional[str] = Field(default=None, max_length=500)
    datasource_id: Optional[int] = None
    enabled: Optional[bool] = None
