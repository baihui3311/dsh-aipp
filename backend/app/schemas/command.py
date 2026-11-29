"""受控命令 schemas（迭代 10 / T07，契约 §7.5）。

输出模型仅作形状约定——服务层返回 dict（平台传统：service → dict → ok() 封装）；
时间字段一律 str（iso_z，共享约定 2）。

红线（D10-17）：confirm_token 服务端持有，任何出参模型不得含该字段；
列表项不含 draft_json，详情 draft 仅 {params, preview}（token 已剥离）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel

COMMAND_STATUSES = ("draft", "confirmed", "executed", "failed", "cancelled")


class CommandListItem(BaseModel):
    """命令中心列表项（§7.5：draft_json 不回显于列表）。"""

    id: int
    command_id: str
    scene_code: str
    status: str
    agent_code: Optional[str] = None
    created_by: int
    confirm_by: Optional[int] = None
    created_at: Optional[str] = None
    expire_at: Optional[str] = None


class CommandDraftView(BaseModel):
    """详情内 draft 视图（confirm_token 服务端剥离后）。"""

    params: Dict[str, Any]
    preview: Dict[str, Any]


class AuditTrailItem(BaseModel):
    """详情内审计轨迹项（command.* 族，按时间升序）。"""

    action: str
    user_id: Optional[int] = None
    detail: Optional[Any] = None
    created_at: Optional[str] = None


class CommandDetail(BaseModel):
    """命令详情（§7.5：draft + result + audit_trail）。"""

    id: int
    command_id: str
    scene_code: str
    status: str
    agent_code: Optional[str] = None
    session_id: Optional[int] = None
    created_by: int
    confirm_by: Optional[int] = None
    confirm_at: Optional[str] = None
    executed_at: Optional[str] = None
    created_at: Optional[str] = None
    expire_at: Optional[str] = None
    draft: CommandDraftView
    result: Optional[Dict[str, Any]] = None
    audit_trail: List[AuditTrailItem] = []


class ConfirmResult(BaseModel):
    """confirm 出参（§7.5：executed|failed + result；幂等重放同形）。"""

    status: str
    result: Optional[Dict[str, Any]] = None


class CancelResult(BaseModel):
    """cancel 出参。"""

    status: str
