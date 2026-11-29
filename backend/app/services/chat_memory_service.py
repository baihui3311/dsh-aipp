"""对话记忆服务（2026-09-11 / 024 DDL chat_memory 表，ADK MemoryService 对照）。

- 写侧 remember：save_memory 工具直通调用（自开 SessionLocal——execute 经
  to_thread 调用不与请求会话跨线程共享；commit 自理），bge-m3 向量化后落行
  （口径同 kb_chunk：L2 归一化 float32x1024 小端=4096 字节）；模型未就绪抛
  EmbeddingNotReadyError 交 execute 结构化回填，对话不中断。
- 读侧 recall：装配期 _asm_memory_injection 每轮以 input_text 检索本人记忆
  （ADK preload_memory 语义）——候选取最近 _RECALL_MAX_CANDIDATES 条载入内存
  算余弦（存储即归一化→点积，同 kb_search_service 口径）；模型未就绪/查询为
  空/任何异常 → []（fail-open 不阻断对话，注入段零开销跳过）。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, select, update

from app.core.database import SessionLocal, utcnow
from app.models.chat import ChatMemory
from app.services.kb_embedding_service import embedding_service
from app.services.llm_gateway import est_tokens

logger = logging.getLogger(__name__)

__all__ = [
    "remember", "recall", "recall_detached",
    "list_memories", "deactivate_memory", "deactivate_all", "count_active",
    "fetch_active", "apply_consolidation", "find_duplicates",
]

RECALL_TOP_K = 5                # 每轮注入条数上限（plan 批次3 口径）
_RECALL_MAX_CANDIDATES = 2000   # 余弦内存算候选硬护栏（防行数增长拖慢装配）
# 注入路径最低余弦门槛（批次 N+2）：bge-m3 相关句对通常 >0.45、无关 <0.35；
# 0.35 为保守下界（宁多注勿漏注——误注入有「以当前为准」兜底，漏注入丢个性化）。
# 仅注入路径消费（_compute_memory_hits）；recall_memory 工具路径不过滤（模型看 score 自判）。
RECALL_MIN_SCORE = 0.35

# 2.1.47 记忆生命周期（Codex memories 对照）：整合触发阈值 / 自动提炼去重门槛
CONSOLIDATE_THRESHOLD = 120     # 单用户 active 记忆达到即触发轻量 LLM 整合
DEDUP_COSINE = 0.9              # 自动提炼候选与既有记忆余弦 ≥0.9 视为重复丢弃


def remember(
    tenant_id: int, user_id: int, session_id: Optional[int], content: str
) -> int:
    """向量化并落一条记忆（自管会话与提交），返回 memory id。

    供 tool_service.execute save_memory 分支经 asyncio.to_thread 调用；
    嵌入失败（模型未就绪）向上抛 EmbeddingNotReadyError。
    """
    blob = embedding_service.embed([content])[0]
    with SessionLocal() as db:
        row = ChatMemory(
            tenant_id=tenant_id,
            user_id=user_id,
            session_id=session_id,
            content=content,
            embedding=blob,
            content_tokens=est_tokens(content),
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return int(row.id)


def recall(
    db: Any, tenant_id: int, user_id: int, query: str, top_k: int = RECALL_TOP_K,
    min_score: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """按查询语义检索本人记忆，按余弦降序返回 [{id, content, session_id, created_at, score}]。

    min_score 非空时先按分数过滤再截 top_k（注入路径传 RECALL_MIN_SCORE 挡无关记忆；
    工具路径默认 None 不过滤——score 随行返回，模型自判）。
    fail-open 口径：模型未就绪 / 查询为空 / 无嵌入候选 / 任何异常 → []（对话照常）。
    """
    if not query.strip():
        return []
    if not embedding_service.check_ready():
        return []
    try:
        import numpy as np

        blob = embedding_service.embed([query])[0]
        qvec = np.frombuffer(blob, dtype="<f4")
        rows = (
            db.execute(
                select(
                    ChatMemory.id,
                    ChatMemory.content,
                    ChatMemory.session_id,
                    ChatMemory.created_at,
                    ChatMemory.embedding,
                )
                .where(
                    ChatMemory.tenant_id == tenant_id,
                    ChatMemory.user_id == user_id,
                    ChatMemory.embedding.isnot(None),
                    ChatMemory.is_active == True,  # noqa: E712 —— 墓碑不参与检索（050）
                )
                .order_by(ChatMemory.id.desc())
                .limit(_RECALL_MAX_CANDIDATES)
            )
            .all()
        )
        if not rows:
            return []
        matrix = np.stack([np.frombuffer(row.embedding, dtype="<f4") for row in rows])
        scores = matrix @ qvec
        order = sorted(
            (i for i in range(len(rows))
             if min_score is None or float(scores[i]) >= min_score),
            key=lambda i: float(scores[i]), reverse=True,
        )[:top_k]
        hits = [
            {
                "id": int(rows[i].id),
                "content": str(rows[i].content),
                "session_id": rows[i].session_id,
                "created_at": rows[i].created_at,
                "score": float(scores[i]),
            }
            for i in order
        ]
        if hits:
            _touch_usage([h["id"] for h in hits])
        return hits
    except Exception:  # noqa: BLE001 —— 装配期检索 fail-open，不阻断对话
        logger.exception("对话记忆检索失败（fail-open 跳过注入）")
        return []


def _touch_usage(memory_ids: List[int]) -> None:
    """命中计数（2.1.47 反馈闭环，Codex usage_count 同语义）：preload 注入与
    recall 工具命中均 +1。自开短会话提交（不动调用方事务），失败仅日志。"""
    if not memory_ids:
        return
    try:
        with SessionLocal() as db:
            db.execute(
                update(ChatMemory)
                .where(ChatMemory.id.in_(memory_ids))
                .values(usage_count=ChatMemory.usage_count + 1, last_used_at=utcnow())
            )
            db.commit()
    except Exception:  # noqa: BLE001 —— 计数失败不影响检索主链
        logger.exception("记忆命中计数失败（忽略）")


def recall_detached(
    tenant_id: int, user_id: int, query: str, top_k: int = RECALL_TOP_K
) -> List[Dict[str, Any]]:
    """自开 SessionLocal 检索（批次 N+2 recall_memory 工具路径）：execute 经
    asyncio.to_thread 调用不与请求会话跨线程共享，自管会话同 remember 口径。"""
    with SessionLocal() as db:
        return recall(db, tenant_id, user_id, query, top_k=top_k)


# ---------------------------------------------------------------------------
# 记忆生命周期（2.1.47，Codex memories 对照五特性①②③的同步数据面）
# ---------------------------------------------------------------------------

def list_memories(
    db: Any, tenant_id: int, user_id: int, *, page: int = 1, size: int = 20,
    keyword: str = "",
) -> Tuple[int, List[Dict[str, Any]]]:
    """管理面板分页清单（仅 is_active=1；keyword LIKE 过滤；created_at 降序）。
    返回 (total, items)；items 不带 embedding（面板无需向量）。"""
    base = select(ChatMemory).where(
        ChatMemory.tenant_id == tenant_id,
        ChatMemory.user_id == user_id,
        ChatMemory.is_active == True,  # noqa: E712
    )
    if keyword.strip():
        base = base.where(ChatMemory.content.like(f"%{keyword.strip()}%"))
    total = db.execute(select(func.count()).select_from(base.subquery())).scalar() or 0
    rows = (
        db.execute(
            base.order_by(ChatMemory.created_at.desc(), ChatMemory.id.desc())
            .offset(max(0, page - 1) * size)
            .limit(size)
        )
        .scalars()
        .all()
    )
    return int(total), [
        {
            "id": int(r.id),
            "content": str(r.content),
            "content_tokens": r.content_tokens,
            "usage_count": int(r.usage_count or 0),
            "last_used_at": r.last_used_at,
            "created_at": r.created_at,
        }
        for r in rows
    ]


def deactivate_memory(tenant_id: int, user_id: int, memory_id: int) -> bool:
    """单条软删（墓碑；归属校验应用层 tenant+user 双条件）。返回是否命中。"""
    with SessionLocal() as db:
        result = db.execute(
            update(ChatMemory)
            .where(
                ChatMemory.id == memory_id,
                ChatMemory.tenant_id == tenant_id,
                ChatMemory.user_id == user_id,
                ChatMemory.is_active == True,  # noqa: E712
            )
            .values(is_active=False)
        )
        db.commit()
        return bool(result.rowcount)


def deactivate_all(tenant_id: int, user_id: int) -> int:
    """一键清空（全部 active 置墓碑）。返回墓碑化条数。"""
    with SessionLocal() as db:
        result = db.execute(
            update(ChatMemory)
            .where(
                ChatMemory.tenant_id == tenant_id,
                ChatMemory.user_id == user_id,
                ChatMemory.is_active == True,  # noqa: E712
            )
            .values(is_active=False)
        )
        db.commit()
        return int(result.rowcount or 0)


def count_active(tenant_id: int, user_id: int) -> int:
    """存活记忆条数（整合触发阈值判断用）。"""
    with SessionLocal() as db:
        return int(
            db.execute(
                select(func.count()).select_from(ChatMemory).where(
                    ChatMemory.tenant_id == tenant_id,
                    ChatMemory.user_id == user_id,
                    ChatMemory.is_active == True,  # noqa: E712
                )
            ).scalar() or 0
        )


def fetch_active(
    tenant_id: int, user_id: int, limit: int = 300
) -> List[Dict[str, Any]]:
    """整合候选全量（is_active=1，按 created_at 升序，含量化向量）。"""
    with SessionLocal() as db:
        rows = (
            db.execute(
                select(ChatMemory)
                .where(
                    ChatMemory.tenant_id == tenant_id,
                    ChatMemory.user_id == user_id,
                    ChatMemory.is_active == True,  # noqa: E712
                )
                .order_by(ChatMemory.created_at.asc(), ChatMemory.id.asc())
                .limit(limit)
            )
            .scalars()
            .all()
        )
        return [
            {
                "id": int(r.id),
                "content": str(r.content),
                "created_at": r.created_at,
                "usage_count": int(r.usage_count or 0),
                "embedding": r.embedding,
            }
            for r in rows
        ]


def apply_consolidation(
    tenant_id: int,
    user_id: int,
    session_id: Optional[int],
    merge_groups: List[Dict[str, Any]],
    delete_ids: List[int],
) -> Dict[str, Any]:
    """整合落地（③）：merge 组→新条目落库+源条目墓碑；delete_ids→墓碑。
    所有 id 先做归属过滤（仅本人在 fetch_active 里出现过的 id 才生效）。
    新条目 content 上限沿用 save_memory 2000 字符口径。"""
    valid_ids = set()
    for group in merge_groups:
        valid_ids.update(int(i) for i in group.get("source_ids") or [])
    valid_ids.update(int(i) for i in delete_ids or [])
    known = {row["id"] for row in fetch_active(tenant_id, user_id, limit=1000)}
    valid_ids &= known

    merged_rows: List[Dict[str, Any]] = []
    for group in merge_groups:
        source_ids = [int(i) for i in group.get("source_ids") or [] if int(i) in valid_ids]
        content = str(group.get("content") or "").strip()[:2000]
        if content and source_ids:
            merged_rows.append({"content": content, "source_ids": source_ids})

    removed = 0
    added = 0
    with SessionLocal() as db:
        tombstone_ids = set(valid_ids)
        for group in merged_rows:
            tombstone_ids.update(group["source_ids"])
        if tombstone_ids:
            result = db.execute(
                update(ChatMemory)
                .where(
                    ChatMemory.id.in_(tombstone_ids),
                    ChatMemory.tenant_id == tenant_id,
                    ChatMemory.user_id == user_id,
                )
                .values(is_active=False)
            )
            removed = int(result.rowcount or 0)
        for group in merged_rows:
            blob = embedding_service.embed([group["content"]])[0]
            db.add(ChatMemory(
                tenant_id=tenant_id,
                user_id=user_id,
                session_id=session_id,
                content=group["content"],
                embedding=blob,
                content_tokens=est_tokens(group["content"]),
            ))
            added += 1
        db.commit()
    return {"removed": removed, "added": added,
            "merge_groups": len(merged_rows), "delete_ids": len(valid_ids & set(delete_ids or []))}


def find_duplicates(
    tenant_id: int, user_id: int, contents: List[str], threshold: float = DEDUP_COSINE
) -> List[bool]:
    """自动提炼候选去重（④）：逐条与本人 active 记忆算最大余弦，
    ≥threshold 视为重复。嵌入未就绪 → 全 False（宁重复勿丢，fail-open）。"""
    if not contents:
        return []
    if not embedding_service.check_ready():
        return [False] * len(contents)
    try:
        import numpy as np

        rows = fetch_active(tenant_id, user_id, limit=_RECALL_MAX_CANDIDATES)
        if rows:
            matrix = np.stack([
                np.frombuffer(r["embedding"], dtype="<f4")
                for r in rows if r["embedding"]
            ])
        else:
            matrix = None
        cand = np.stack([
            np.frombuffer(b, dtype="<f4")
            for b in embedding_service.embed(list(contents))
        ])
        flags: List[bool] = []
        for vec in cand:
            if matrix is None:
                flags.append(False)
                continue
            flags.append(bool(float((matrix @ vec).max()) >= threshold))
        return flags
    except Exception:  # noqa: BLE001 —— 去重失败不阻断提炼主链
        logger.exception("记忆去重计算失败（按全部新增处理）")
        return [False] * len(contents)
