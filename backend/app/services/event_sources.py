"""站内事件源（2.1.74，dsh-superagent 对照 P1）。

拍板口径（2026-11-02）：首个 Source=biz_alert（链路最短）；事件进入=告警落单
时入队 effect 'source.biz_alert'，Passes 认领后走纯代码准入：
- observe（默认）→ 只落 admission_log 影子决策（would_accept），不建单不执行；
- auto → 建工单 + 入队 'workitem.run' 交给工单执行体；
- off / 无规则 → ignore。

注意：create_alert 在调用方事务内 flush 而尚未 commit，效果行可能先于告警行
可见——handler 取不到告警按失败退避重试（60s×3），调用方事务毫秒级提交，
窗口内自愈（书面记录）。
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from app.models.biz_alert import BizAlert
from app.core.database import SessionLocal
from app.services import admission_service, effect_queue, work_item_service

logger = logging.getLogger(__name__)

__all__ = ["handle_biz_alert"]


BIZ_ALERT_SOURCE_KIND = "source.biz_alert"
WORK_ITEM_KIND_ALERT = "biz_alert"


@effect_queue.register_handler(BIZ_ALERT_SOURCE_KIND)
async def handle_biz_alert(payload: Dict[str, Any]) -> None:
    alert_id = int(payload.get("alert_id") or 0)
    if alert_id <= 0:
        raise ValueError(f"payload 缺 alert_id：{payload!r}")
    db = SessionLocal()
    try:
        alert = db.get(BizAlert, alert_id)
        if alert is None:
            raise LookupError(f"告警不存在（调用方事务未提交或被删）：alert_id={alert_id}")
        eval_payload = {
            "level": "high",  # 036 告警暂无分级列，全量按 high 参与规则匹配（书面记录）
            "title": str(alert.title or ""),
            "code": str(alert.code or ""),
            "source_type": str(alert.source_type or ""),
        }
        owner_user_id = int(alert.created_by or 0)
        title = str(alert.title or f"预警 {alert.code}")
    finally:
        db.close()

    verdict = admission_service.evaluate(WORK_ITEM_KIND_ALERT, alert_id, eval_payload)
    logger.info(
        "预警准入判定：alert_id=%s decision=%s would_accept=%s mode=%s rule=%s",
        alert_id, verdict["decision"], verdict["would_accept"],
        verdict["mode"], verdict["rule_id"],
    )
    if verdict["decision"] != "accept":
        return  # observe/off/无规则：影子决策已留痕，到此为止
    item = work_item_service.create_from_source(
        WORK_ITEM_KIND_ALERT, alert_id, title,
        {**eval_payload, "prompt": (
            f"业务预警「{title}」已自动接单。请分析该预警的成因与影响，"
            "给出处置建议并生成报告卡（save_report）。"
        )},
        agent_code="general-agent",
        owner_user_id=owner_user_id or 1,
    )
    effect_queue.enqueue(
        work_item_service.WORK_ITEM_RUN_KIND, f"item:{int(item.id)}",
        {"item_id": int(item.id)},
    )
