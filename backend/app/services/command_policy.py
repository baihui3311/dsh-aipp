"""命令确认分档策略服务（codex 对照 C-3，docs/codex对照改进建议.md）。

规则模型：command_policy_rule（scope global/session × scene_code × action ×
table_name 三维匹配，'*' 通配）——M10 现实是命令面即「命令头+资源类型」
（唯一场景 demo.report_write，影响预览天然含 action/table 字段），无需
codex execpolicy 的进程/命令行级规则语法。

判定口径（fail-closed）：
- 显式规则（approved/manual）优先于种子基线：种子行只兜底「无显式命中时
  默认 prompt」，不参与取最严竞争（否则种子 prompt 恒命中压死 allow/forbidden）；
- 显式规则命中多条取最严：forbidden > prompt > allow；
- 全无命中默认 prompt（与迭代 10 现行行为零漂移——不出卡不执行）；
- scope='session' 规则仅命中绑定会话，global 全局命中。

固化（remember_approval）：用户批准某命令时勾选「本会话记住」→ 落
scope='session'/source='approved' 规则，同类命令本会话内后续自动执行；
幂等（同元组已存在即跳过）；global 固化本期预留不做（防误固化全局放行）。

管理面：list_rules / delete_rule（只读+删除——删除仅收窄自动化，安全方向；
无手工新增端点，规则仅经种子与批准固化产生）。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.errors import BizCode, BizError
from app.models.command import CommandPolicyRule
from app.schemas.common import iso_z
from app.services.audit_service import write_audit

logger = logging.getLogger(__name__)

# 判定严重度（越小越严）；无命中默认 prompt
_DECISION_RANK = {"forbidden": 0, "prompt": 1, "allow": 2}
_RANK_DECISION = {v: k for k, v in _DECISION_RANK.items()}
DEFAULT_DECISION = "prompt"


def _match(action_value: str, table_value: str, rule: CommandPolicyRule) -> bool:
    return rule.action in ("*", action_value) and rule.table_name in ("*", table_value)


def _preview_dims(preview: Any) -> tuple[str, str]:
    """从影响预览提取分档维度（preview 形态守卫：非 dict/缺键 → ('*','*') 通配兜底）。"""
    if not isinstance(preview, dict):
        return ("*", "*")
    action = preview.get("action")
    table = preview.get("table")
    return (
        action if isinstance(action, str) and action else "*",
        table if isinstance(table, str) and table else "*",
    )


def decide(
    db: Session,
    *,
    scene_code: str,
    preview: Any,
    session_id: Optional[int],
    mode: str = "auto",
) -> str:
    """判定命令分档：返回 'allow' | 'prompt' | 'forbidden'。

    显式规则（source=approved/manual）优先于种子基线——种子行只承担
    「无显式规则命中时默认 prompt」的兜底，不参与取最严竞争（否则种子
    prompt 恒命中会把 allow/forbidden 档永久压死在种子维度上）。显式
    规则之间仍取最严（forbidden > prompt > allow）；全无命中 → 默认 prompt。
    mode='full'（对话完全控制档）→ prompt/allow 提升为 allow（会话内自动执行），
    forbidden 档维持不变（安全闸不让步）。
    """
    action_value, table_value = _preview_dims(preview)
    stmt = select(CommandPolicyRule).where(
        CommandPolicyRule.tenant_id == 1,
        CommandPolicyRule.scene_code == scene_code,
    )
    if session_id is None:
        stmt = stmt.where(CommandPolicyRule.scope == "global")
    else:
        stmt = stmt.where(
            (CommandPolicyRule.scope == "global")
            | ((CommandPolicyRule.scope == "session") & (CommandPolicyRule.session_id == int(session_id)))
        )
    rules = db.scalars(stmt).all()
    matched = [rule for rule in rules if _match(action_value, table_value, rule)]
    explicit = [rule for rule in matched if rule.source in ("approved", "manual")]
    pool = explicit or matched
    rank: Optional[int] = None
    for rule in pool:
        r = _DECISION_RANK.get(rule.decision)
        if r is not None and (rank is None or r < rank):
            rank = r
    verdict = DEFAULT_DECISION if rank is None else _RANK_DECISION[rank]
    if mode == "full" and verdict != "forbidden":
        return "allow"
    return verdict


def remember_approval(
    db: Session,
    *,
    scene_code: str,
    preview: Any,
    session_id: int,
    created_by: int,
    ip: Optional[str] = None,
) -> bool:
    """批准固化：落 scope='session'/source='approved' 规则（幂等，同元组已存在即跳过）。

    返回是否新落行。固化维度=影响预览的 action/table 精确值（'*' 兜底），与
    decide 匹配口径一致。审计 command.policy_approve。
    """
    action_value, table_value = _preview_dims(preview)
    existing = db.scalar(
        select(CommandPolicyRule).where(
            CommandPolicyRule.tenant_id == 1,
            CommandPolicyRule.scope == "session",
            CommandPolicyRule.session_id == int(session_id),
            CommandPolicyRule.scene_code == scene_code,
            CommandPolicyRule.action == action_value,
            CommandPolicyRule.table_name == table_value,
        )
    )
    if existing is not None:
        return False
    now = utcnow()
    db.add(
        CommandPolicyRule(
            tenant_id=1,
            scope="session",
            session_id=int(session_id),
            scene_code=scene_code,
            action=action_value,
            table_name=table_value,
            decision="allow",
            source="approved",
            created_by=int(created_by),
            created_at=now,
            updated_at=now,
        )
    )
    write_audit(
        db,
        action="command.policy_approve",
        user_id=int(created_by),
        target=scene_code,
        detail={"scope": "session", "session_id": int(session_id),
                "action": action_value, "table": table_value, "decision": "allow"},
        ip=ip,
    )
    logger.info("确认策略批准固化：scene=%s session=%s action=%s table=%s",
                scene_code, session_id, action_value, table_value)
    return True


def _rule_item(rule: CommandPolicyRule) -> Dict[str, Any]:
    return {
        "id": int(rule.id),
        "scope": rule.scope,
        "session_id": int(rule.session_id) if rule.session_id is not None else None,
        "scene_code": rule.scene_code,
        "action": rule.action,
        "table_name": rule.table_name,
        "decision": rule.decision,
        "source": rule.source,
        "created_by": int(rule.created_by) if rule.created_by is not None else None,
        "created_at": iso_z(rule.created_at),
    }


def list_rules(
    db: Session,
    *,
    scene_code: Optional[str] = None,
    scope: Optional[str] = None,
    page: int,
    size: int,
) -> Dict[str, Any]:
    """规则分页列表（created_at 倒序）。"""
    stmt = select(CommandPolicyRule).where(CommandPolicyRule.tenant_id == 1)
    if scene_code:
        stmt = stmt.where(CommandPolicyRule.scene_code == scene_code)
    if scope:
        stmt = stmt.where(CommandPolicyRule.scope == scope)
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = db.scalars(
        stmt.order_by(CommandPolicyRule.created_at.desc(), CommandPolicyRule.id.desc())
        .offset((page - 1) * size)
        .limit(size)
    ).all()
    return {"items": [_rule_item(r) for r in rows], "total": total, "page": page, "size": size}


def delete_rule(db: Session, pk: int, *, user_id: int, ip: Optional[str] = None) -> None:
    """删除规则（仅收窄自动化，安全方向）。40401 不存在；审计 command.policy_delete。"""
    rule = db.get(CommandPolicyRule, int(pk))
    if rule is None:
        raise BizError(BizCode.NOT_FOUND, "规则不存在", 404)
    db.delete(rule)
    write_audit(
        db,
        action="command.policy_delete",
        user_id=int(user_id),
        target=rule.scene_code,
        detail={"rule_id": int(rule.id), "scope": rule.scope,
                "action": rule.action, "table": rule.table_name,
                "decision": rule.decision, "source": rule.source},
        ip=ip,
    )
    db.commit()
