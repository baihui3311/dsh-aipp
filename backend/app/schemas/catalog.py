"""动态目录 schema（契约 7.3）：CatalogOut / CategoryOut / EntryOut / MenuOut / QuickActionOut / StatsOut。

GET /app-catalog 为前端唯一数据源，按当前用户角色实时组装。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class CatalogUserOut(BaseModel):
    """目录响应中的当前用户卡片（头像首字母/角色徽标）。

    迭代 15（037 additive）：chat_input_enabled=用户维度对话框显示闸（用户管理
    逐人切换），随目录下发供前端应用态输入卡渲染判定；默认 True 存量零漂移。
    """

    id: int
    name: str
    role_label: str
    avatar_text: str
    chat_input_enabled: bool = True


class EntrySkillRef(BaseModel):
    """条目智能体绑定的技能摘要（迭代 11；仅 enabled，供应用入口默认预填「@code+说明」）。"""

    code: str
    name: str
    description: Optional[str] = None


class EntryWebappRef(BaseModel):
    """条目智能体绑定的网页小程序（绑定序首个；供应用欢迎态渲染看板缩略图）。"""

    id: int
    title: str


class EntryOut(BaseModel):
    """智能体条目（分类二级列表元素）。

    迭代 6（D6-13，additive 增量字段）：name=COALESCE(entry.display_name, agent.name)、
    welcome_prompt=COALESCE(entry.welcome_prompt, agent.welcome_prompt)（覆盖语义服务端
    完成，前端零分支）；icon_svg=NULL 前端回落分类图标；preset_prompts=服务端解析
    preset_prompts_json（≤4 条，解析失败按 []）；tools_enabled=纯对话应用闸口（D6-12）。
    存量 general-agent 条目扩列全 NULL → 各字段回落 agent 值，渲染零漂移（A1⑥）。
    迭代 11：skills/webapp 为智能体运行期绑定（不升版本不入快照），additive 下发；
    无绑定 = 空列表/None，存量条目零漂移。
    """

    entry_id: int
    agent_code: str
    name: str
    welcome_prompt: Optional[str]
    sort: int
    icon_svg: Optional[str] = None
    preset_prompts: List[str] = Field(default_factory=list)
    tools_enabled: bool = True
    # 迭代 15（037 additive）：应用条目维度对话框显示闸（false=该条目企业应用态
    # 隐藏输入卡；通用类-通用智能体条目前端恒显示；与用户闸双闸相交）
    chat_input_enabled: bool = True
    skills: List[EntrySkillRef] = Field(default_factory=list)
    webapp: Optional[EntryWebappRef] = None


class CategoryOut(BaseModel):
    """业务分类（一级手风琴，允许空分类渲染空态）。

    迭代 12（additive）：group_code 分组字段——None=业务分类默认组，
    'ai-brain'=AI大脑组；前端组序按 group 优先（AI大脑在上），组内按 sort。
    """

    code: str
    name: str
    icon_svg: str
    sort: int
    group_code: Optional[str] = None
    entries: List[EntryOut] = Field(default_factory=list)


class MenuOut(BaseModel):
    """菜单项（dev/sys 面板通用；badge 为 None 时前端隐藏角标）。"""

    code: str
    name: str
    icon_svg: Optional[str]
    route: Optional[str]
    badge: Optional[int] = None


class MenuSectionOut(BaseModel):
    """dev 面板分组（渲染分隔线）。"""

    section: int
    menus: List[MenuOut] = Field(default_factory=list)


class QuickActionOut(BaseModel):
    """快捷操作（action 为解析后的 JSON 对象，本期唯一形态 fill_input）。"""

    code: str
    name: str
    icon_svg: Optional[str]
    action: Dict[str, Any]


class StatsOut(BaseModel):
    """角标统计（agents=已发布智能体计数；skills 本期无 resolver → None）。"""

    agents: Optional[int]
    skills: Optional[int]


class CatalogOut(BaseModel):
    """GET /app-catalog 响应 data（契约 7.3）。"""

    user: CatalogUserOut
    app_panel: Dict[str, List[CategoryOut]]
    dev_panel: Dict[str, List[MenuSectionOut]]
    sys_panel: Dict[str, List[MenuOut]]
    quick_actions: List[QuickActionOut]
    stats: StatsOut
