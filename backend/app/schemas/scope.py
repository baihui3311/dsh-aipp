"""数据范围 schema（迭代 10 / T15，契约 §7.3，R10-22）。

scope_values 异构：stock=仓库内码字符串数组；dept=部门 id 整数数组。
类型成员校验在服务层按 scope_type 分派（stock 全 str / dept 全 int）。
"""
from __future__ import annotations

from typing import List, Union

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr


class ScopeBindIn(BaseModel):
    """PUT /users/{id}/data-scopes 请求（覆盖式；空数组=解绑等价 DELETE）。

    extra="forbid"：未声明入参一律 40001（自由入参红线顺延，共享约定 17）。
    """

    model_config = ConfigDict(extra="forbid")

    datasource_id: StrictInt
    scope_type: str = Field(pattern=r"^(stock|dept)$")
    scope_values: List[Union[StrictStr, StrictInt]] = Field(default_factory=list, max_length=500)
