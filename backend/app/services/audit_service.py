"""审计服务：audit_log 写入（action/target/detail_json/ip）。

共享约定 3：action 命名 {模块}.{动词}；detail_json 禁记密码/token 原文（调用方负责脱敏）。
"""
from __future__ import annotations

import json
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models.audit import AuditLog


def write_audit(
    db: Session,
    *,
    action: str,
    user_id: Optional[int] = None,
    target: Optional[str] = None,
    detail: Optional[Any] = None,
    ip: Optional[str] = None,
) -> None:
    """写入一条审计记录（仅 add，由调用方随业务操作一并 commit，保证同事务）。"""
    entry = AuditLog(
        user_id=user_id,
        action=action,
        target=target,
        detail_json=json.dumps(detail, ensure_ascii=False) if detail is not None else None,
        ip=ip,
    )
    db.add(entry)
