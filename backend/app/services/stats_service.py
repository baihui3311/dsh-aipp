"""用量统计与系统状态服务（迭代 5 / T03，D5-5/D5-6/D5-10，契约 7.2/7.5）。

口径（共享约定 33，A1① 判定基准 D5-5，与附录 C 对账 SQL 逐字段同源）：
- 计量单位=llm_call_log 行数（每次 provider 尝试一行，retry/round 各行独立计入）
- tokens 真实/估算永不分列合并：real=estimated=0 组、est=estimated=1 组，
  各行 COALESCE(tokens,0)；est_ratio=(est_in+est_out)/总 tokens（分母 0 → 0）
- error_count=status='error' 行数；fail_rate=error_count/calls；比率 ROUND(x,3)
  （应用层与对账同式计算，附录 C 注）
- 按日=UTC 日历日（CAST(created_at AS DATE)，与 CONVERT(date,...) 同值，不做本地
  时区换算——页面注明「按 UTC 日期聚合」）；范围 from/to 闭区间日期
  （from 00:00:00 ≤ created_at < to+1 天 00:00:00），跨度 >90 天或起止倒置 → 40001
- 聚合一律 SQL 层一次 GROUP BY 完成（禁应用层逐行累加，杜绝口径漂移，R3 缓释核心）
- dim=user：LEFT JOIN sys_user 取 label=「姓名（用户名）」，删用户兜底「用户#id」
- dim=agent：LEFT JOIN chat_session 取 agent_code，悬挂/NULL 归 key='unknown'
  label='未知'（会话清理后悬挂引用语义诚实，D5-7 定稿）
- tool_calls（P1，dim=day 行内追加）：audit_log action='tool.invoke' 同范围按日
  计数并入（D5-5 同口径两次查询应用层按日期键合并）

系统状态（D5-10）：版本/运行时长/db·redis 连通与延迟/核心 8 表行数快照；
db/redis 任一 down → status='down'、latency_ms=null，接口本身仍 200
（监控页须可见故障，不做 503 自残；/health 的 503 语义不变）。
MSSQL BIT 列比较一律 `== True`（estimated，迭代 1 踩坑顺延）。
迭代 7（§7.6 / T04）：+knowledge 区块——嵌入模型三态（kb_embedding_service.status
同构）/ chunk 总量 / 管道队列计数（pending/parsing）/ 各库 doc·chunk 明细；
db down 时库侧字段 null（接口仍 200，与 tables 快照同口径）。
"""
from __future__ import annotations

import logging
import time
from datetime import date, datetime, time as dt_time, timedelta
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import Date, case, cast, desc, func, literal_column, select, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import utcnow
from app.core.errors import BizCode, BizError
from app.core.redis_client import get_redis
from app.models.artifact import Artifact
from app.models.audit import AuditLog
from app.models.chat import ChatMessage, ChatSession
from app.models.kb import KbBase, KbChunk, KbDoc
from app.models.llm import LlmCallLog
from app.models.rbac import SysUser
from app.models.security import SecurityPolicy
from app.models.template import SqlTemplate
from app.schemas.common import iso_z
from app.services.kb_embedding_service import embedding_service

logger = logging.getLogger(__name__)

_TENANT_ID = 1
DIMS = ("day", "user", "model", "agent", "channel")  # 迭代 10 / §7.11（T09）：+channel
MAX_SPAN_DAYS = 90        # D5-5⑦：跨度 >90 天 → 40001
DEFAULT_SPAN_DAYS = 7     # 契约 7.2：缺省=近 7 天
UNKNOWN_AGENT_KEY = "unknown"
UNKNOWN_CHANNEL_KEY = "unknown"  # T09：channel_code NULL（存量行/未接线期）归「未知」

# D5-10②：核心表行数快照清单（文档定稿 8 表）
_TABLE_SNAPSHOT_MODELS: List[Tuple[str, Any]] = [
    ("sys_user", SysUser),
    ("chat_session", ChatSession),
    ("chat_message", ChatMessage),
    ("llm_call_log", LlmCallLog),
    ("audit_log", AuditLog),
    ("artifact", Artifact),
    ("sql_template", SqlTemplate),
    ("security_policy", SecurityPolicy),
]

