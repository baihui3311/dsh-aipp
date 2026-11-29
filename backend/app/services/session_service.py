"""会话管理服务（迭代 2 / T03，契约 7.3；迭代 4 / T02 回放扩展 D4-7/D4-8）。

口径：
- 全部操作仅限本人 active 会话；非本人/已删除/不存在一律 40401（不暴露存在性）
- 列表：置顶优先 + updated_at 倒序；agent_name 实时 join agent 表取当前名（禁快照）
- last_message_preview=最新一条 text 消息前 50 字；message_count=会话内消息总数
- 删除=软删 status='deleted'（用户拍板①：消息行物理保留，第一期不做物理清理）；
  软删后该 id 所有接口 40401
- 写操作落审计：session.rename / session.delete / session.pin（D2-8，chat.send 不落审计）
- 迭代 4 回放扩展（D4-7/D4-8，§7.6）：tool 行（role='tool', msg_type='tool_call'）
  随消息分页天然同构返回（折叠块回放数据源）；assistant 消息项增加 artifacts 数组
  （按 message_id 批量装配，含 columns+rows 全量，「刷新后完整重现」原子性要求）；
  缺省空数组不破坏旧前端（迭代 2 前端对未知 role 行防御性跳过）
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, Optional, Tuple

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.deps import CurrentUser
from app.core.errors import BizCode, BizError
from app.models.agent import Agent
from app.models.chat import ChatMessage, ChatSession
from app.models.channel import ModelChannel
from app.models.expert import Expert
from app.models.llm import LlmCallLog
from app.models.rbac import SysUser
from app.schemas.common import iso_z
from app.services import artifact_service
from app.services.audit_service import write_audit
from app.services.redact import redact_secrets

logger = logging.getLogger(__name__)

__all__ = [
    "list_sessions",
    "get_session_detail",
    "list_messages",
    "rename_session",
    "delete_session",
    "pin_session",
    "rewind_session",
    "export_session",
    "admin_list_sessions",
    "admin_session_detail",
]

_PREVIEW_CHARS = 50  # last_message_preview 取最新 text 消息前 50 字（契约 7.3）


def _get_own_active_session(db: Session, user: CurrentUser, session_id: int) -> ChatSession:
    """取本人 active 会话；非本人/已删除/不存在一律 40401（不暴露存在性）。"""
    session = (
        db.query(ChatSession)
        .filter(
            ChatSession.id == session_id,
            ChatSession.user_id == user.id,
            ChatSession.status == "active",
        )
        .first()
    )
    if session is None:
        raise BizError(BizCode.NOT_FOUND, "会话不存在或已被删除", 404)
    return session


def _agent_brief(db: Session, agent_code: str) -> Tuple[str, str]:
    """实时取智能体当前名称与状态（禁快照）。定义缺失按 offline 兜底（横幅展示用）。"""
    agent = db.query(Agent).filter(Agent.code == agent_code).first()
    if agent is None:
        return agent_code, "offline"
    return agent.name, agent.status


def _parse_content(content_json: str) -> Dict[str, Any]:
    """content_json → 对象；解析失败按空文本兜底（防御，不阻断回放）。"""
    try:
        parsed = json.loads(content_json)
        return parsed if isinstance(parsed, dict) else {"text": str(parsed)}
    except (json.JSONDecodeError, TypeError):
        logger.warning("消息 content_json 解析失败，按空文本回放")
        return {"text": ""}


def _parse_meta(meta_json: Optional[str]) -> Optional[Dict[str, Any]]:
    """meta_json → 对象（NULL→null；解析失败按 None 兜底防御，不阻断回放）。

    迭代 7 / D7-19：RAG 注入留痕四字段（kb_hit_count/kb_doc_ids/kb_degraded/
    kb_latency_ms），导出/追溯数据源（§7.6，前端本期不渲染）。
    """
    if not meta_json:
        return None
    try:
        parsed = json.loads(meta_json)
        return parsed if isinstance(parsed, dict) else None
    except (json.JSONDecodeError, TypeError):
        logger.warning("消息 meta_json 解析失败，按 null 透传")
        return None


def _message_out(row: ChatMessage, artifacts: Optional[list] = None) -> Dict[str, Any]:
    return {
        "id": int(row.id),
        "seq": row.seq,
        "role": row.role,
        "msg_type": row.msg_type,
        "content": _parse_content(row.content_json),
        "truncated": bool(row.truncated),
        "model": row.model,
        "tokens_in": row.tokens_in,
        "tokens_out": row.tokens_out,
        "latency_ms": row.latency_ms,
        "created_at": iso_z(row.created_at),
        # 迭代 4（D4-8）：assistant 行内嵌 artifacts（无产物为空数组，缺省不破坏旧前端）
        "artifacts": artifacts if artifacts is not None else [],
        # 迭代 7（§7.6）：meta_json 透传（NULL→null）
        "meta_json": _parse_meta(row.meta_json),
    }


def _session_out(db: Session, session: ChatSession) -> Dict[str, Any]:
    """详情/写操作响应对象（含 agent_status，供"已下线仅供回看"横幅）。

    迭代 10（T26④ D10-33③）：绑定专家三字段回显。本函数仅服务详情/写操作
    单条路径（list_sessions 自构 items 不经此），单条直查无 N+1。
    专家行已被物理删除时 code/name 回退 None（expert_id 仍回显持久值）。
    """
    agent_name, agent_status = _agent_brief(db, session.agent_code)
    expert_code: Optional[str] = None
    expert_name: Optional[str] = None
    if session.expert_id is not None:
        expert_row = (
            db.query(Expert.code, Expert.name)
            .filter(Expert.id == int(session.expert_id))
            .first()
        )
        if expert_row is not None:
            expert_code, expert_name = expert_row.code, expert_row.name
    # 2026-09-12（027 DDL）：会话级通道绑定回显（additive 缺省 None，不破坏旧前端）；
    # code 持久值恒回显（通道已删除时 name=None，前端按 code 兜底展示）
    channel_name: Optional[str] = None
    if (session.channel_code or "").strip():
        ch_row = (
            db.query(ModelChannel.name)
            .filter(ModelChannel.tenant_id == 1, ModelChannel.code == session.channel_code)
            .first()
        )
        if ch_row is not None:
            channel_name = ch_row.name
    # 2026-10-16 流水页目录改版：详情页 hero 要显「N 条消息」，不能靠列表跳转带参数
    # （深链/刷新时那个参数就不存在了）。本函数只服务单条路径，一次 COUNT 无 N+1。
    message_count = int(
        db.query(func.count(ChatMessage.id)).filter(ChatMessage.session_id == int(session.id)).scalar() or 0
    )
    return {
        "id": int(session.id),
        "agent_code": session.agent_code,
        "agent_name": agent_name,
        "agent_status": agent_status,
        "title": session.title,
        "is_pinned": bool(session.is_pinned),
        # 迭代 6（P1 R6-14）：会话来源（user/task），历史页「定时任务」徽标数据源
        "source": session.source,
        # 迭代 10（T26④ D10-33③）：additive 缺省 None，不破坏旧前端
        "expert_id": int(session.expert_id) if session.expert_id is not None else None,
        "expert_code": expert_code,
        "expert_name": expert_name,
        # 2026-09-12（027）：会话级通道绑定回显，additive 缺省 None 不破坏旧前端
        "channel_code": session.channel_code,
        "channel_name": channel_name,
        "created_at": iso_z(session.created_at),
        "updated_at": iso_z(session.updated_at),
        "message_count": message_count,
        # 2026-10-19（051）：会话级对话权限档位回显（additive；NULL→auto 存量兼容）
        "permission_mode": session.permission_mode or "auto",
    }


_SESSION_ORDERS = {
    "updated_desc": ChatSession.updated_at.desc(),
    "updated_asc": ChatSession.updated_at.asc(),
    "created_desc": ChatSession.created_at.desc(),
    "created_asc": ChatSession.created_at.asc(),
}


def list_sessions(
    db: Session,
    user: CurrentUser,
    page: int,
    size: int,
    q: Optional[str] = None,
    order: str = "updated_desc",
    source: Optional[str] = None,
    pinned: Optional[bool] = None,
) -> Dict[str, Any]:
    """本人会话列表：status='active'、置顶优先 + 时间序（契约 7.3）。

    2026-10-16 流水页目录改版 B1：列表 1417 条远超单页上限 le=100，页签计数与关键词
    搜索都不能在前端算（拿首页数出来的是抽样不是全局），故：
    - q：标题 LIKE（MSSQL 排序规则大小写不敏感，无需 lower()）
    - order：updated/created × desc/asc 四档；**置顶优先恒为首序**（现网契约不变）
    - source / pinned：页签过滤。前端把三档映射成 pinned=true / source=user&pinned=false /
      source=task&pinned=false，与下面 counts 的「置顶优先互斥」三桶严格同口径
    - counts：与列表同一 WHERE、但不含页签维度的 GROUP BY，三桶按「置顶优先」互斥
    """
    conditions = [
        ChatSession.user_id == user.id,
        ChatSession.status == "active",
    ]
    keyword = (q or "").strip()
    if keyword:
        conditions.append(ChatSession.title.like(f"%{keyword}%"))
    if source in ("user", "task"):
        conditions.append(ChatSession.source == source)
    if pinned is not None:
        conditions.append(
            ChatSession.is_pinned == True  # noqa: E712  MSSQL BIT 比较一律 == True
            if pinned
            else or_(ChatSession.is_pinned == False, ChatSession.is_pinned.is_(None))  # noqa: E712
        )

    base = db.query(ChatSession).filter(*conditions)
    total = base.count()
    sessions = (
        base.order_by(ChatSession.is_pinned.desc(), _SESSION_ORDERS.get(order, _SESSION_ORDERS["updated_desc"]))
        .offset((page - 1) * size)
        .limit(size)
        .all()
    )
    # 页签计数：一次 GROUP BY (is_pinned, source)，互斥规则与前端 tabOf 同口径。
    # 变量名不能叫 counts——函数后半段的 counts 是「每会话消息数」映射（P0-2 批量口径）。
    # 计数恒不含 pinned/source（页签本身），其余过滤（q）保留。
    tab_counts = {"pinned": 0, "user": 0, "task": 0}
    for pinned_flag, src, n in (
        db.query(ChatSession.is_pinned, ChatSession.source, func.count(ChatSession.id))
        .filter(
            ChatSession.user_id == user.id,
            ChatSession.status == "active",
            *((ChatSession.title.like(f"%{keyword}%"),) if keyword else ()),
        )
        .group_by(ChatSession.is_pinned, ChatSession.source)
        .all()
    ):
        if pinned_flag:
            tab_counts["pinned"] += int(n)
        elif src == "task":
            tab_counts["task"] += int(n)
        else:
            tab_counts["user"] += int(n)

    items = []
    if sessions:
        # P0-2（2026-09-04）：原每 session 3 查询（agent 概要/消息计数/最新 text 消息）
        # 改 3 次批量查询，消 N+1；语义与原逐条口径逐字段一致
        session_ids = [int(s.id) for s in sessions]
        agent_map = {
            a.code: (a.name, a.status)
            for a in db.query(Agent.code, Agent.name, Agent.status)
            .filter(Agent.code.in_({s.agent_code for s in sessions}))
            .all()
        }
        counts = dict(
            db.query(ChatMessage.session_id, func.count(ChatMessage.id))
            .filter(ChatMessage.session_id.in_(session_ids))
            .group_by(ChatMessage.session_id)
            .all()
        )
        latest_sub = (
            db.query(
                ChatMessage.session_id,
                ChatMessage.content_json,
                func.row_number()
                .over(
                    partition_by=ChatMessage.session_id,
                    order_by=ChatMessage.seq.desc(),
                )
                .label("rn"),
            )
            .filter(
                ChatMessage.session_id.in_(session_ids),
                ChatMessage.msg_type == "text",
                ChatMessage.hidden == False,  # 2026-09-11 撤回墓碑：预览不泄漏撤回段
            )
            .subquery()
        )
        previews = {
            int(sid): str(_parse_content(content).get("text", ""))[:_PREVIEW_CHARS]
            for sid, content in (
                db.query(latest_sub.c.session_id, latest_sub.c.content_json)
                .filter(latest_sub.c.rn == 1)
                .all()
            )
        }

    for session in sessions:
        agent_name, _ = agent_map.get(session.agent_code, (session.agent_code, "offline"))
        message_count = counts.get(int(session.id), 0)
        preview: Optional[str] = previews.get(int(session.id))
        items.append({
            "id": int(session.id),
            "agent_code": session.agent_code,
            "agent_name": agent_name,
            "title": session.title,
            "is_pinned": bool(session.is_pinned),
            # 迭代 6（P1 R6-14）：会话来源（user/task），历史页「定时任务」徽标数据源
            "source": session.source,
            "last_message_preview": preview,
            "message_count": message_count,
            "created_at": iso_z(session.created_at),
            "updated_at": iso_z(session.updated_at),
        })
    return {"items": items, "total": total, "page": page, "size": size, "counts": tab_counts}


def get_session_detail(db: Session, user: CurrentUser, session_id: int) -> Dict[str, Any]:
    """会话详情（续聊进入用）。40401：非本人/已删除/不存在。"""
    return _session_out(db, _get_own_active_session(db, user, session_id))


def list_messages(
    db: Session,
    user: CurrentUser,
    session_id: int,
    before_seq: Optional[int],
    size: int,
) -> Dict[str, Any]:
    """消息分页回放（PRD 5.4）：无 before_seq 取 seq 最大 size 条；有则取 seq < before_seq
    的最近 size 条；响应正序。has_more=是否还有更早消息。

    撤回墓碑（2026-09-11 / 024 chat_message.hidden）：hidden=1 行不回放
    （与装配 _asm_history 同口径）；续聊新消息 hidden=0 天然可见。
    """
    _get_own_active_session(db, user, session_id)  # 归属校验 40401

    query = db.query(ChatMessage).filter(
        ChatMessage.session_id == session_id,
        ChatMessage.hidden == False,
    )
    if before_seq is not None:
        query = query.filter(ChatMessage.seq < before_seq)
    rows = query.order_by(ChatMessage.seq.desc()).limit(size).all()
    rows.reverse()  # 响应正序

    has_more = False
    if rows:
        earliest_seq = rows[0].seq
        has_more = (
            db.query(func.count(ChatMessage.id))
            .filter(
                ChatMessage.session_id == session_id,
                ChatMessage.hidden == False,
                ChatMessage.seq < earliest_seq,
            )
            .scalar()
            or 0
        ) > 0
    # 迭代 4（D4-8）：assistant 消息按 message_id 批量装配 artifacts 内嵌（一次查询，
    # 无 N+1；tool 行无产物不参与装配）
    assistant_ids = [int(row.id) for row in rows if row.role == "assistant"]
    attached = artifact_service.attach_for_messages(db, assistant_ids)
    items = [
        _message_out(row, artifacts=attached.get(int(row.id), [])) for row in rows
    ]
    # 批次 N+1：会话级 token 用量仅首屏计算（上拉加载更早不重复查询）
    usage = _session_usage(db, session_id) if before_seq is None else None
    return {"items": items, "has_more": has_more, "usage": usage}


def _session_usage(db: Session, session_id: int) -> Optional[Dict[str, Any]]:
    """会话 token 用量汇总（批次 N+1，对标 Codex last_token_usage 恢复）。

    last=最后一轮 status='ok' 的 prompt/completion（≈当前上下文）；
    total=全部 ok 记录 in+out 累计（含工具轮）；无 ok 记录返回 None（前端显示 --）。
    """
    last = (
        db.query(LlmCallLog)
        .filter(LlmCallLog.session_id == session_id, LlmCallLog.status == "ok")
        .order_by(LlmCallLog.id.desc())
        .first()
    )
    if last is None:
        return None
    total = (
        db.query(
            func.coalesce(
                func.sum(LlmCallLog.tokens_in + LlmCallLog.tokens_out), 0
            )
        )
        .filter(LlmCallLog.session_id == session_id, LlmCallLog.status == "ok")
        .scalar()
    )
    return {
        "last_tokens_in": last.tokens_in,
        "last_tokens_out": last.tokens_out,
        "total_tokens": int(total or 0),
        "estimated": bool(last.estimated),
    }


def rename_session(
    db: Session, user: CurrentUser, session_id: int, title: str, ip: str
) -> Dict[str, Any]:
    """重命名（trim 1~200 字由 schema 校验 40001）；审计 session.rename。"""
    session = _get_own_active_session(db, user, session_id)
    session.title = title
    session.updated_at = utcnow()
    write_audit(
        db,
        action="session.rename",
        user_id=user.id,
        target=f"session:{session.id}",
        detail={"title": title},
        ip=ip,
    )
    db.commit()
    return _session_out(db, session)


def delete_session(db: Session, user: CurrentUser, session_id: int, ip: str) -> None:
    """软删 status='deleted'（用户拍板①：消息行物理保留）；审计 session.delete；
    此后该 id 所有接口 40401。"""
    session = _get_own_active_session(db, user, session_id)
    session.status = "deleted"
    session.updated_at = utcnow()
    write_audit(
        db,
        action="session.delete",
        user_id=user.id,
        target=f"session:{session.id}",
        detail=None,
        ip=ip,
    )
    db.commit()


def pin_session(
    db: Session, user: CurrentUser, session_id: int, is_pinned: bool, ip: str
) -> Dict[str, Any]:
    """置顶/取消置顶；审计 session.pin。"""
    session = _get_own_active_session(db, user, session_id)
    session.is_pinned = is_pinned
    session.updated_at = utcnow()
    write_audit(
        db,
        action="session.pin",
        user_id=user.id,
        target=f"session:{session.id}",
        detail={"is_pinned": is_pinned},
        ip=ip,
    )
    db.commit()
    return _session_out(db, session)


def rewind_session(
    db: Session, user: CurrentUser, session_id: int, before_seq: int, ip: str
) -> Dict[str, Any]:
    """轮级撤回（2026-09-11 / 024 chat_message.hidden，ADK rewind 对照）：非破坏性
    行级墓碑。

    before_seq=要撤回的用户消息 seq：该行及其后全部可见行标 hidden=1（装配/回放/
    导出/列表预览统一过滤 hidden=0；续聊新消息 hidden=0 天然可见、seq 仍 max+1
    不与墓碑行冲突）。目标行须存在且为 user/text 且未撤回 → 40001；重复撤回对
    已隐藏行幂等。摘要边界被撤回覆盖（summary_seq >= before_seq）→ 置 NULL 全量
    回退（简明原则：下轮装配全量历史，压缩后台任务幂等重算）。审计 session.rewind。
    """
    session = _get_own_active_session(db, user, session_id)
    target = (
        db.query(ChatMessage)
        .filter(
            ChatMessage.session_id == session_id,
            ChatMessage.seq == before_seq,
            ChatMessage.role == "user",
            ChatMessage.msg_type == "text",
            ChatMessage.hidden == False,
        )
        .first()
    )
    if target is None:
        raise BizError(BizCode.PARAM_INVALID, "撤回目标必须是会话中未撤回的用户消息", 400)
    db.query(ChatMessage).filter(
        ChatMessage.session_id == session_id,
        ChatMessage.seq >= before_seq,
        ChatMessage.hidden == False,
    ).update({"hidden": True}, synchronize_session=False)
    if session.summary_seq is not None and int(session.summary_seq) >= before_seq:
        session.summary = None
        session.summary_seq = None
    session.updated_at = utcnow()
    write_audit(
        db,
        action="session.rewind",
        user_id=user.id,
        target=f"session:{session.id}",
        detail={"before_seq": before_seq},
        ip=ip,
    )
    db.commit()
    return _session_out(db, session)


def _redact_deep(obj: Any) -> Any:
    """递归出站脱敏（codex 对照 B-1 管道复用）：dict/list 容器下钻，str 值过
    redact_secrets（密钥命中替换 ***，其余字符原样）；其余类型原样返回。"""
    if isinstance(obj, str):
        return redact_secrets(obj)
    if isinstance(obj, dict):
        return {key: _redact_deep(value) for key, value in obj.items()}
    if isinstance(obj, list):
        return [_redact_deep(item) for item in obj]
    return obj


def export_session(db: Session, user: CurrentUser, session_id: int) -> Dict[str, Any]:
    """会话导出（2026-09-11，JSON 文件下载）：本人 active 会话元信息 + 可见消息
    全量（撤回段不导出，与回放同口径）；全部文本面过 redact 脱敏管道后出站。
    """
    session = _get_own_active_session(db, user, session_id)
    agent_name, agent_status = _agent_brief(db, session.agent_code)
    rows = (
        db.query(ChatMessage)
        .filter(
            ChatMessage.session_id == session_id,
            ChatMessage.hidden == False,
        )
        .order_by(ChatMessage.seq.asc())
        .all()
    )
    assistant_ids = [int(row.id) for row in rows if row.role == "assistant"]
    attached = artifact_service.attach_for_messages(db, assistant_ids)
    messages = [
        _redact_deep(_message_out(row, artifacts=attached.get(int(row.id), [])))
        for row in rows
    ]
    return _redact_deep({
        "session": {
            "id": int(session.id),
            "agent_code": session.agent_code,
            "agent_name": agent_name,
            "agent_status": agent_status,
            "title": session.title,
            "source": session.source,
            "summary": session.summary,
            "created_at": iso_z(session.created_at),
            "updated_at": iso_z(session.updated_at),
            "exported_at": iso_z(utcnow()),
        },
        "messages": messages,
    })


# ---------------------------------------------------------------------------
# 管理面只读会话查看器（024 批次5③，权限点 session:read；与用户侧接口物理隔离，
# 挂 /chat/admin/* 前缀）——原始消息流+meta 审计视图：含已撤回墓碑行、meta_json
# 全量原样、不做出站脱敏（管理面口径为原始数据审计；导出接口仍走 redact 管道）
# ---------------------------------------------------------------------------

def admin_list_sessions(
    db: Session,
    user: CurrentUser,
    *,
    page: int = 1,
    size: int = 20,
    keyword: Optional[str] = None,
) -> Dict[str, Any]:
    """全租户会话列表（024 批次5③）：join sys_user 带用户名；keyword 模糊匹配
    标题/用户名；updated_at 倒序；message_count 仅对本页行做 GROUP BY 聚合。"""
    q = (
        db.query(ChatSession, SysUser.username, SysUser.name)
        .join(SysUser, ChatSession.user_id == SysUser.id)
        .filter(ChatSession.tenant_id == user.tenant_id)
    )
    kw = (keyword or "").strip()
    if kw:
        like = f"%{kw}%"
        q = q.filter(or_(ChatSession.title.like(like), SysUser.username.like(like)))
    total = q.count()
    rows = (
        q.order_by(ChatSession.updated_at.desc(), ChatSession.id.desc())
        .offset((page - 1) * size)
        .limit(size)
        .all()
    )
    session_ids = [int(s.id) for s, _, _ in rows]
    counts: Dict[int, int] = {}
    if session_ids:
        counts = {
            int(sid): int(cnt)
            for sid, cnt in db.query(
                ChatMessage.session_id, func.count(ChatMessage.id)
            )
            .filter(ChatMessage.session_id.in_(session_ids))
            .group_by(ChatMessage.session_id)
            .all()
        }
    items = [
        {
            "id": int(s.id),
            "title": s.title,
            "agent_code": s.agent_code,
            "status": s.status,
            "source": s.source or "user",
            "user_id": int(s.user_id),
            "username": username,
            "user_name": name,
            "message_count": counts.get(int(s.id), 0),
            "created_at": iso_z(s.created_at),
            "updated_at": iso_z(s.updated_at),
        }
        for s, username, name in rows
    ]
    return {"total": total, "page": page, "size": size, "items": items}


def admin_session_detail(db: Session, tenant_id: int, session_id: int) -> Dict[str, Any]:
    """会话原始详情（024 批次5③）：含已撤回墓碑行与全部 meta（原样不脱敏）；
    agent_name 实时 join 取当前名（禁快照，与用户侧同口径）。不存在 → 40401。"""
    session = (
        db.query(ChatSession)
        .filter(ChatSession.id == session_id, ChatSession.tenant_id == tenant_id)
        .first()
    )
    if session is None:
        raise BizError(BizCode.NOT_FOUND, "会话不存在或已被删除", 404)
    owner = db.query(SysUser).filter(SysUser.id == session.user_id).first()
    agent_name, agent_status = _agent_brief(db, session.agent_code)
    rows = (
        db.query(ChatMessage)
        .filter(ChatMessage.session_id == session_id)
        .order_by(ChatMessage.seq.asc())
        .all()
    )
    messages = [
        {
            "id": int(row.id),
            "seq": row.seq,
            "role": row.role,
            "msg_type": row.msg_type,
            "content": _parse_content(row.content_json),
            "meta": _parse_meta(row.meta_json),
            "hidden": bool(row.hidden),
            "truncated": bool(row.truncated),
            "model": row.model,
            "tokens_in": row.tokens_in,
            "tokens_out": row.tokens_out,
            "latency_ms": row.latency_ms,
            "created_at": iso_z(row.created_at),
        }
        for row in rows
    ]
    return {
        "session": {
            "id": int(session.id),
            "title": session.title,
            "agent_code": session.agent_code,
            "agent_name": agent_name,
            "agent_status": agent_status,
            "status": session.status,
            "source": session.source or "user",
            "user_id": int(session.user_id),
            "username": owner.username if owner else None,
            "user_name": owner.name if owner else None,
            "is_pinned": bool(session.is_pinned),
            "summary_seq": session.summary_seq,
            "summary": session.summary,
            "initial_state": _parse_meta(session.initial_state_json)
            if session.initial_state_json
            else None,
            "expert_id": session.expert_id,
            "created_at": iso_z(session.created_at),
            "updated_at": iso_z(session.updated_at),
        },
        "messages": messages,
    }
