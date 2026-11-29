"""应用发布 schema（迭代 6 / 契约 §7.3）：AppCreateIn / AppUpdateIn / AppOut / VisibilityIn。

- 定义（agent)/分发（app_entry）两层分离（PRD D1）：一智能体可多条目；创建即 draft
- visibility 两模式：{"mode":"all"} / {"mode":"roles","role_ids":[...]}——
  role_ids 由服务层翻译为 role_codes 存 visibility_json（既有 catalog 解析零改动，D6-13）
- preset_prompts ≤4 条且每条 ≤50 字（服务层校验 40001；库内 CK_ae_preset_json 兜 ISJSON）
- 覆盖语义（D6-13）：display_name/icon_svg/welcome_prompt/preset_prompts 留空=回落 agent 定义
"""
from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field, field_validator

# 预置提示词护栏（契约 §7.3：≤4 条且每条 ≤50 字，非法 40001）
PRESET_PROMPTS_MAX_COUNT = 4
PRESET_PROMPT_MAX_CHARS = 50


class VisibilityIn(BaseModel):
    """可见性入参（两模式；roles 模式 role_ids 服务层翻译 role_codes，存在性校验 40001）。"""

    mode: str = Field(default="all")
    role_ids: Optional[List[int]] = Field(default=None)

    @field_validator("mode")
    @classmethod
    def _mode_domain(cls, value: str) -> str:
        if value not in ("all", "roles"):
            raise ValueError("visibility.mode 仅支持 all / roles")
        return value


class AppCreateIn(BaseModel):
    """发布为应用请求（POST /apps；创建即 publish_status='draft'）。"""

    agent_code: str = Field(min_length=1, max_length=64)
    category_id: int
    display_name: Optional[str] = Field(default=None, max_length=100)
    icon_svg: Optional[str] = Field(default=None)
    welcome_prompt: Optional[str] = Field(default=None, max_length=500)
    preset_prompts: Optional[List[str]] = Field(default=None)
    tools_enabled: bool = True
    # 迭代 15（037）：应用条目维度对话框显示闸（false=企业应用态隐藏输入卡；
    # 通用类-通用智能体条目前端恒显示，不受此值约束）
    chat_input_enabled: bool = True
    visibility: VisibilityIn = Field(default_factory=VisibilityIn)
    sort: int = 0

    @field_validator("preset_prompts")
    @classmethod
    def _preset_prompts_guard(cls, value: Optional[List[str]]) -> Optional[List[str]]:
        if value is None:
            return value
        if len(value) > PRESET_PROMPTS_MAX_COUNT:
            raise ValueError(f"预置提示词最多 {PRESET_PROMPTS_MAX_COUNT} 条")
        for item in value:
            if not item or not item.strip():
                raise ValueError("预置提示词不能为空")
            if len(item) > PRESET_PROMPT_MAX_CHARS:
                raise ValueError(f"每条预置提示词不超过 {PRESET_PROMPT_MAX_CHARS} 字")
        return value


class AppUpdateIn(BaseModel):
    """修改应用条目请求（PUT /apps/{id}；全字段替换，draft/published 均可编辑，状态不变）。"""

    agent_code: str = Field(min_length=1, max_length=64)
    category_id: int
    display_name: Optional[str] = Field(default=None, max_length=100)
    icon_svg: Optional[str] = Field(default=None)
    welcome_prompt: Optional[str] = Field(default=None, max_length=500)
    preset_prompts: Optional[List[str]] = Field(default=None)
    tools_enabled: bool = True
    chat_input_enabled: bool = True
    visibility: VisibilityIn = Field(default_factory=VisibilityIn)
    sort: int = 0

    @field_validator("preset_prompts")
    @classmethod
    def _preset_prompts_guard(cls, value: Optional[List[str]]) -> Optional[List[str]]:
        if value is None:
            return value
        if len(value) > PRESET_PROMPTS_MAX_COUNT:
            raise ValueError(f"预置提示词最多 {PRESET_PROMPTS_MAX_COUNT} 条")
        for item in value:
            if not item or not item.strip():
                raise ValueError("预置提示词不能为空")
            if len(item) > PRESET_PROMPT_MAX_CHARS:
                raise ValueError(f"每条预置提示词不超过 {PRESET_PROMPT_MAX_CHARS} 字")
        return value


class VisibilityOut(BaseModel):
    """可见性出参（服务端存储口径：roles 模式为 role_codes，D6-13）。"""

    mode: str
    role_codes: Optional[List[str]] = None


class AppOut(BaseModel):
    """应用条目元素（GET /apps 列表/详情，契约 §7.3）。

    preset_prompts 为服务端解析后的数组（解析失败按 []）；时间字段 ISO 8601 带 Z。
    """

    id: int
    agent_code: str
    agent_name: Optional[str]
    category_id: int
    category_name: Optional[str]
    display_name: Optional[str]
    icon_svg: Optional[str]
    welcome_prompt: Optional[str]
    preset_prompts: List[str] = Field(default_factory=list)
    tools_enabled: bool
    chat_input_enabled: bool = True
    visibility: VisibilityOut
    publish_status: str
    published_at: Optional[str]
    sort: int
    updated_at: Optional[str]
