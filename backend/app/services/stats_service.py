"""统计服务（发布台新口径，P3 实现 FE-16）。

旧 llm_call_log 计量口径随自有对话下线废弃；新数据源：
- 发布趋势/分类分布：publish_log（P2 起积累）
- 工具调用：tool_call_log（薄壳与工具路由轻量计量）
- 知识库规模与嵌入健康：复用旧迭代 7 knowledge 区块逻辑（P3 恢复）
- 系统健康：system-info（FE-12）复用
本模块当前为占位：P3 按《系统功能设计报告（最终版）》FE-16 实装 dashboard()。
"""
from __future__ import annotations

from typing import Any, Dict

from sqlalchemy.orm import Session

__all__ = ["dashboard"]


def dashboard(db: Session, *, days: int = 14) -> Dict[str, Any]:
    """统计大屏聚合（P3 实装：发布趋势/分类分布/工具 TOP/系统健康）。"""
    return {"days": days, "sections": {}}
