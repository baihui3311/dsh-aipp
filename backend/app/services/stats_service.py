"""统计服务（发布台新口径，FE-16）：发布趋势 / 分类分布 / 工具调用 / 知识库规模。

数据源：publish_log（发布审计）+ tool_call_log（MCP·HTTP 工具计量）+ kb 三表计数。
聚合一律 SQL 层 GROUP BY（沿用旧 stats「禁应用层逐行累加」纪律）；时间口径 UTC。
"""
from __future__ import annotations

import logging

from typing import Any, Dict, List

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services import kb_embedding_service

__all__ = ["dashboard"]

logger = logging.getLogger(__name__)


def dashboard(db: Session, *, days: int = 14) -> Dict[str, Any]:
    out: Dict[str, Any] = {"days": days}
    # —— 发布趋势（近 N 天，publish_log 按日）——
    try:
        rows = db.execute(text(
            "SELECT date(created_at) AS d, COUNT(*) AS n FROM publish_log "
            "WHERE created_at >= datetime('now', :off) GROUP BY date(created_at) ORDER BY d"
        ), {"off": f"-{days - 1} days"}).all()
        by_day = {str(r[0]): int(r[1]) for r in rows}
        import datetime as _dt
        today = _dt.date.today()
        daily = []
        for i in range(days):
            d = (today - _dt.timedelta(days=days - 1 - i)).isoformat()
            daily.append({"date": d, "count": by_day.get(d, 0)})
        out["publish"] = {"daily": daily,
                          "total_entries": int(db.execute(text(
                              "SELECT COUNT(*) FROM app_entry WHERE tenant_id = 1")).scalar() or 0),
                          "published": int(db.execute(text(
                              "SELECT COUNT(*) FROM app_entry WHERE tenant_id = 1 AND publish_status = 'published'")).scalar() or 0),
                          "by_category": [
                              {"name": str(r[0]), "count": int(r[1])}
                              for r in db.execute(text(
                                  "SELECT COALESCE(c.name,'未分类') AS name, COUNT(*) FROM app_entry e "
                                  "LEFT JOIN app_category c ON c.id = e.category_id "
                                  "WHERE e.tenant_id = 1 AND e.publish_status='published' "
                                  "GROUP BY c.id ORDER BY COUNT(*) DESC")).all()
                          ]}
    except Exception:
        logger.exception("stats publish 块失败")
        out["publish"] = {"daily": [], "total_entries": 0, "published": 0, "by_category": []}
    # —— 工具调用 TOP（近 7 天，tool_call_log）——
    try:
        top = db.execute(text(
            "SELECT tool, COUNT(*) AS calls, "
            "CAST(ROUND(100.0 * SUM(ok) / COUNT(*), 1) AS INT) AS ok_rate "
            "FROM tool_call_log WHERE created_at >= datetime('now', '-6 days') "
            "GROUP BY tool ORDER BY calls DESC LIMIT 8")).all()
        calls7d = int(db.execute(text(
            "SELECT COUNT(*) FROM tool_call_log WHERE created_at >= datetime('now', '-6 days')")).scalar() or 0)
        ok7d = int(db.execute(text(
            "SELECT COUNT(*) FROM tool_call_log WHERE created_at >= datetime('now', '-6 days') AND ok = 1")).scalar() or 0)
        out["tools"] = {"top": [{"tool": str(r[0]), "calls": int(r[1]), "ok_rate": r[2]} for r in top],
                        "calls7d": calls7d,
                        "ok_rate": (round(100.0 * ok7d / calls7d, 1) if calls7d else None)}
    except Exception:
        logger.exception("stats tools 块失败")
        out["tools"] = {"top": [], "calls7d": 0, "ok_rate": None}
    # —— 知识库规模 ——
    try:
        out["knowledge"] = {
            "bases": int(db.execute(text("SELECT COUNT(*) FROM kb_base WHERE tenant_id = 1")).scalar() or 0),
            "docs": int(db.execute(text("SELECT COUNT(*) FROM kb_doc WHERE tenant_id = 1")).scalar() or 0),
            "chunks": int(db.execute(text("SELECT COUNT(*) FROM kb_chunk WHERE tenant_id = 1")).scalar() or 0),
            "embedding": "ready" if kb_embedding_service.embedding_service.check_ready() else "degraded",
        }
    except Exception:
        logger.exception("stats knowledge 块失败")
        out["knowledge"] = {"bases": 0, "docs": 0, "chunks": 0, "embedding": "degraded"}
    return out


def system_info(db: Session) -> Dict[str, Dict[str, str]]:
    """FE-12 系统信息（只读六宫格数据）。"""
    from app.core.config import settings
    from pathlib import Path
    db_path = Path(settings.app_db_path or "data/m10agent.db")
    size_mb = round(db_path.stat().st_size / 1024 / 1024, 1) if db_path.exists() else 0
    tables = int(db.execute(text(
        "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")).scalar() or 0)
    try:
        ready = kb_embedding_service.embedding_service.check_ready()
    except Exception:
        ready = False
    try:
        ds_total = int(db.execute(text("SELECT COUNT(*) FROM datasource WHERE tenant_id = 1")).scalar() or 0)
    except Exception:
        ds_total = 0
    return {
        "应用库": {"value": "SQLite · WAL", "detail": f"{db_path} · {size_mb} MB · {tables} 表 · busy_timeout=5000"},
        "版本": {"value": f"发布台 {settings.app_version}（publisher）",
                 "detail": "源 2e83c2e · schema rev 075"},
        "嵌入模型": {"value": "bge-m3 已就绪" if ready else "未就绪（降级关键词）",
                     "detail": str(getattr(settings, "kb_embedding_model_dir", "") or "models/bge-m3")},
        "DSH 挂载": {"value": "stdio 由 DSH 宿主拉起",
                     "detail": "serverName=m10 · 14 工具 + resources · timeout=300s"},
        "数据源": {"value": f"{ds_total} 个已配置", "detail": "连通状态见数据源页最近测试列"},
        "DPAPI": {"value": "当前用户上下文", "detail": "init_db 与服务同为登录账户；换账户需重录口令"},
    }
