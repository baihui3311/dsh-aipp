"""API 连接与同步作业请求载荷（2026-12-05）。

红线：password/token 只进不出；出参由服务层显式白名单装配（不含 conn_json_encrypted）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

CODE_PATTERN = r"^[a-z][a-z0-9_]{1,63}$"


class ConnIn(BaseModel):
    """新建 API 连接（内部落 datasource type='api'）。"""

    name: str = Field(min_length=1, max_length=64)
    code: str = Field(pattern=CODE_PATTERN)
    base_url: str = Field(min_length=8, max_length=500)
    auth_type: str = Field(default="none")
    username: Optional[str] = Field(default=None, max_length=128)
    password: Optional[str] = Field(default=None, max_length=512)
    remark: Optional[str] = Field(default=None, max_length=200)
    headers: Optional[Dict[str, str]] = None
    insecure: bool = False
    table_prefix: Optional[str] = Field(default=None, max_length=64)
    write_mode: str = Field(default="replace")
    empty_protect: bool = True


class ConnUpdateIn(BaseModel):
    """编辑 API 连接（password 缺省/空=保持原值，非空=重置）。"""

    name: Optional[str] = Field(default=None, min_length=1, max_length=64)
    base_url: Optional[str] = Field(default=None, min_length=8, max_length=500)
    auth_type: Optional[str] = None
    username: Optional[str] = Field(default=None, max_length=128)
    password: Optional[str] = Field(default=None, max_length=512)
    remark: Optional[str] = Field(default=None, max_length=200)
    headers: Optional[Dict[str, str]] = None
    insecure: Optional[bool] = None
    table_prefix: Optional[str] = Field(default=None, max_length=64)
    write_mode: Optional[str] = None
    empty_protect: Optional[bool] = None


class JobIn(BaseModel):
    """新建同步作业。"""

    datasource_id: int
    code: str = Field(pattern=CODE_PATTERN)
    name: str = Field(min_length=1, max_length=64)
    path: str = Field(min_length=1, max_length=300)
    method: str = Field(default="GET", description="GET / POST")
    body: Optional[Dict[str, Any]] = Field(default=None, description="POST 请求体模板（{{page}}/{{size}}/{{watermark}} 占位）")
    description: Optional[str] = Field(default=None, max_length=500)
    query: Optional[Dict[str, Any]] = None
    rows_path: Optional[str] = Field(
        default=None, max_length=120,
        description="行集点分路径，相对原始响应体（如 data.items）；留空自动识别；路径取不到值会报错而非落 0 行",
    )
    page_mode: str = Field(default="none")
    page_param: Optional[Dict[str, Any]] = None
    target_table: Optional[str] = Field(default=None, max_length=64)
    columns: Optional[List[Dict[str, Any]]] = None
    write_mode: Optional[str] = None
    pk_columns: Optional[List[str]] = None
    watermark_column: Optional[str] = Field(default=None, max_length=120)
    empty_protect: Optional[bool] = None
    max_rows: int = Field(default=50000, ge=1)
    interval_minutes: int = Field(default=60, ge=0, le=7 * 24 * 60)
    enabled: bool = True


class JobUpdateIn(BaseModel):
    """编辑同步作业（code 不可改；水位由系统维护，不接受手工提交）。"""

    name: Optional[str] = Field(default=None, min_length=1, max_length=64)
    description: Optional[str] = Field(default=None, max_length=500)
    path: Optional[str] = Field(default=None, min_length=1, max_length=300)
    method: Optional[str] = Field(default=None, description="GET / POST")
    body: Optional[Dict[str, Any]] = Field(default=None, description="POST 请求体模板（{{page}}/{{size}}/{{watermark}} 占位）")
    query: Optional[Dict[str, Any]] = None
    rows_path: Optional[str] = Field(default=None, max_length=120)
    page_mode: Optional[str] = None
    page_param: Optional[Dict[str, Any]] = None
    target_table: Optional[str] = Field(default=None, max_length=64)
    columns: Optional[List[Dict[str, Any]]] = None
    write_mode: Optional[str] = None
    pk_columns: Optional[List[str]] = None
    watermark_column: Optional[str] = Field(default=None, max_length=120)
    empty_protect: Optional[bool] = None
    max_rows: Optional[int] = Field(default=None, ge=1)
    interval_minutes: Optional[int] = Field(default=None, ge=0, le=7 * 24 * 60)
    enabled: Optional[bool] = None


class ToggleIn(BaseModel):
    enabled: bool


class SnapshotIn(BaseModel):
    webapp_id: int
    row_limit: int = Field(default=500, ge=1, le=500)


class DryRunIn(BaseModel):
    """未保存作业的试运行（试运行按钮在保存前即可用）。"""

    datasource_id: Optional[int] = None
    code: Optional[str] = Field(default=None, pattern=CODE_PATTERN)
    name: Optional[str] = None
    path: Optional[str] = None
    method: Optional[str] = Field(default=None, description="GET / POST（ERP 取数接口多为 POST）")
    body: Optional[Dict[str, Any]] = Field(
        default=None,
        description='POST 请求体模板，值可用 {{page}}/{{size}}/{{offset}}/{{cursor}}/{{watermark}} 占位；'
                    '整段就是一个占位符时按原类型注入（如 "pageIndex": "{{page}}" → 数字）',
    )
    query: Optional[Dict[str, Any]] = None
    rows_path: Optional[str] = None
    page_mode: Optional[str] = None
    page_param: Optional[Dict[str, Any]] = None
    target_table: Optional[str] = None
    columns: Optional[List[Dict[str, Any]]] = None
    write_mode: Optional[str] = None
    pk_columns: Optional[List[str]] = None
    watermark_column: Optional[str] = None
    watermark_value: Optional[str] = None
    max_rows: Optional[int] = Field(default=None, ge=1)
    max_preview: int = Field(default=20, ge=1, le=200)
