"""应用目录元数据 ORM 模型（4 张表，5.3 节）：app_category / app_entry / app_menu / app_quick_action。

visibility_json 三形态（7.3）：{"mode":"all"} / {"mode":"roles","role_codes":[...]} /
{"mode":"all_except","exclude_role_codes":[...]}，由 catalog_service 解析。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, Boolean, NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class AppCategory(Base):
    """业务分类（一级手风琴）。icon_svg 存 SVG 内部元素标记，前端包 viewBox。

    迭代 12（014 DDL）：group_code 分组——NULL=业务分类默认组，
    'ai-brain'=AI大脑组（运营/PMC/成本）；前端组序按 group 优先，组内按 sort。
    """

    __tablename__ = "app_category"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    code: Mapped[str] = mapped_column(NVARCHAR(50))
    name: Mapped[str] = mapped_column(NVARCHAR(50))
    icon_svg: Mapped[str] = mapped_column(NVARCHAR(None))
    sort: Mapped[int] = mapped_column(default=0)
    group_code: Mapped[Optional[str]] = mapped_column(NVARCHAR(50), default=None)
    # 042 组织限定（NULL=全集团可见；企业应用菜单按登录用户所属公司过滤）
    group_id: Mapped[Optional[int]] = mapped_column(default=None)
    company_id: Mapped[Optional[int]] = mapped_column(default=None)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)


class AppEntry(Base):
    """智能体上架条目（分类 × 智能体 × 授权）。agent_code 弱关联 agent.code（不建 FK）。

    迭代 6（006 §5.1，PRD D1/D6-13）应用化包装层 5 列：NULL=回落 agent 定义
    （覆盖语义服务端 COALESCE，前端零分支）；tools_enabled=0 为「纯对话应用」
    闸口（D6-12：该入口永不发工具，与 owner 有无 datasource:read 无关）。
    存量行全 NULL+tools_enabled=1（DEFAULT 回填）→ 渲染零漂移（A1⑥）。
    """

    __tablename__ = "app_entry"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    category_id: Mapped[int] = mapped_column()
    agent_code: Mapped[str] = mapped_column(NVARCHAR(64))
    sort: Mapped[int] = mapped_column(default=0)
    visibility_json: Mapped[str] = mapped_column(NVARCHAR(None), default='{"mode":"all"}')
    publish_status: Mapped[str] = mapped_column(NVARCHAR(20), default="draft")
    datasource_id: Mapped[Optional[int]] = mapped_column(default=None)     # 预留：迭代 3
    published_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    # ---- 迭代 6 应用化扩列（006 §5.1）----
    display_name: Mapped[Optional[str]] = mapped_column(NVARCHAR(100), default=None)
    icon_svg: Mapped[Optional[str]] = mapped_column(NVARCHAR(None), default=None)
    welcome_prompt: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    preset_prompts_json: Mapped[Optional[str]] = mapped_column(NVARCHAR(None), default=None)
    tools_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # 迭代 15（037 扩列）：应用条目维度对话框显示闸（企业应用态输入卡渲染；
    # 通用类-通用智能体条目不受此闸约束恒显示；与 sys_user 用户闸双闸相交）
    chat_input_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # ---- 075 发布台扩列（功能设计报告最终版 §六）----
    kind: Mapped[str] = mapped_column(NVARCHAR(20), default="agent")   # agent/webapp/app/board
    webapp_id: Mapped[Optional[int]] = mapped_column(BigInteger, default=None)  # 弱引用 webapp.id
    source: Mapped[Optional[str]] = mapped_column(NVARCHAR(20), default=None)   # m10-legacy / dsh-session / ui
    description: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)


class AppMenu(Base):
    """菜单（panel: app=企业应用面板 / dev=开发面板 / sys=用户管理区，D-7）。"""

    __tablename__ = "app_menu"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    panel: Mapped[str] = mapped_column(NVARCHAR(10))
    code: Mapped[str] = mapped_column(NVARCHAR(50))
    name: Mapped[str] = mapped_column(NVARCHAR(50))
    icon_svg: Mapped[Optional[str]] = mapped_column(NVARCHAR(None), default=None)
    route: Mapped[Optional[str]] = mapped_column(NVARCHAR(200), default=None)
    section: Mapped[int] = mapped_column(default=1)
    sort: Mapped[int] = mapped_column(default=0)
    badge_source: Mapped[Optional[str]] = mapped_column(NVARCHAR(50), default=None)
    permission_code: Mapped[Optional[str]] = mapped_column(NVARCHAR(100), default=None)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)


class AppQuickAction(Base):
    """首页快捷操作。action_json 本期唯一形态 {"type":"fill_input","text":"…"}。"""

    __tablename__ = "app_quick_action"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    code: Mapped[str] = mapped_column(NVARCHAR(50))
    name: Mapped[str] = mapped_column(NVARCHAR(50))
    icon_svg: Mapped[Optional[str]] = mapped_column(NVARCHAR(None), default=None)
    action_json: Mapped[str] = mapped_column(NVARCHAR(None))
    sort: Mapped[int] = mapped_column(default=0)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)


class AppUserCategory(Base):
    """用户分类可见授权（039，分类管理批次）。

    allow-list 语义：某用户存在授权行 = 企业应用态仅见所列分类；无任何行 = 见全部。
    category_code 弱关联 app_category.code（不建 FK，改名保 code 不动；删分类时服务层
    级联清理授权行）。admin（持 catalog:manage）运行期豁免过滤。
    """

    __tablename__ = "app_user_category"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    user_id: Mapped[int] = mapped_column()
    category_code: Mapped[str] = mapped_column(NVARCHAR(50))
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
