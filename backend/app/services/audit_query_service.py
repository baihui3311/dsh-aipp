"""审计查询服务（迭代 5 / T03，D5-14/D5-15，契约 7.3）。

口径（共享约定 36）：
- 四维筛选：操作者 user_id 精确 / action 精确（tool.invoke）或前缀组（auth.* →
  LIKE 'auth.%'）/ 时间范围（ISO 日期或 datetime，日期=闭区间到日）/
  keyword=target 模糊 LIKE（≤64 字）
- 分页 page/size（size 仅 20|50，缺省 20，枚举外 40001）；排序 created_at DESC,
  id DESC（稳定分页）；total 随响应返回
- detail_json 全量原文不截断（80 字摘要为前端展示层行为，PRD D3）；
  user_id IS NULL 行（登录失败）username/name 返回 null
- operators 下拉（D5-15）：audit_log DISTINCT user_id（非空）JOIN sys_user——
  审计页操作者下拉数据源，不复用 GET /users（避免审计员被迫持 user:manage）
- CSV 导出（D5-14）：与列表同筛选先 COUNT 护栏 >audit_export_max_rows（默认 10000）
  → 40001「结果过多，请先收窄筛选」；未超限一次性内存构建（1 万行 × ~300B ≈ 3MB，
  单进程无压力），csv 标准库自动引号/逗号/换行转义，UTF-8 BOM 头（Excel 中文不乱码），
  Content-Disposition filename=audit_YYYYMMDD_HHmmss.csv；落 audit.export 审计
  （detail=filters 摘要+row_count，不含任何行内容）
"""
from __future__ import annotations

import csv
import io
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import utcnow
from app.core.errors import BizCode, BizError
from app.models.audit import AuditLog
from app.models.rbac import SysUser
from app.schemas.common import iso_z
from app.services.audit_service import write_audit

logger = logging.getLogger(__name__)

_TENANT_ID = 1
PAGE_SIZES = (20, 50)                # 契约 7.3：size 枚举，枚举外 40001
MAX_KEYWORD_LEN = 64                 # 契约 7.3：keyword ≤64 字
MAX_ACTION_LEN = 50                  # audit_log.action NVARCHAR(50)
CSV_HEADER = ["id", "created_at", "user_id", "username", "action", "target", "ip", "detail_json"]
_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass
class AuditFilters:
    """审计筛选条件（API 层原始 query 值，服务层统一校验，非法 → 40001）。"""

    user_id: Optional[int] = None
    action: Optional[str] = None
    keyword: Optional[str] = None
    date_from: Optional[str] = None
    date_to: Optional[str] = None


def _parse_iso(value: str, field: str) -> Tuple[datetime, bool]:
    """ISO 日期或 datetime 解析 → (naive UTC datetime, 是否纯日期)。

    纯日期（YYYY-MM-DD）由调用方按「闭区间到日」语义处理；带时区转 UTC naive。
    非法 → 40001。
    """
    text_value = value.strip()
    date_only = bool(_DATE_ONLY_RE.match(text_value))
    try:
        parsed = datetime.fromisoformat(text_value.replace("Z", "+00:00"))
    except ValueError:
        raise BizError(
            BizCode.PARAM_INVALID, f"{field} 时间格式不正确（ISO 日期或 datetime）", 400
        )
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed, date_only


def _conditions(filters: AuditFilters) -> List[Any]:
    """筛选谓词组装（tenant 恒 1；action 前缀组/keyword/时间闭区间口径见模块 docstring）。"""
    conds: List[Any] = [AuditLog.tenant_id == _TENANT_ID]

    if filters.user_id is not None:
        conds.append(AuditLog.user_id == filters.user_id)

    if filters.action is not None and filters.action.strip():
        action = filters.action.strip()
        if len(action) > MAX_ACTION_LEN:
            raise BizError(BizCode.PARAM_INVALID, f"action 最长 {MAX_ACTION_LEN} 字", 400)
        if action.endswith(".*"):
            # 前缀组：auth.* → LIKE 'auth.%'
            conds.append(AuditLog.action.like(action[:-1] + "%"))
        elif "*" in action:
            raise BizError(BizCode.PARAM_INVALID, "action 仅支持精确值或「前缀.*」形式", 400)
        else:
            conds.append(AuditLog.action == action)

    if filters.keyword is not None and filters.keyword.strip():
        keyword = filters.keyword.strip()
        if len(keyword) > MAX_KEYWORD_LEN:
            raise BizError(BizCode.PARAM_INVALID, f"keyword 最长 {MAX_KEYWORD_LEN} 字", 400)
        conds.append(AuditLog.target.like(f"%{keyword}%"))

    if filters.date_from is not None and filters.date_from.strip():
        dt_from, _ = _parse_iso(filters.date_from, "from")
        conds.append(AuditLog.created_at >= dt_from)
    if filters.date_to is not None and filters.date_to.strip():
        dt_to, to_is_date = _parse_iso(filters.date_to, "to")
        if to_is_date:
            # 闭区间到日：created_at < to+1 天 00:00:00
            conds.append(AuditLog.created_at < dt_to + timedelta(days=1))
        else:
            conds.append(AuditLog.created_at <= dt_to)
    return conds


