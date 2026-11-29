"""响应封装 Res[T]{code,message,data} 与分页 Page[T]（契约 7.1）。

时间字段：库内 DATETIME2(3) UTC naive；API 输出 ISO 8601 带 Z（共享约定 2）。
输出 schema 中时间字段一律声明为 str，由服务层用 iso_z() 转换。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Generic, List, Optional, TypeVar

from pydantic import BaseModel

T = TypeVar("T")


class Res(BaseModel, Generic[T]):
    """统一响应封装：成功 code=0；失败由 BizError 处理器输出业务码。"""

    code: int = 0
    message: str = "ok"
    data: Optional[T] = None


class Page(BaseModel, Generic[T]):
    """分页封装。"""

    items: List[T]
    total: int
    page: int
    size: int


def ok(data: Any = None) -> dict:
    """成功响应体快捷构造：{"code":0,"message":"ok","data":data}。"""
    return {"code": 0, "message": "ok", "data": data}


def iso_z(dt: Optional[datetime]) -> Optional[str]:
    """naive UTC datetime → ISO 8601 带 Z（毫秒精度），None 透传。"""
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
