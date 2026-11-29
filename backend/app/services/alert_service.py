"""业务预警领域服务（036）：列表/详情/新建/审核/关闭 + save_alert 对话生成落单。

口径：
- 单号 code=YJ+yyyyMMdd+N2 当日序号（MAX 兜底 + UQ 冲突重试，同租户内唯一）；
- 审核 unaudited→audited 单向一次性（重复审核 40901）；关闭 open→closed 须
  已审核（未审核先关 40901），已关闭再关 40901；
- save_alert_from_tool 同手工新建落单（source_type='chat' 回填会话），
  不 commit（调用方 tool_service 分支统一提交，save_skill_from_tool 口径）；
- 审核明细进 audit（action=bizalert.audit/close），表体明细全文不进审计 detail。
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.errors import BizCode, BizError
from app.models.biz_alert import BizAlert, BizAlertItem
from app.schemas.common import iso_z
from app.services import audit_service

_ALERT_CODE_PREFIX = "YJ"
_AUDIT_STATUSES = ("unaudited", "audited")
_CLOSE_STATUSES = ("open", "closed")


def _gen_code(db: Session, tenant_id: int, alert_date: date) -> str:
    """单号 YJ+yyyyMMdd+N2：当日 MAX 序号 +1（UQ 冲突由调用方重试兜底并发）。"""
    prefix = f"{_ALERT_CODE_PREFIX}{alert_date.strftime('%Y%m%d')}"
    rows = db.execute(
        select(BizAlert.code).where(
            BizAlert.tenant_id == tenant_id, BizAlert.code.like(prefix + "%")
        )
    ).all()
    max_seq = 0
    for (code,) in rows:
        try:
            max_seq = max(max_seq, int(str(code)[len(prefix):]))
        except ValueError:
            continue
    return f"{prefix}{max_seq + 1:02d}"


def _out(alert: BizAlert) -> Dict[str, Any]:
    return {
        "id": alert.id,
        "code": alert.code,
        "title": alert.title,
        "summary": alert.summary,
        "source_type": alert.source_type,
        "source_session_id": alert.source_session_id,
        "alert_date": alert.alert_date.isoformat(),
        "audit_status": alert.audit_status,
        "close_status": alert.close_status,
        "audit_at": iso_z(alert.audit_at),
        "audit_remark": alert.audit_remark,
        "close_at": iso_z(alert.close_at),
        "close_remark": alert.close_remark,
        "remark": alert.remark,
        "created_by": alert.created_by,
        "created_at": iso_z(alert.created_at),
        "item_count": None,
    }


def _item_out(item: BizAlertItem) -> Dict[str, Any]:
    return {
        "seq": item.seq,
        "content": item.content,
        "detail": item.detail,
    }


def list_alerts(
    db: Session,
    audit_status: Optional[str],
    close_status: Optional[str],
    keyword: Optional[str],
    page: int,
    size: int,
) -> Dict[str, Any]:
    """分页列表（audit_status/close_status 过滤 + keyword 命中 code/title/summary）。"""
    stmt = select(BizAlert).where(BizAlert.tenant_id == 1)
    if audit_status:
        if audit_status not in _AUDIT_STATUSES:
            raise BizError(BizCode.PARAM_INVALID, "audit_status 取值须为 unaudited/audited", 400)
        stmt = stmt.where(BizAlert.audit_status == audit_status)
    if close_status:
        if close_status not in _CLOSE_STATUSES:
            raise BizError(BizCode.PARAM_INVALID, "close_status 取值须为 open/closed", 400)
        stmt = stmt.where(BizAlert.close_status == close_status)
    if keyword:
        kw = f"%{keyword.strip()}%"
        stmt = stmt.where(
            BizAlert.code.like(kw) | BizAlert.title.like(kw) | BizAlert.summary.like(kw)
        )
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = (
        db.scalars(
            stmt.order_by(BizAlert.id.desc()).offset((page - 1) * size).limit(size)
        )
        .all()
    )
    ids = [r.id for r in rows]
    counts: Dict[int, int] = {}
    if ids:
        for alert_id, cnt in db.execute(
            select(BizAlertItem.alert_id, func.count())
            .where(BizAlertItem.alert_id.in_(ids))
            .group_by(BizAlertItem.alert_id)
        ).all():
            counts[alert_id] = int(cnt)
    items = []
    for r in rows:
        out = _out(r)
        out["item_count"] = counts.get(r.id, 0)
        items.append(out)
    return {"items": items, "total": total, "page": page, "size": size}


def get_alert(db: Session, alert_id: int) -> Dict[str, Any]:
    """详情：表头 + 表体明细行（seq 正序）。"""
    alert = db.get(BizAlert, alert_id)
    if alert is None or alert.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "业务预警单据不存在", 404)
    items = (
        db.scalars(
            select(BizAlertItem)
            .where(BizAlertItem.alert_id == alert_id)
            .order_by(BizAlertItem.seq)
        )
        .all()
    )
    out = _out(alert)
    out["item_count"] = len(items)
    out["items"] = [_item_out(i) for i in items]
    return out


def _insert_items(db: Session, alert: BizAlert, items: List[Dict[str, Any]]) -> None:
    for seq, it in enumerate(items, start=1):
        db.add(BizAlertItem(
            tenant_id=alert.tenant_id, alert_id=alert.id, seq=seq,
            content=it["content"], detail=it.get("detail"),
        ))


def create_alert(
    db: Session,
    title: str,
    items: List[Dict[str, Any]],
    summary: Optional[str] = None,
    remark: Optional[str] = None,
    source_type: str = "manual",
    source_session_id: Optional[int] = None,
    operator_id: Optional[int] = None,
) -> BizAlert:
    """新建（manual 手工 / chat 对话生成共用；默认 unaudited + open）。"""
    alert = BizAlert(
        tenant_id=1,
        code="",
        title=title,
        summary=summary,
        source_type=source_type,
        source_session_id=source_session_id,
        alert_date=utcnow().date(),
        created_by=operator_id,
        remark=remark,
    )
    db.add(alert)
    db.flush()
    for attempt in range(5):
        code = _gen_code(db, alert.tenant_id, alert.alert_date)
        clash = db.scalar(
            select(BizAlert.id).where(
                BizAlert.tenant_id == alert.tenant_id, BizAlert.code == code
            )
        )
        if clash is None:
            alert.code = code
            break
    else:
        raise BizError(BizCode.INTERNAL_ERROR, "预警单号生成冲突，请重试", 500)
    _insert_items(db, alert, items)
    db.flush()
    # 2.1.74 事件源钩子（dsh 对照 P1）：告警落单 → 入队 source.biz_alert 效果。
    # 调用方事务尚未提交，handler 取不到告警时按失败退避重试自愈（见 event_sources）。
    # M10_EVENT_SOURCES_DISABLED=1 跳过（pytest：告警被测试清理后，遗留效果行会被
    # live 服务认领而 failed——测试进程不入队，钩子行为由 test_work_item 直驱覆盖）。
    import os

    if os.environ.get("M10_EVENT_SOURCES_DISABLED") != "1":
        try:
            from app.services import effect_queue

            effect_queue.enqueue(
                "source.biz_alert", f"alert:{int(alert.id)}", {"alert_id": int(alert.id)}
            )
        except Exception:  # noqa: BLE001 —— 事件入队失败不影响落单
            pass
    return alert


def create_alert_from_manual(
    db: Session, payload: Dict[str, Any], operator_id: int, ip: str
) -> Dict[str, Any]:
    alert = create_alert(
        db, title=payload["title"], items=payload["items"],
        summary=payload.get("summary"), remark=payload.get("remark"),
        source_type="manual", operator_id=operator_id,
    )
    db.flush()
    audit_service.write_audit(
        db, action="bizalert.create", user_id=operator_id, ip=ip,
        detail={"summary": f"新建业务预警 {alert.code}（{len(payload['items'])} 行）"},
        target=alert.code,
    )
    return get_alert(db, alert.id)


def save_alert_from_tool(
    db: Session, title: str, items: List[Dict[str, Any]],
    summary: Optional[str], session_id: int, operator_id: int,
) -> Dict[str, Any]:
    """对话生成落单（source_type='chat' + source_session_id 回填；不 commit）。"""
    alert = create_alert(
        db, title=title, items=items, summary=summary,
        source_type="chat", source_session_id=session_id, operator_id=operator_id,
    )
    audit_service.write_audit(
        db, action="bizalert.generate", user_id=operator_id, ip="chat-tool",
        detail={"summary": f"对话生成业务预警 {alert.code}（{len(items)} 行）"},
        target=alert.code,
    )
    return {"id": alert.id, "code": alert.code, "item_count": len(items)}


def audit_alert(
    db: Session, alert_id: int, operator_id: int, remark: Optional[str], ip: str
) -> Dict[str, Any]:
    """审核（unaudited→audited 单向一次性）。"""
    alert = db.get(BizAlert, alert_id)
    if alert is None or alert.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "业务预警单据不存在", 404)
    if alert.audit_status == "audited":
        raise BizError(BizCode.UNIQUE_CONFLICT, "该预警单已审核，不能重复审核", 409)
    alert.audit_status = "audited"
    alert.audit_by = operator_id
    alert.audit_at = utcnow()
    if remark:
        alert.audit_remark = remark
    alert.updated_at = utcnow()
    db.flush()
    audit_service.write_audit(
        db, action="bizalert.audit", user_id=operator_id, ip=ip,
        detail={"summary": f"审核业务预警 {alert.code}"}, target=alert.code,
    )
    return get_alert(db, alert.id)


def close_alert(
    db: Session, alert_id: int, operator_id: int, remark: Optional[str], ip: str
) -> Dict[str, Any]:
    """关闭（open→closed 须已审核）。"""
    alert = db.get(BizAlert, alert_id)
    if alert is None or alert.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "业务预警单据不存在", 404)
    if alert.close_status == "closed":
        raise BizError(BizCode.UNIQUE_CONFLICT, "该预警单已关闭，不能重复关闭", 409)
    if alert.audit_status != "audited":
        raise BizError(BizCode.UNIQUE_CONFLICT, "该预警单未审核，须先审核再关闭", 409)
    alert.close_status = "closed"
    alert.close_by = operator_id
    alert.close_at = utcnow()
    if remark:
        alert.close_remark = remark
    alert.updated_at = utcnow()
    db.flush()
    audit_service.write_audit(
        db, action="bizalert.close", user_id=operator_id, ip=ip,
        detail={"summary": f"关闭业务预警 {alert.code}"}, target=alert.code,
    )
    return get_alert(db, alert.id)