def _item_out(log: AuditLog, username: Optional[str], name: Optional[str]) -> Dict[str, Any]:
    """审计行 → 契约 7.3 items 元素（detail_json 全量原文不截断）。"""
    return {
        "id": int(log.id),
        "user_id": log.user_id,
        "username": username,
        "name": name,
        "action": log.action,
        "target": log.target,
        "ip": log.ip,
        "detail_json": log.detail_json,
        "created_at": iso_z(log.created_at),
    }


def _paged_stmt(conds: List[Any], offset: Optional[int], limit: Optional[int]) -> Any:
    """稳定序查询（created_at DESC, id DESC）；offset/limit 可选（导出不分页）。"""
    stmt = (
        select(AuditLog, SysUser.username, SysUser.name)
        .outerjoin(SysUser, SysUser.id == AuditLog.user_id)
        .where(*conds)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
    )
    if offset is not None:
        stmt = stmt.offset(offset)
    if limit is not None:
        stmt = stmt.limit(limit)
    return stmt


def query_logs(db: Session, *, filters: AuditFilters, page: int, size: int) -> Dict[str, Any]:
    """GET /audit/logs 响应 data（契约 7.3；page/size 非法 → 40001）。"""
    if page < 1:
        raise BizError(BizCode.PARAM_INVALID, "page 必须 ≥ 1", 400)
    if size not in PAGE_SIZES:
        raise BizError(BizCode.PARAM_INVALID, "size 仅支持 20 或 50", 400)
    conds = _conditions(filters)
    total = int(db.scalar(select(func.count()).select_from(AuditLog).where(*conds)) or 0)
    rows = db.execute(_paged_stmt(conds, (page - 1) * size, size)).all()
    return {
        "total": total,
        "page": page,
        "size": size,
        "items": [_item_out(log, username, name) for log, username, name in rows],
    }


def operators(db: Session) -> Dict[str, Any]:
    """GET /audit/operators 响应 data（D5-15：DISTINCT user_id 非空 JOIN sys_user）。"""
    stmt = (
        select(AuditLog.user_id, SysUser.username, SysUser.name)
        .join(SysUser, SysUser.id == AuditLog.user_id)
        .where(AuditLog.tenant_id == _TENANT_ID, AuditLog.user_id.is_not(None))
        .group_by(AuditLog.user_id, SysUser.username, SysUser.name)
        .order_by(AuditLog.user_id)
    )
    return {
        "items": [
            {"user_id": int(user_id), "username": username, "name": name}
            for user_id, username, name in db.execute(stmt).all()
        ]
    }


def _filters_summary(filters: AuditFilters) -> Dict[str, Any]:
    """audit.export 审计 detail 的 filters 摘要（仅实际提供的条件）。"""
    summary: Dict[str, Any] = {}
    if filters.user_id is not None:
        summary["user_id"] = filters.user_id
    if filters.action is not None and filters.action.strip():
        summary["action"] = filters.action.strip()
    if filters.date_from is not None and filters.date_from.strip():
        summary["from"] = filters.date_from.strip()
    if filters.date_to is not None and filters.date_to.strip():
        summary["to"] = filters.date_to.strip()
    if filters.keyword is not None and filters.keyword.strip():
        summary["keyword"] = filters.keyword.strip()
    return summary


def export_csv(
    db: Session,
    *,
    filters: AuditFilters,
    operator_id: int,
    operator: str,
    ip: Optional[str],
) -> Tuple[str, str]:
    """GET /audit/logs/export（D5-14）→ (带 BOM 的 CSV 文本, 文件名)。

    先 COUNT 护栏（超限 40001）→ 一次性全量查询 → StringIO 组装（csv 标准库转义，
    detail_json 原样）→ 落 audit.export 审计 → UTF-8 BOM 前缀返回。
    """
    conds = _conditions(filters)
    total = int(db.scalar(select(func.count()).select_from(AuditLog).where(*conds)) or 0)
    if total > settings.audit_export_max_rows:
        raise BizError(
            BizCode.PARAM_INVALID,
            f"结果过多（{total} 行，上限 {settings.audit_export_max_rows} 行），请先收窄筛选",
            400,
        )

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(CSV_HEADER)
    for log, username, _name in db.execute(_paged_stmt(conds, None, None)).all():
        writer.writerow(
            [
                log.id,
                iso_z(log.created_at),
                log.user_id if log.user_id is not None else "",
                username or "",
                log.action,
                log.target or "",
                log.ip or "",
                log.detail_json or "",
            ]
        )

    write_audit(
        db,
        action="audit.export",
        user_id=operator_id,
        target="audit_log",
        detail={
            "filters": _filters_summary(filters),
            "row_count": total,
            "operator": operator,
        },
        ip=ip,
    )
    db.commit()

    filename = f"audit_{utcnow().strftime('%Y%m%d_%H%M%S')}.csv"
    logger.info("审计 CSV 导出：operator=%s rows=%d file=%s", operator, total, filename)
    return "\ufeff" + buf.getvalue(), filename