# 进程启动锚（uptime 口径=进程启动至今秒数，契约 7.5）
_PROCESS_STARTED_MONO = time.monotonic()


# ---------------------------------------------------------------------------
# 时间范围解析与校验（D5-5⑦）
# ---------------------------------------------------------------------------


def _parse_date(value: str, field: str) -> date:
    """严格 YYYY-MM-DD 解析；非法 → 40001。"""
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d").date()
    except (ValueError, AttributeError):
        raise BizError(BizCode.PARAM_INVALID, f"{field} 日期格式不正确（YYYY-MM-DD）", 400)


def _resolve_range(date_from: Optional[str], date_to: Optional[str]) -> Tuple[date, date]:
    """闭区间日期解析：缺省=近 7 天（UTC）；起止倒置/跨度 >90 天 → 40001。"""
    d_to = _parse_date(date_to, "to") if date_to else utcnow().date()
    d_from = (
        _parse_date(date_from, "from")
        if date_from
        else d_to - timedelta(days=DEFAULT_SPAN_DAYS - 1)
    )
    if d_from > d_to:
        raise BizError(BizCode.PARAM_INVALID, "起始日期不能晚于结束日期", 400)
    if (d_to - d_from).days + 1 > MAX_SPAN_DAYS:
        raise BizError(BizCode.PARAM_INVALID, f"时间跨度不能超过 {MAX_SPAN_DAYS} 天", 400)
    return d_from, d_to


# ---------------------------------------------------------------------------
# 聚合（SQL 层 GROUP BY 一次完成，D5-5 全口径，附录 C 同源）
# ---------------------------------------------------------------------------


def _agg_columns() -> List[Any]:
    """五列聚合 + 调用次数（estimated 分列、tokens NULL 归零、error 计数，附录 C 同式）。

    MSSQL BIT 列比较 `== True`/`== False`（迭代 1 踩坑顺延，noqa: E712 为口径注释）。
    """
    return [
        func.count().label("calls"),
        func.sum(
            case((LlmCallLog.estimated == False, func.coalesce(LlmCallLog.tokens_in, 0)), else_=0)  # noqa: E712
        ).label("tokens_in_real"),
        func.sum(
            case((LlmCallLog.estimated == True, func.coalesce(LlmCallLog.tokens_in, 0)), else_=0)  # noqa: E712
        ).label("tokens_in_est"),
        func.sum(
            case((LlmCallLog.estimated == False, func.coalesce(LlmCallLog.tokens_out, 0)), else_=0)  # noqa: E712
        ).label("tokens_out_real"),
        func.sum(
            case((LlmCallLog.estimated == True, func.coalesce(LlmCallLog.tokens_out, 0)), else_=0)  # noqa: E712
        ).label("tokens_out_est"),
        func.sum(case((LlmCallLog.status == "error", 1), else_=0)).label("error_count"),
    ]


def _base_conditions(ts_from: datetime, ts_to: datetime) -> List[Any]:
    """范围谓词（附录 C 同口径）：tenant_id=1 AND ts_from ≤ created_at < ts_to。"""
    return [
        LlmCallLog.tenant_id == _TENANT_ID,
        LlmCallLog.created_at >= ts_from,
        LlmCallLog.created_at < ts_to,
    ]


def _ratios(calls: int, error_count: int, total_est: int, total_all: int) -> Tuple[float, float]:
    """est_ratio/fail_rate（ROUND(x,3)；分母 0 → 0，D5-5③④）。"""
    est_ratio = round(total_est / total_all, 3) if total_all else 0.0
    fail_rate = round(error_count / calls, 3) if calls else 0.0
    return est_ratio, fail_rate


def _user_label(user_id: int, username: Optional[str], name: Optional[str]) -> str:
    """dim=user label=「姓名（用户名）」；删用户（LEFT JOIN 落空）兜底「用户#id」（D5-5⑥）。"""
    if username is None:
        return f"用户#{user_id}"
    return f"{name}（{username}）"


