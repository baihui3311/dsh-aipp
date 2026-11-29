"""SQL 模板管理请求/响应 schema（迭代 4 / T03，契约 §7.5，D4-9④）。

红线（共享约定 24/26）：
- sql_text 仅经注册五道关后方可入库（服务层 D4-9 承载，schema 层只做形状校验）
- 审计不复制 SQL 资产（template.create/update 审计 detail 不含 sql_text 全文）
- code ^[a-z0-9-]{2,64}$ 保存后不可改（UpdateIn 无 code 字段，传了忽略——extra=ignore）
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

# 参数类型枚举（D4-9④）
ParamType = Literal["string", "int", "decimal", "date", "datetime"]

PARAM_NAME_PATTERN = r"^[A-Za-z_]\w{0,63}$"
CODE_PATTERN = r"^[a-z0-9-]{2,64}$"


class ParamsDecl(BaseModel):
    """模板参数声明（D4-9④）。pattern 仅 string 类型可用且必须为合法正则。"""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=PARAM_NAME_PATTERN)
    type: ParamType
    required: bool = True
    pattern: Optional[str] = Field(default=None, max_length=500)
    example: Optional[str] = Field(default=None, max_length=200)

    @field_validator("pattern")
    @classmethod
    def _pattern_valid(cls, value: Optional[str]) -> Optional[str]:
        if value is not None:
            try:
                re.compile(value)
            except re.error as exc:
                raise ValueError(f"pattern 不是合法正则：{exc}") from exc
        return value

    @field_validator("pattern")
    @classmethod
    def _pattern_only_string(cls, value: Optional[str], info) -> Optional[str]:
        # 仅 string 类型允许声明 pattern（D4-9④）
        if value is not None and info.data.get("type") not in (None, "string"):
            raise ValueError("pattern 仅 string 类型参数可声明")
        return value


class TemplateIn(BaseModel):
    """新建模板请求（契约 §7.5 POST）。description ≤200 字（作为工具描述下发 LLM）。"""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(pattern=CODE_PATTERN)
    name: str = Field(min_length=1, max_length=128)
    description: Optional[str] = Field(default=None, max_length=200)
    sql_text: str = Field(min_length=1, max_length=8000)
    params: List[ParamsDecl] = Field(default_factory=list, max_length=50)


class TemplateUpdateIn(BaseModel):
    """编辑/启停请求（契约 §7.5 PUT）：无 code 字段（传了忽略，extra=ignore）；
    sql_text/params 变更重跑注册五道关（服务层判定）。"""

    model_config = ConfigDict(extra="ignore")

    name: Optional[str] = Field(default=None, min_length=1, max_length=128)
    description: Optional[str] = Field(default=None, max_length=200)
    sql_text: Optional[str] = Field(default=None, min_length=1, max_length=8000)
    params: Optional[List[ParamsDecl]] = Field(default=None, max_length=50)
    status: Optional[Literal["active", "disabled"]] = None


class TemplateTestIn(BaseModel):
    """测试执行请求：参数键值对（值级强校验在执行管线，D4-10②）。"""

    model_config = ConfigDict(extra="forbid")

    params: Dict[str, Any] = Field(default_factory=dict)


class TemplateOut(BaseModel):
    """模板输出（列表/详情同构，契约 §7.5）。"""

    id: int
    code: str
    name: str
    description: Optional[str]
    sql_text: str
    params: List[Dict[str, Any]]
    status: str
    created_at: Optional[str]
    updated_at: Optional[str]


class TemplateListOut(BaseModel):
    """模板列表封装（全状态，启停管理需要见 disabled 行）。"""

    items: List[TemplateOut]
