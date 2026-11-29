"""插件 schema（迭代 10 / T14，契约 §7.9，D10-1 案 A）。

上传为 multipart zip（无请求体模型；出参由服务层组 dict，kb/skill 先例）。
本文件仅落 plugin.json manifest 结构模型——服务层 model_validate 做结构校验，
字段级语义（code/version 形态、contains.skills 非空）在服务层复核，缺项 40001。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel


class PluginContains(BaseModel):
    """manifest.contains：skills 必填（案 A 本期钩子=技能包注册）；connectors 占位。"""

    skills: List[str]
    connectors: Optional[List[str]] = None


class PluginManifest(BaseModel):
    """plugin.json manifest（原文经 ISJSON 约束落 plugin.manifest_json）。"""

    code: str
    name: str
    version: str
    description: Optional[str] = None
    icon: Optional[str] = None  # 目录卡片图标（SVG 内部标记，可选）
    contains: PluginContains
    lifecycle: Optional[Dict[str, Any]] = None  # 生命周期声明占位（本期不实装钩子扩展）
