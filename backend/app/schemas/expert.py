"""专家中心 schema（迭代 10 / T16，契约 §7.10）。

- persona=SOUL 卡三段（role 角色 / tone 语气风格 / boundary 边界）必填，缺段 40001
- code 规则 `^[a-z0-9][a-z0-9-]{1,49}$`（创建后锁定；PUT 传异值 → 40001，同 agents 口径）
- model_params 入参为 JSON 对象（服务层序列化落 model_params_json；None → NULL）
- skill_ids 元素存在性（skill 表且 review_status='approved'）与 kb_base_id 存在性
  由服务层校验（不存在 40001），schema 层只做形状校验
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, field_validator

# 专家 code 规则（契约 §7.10；列宽 NVARCHAR(50)，40901 重复、40001 非法）
EXPERT_CODE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,49}$")


class ExpertPersonaIn(BaseModel):
    """SOUL 卡三段（契约 §7.10：persona:{role,tone,boundary}，三段必填缺一 40001）。"""

    role: str = Field(min_length=1, max_length=2000)
    tone: str = Field(min_length=1, max_length=2000)
    boundary: str = Field(min_length=1, max_length=2000)


class ExpertCreateIn(BaseModel):
    """新建专家请求（POST /experts；创建即 status='active' + expert_skill 绑定落库）。"""

    code: str = Field(min_length=2, max_length=50)
    name: str = Field(min_length=1, max_length=100)
    persona: ExpertPersonaIn
    system_prompt: str = Field(min_length=1)
    skill_ids: List[int] = Field(default_factory=list)  # 可为空集；元素存在性服务层校验
    kb_base_id: Optional[int] = Field(default=None)
    model_name: Optional[str] = Field(default=None, max_length=100)  # NULL=按通道解析（D10-20）
    model_params: Optional[Dict[str, Any]] = Field(default=None)

    @field_validator("code")
    @classmethod
    def _code_format(cls, value: str) -> str:
        if not EXPERT_CODE_PATTERN.match(value):
            raise ValueError("code 仅允许小写字母/数字/连字符，且以字母或数字开头")
        return value


class ExpertUpdateIn(BaseModel):
    """修改专家请求（PUT /experts/{id}；可编辑字段=除 code 外全部，契约「同上可选」）。

    code 出现在 body 且与现值不同 → 服务层 40001「code 创建后不可修改」；
    与现值相同视为无操作字段（幂等全量表单提交容忍，同 agents 口径）。
    persona/system_prompt/skill_ids 传入即整体替换（expert_skill 先清后绑）。
    """

    code: Optional[str] = Field(default=None, max_length=50)
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    persona: Optional[ExpertPersonaIn] = Field(default=None)
    system_prompt: Optional[str] = Field(default=None, min_length=1)
    skill_ids: Optional[List[int]] = Field(default=None)
    kb_base_id: Optional[int] = Field(default=None)
    model_name: Optional[str] = Field(default=None, max_length=100)
    model_params: Optional[Dict[str, Any]] = Field(default=None)
    status: Optional[str] = Field(default=None, pattern="^(active|disabled)$")


class ExpertSkillItem(BaseModel):
    """专家绑定技能元素（契约 §7.10 skills:[…]）。"""

    id: int
    code: str
    name: str


class ExpertOut(BaseModel):
    """专家列表元素（GET /experts；契约 §7.10 items 结构）。"""

    id: int
    code: str
    name: str
    status: str
    skills: List[ExpertSkillItem]
    kb_base_id: Optional[int]
    model_name: Optional[str]


class ExpertDetailOut(ExpertOut):
    """专家行出参（POST/PUT 返回；列表字段外的可编辑字段一并回显）。

    时间字段：库内 DATETIME2(3) UTC naive，输出 ISO 8601 带 Z（服务层 iso_z 转换）。
    """

    persona: Dict[str, Any]
    system_prompt: str
    model_params: Optional[Dict[str, Any]]
    created_by: Optional[int]
    created_at: Optional[str]
    updated_at: Optional[str]


class ExpertOptionOut(BaseModel):
    """对话专家选择器元素（GET /experts/options，闸 agent:chat；仅 active）。"""

    id: int
    code: str
    name: str
