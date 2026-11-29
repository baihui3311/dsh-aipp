"""工作项与准入测试（2.1.74，dsh-superagent 对照 P1）。

覆盖：工单幂等建单/认领/关单状态机；准入矩阵（auto/off 首命中、无规则
fail-closed、坏 match_json 不命中）；observe 影子决策 would_accept 留痕；
level+keyword 匹配；mode 切换校验；biz_alert 事件源钩子（observe 不建单）。
测试数据用 test.wi kind 前缀，结束清理。
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import date

from app.core.database import SessionLocal
from app.models.biz_alert import BizAlert
from app.models.workitem import AdmissionLog, AdmissionRule, WorkItem
from app.services import admission_service, work_item_service

_KIND = "test.wi"


def _mk_alert(title: str = "测试预警") -> int:
    db = SessionLocal()
    try:
        alert = BizAlert(code=f"YJTEST{uuid.uuid4().hex[:8]}", title=title,
                         alert_date=date.today())
        db.add(alert)
        db.commit()
        return int(alert.id)
    finally:
        db.close()


def _drop_alert(alert_id: int) -> None:
    db = SessionLocal()
    try:
        db.query(AdmissionLog).filter(
            AdmissionLog.kind == "biz_alert",
            AdmissionLog.source_ref == alert_id,
        ).delete(synchronize_session=False)
        db.query(WorkItem).filter(
            WorkItem.kind == "biz_alert", WorkItem.source_ref == alert_id
        ).delete(synchronize_session=False)
        db.query(BizAlert).filter(BizAlert.id == alert_id).delete(
            synchronize_session=False)
        db.commit()
    finally:
        db.close()


def _mk_rule(name: str, mode: str, match_json=None, priority: int = 100) -> int:
    db = SessionLocal()
    try:
        r = AdmissionRule(kind=_KIND, name=name, match_json=match_json,
                          mode=mode, priority=priority)
        db.add(r)
        db.commit()
        return int(r.id)
    finally:
        db.close()


def _drop_rules(rule_ids) -> None:
    db = SessionLocal()
    try:
        db.query(AdmissionRule).filter(
            AdmissionRule.id.in_(list(rule_ids))).delete(synchronize_session=False)
        db.query(AdmissionLog).filter(
            AdmissionLog.kind == _KIND).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def test_work_item_idempotent_create_and_lifecycle():
    item = work_item_service.create_from_source(
        _KIND, 990_001, "测试工单", {"prompt": "x"}, agent_code="general-agent",
        owner_user_id=1,
    )
    try:
        again = work_item_service.create_from_source(_KIND, 990_001, "测试工单", {})
        assert int(item.id) == int(again.id), "同 (kind, source_ref) 应复用既有工单"
        assert item.status == "open"
        assert work_item_service.claim(int(item.id), 990_002) is True
        assert work_item_service.claim(int(item.id), 990_003) is False, "已认领不可重复"
        detail = work_item_service.get_item(int(item.id))
        assert detail["status"] == "in_progress" and detail["session_id"] == 990_002
        work_item_service.complete(int(item.id), "completed", "测试完结")
        detail = work_item_service.get_item(int(item.id))
        assert detail["status"] == "ended" and detail["outcome"] == "completed"
    finally:
        db = SessionLocal()
        try:
            db.query(WorkItem).filter(WorkItem.id == int(item.id)).delete(
                synchronize_session=False)
            db.query(AdmissionLog).filter(
                AdmissionLog.kind == _KIND).delete(synchronize_session=False)
            db.commit()
        finally:
            db.close()


def test_admission_off_first_and_fail_closed():
    alert_id = _mk_alert("矩阵预警")
    r_bad = _mk_rule("r-bad", "auto", match_json="{bad", priority=5)
    r_off = _mk_rule("r-off", "off", priority=10)
    try:
        v = admission_service.evaluate("test.norule", 1, {})
        assert v["decision"] == "ignore" and v["would_accept"] is False
        assert v["mode"] == "no_rule", "无规则 fail-closed"

        v = admission_service.evaluate(_KIND, alert_id, {})
        assert v["decision"] == "ignore" and v["would_accept"] is False
        assert v["mode"] == "off" and v["rule_id"] == r_off, \
            "坏 match_json 不命中，priority 次序取 off"
    finally:
        _drop_rules([r_bad, r_off])
        _drop_alert(alert_id)
        db = SessionLocal()
        try:
            db.query(AdmissionLog).filter(
                AdmissionLog.kind == "test.norule").delete(synchronize_session=False)
            db.commit()
        finally:
            db.close()


def test_admission_observe_shadow_decision():
    alert_id = _mk_alert("影子决策预警")
    rule_id = _mk_rule("r-observe", "observe")
    try:
        v = admission_service.evaluate(_KIND, alert_id, {"title": "影子决策预警"})
        assert v["decision"] == "ignore" and v["would_accept"] is True, \
            "observe=影子决策：不接单但记录「本来会接」"
        db = SessionLocal()
        try:
            log = (
                db.query(AdmissionLog)
                .filter(AdmissionLog.kind == _KIND, AdmissionLog.source_ref == alert_id)
                .one()
            )
            assert log.would_accept is True and log.rule_id == rule_id
        finally:
            db.close()
    finally:
        _drop_rules([rule_id])
        _drop_alert(alert_id)


def test_admission_level_keyword_match():
    alert_id = _mk_alert("关键字命中预警")
    rule_id = _mk_rule("r-kw", "auto",
                       match_json='{"keyword": "关键字命中", "level": ["high"]}')
    try:
        hit = admission_service.evaluate(
            _KIND, alert_id, {"title": "关键字命中预警", "level": "high"})
        assert hit["decision"] == "accept"
        miss = admission_service.evaluate(
            _KIND, alert_id, {"title": "不相关标题", "level": "high"})
        assert miss["decision"] == "ignore" and miss["would_accept"] is False
    finally:
        _drop_rules([rule_id])
        _drop_alert(alert_id)


def test_set_rule_mode_validates():
    rule_id = _mk_rule("r-mode", "observe")
    try:
        rule = admission_service.set_rule_mode(SessionLocal(), rule_id, "auto")
        assert rule.mode == "auto"
        import pytest
        with pytest.raises(ValueError):
            admission_service.set_rule_mode(SessionLocal(), rule_id, "bogus")
    finally:
        _drop_rules([rule_id])


def test_biz_alert_source_hook_observe_creates_no_item():
    """observe 默认口径（种子规则）：告警钩子只落影子决策，不建工单。"""
    alert_id = _mk_alert("钩子观察预警")
    try:
        from app.services.event_sources import handle_biz_alert
        asyncio.run(handle_biz_alert({"alert_id": alert_id}))
        items = [i for i in work_item_service.list_items(kind="biz_alert")
                 if i["source_ref"] == alert_id]
        assert items == [], "observe 模式不得建工单"
        db = SessionLocal()
        try:
            log = (
                db.query(AdmissionLog)
                .filter(AdmissionLog.kind == "biz_alert", AdmissionLog.source_ref == alert_id)
                .one()
            )
            assert log.would_accept is True, "种子 observe 规则应记录影子决策"
        finally:
            db.close()
    finally:
        _drop_alert(alert_id)
