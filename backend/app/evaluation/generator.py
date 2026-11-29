"""从历史会话批量生成回归用例（#126 ADK 对照 dev_server 一键存例设计移植）。

数据源：chat_message（tool 行留痕即轨迹；llm_call_log 供后续扩展计量维度）。
切分：会话内按 seq 遍历，user text 消息开新回合，tool 行归当前回合，
assistant text 为回合结束标记；产出 case_id=session{sid}-r{seq} 幂等。
只有含工具调用的回合生成用例（纯对话轮无轨迹可比，回归价值低）。
"""
from __future__ import annotations

import json
import logging
from typing import List, Optional

from sqlalchemy.orm import Session

from app.evaluation.case_model import EvalCase, ExpectedTrajectory
from app.models.chat import ChatMessage, ChatSession
from app.models.llm import LlmCallLog

logger = logging.getLogger(__name__)


def _decode_text(content_json: Optional[str]) -> Optional[str]:
    if not content_json:
        return None
    try:
        text = json.loads(content_json).get("text")
    except (json.JSONDecodeError, AttributeError):
        return None
    return str(text) if text else None


def _decode_tool(content_json: Optional[str]) -> Optional[str]:
    if not content_json:
        return None
    try:
        tool = json.loads(content_json).get("tool")
    except (json.JSONDecodeError, AttributeError):
        return None
    return str(tool) if tool else None


def collect_cases(
    db: Session,
    *,
    session_id: Optional[int] = None,
    min_tools: int = 1,
    limit: Optional[int] = None,
) -> List[EvalCase]:
    """扫描历史会话（有 tool 行的），按回合生成 EvalCase 列表。

    min_tools：回合工具调用数下限；limit：最多产出用例数（按会话倒序取新会话优先）。
    """
    session_ids = [
        int(row[0])
        for row in db.query(ChatMessage.session_id)
        .filter(ChatMessage.role == "tool", ChatMessage.msg_type == "tool_call")
        .distinct()
        .order_by(ChatMessage.session_id.desc())
        .all()
    ]
    if session_id is not None:
        session_ids = [sid for sid in session_ids if sid == int(session_id)]

    cases: List[EvalCase] = []
    for sid in session_ids:
        if limit is not None and len(cases) >= limit:
            break
        sess = db.query(ChatSession).filter(ChatSession.id == sid).first()
        if sess is None:
            continue
        rows = (
            db.query(ChatMessage)
            .filter(ChatMessage.session_id == sid)
            .order_by(ChatMessage.seq.asc())
            .all()
        )
        tokens = {
            int(row[0]): int(row[1] or 0)
            for row in db.query(LlmCallLog.message_id, LlmCallLog.tokens_in)
            .filter(LlmCallLog.session_id == sid, LlmCallLog.message_id.isnot(None))
            .all()
        }

        # 回合切分：user 开回合，tool 归回合，assistant 收回合
        current: Optional[dict] = None
        rounds: List[dict] = []
        for row in rows:
            if row.role == "user" and row.msg_type == "text":
                current = {"user_seq": int(row.seq), "input": _decode_text(row.content_json),
                           "tools": [], "message_id": None}
                rounds.append(current)
            elif row.role == "tool" and row.msg_type == "tool_call" and current is not None:
                tool = _decode_tool(row.content_json)
                if tool:
                    current["tools"].append(tool)
            elif row.role == "assistant" and row.msg_type == "text" and current is not None:
                current["message_id"] = int(row.id)
                current = None

        for rnd in rounds:
            if len(rnd["tools"]) < min_tools or not rnd["input"]:
                continue
            if limit is not None and len(cases) >= limit:
                break
            cases.append(EvalCase(
                case_id=f"session{sid}-r{rnd['user_seq']}",
                name=f"会话{sid} 回合{rnd['user_seq']}（{rnd['input'][:24]}…）",
                conversation=[{"role": "user", "content": rnd["input"]}],
                expected_trajectory=ExpectedTrajectory(
                    tools=rnd["tools"], order="any_order", ignore_args=True,
                ),
                source={
                    "session_id": sid,
                    "user_msg_seq": rnd["user_seq"],
                    "assistant_message_id": rnd["message_id"],
                    "tokens_in": tokens.get(rnd["message_id"], 0),
                },
            ))
    return cases