def _numbers(row: Any) -> Dict[str, int]:
    """聚合行数值规整（空集 SUM 返回 None → 0）。"""
    return {
        "calls": int(row["calls"] or 0),
        "tokens_in_real": int(row["tokens_in_real"] or 0),
        "tokens_in_est": int(row["tokens_in_est"] or 0),
        "tokens_out_real": int(row["tokens_out_real"] or 0),
        "tokens_out_est": int(row["tokens_out_est"] or 0),
        "error_count": int(row["error_count"] or 0),
    }


def _row_out(dim: str, row: Any) -> Dict[str, Any]:
    """聚合行 → 契约 7.2 rows 元素（key/label + 五列 + 比率）。"""
    nums = _numbers(row)
    est_ratio, fail_rate = _ratios(
        nums["calls"],
        nums["error_count"],
        nums["tokens_in_est"] + nums["tokens_out_est"],
        nums["tokens_in_real"] + nums["tokens_in_est"]
        + nums["tokens_out_real"] + nums["tokens_out_est"],
    )
    if dim == "day":
        key: Any = row["key"].isoformat()  # DATE → YYYY-MM-DD（UTC 日历日）
        label = None
    elif dim == "user":
        key = int(row["key"])
        label = _user_label(key, row["username"], row["name"])
    elif dim == "model":
        key = str(row["key"])
        label = None
    else:  # agent
        key = str(row["key"])
        label = "未知" if key == UNKNOWN_AGENT_KEY else None
    return {
        "key": key,
        "label": label,
        "calls": nums["calls"],
        "tokens_in_real": nums["tokens_in_real"],
        "tokens_in_est": nums["tokens_in_est"],
        "tokens_out_real": nums["tokens_out_real"],
        "tokens_out_est": nums["tokens_out_est"],
        "est_ratio": est_ratio,
        "error_count": nums["error_count"],
        "fail_rate": fail_rate,
    }


def _aggregate(db: Session, dim: str, ts_from: datetime, ts_to: datetime) -> List[Dict[str, Any]]:
    """四维度聚合（附录 C.1~C.4 同源；day 按 key 升序，user/model/agent 按 calls 降序）。"""
    conds = _base_conditions(ts_from, ts_to)
    if dim == "day":
        day_col = cast(LlmCallLog.created_at, Date)  # = CONVERT(date, created_at)
        stmt = (
            select(day_col.label("key"), *_agg_columns())
            .where(*conds)
            .group_by(day_col)
            .order_by(day_col)
        )
    elif dim == "user":
        stmt = (
            select(
                LlmCallLog.user_id.label("key"),
                SysUser.username,
                SysUser.name,
                *_agg_columns(),
            )
            .outerjoin(SysUser, SysUser.id == LlmCallLog.user_id)
            .where(*conds)
            .group_by(LlmCallLog.user_id, SysUser.username, SysUser.name)
            .order_by(desc("calls"))
        )
    elif dim == "model":
        stmt = (
            select(LlmCallLog.model.label("key"), *_agg_columns())
            .where(*conds)
            .group_by(LlmCallLog.model)
            .order_by(desc("calls"))
        )
    elif dim == "agent":  # agent：悬挂/NULL 归「未知」（D5-7 定稿，附录 C.4）
        # literal_column 内联字面量而非绑定参数：SQL Server 要求 SELECT 与 GROUP BY
        # 表达式逐字一致（绑定参数会被视为两个不同表达式，报 8120）
        agent_col = func.coalesce(
            ChatSession.agent_code, literal_column(f"N'{UNKNOWN_AGENT_KEY}'")
        )
        stmt = (
            select(agent_col.label("key"), *_agg_columns())
            .outerjoin(ChatSession, ChatSession.id == LlmCallLog.session_id)
            .where(*conds)
            .group_by(agent_col)
            .order_by(desc("calls"))
        )
    else:  # channel（迭代 10 / §7.11，T09）：channel_code 直聚，NULL 归「未知」
        channel_col = func.coalesce(
            LlmCallLog.channel_code, literal_column(f"N'{UNKNOWN_CHANNEL_KEY}'")
        )
        stmt = (
            select(channel_col.label("key"), *_agg_columns())
            .where(*conds)
            .group_by(channel_col)
            .order_by(desc("calls"))
        )
    return [_row_out(dim, row) for row in db.execute(stmt).mappings()]


