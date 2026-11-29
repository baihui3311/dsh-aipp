"""结构化产物服务（迭代 4 / T02，D4-6/D4-8）。

职责：
- create_from_tool：工具执行成功即落 artifact（message_id 暂 NULL，D4-6④；
  行数据内嵌 meta_json={columns,rows} ≤100 行，storage_key 预留置空，拍板②）
- backfill_message：assistant 消息终态落库后回填 message_id
  （正常完成/中断部分落库两分支共用，stream_chat 内跟踪本回合 artifact_ids）
- get_owned：live 拉取归属读取（artifact→session→user 非本人 40401，不暴露存在性；
  归属校验在先，随后下沉数据授权闸：持 datasource:read 或该会话 agent 使用点
  任一点放行，否则 40301——D8-9a 补遗，api 层只验 agent:chat 使用点）
- attach_for_messages：消息回放按 message_id 批量装配 artifacts 数组（D4-8）

口径：
- 两条数据路径（live 拉取 / 回放内嵌）共用 artifact_out 同一序列化函数（D4-8，杜绝口径漂移）
- 中断时已产出 artifact 保留（PRD R4-06）；会话软删不级联（用户拍板①顺延）
- kind: 'data_table'（表格）/ 'report'（HTML 报告产物，2026-09-08 save_report 链启用；
  CHECK 枚举预留 chart/file）
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.core.deps import CurrentUser
from app.core.errors import BizCode, BizError
from app.models.artifact import Artifact
from app.models.chat import ChatSession
from app.services import report_skin
from app.schemas.common import iso_z
from app.services import app_publish_service

logger = logging.getLogger(__name__)

__all__ = [
    "artifact_out",
    "attach_for_messages",
    "backfill_message",
    "create_attachment",
    "create_from_tool",
    "get_owned",
    "list_for_user",
]


def artifact_out(artifact: Artifact) -> Dict[str, Any]:
    """artifact 全量序列化（live 拉取与回放内嵌共用，D4-8）。

    meta_json 解析失败按空 columns/rows 兜底（防御，不阻断回放）；
    kind='report' 额外带 html 或 md 全文（2026-09-14 format=md；data_table 行恒 None）。
    """
    try:
        meta = json.loads(artifact.meta_json)
        columns = meta.get("columns") if isinstance(meta, dict) else None
        rows = meta.get("rows") if isinstance(meta, dict) else None
        html = meta.get("html") if isinstance(meta, dict) else None
        md = meta.get("md") if isinstance(meta, dict) else None
    except (json.JSONDecodeError, TypeError):
        logger.warning("artifact meta_json 解析失败，按空表回放：id=%s", artifact.id)
        columns, rows, html, md = None, None, None, None
    return {
        "id": int(artifact.id),
        "kind": artifact.kind,
        "title": artifact.title,
        "columns": columns if isinstance(columns, list) else [],
        "rows": rows if isinstance(rows, list) else [],
        "html": html if isinstance(html, str) else None,
        "md": md if isinstance(md, str) else None,
        "row_count": artifact.rows_count,
        "truncated": bool(artifact.truncated),
        "created_at": iso_z(artifact.created_at),
    }


def create_from_tool(
    db: Session,
    *,
    user_id: int,
    session_id: int,
    title: str,
    data: Dict[str, Any],
) -> int:
    """工具成功结果自动转 artifact（D4-6①；0 行也产生空表卡片，PRD 5.2）。

    data = 公共核心/模板执行器结果 {columns, rows, row_count, truncated}；
    message_id 暂 NULL，终态由 backfill_message 回填。返回 artifact_id。
    """
    meta = {"columns": data.get("columns") or [], "rows": data.get("rows") or []}
    artifact = Artifact(
        session_id=session_id,
        message_id=None,
        kind="data_table",
        title=str(title)[:200],
        storage_key=None,  # 拍板②：本期一律 NULL（图表/大产物期启用）
        rows_count=int(data.get("row_count") or 0),
        truncated=bool(data.get("truncated")),
        meta_json=json.dumps(meta, ensure_ascii=False),
        created_by=user_id,
    )
    db.add(artifact)
    db.commit()
    return int(artifact.id)


def create_report(
    db: Session,
    *,
    user_id: int,
    session_id: int,
    title: str,
    html: Optional[str] = None,
    md: Optional[str] = None,
) -> int:
    """报告产物落库（2026-09-08，save_report 工具链）：kind='report'，
    全文内嵌 meta_json（2026-09-14 起 html= → {"html": ...} 单文件 HTML 报告，
    md= → {"md": ...} Markdown 文档，二选一由调用方保证），（CHECK 枚举预留期启用，
    D4-14）；message_id 暂 NULL，终态由 backfill_message 回填（与 data_table 同口径）。
    返回 artifact_id。
    """
    meta: Dict[str, Any] = {"md": md} if md is not None else {
        "html": report_skin.apply_skin(html or ""),
    }
    artifact = Artifact(
        session_id=session_id,
        message_id=None,
        kind="report",
        title=str(title)[:200],
        storage_key=None,
        rows_count=0,
        truncated=False,
        meta_json=json.dumps(meta, ensure_ascii=False),
        created_by=user_id,
    )
    db.add(artifact)
    db.commit()
    return int(artifact.id)


def create_attachment(
    db: Session,
    *,
    user_id: int,
    session_id: int,
    filename: str,
    content: str,
) -> int:
    """附件工件直通（024 批次5②，ADK save_input_blobs_as_artifacts 简化版）：
    附件随 user 消息入库时同步落 artifact kind='file'（CHECK 枚举预留期启用），
    meta_json={filename, content, chars}（全文内嵌，版本1 口径与 report 同）；
    message_id 暂 NULL，user 消息落库后由调用方 backfill_message 回填。返回 artifact_id。
    """
    artifact = Artifact(
        session_id=session_id,
        message_id=None,
        kind="file",
        title=str(filename)[:200],
        storage_key=None,
        rows_count=0,
        truncated=False,
        meta_json=json.dumps(
            {"filename": filename, "content": content, "chars": len(content)},
            ensure_ascii=False,
        ),
        created_by=user_id,
    )
    db.add(artifact)
    db.commit()
    return int(artifact.id)


def list_for_user(
    db: Session,
    user: CurrentUser,
    *,
    page: int = 1,
    size: int = 20,
) -> Dict[str, Any]:
    """本人工件清单（024 批次5② GET /chat/artifacts）：tenant+user 归属经
    artifact→session join（active 会话口径与 get_owned 一致），id 倒序分页；
    摘要不含 columns/rows/html 全量（live 全量走既有 GET /chat/artifacts/{id}）。
    """
    q = (
        db.query(Artifact)
        .join(ChatSession, Artifact.session_id == ChatSession.id)
        .filter(
            ChatSession.tenant_id == user.tenant_id,
            ChatSession.user_id == user.id,
            ChatSession.status == "active",
        )
    )
    total = q.count()
    rows = (
        q.order_by(Artifact.id.desc())
        .offset((page - 1) * size)
        .limit(size)
        .all()
    )
    items = [
        {
            "id": int(a.id),
            "session_id": int(a.session_id),
            "message_id": int(a.message_id) if a.message_id is not None else None,
            "kind": a.kind,
            "title": a.title,
            "row_count": a.rows_count,
            "truncated": bool(a.truncated),
            "created_at": iso_z(a.created_at),
        }
        for a in rows
    ]
    return {"total": total, "page": page, "size": size, "items": items}


def backfill_message(db: Session, artifact_ids: List[int], message_id: int) -> None:
    """终态回填 message_id（D4-6④：正常完成/中断部分落库两分支共用）。

    仅回填仍 NULL 的行（幂等；中断重入安全）。
    """
    if not artifact_ids:
        return
    (
        db.query(Artifact)
        .filter(Artifact.id.in_(artifact_ids), Artifact.message_id.is_(None))
        .update({"message_id": message_id}, synchronize_session=False)
    )
    db.commit()


def get_owned(db: Session, user: CurrentUser, artifact_id: int) -> Dict[str, Any]:
    """live 拉取（D4-8 + D8-9a）：归属校验在先，数据授权闸在后。

    校验链（40401 不暴露存在性，须在授权闸之前）：
    1. artifact 不存在 → 40401；session 缺失/非本人 → 40401
    2. 数据授权闸（D8-9a 补遗，方案 A）：持 datasource:read 直接放行（兜底单点
       向后兼容）；否则按会话 agent_code 经 resolve_required_permission 取使用点
       清单，任持一点即放行；全无 → 40301（api 层已只验 agent:chat 使用点）
    """
    artifact = db.get(Artifact, artifact_id)
    if artifact is None:
        raise BizError(BizCode.NOT_FOUND, "产物不存在或已被删除", 404)
    session = db.get(ChatSession, artifact.session_id)
    if session is None or session.user_id != user.id:
        raise BizError(BizCode.NOT_FOUND, "产物不存在或已被删除", 404)
    if "datasource:read" not in user.permissions:
        required = app_publish_service.resolve_required_permission(db, session.agent_code)
        if not required or not any(p in user.permissions for p in required):
            raise BizError(BizCode.PERMISSION_DENIED, "无该操作权限", 403)
    return artifact_out(artifact)


def attach_for_messages(db: Session, message_ids: List[int]) -> Dict[int, List[Dict[str, Any]]]:
    """消息回放批量装配（D4-8）：message_id → [artifact_out, ...]（按 id 正序）。"""
    if not message_ids:
        return {}
    artifacts = (
        db.query(Artifact)
        .filter(Artifact.message_id.in_(message_ids))
        .order_by(Artifact.id.asc())
        .all()
    )
    attached: Dict[int, List[Dict[str, Any]]] = {}
    for artifact in artifacts:
        if artifact.message_id is None:
            continue
        attached.setdefault(int(artifact.message_id), []).append(artifact_out(artifact))
    return attached
