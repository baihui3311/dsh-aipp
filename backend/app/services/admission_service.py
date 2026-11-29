"""准入判定（2.1.74，dsh-superagent 对照 P1）。

对照来源：dsh-superagent src/policy.ts 两层准入的**第一层**（纯代码、零 token）。
拍板口径（2026-11-02）：
- 默认 observe 影子决策——规则命中只落 admission_log（decision=ignore +
  would_accept=1），不创建工单不执行；开 auto 须管理面显式改规则 mode；
- fail-closed：无规则/无命中/规则 off → 一律 ignore（宁可不做不可错做）；
- LLM 自评层（dsh 的 orchestrator_eval）本批不引入——先观察代码规则命中率，
  开 auto 前再补第二层（书面记录）。

匹配语义（match_json 纯代码，保持极小）：
- NULL → 全匹配；
- {"level": ["high", ...]} → payload["level"] ∈ 列表；
- {"keyword": "x"} → payload["title"] 含子串（不区分大小写）。
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, Optional, Tuple

from app.core.database import SessionLocal, utcnow
from app.models.workitem import AdmissionLog, AdmissionRule

logger = logging.getLogger(__name__)

__all__ = ["evaluate", "list_rules", "set_rule_mode"]


def _rule_matches(rule: AdmissionRule, payload: Dict[str, Any]) -> bool:
    if not rule.match_json:
        return True
    try:
        cond = json.loads(rule.match_json)
    except (json.JSONDecodeError, TypeError):
        return False  # 坏规则条件按不命中（fail-closed）
    if not isinstance(cond, dict):
        return False
    levels = cond.get("level")
    if isinstance(levels, list):
        if str(payload.get("level") or "") not in {str(x) for x in levels}:
            return False
    keyword = cond.get("keyword")
    if isinstance(keyword, str) and keyword:
        title = str(payload.get("title") or "")
        if keyword.lower() not in title.lower():
            return False
    return True


def evaluate(kind: str, source_ref: int, payload: Dict[str, Any]) -> Dict[str, Any]:
    """纯代码准入判定并落留痕（独立短会话自提交）。

    返回 {"decision": accept|ignore, "would_accept": bool, "rule_id": int|None,
    "mode": observe|auto|off|no_rule}。任何异常按 ignore 落日志（不阻断调用方）。
    """
    decision = "ignore"
    would_accept = False
    mode = "no_rule"
    rule_id: Optional[int] = None
    reason = "无启用规则（fail-closed）"
    db = SessionLocal()
    try:
        rules = (
            db.query(AdmissionRule)
            .filter(
                AdmissionRule.tenant_id == 1,
                AdmissionRule.kind == kind,
                AdmissionRule.enabled == True,  # noqa: E712  MSSQL BIT
            )
            .order_by(AdmissionRule.priority, AdmissionRule.id)
            .all()
        )
        for rule in rules:
            if not _rule_matches(rule, payload):
                continue
            rule_id = int(rule.id)
            mode = rule.mode
            if rule.mode == "auto":
                decision = "accept"
                would_accept = True
                reason = f"规则「{rule.name}」auto 接单"
            elif rule.mode == "observe":
                would_accept = True  # 影子决策：本来会接
                reason = f"规则「{rule.name}」observe 影子决策"
            else:
                reason = f"规则「{rule.name}」off 停用"
            break  # 首条命中规则即裁定（priority 序）
        db.add(AdmissionLog(
            kind=kind, source_ref=int(source_ref), decision=decision,
            would_accept=would_accept, rule_id=rule_id, reason=reason[:500],
        ))
        db.commit()
    except Exception:  # noqa: BLE001 —— 判定失败绝不阻断事件源
        db.rollback()
        logger.exception("准入判定异常（按 ignore 处理）：kind=%s ref=%s", kind, source_ref)
        decision, would_accept, mode = "ignore", False, "error"
    finally:
        db.close()
    return {"decision": decision, "would_accept": would_accept,
            "rule_id": rule_id, "mode": mode}


def list_rules(db, kind: Optional[str] = None) -> list:
    """规则清单（管理面读；调用方 commit）。"""
    q = db.query(AdmissionRule).filter(AdmissionRule.tenant_id == 1)
    if kind:
        q = q.filter(AdmissionRule.kind == kind)
    return q.order_by(AdmissionRule.kind, AdmissionRule.priority, AdmissionRule.id).all()


def set_rule_mode(db, rule_id: int, mode: str) -> AdmissionRule:
    """切换规则 mode（管理面写；observe→auto 为显式开闸动作，调用方审计）。"""
    if mode not in ("observe", "auto", "off"):
        raise ValueError(f"非法 mode：{mode}")
    rule = db.get(AdmissionRule, int(rule_id))
    if rule is None or rule.tenant_id != 1:
        raise LookupError("规则不存在")
    rule.mode = mode
    rule.updated_at = utcnow()
    db.commit()
    return rule