def _summary(db: Session, ts_from: datetime, ts_to: datetime) -> Dict[str, Any]:
    """汇总行（无 GROUP BY 同式聚合，附录 C.1 注；空范围全 0）。"""
    stmt = select(*_agg_columns()).where(*_base_conditions(ts_from, ts_to))
    row = db.execute(stmt).mappings().one()
    nums = _numbers(row)
    est_ratio, fail_rate = _ratios(
        nums["calls"],
        nums["error_count"],
        nums["tokens_in_est"] + nums["tokens_out_est"],
        nums["tokens_in_real"] + nums["tokens_in_est"]
        + nums["tokens_out_real"] + nums["tokens_out_est"],
    )
    return {
        "calls": nums["calls"],
        "tokens_in_real": nums["tokens_in_real"],
        "tokens_in_est": nums["tokens_in_est"],
        "tokens_out_real": nums["tokens_out_real"],
        "tokens_out_est": nums["tokens_out_est"],
        "est_ratio": est_ratio,
        "error_count": nums["error_count"],
        "fail_rate": fail_rate,
    }


def _tool_calls_by_day(db: Session, ts_from: datetime, ts_to: datetime) -> Dict[str, int]:
    """tool_calls（P1，附录 C.5）：audit_log action='tool.invoke' 同范围按 UTC 日计数。"""
    day_col = cast(AuditLog.created_at, Date)
    stmt = (
        select(day_col.label("key"), func.count().label("tool_calls"))
        .where(
            AuditLog.tenant_id == _TENANT_ID,
            AuditLog.action == "tool.invoke",
            AuditLog.created_at >= ts_from,
            AuditLog.created_at < ts_to,
        )
        .group_by(day_col)
    )
    return {
        row["key"].isoformat(): int(row["tool_calls"])
        for row in db.execute(stmt).mappings()
    }


def usage(
    db: Session,
    *,
    dim: str,
    date_from: Optional[str],
    date_to: Optional[str],
) -> Dict[str, Any]:
    """GET /stats/usage 响应 data（契约 7.2；dim 枚举外/范围非法 → 40001）。"""
    if dim not in DIMS:
        raise BizError(
            BizCode.PARAM_INVALID,
            f"dim 参数非法：{dim}（支持 {'/'.join(DIMS)}）",
            400,
        )
    d_from, d_to = _resolve_range(date_from, date_to)
    ts_from = datetime.combine(d_from, dt_time.min)
    ts_to = datetime.combine(d_to + timedelta(days=1), dt_time.min)

    rows = _aggregate(db, dim, ts_from, ts_to)
    if dim == "day":
        # tool_calls 并入按日维度（同范围第二次查询，应用层按日期键合并，D5-5 注）
        tool_calls = _tool_calls_by_day(db, ts_from, ts_to)
        for row in rows:
            row["tool_calls"] = tool_calls.get(row["key"], 0)

    return {
        "dim": dim,
        "from": d_from.isoformat(),
        "to": d_to.isoformat(),
        "summary": _summary(db, ts_from, ts_to),
        "rows": rows,
    }


# ---------------------------------------------------------------------------
# 系统状态（D5-10，契约 7.5）
# ---------------------------------------------------------------------------


def _probe_db(db: Session) -> Dict[str, Any]:
    """db 连通与延迟；异常 → down/null（接口仍 200，监控页须可见故障）。"""
    started = time.perf_counter()
    try:
        db.execute(text("SELECT 1"))
        return {"status": "up", "latency_ms": max(0, int((time.perf_counter() - started) * 1000))}
    except Exception:
        logger.exception("system/status：应用库探活失败")
        db.rollback()
        return {"status": "down", "latency_ms": None}


