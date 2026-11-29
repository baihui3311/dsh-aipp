"""结构化产物 ORM 模型（1 张表，迭代 4 / 004 DDL §5.2）：artifact。

口径（D4-6/D4-8/D4-14，拍板②）：
- 本期 kind 恒为 'data_table'（CHECK 枚举预留 chart/report/file）；行数据内嵌
  meta_json（≤100 行），storage_key 预留一律 NULL（不引 MinIO）
- 产生时机 = 工具执行成功即插（message_id 暂 NULL），assistant 消息终态落库后回填
  message_id（正常完成/中断部分落库两分支都回填）；中断时已产出 artifact 保留
- 归属校验经 session → user（D4-8）：FK 全 NO ACTION，会话软删不级联
- MSSQL BIT 列比较一律 `== True`（truncated，迭代 1 踩坑顺延）
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, Boolean, ForeignKey, NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class Artifact(Base):
    """结构化产物。kind: data_table/chart/report/file（本期仅 data_table）。"""

    __tablename__ = "artifact"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    # 归属会话（归属校验经 session → user，D4-8）
    session_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("chat_session.id"))
    # 关联 assistant 消息（终态回填；流进行中为 NULL，D4-6④）
    message_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("chat_message.id"), default=None
    )
    kind: Mapped[str] = mapped_column(NVARCHAR(20), default="data_table")
    title: Mapped[str] = mapped_column(NVARCHAR(200))  # 表格标题=视图/模板中文名
    # 预留（图表/大产物期启用），本期一律 NULL（拍板②）
    storage_key: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    rows_count: Mapped[int] = mapped_column(default=0)
    # 比较一律 == True（踩坑顺延）
    truncated: Mapped[bool] = mapped_column(Boolean, default=False)
    # {"columns":[{name,data_type}],"rows":[[...]]}（≤100 行，行数据内嵌）
    meta_json: Mapped[str] = mapped_column(NVARCHAR(None))
    created_by: Mapped[Optional[int]] = mapped_column(ForeignKey("sys_user.id"), default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