def _probe_redis() -> Dict[str, Any]:
    """redis 连通与延迟；任何异常 → down/null（不抛出）。"""
    started = time.perf_counter()
    try:
        if get_redis().ping():
            return {
                "status": "up",
                "latency_ms": max(0, int((time.perf_counter() - started) * 1000)),
            }
    except Exception:
        logger.warning("system/status：Redis 探活失败", exc_info=True)
    return {"status": "down", "latency_ms": None}


def _knowledge_block(db: Session, db_up: bool) -> Dict[str, Any]:
    """knowledge 区块（迭代 7 / §7.6）：嵌入模型三态 + chunk 总量 + 队列计数 + 各库明细。

    embedding_model 与 kb_embedding_service.status() 同构（懒加载单例，进程内只载一次）；
    db down 时库侧字段 None（接口仍 200，与 tables 快照同口径）；各查询独立兜底不抛出。
    """
    block: Dict[str, Any] = {
        "embedding_model": embedding_service.status(),
        "total_chunks": None,
        # 平台级分块策略（config 单值，全库统一；kb 表无 per-库 策略列，列出即真实口径）
        "chunk_strategy": {"chunk_tokens": settings.kb_chunk_tokens, "overlap": settings.kb_chunk_overlap},
        "queue": {"pending": None, "parsing": None},
        "bases": None,
    }
    if not db_up:
        return block
    try:
        block["total_chunks"] = int(
            db.scalar(select(func.count()).select_from(KbChunk)) or 0
        )
    except Exception:
        logger.exception("system/status：kb_chunk 总量快照失败")
        db.rollback()
    try:
        queue_rows = db.execute(
            select(KbDoc.parse_status, func.count())
            .where(KbDoc.parse_status.in_(("pending", "parsing")))
            .group_by(KbDoc.parse_status)
        ).all()
        queue = {str(row[0]): int(row[1]) for row in queue_rows}
        block["queue"] = {
            "pending": queue.get("pending", 0),
            "parsing": queue.get("parsing", 0),
        }
    except Exception:
        logger.exception("system/status：kb 队列计数快照失败")
        db.rollback()
    try:
        bases = db.scalars(
            select(KbBase).where(KbBase.tenant_id == _TENANT_ID).order_by(KbBase.id)
        ).all()
        items: List[Dict[str, Any]] = []
        for base in bases:
            doc_count = int(
                db.scalar(
                    select(func.count()).select_from(KbDoc).where(KbDoc.base_id == base.id)
                ) or 0
            )
            chunk_count = int(
                db.scalar(
                    select(func.count()).select_from(KbChunk).where(KbChunk.base_id == base.id)
                ) or 0
            )
            items.append({
                "id": int(base.id),
                "name": base.name,
                "doc_count": doc_count,
                "chunk_count": chunk_count,
            })
        block["bases"] = items
    except Exception:
        logger.exception("system/status：kb 各库明细快照失败")
        db.rollback()
    return block


def system_status(db: Session) -> Dict[str, Any]:
    """GET /system/status 响应 data（D5-10② 契约 7.5 全字段 + 迭代 7 §7.6 knowledge）。"""
    db_probe = _probe_db(db)
    redis_probe = _probe_redis()

    tables: Dict[str, Optional[int]] = {}
    for name, model in _TABLE_SNAPSHOT_MODELS:
        if db_probe["status"] != "up":
            tables[name] = None
            continue
        try:
            tables[name] = int(db.scalar(select(func.count()).select_from(model)) or 0)
        except Exception:
            logger.exception("system/status：表行数快照失败 table=%s", name)
            db.rollback()
            tables[name] = None

    return {
        "version": settings.app_version,
        "uptime_seconds": int(time.monotonic() - _PROCESS_STARTED_MONO),
        "db": db_probe,
        "redis": redis_probe,
        "tables": tables,
        "knowledge": _knowledge_block(db, db_probe["status"] == "up"),
        "generated_at": iso_z(utcnow()),
    }
