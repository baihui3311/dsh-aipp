"""混合检索服务（迭代 7 / T04，D7-14~D7-16/D7-21，契约 §7.4）。

主流水线（检索测试台与对话 RAG 注入共用同一管线零分叉，共享约定 49）：
  预过滤三剔除（D7-21：disabled 库由 API/装配层前置剔除、非 done 文档 EXISTS 剔除、
  向量路额外 embedding IS NOT NULL；候选硬护栏 kb_search_max_candidates=20000，
  超限按 doc_id,seq 截断 + WARN）
  → numpy 余弦（D7-14：库存储即 L2 归一化小端 float32，查询向量同法归一化，
    余弦=矩阵乘点积，无 Python 循环）
  → jieba 关键词打分（D7-15：lcut terms 过滤 → tf=content.count(t) 子串计数
    → kw_raw=Σln(1+tf)，content 不再分词——万级 chunk 全文分词成本不可接受）
  → 两路各自 min-max 归一（退化规则：max=min 含全零/单候选 → 全体 0，
    关键词路不产生虚假区分度）
  → 融合 fused=0.7×v_norm+0.3×kw_norm（FUSION_* 模块常量，D7-8 服务端常量
    不入库禁入配置，pytest 锁定）→ 降序 top_k（同分 chunk_id 升序兜底确定性）

降级矩阵（D7-6/D7-15⑥）：模型未就绪 / embed 异常 / 零嵌入候选 → 跳过向量路，
fused=kw_norm 关键词单路直出，degraded=true 且 vector_score 全 0（结构不变）。

KeywordEngine 策略抽象（D7-16，R7-11 P1 代码就绪）：
- 协议 score(db, base_ids, terms, query) -> Dict[chunk_id, kw_raw]（归一前原始分）；
  AppKeywordEngine（D7-15 jieba 实现，默认；返回全部预过滤候选，未命中 0 分）
- FtsKeywordEngine（CONTAINSTABLE 写法，RANK 即 kw_raw；settings.kb_keyword_engine='fts'
  时选用，启动懒检测 IsFullTextInstalled + kb_chunk 全文索引双查，未装 → WARN 回落
  app 不 crash；每次检索重检不缓存——DBA 装完组件无需重启应用）；
  全文索引建置=scripts/ddl/kb_fts_optional.sql（DBA 可选，不进 007 自动迁移）
"""
from __future__ import annotations

import json
import logging
import math
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import numpy as np
from sqlalchemy import bindparam, select, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import BizCode, BizError
from app.models.kb import KbBase, KbChunk, KbDoc
from app.schemas.kb import KbSearchIn
from app.services.kb_embedding_service import embedding_service

logger = logging.getLogger(__name__)

__all__ = [
    "FUSION_VECTOR_WEIGHT",
    "FUSION_KEYWORD_WEIGHT",
    "SearchItem",
    "SearchResult",
    "KeywordEngine",
    "AppKeywordEngine",
    "FtsKeywordEngine",
    "jieba_terms",
    "search",
    "search_api",
]

# 融合权重（D7-15⑤/D7-8：服务端模块常量，禁入库禁入配置，pytest 锁定）
FUSION_VECTOR_WEIGHT = 0.7
FUSION_KEYWORD_WEIGHT = 0.3

# jieba 模块导入 + 首次分词预热（词典加载有百 ms 级一次性成本；预热防首次
# 对话注入撞 3s 超时护栏，D7-18⑥ N2 口径）。导入失败不致命——关键词路整体 0 分。
try:
    import jieba

    jieba.lcut("预热")
except Exception:  # noqa: BLE001 —— jieba 不可用退化为全 0 关键词路（向量路不受影响）
    jieba = None  # type: ignore[assignment]
    logger.warning("jieba 导入/预热失败，关键词路整体 0 分", exc_info=True)


# ---------------------------------------------------------------------------
# 结果结构
# ---------------------------------------------------------------------------

@dataclass
class SearchItem:
    """单条检索结果（三项得分均为 [0,1] 归一值；degraded 时 vector_score=0）。"""

    chunk_id: int
    doc_id: int
    doc_name: str
    seq: int
    content: str
    token_count: int
    meta: Optional[Dict[str, Any]]
    vector_score: float
    keyword_score: float
    fused_score: float


@dataclass
class SearchResult:
    """检索管线产出（§7.4 响应同构；零结果=items 空非错误）。"""

    degraded: bool
    engine: str                       # 实际生效的关键词引擎（fts 未装回落后为 'app'）
    took_ms: int
    items: List[SearchItem] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 纯函数（便于单测）：分词 / 关键词原始分 / min-max 归一 / 余弦
# ---------------------------------------------------------------------------

def jieba_terms(query: str) -> List[str]:
    """查询分词（D7-15①）：lcut → 去空白、去长度 1 且非字母数字的 token。

    空 terms → 关键词路整体 0 分（调用方判空短路）。jieba 不可用 → 空列表。
    """
    if jieba is None:
        return []
    terms: List[str] = []
    for token in jieba.lcut(query):
        token = token.strip()
        if not token:
            continue
        if len(token) == 1 and not token.isalnum():
            continue
        terms.append(token)
    return terms


def _keyword_raw(content: str, terms: List[str]) -> float:
    """单候选关键词原始分（D7-15②）：tf=子串计数，kw_raw=Σln(1+tf)。"""
    score = 0.0
    for term in terms:
        tf = content.count(term)
        if tf > 0:
            score += math.log(1 + tf)
    return score


def _minmax_normalize(raw: Dict[int, float]) -> Dict[int, float]:
    """候选集内 min-max 归一（D7-15③④）。

    max=min 分派：全零 → 全体 0（无信号）；非零（单候选/同分）→ 全体 1.0——并列候选
    即候选集内最优（R10-fix 2026-09-04：原"全体 0"使唯一命中在检索台显示全 0.00，
    排序不受影响——同分并列次序仍由 chunk_id 兜底）。
    """
    if not raw:
        return {}
    low = min(raw.values())
    high = max(raw.values())
    if high <= low:
        return {key: (1.0 if high > 0 else 0.0) for key in raw}
    span = high - low
    return {key: (value - low) / span for key, value in raw.items()}


def _cosine_scores(ids: List[int], blobs: List[bytes], query_vec: np.ndarray) -> Dict[int, float]:
    """numpy 批量余弦（D7-14②）：存储即归一化 → 余弦=点积，单次矩阵乘无 Python 循环。"""
    matrix = np.stack([np.frombuffer(blob, dtype="<f4") for blob in blobs])
    scores = matrix @ query_vec  # float32 累加误差 <1e-6 可忽略（D7-14 定稿口径）
    return {chunk_id: float(scores[index]) for index, chunk_id in enumerate(ids)}


# ---------------------------------------------------------------------------
# 预过滤护栏（D7-21⑥：候选 >20000 按 doc_id,seq 截断 + WARN）
# ---------------------------------------------------------------------------

def _candidate_cap_warn(scenario: str, total: int) -> None:
    if total > settings.kb_search_max_candidates:
        logger.warning(
            "%s候选 %s 超硬护栏 %s，按 doc_id,seq 截断（D7-14③/N1 阈值远在此前触发）",
            scenario, total, settings.kb_search_max_candidates,
        )


# ---------------------------------------------------------------------------
# KeywordEngine 策略（D7-16）
# ---------------------------------------------------------------------------

class KeywordEngine:
    """关键词打分策略协议：score(db, base_ids, terms, query, doc_ids_allowed)
    -> Dict[chunk_id, kw_raw]。

    052：doc_ids_allowed 为 L3 文档级可见集（None=不限制，全量候选）——权限过滤
    在候选阶段生效，不做命中后裁剪（防"先取后滤"漏内容）。
    """

    name = "base"

    def score(
        self,
        db: Session,
        base_ids: List[int],
        terms: List[str],
        query: str,
        doc_ids_allowed: Optional[List[int]] = None,
    ) -> Dict[int, float]:
        raise NotImplementedError


class AppKeywordEngine(KeywordEngine):
    """应用层 jieba 实现（D7-15，默认）：读全部预过滤候选 id+content，子串计数打分。

    返回覆盖全部候选（未命中 0 分）——embedding NULL 行由此天然只参与关键词路
    （D7-21④/PRD §4 设计备注）。
    """

    name = "app"

    def score(
        self,
        db: Session,
        base_ids: List[int],
        terms: List[str],
        query: str,
        doc_ids_allowed: Optional[List[int]] = None,
    ) -> Dict[int, float]:
        stmt_where = [
            KbChunk.tenant_id == 1,
            KbChunk.base_id.in_(base_ids),
            KbChunk.doc_id.in_(
                select(KbDoc.id).where(KbDoc.tenant_id == 1, KbDoc.parse_status == "done")
            ),
        ]
        if doc_ids_allowed is not None:
            if not doc_ids_allowed:
                return {}
            stmt_where.append(KbChunk.doc_id.in_(doc_ids_allowed))  # 052：L3 文档级可见集
        rows = db.execute(
            select(KbChunk.id, KbChunk.content)
            .where(*stmt_where)
            .order_by(KbChunk.doc_id, KbChunk.seq)
            .limit(settings.kb_search_max_candidates + 1)
        ).all()
        _candidate_cap_warn("关键词路", len(rows))
        rows = rows[: settings.kb_search_max_candidates]
        if not terms:
            return {int(row[0]): 0.0 for row in rows}
        return {int(row[0]): _keyword_raw(str(row[1]), terms) for row in rows}


class FtsKeywordEngine(KeywordEngine):
    """SQL Server FTS 实现（D7-16②，P1 代码就绪）：CONTAINSTABLE RANK 即 kw_raw。

    仅返回命中的候选（未出现=0 分，融合侧按缺失 0 处理）；候选仍受 D7-21
    预过滤约束（JOIN 条件带 base_id + 文档 done）。选用前置=_fts_available 双查。
    """

    name = "fts"

    def score(
        self,
        db: Session,
        base_ids: List[int],
        terms: List[str],
        query: str,
        doc_ids_allowed: Optional[List[int]] = None,
    ) -> Dict[int, float]:
        if not terms:
            return {}
        if doc_ids_allowed is not None and not doc_ids_allowed:
            return {}  # 052：可见集为空 = 零候选
        # terms → "t1" OR "t2"（双引号内双引号转义；CONTAINSTABLE 查询串可参数化）
        fts_query = " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)
        doc_filter = ""
        params: dict = {"fts_query": fts_query, "base_ids": list(base_ids)}
        if doc_ids_allowed is not None:
            doc_filter = " AND c.doc_id IN :doc_ids_allowed"
            params["doc_ids_allowed"] = list(doc_ids_allowed)
        statement = text(
            "SELECT ct.[KEY] AS chunk_id, ct.RANK AS rank "
            "FROM CONTAINSTABLE(dbo.kb_chunk, content, :fts_query) ct "
            "JOIN dbo.kb_chunk c ON c.id = ct.[KEY] "
            "WHERE c.tenant_id = 1 AND c.base_id IN :base_ids "
            "AND EXISTS (SELECT 1 FROM dbo.kb_doc d "
            "            WHERE d.id = c.doc_id AND d.parse_status = N'done')"
            + doc_filter
            + " ORDER BY c.doc_id, c.seq"
        ).bindparams(bindparam("base_ids", expanding=True), bindparam("doc_ids_allowed", expanding=True))
        rows = db.execute(statement, params).all()
        _candidate_cap_warn("FTS 关键词路", len(rows))
        rows = rows[: settings.kb_search_max_candidates]
        return {int(row[0]): float(row[1]) for row in rows}


def _fts_available(db: Session) -> bool:
    """FTS 懒检测（D7-16③）：IsFullTextInstalled + kb_chunk 全文索引双查。

    每次检索重检不缓存——DBA 装完组件/建完索引无需重启应用；检测本身异常按不可用。
    """
    try:
        installed = db.execute(
            text("SELECT CAST(SERVERPROPERTY('IsFullTextInstalled') AS INT)")
        ).scalar()
        if not installed:
            return False
        index_count = db.execute(
            text(
                "SELECT COUNT(*) FROM sys.fulltext_indexes fi "
                "JOIN sys.tables t ON t.object_id = fi.object_id WHERE t.name = N'kb_chunk'"
            )
        ).scalar()
        return bool(index_count)
    except Exception:  # noqa: BLE001 —— 检测失败按不可用回落，不 crash（D7-16③）
        logger.warning("FTS 可用性检测失败，按未安装回落 app 引擎", exc_info=True)
        return False


def _select_engine(db: Session) -> KeywordEngine:
    """按 kb_keyword_engine 配置择引擎；fts 未装组件 → WARN + 回落 app（D7-16③）。"""
    configured = (settings.kb_keyword_engine or "app").strip().lower()
    if configured == "fts":
        if _fts_available(db):
            return FtsKeywordEngine()
        logger.warning(
            "kb_keyword_engine=fts 但 FTS 组件/全文索引未就绪（IsFullTextInstalled 或 "
            "kb_chunk 全文索引缺失），自动回落 app 引擎（每次检索重检不缓存，D7-16③）"
        )
    elif configured != "app":
        logger.warning("未知 kb_keyword_engine 配置 %r，按 app 引擎执行", configured)
    return AppKeywordEngine()


# ---------------------------------------------------------------------------
# 向量路（D7-14）
# ---------------------------------------------------------------------------

def _vector_candidates(
    db: Session, base_ids: List[int], doc_ids_allowed: Optional[List[int]] = None
) -> tuple[List[int], List[bytes]]:
    """向量路候选（D7-21③：预过滤 + embedding IS NOT NULL；同 20000 硬护栏；
    052：doc_ids_allowed 非空时附加 L3 文档可见集过滤）。"""
    stmt_where = [
        KbChunk.tenant_id == 1,
        KbChunk.base_id.in_(base_ids),
        KbChunk.embedding.isnot(None),
        KbChunk.doc_id.in_(
            select(KbDoc.id).where(KbDoc.tenant_id == 1, KbDoc.parse_status == "done")
        ),
    ]
    if doc_ids_allowed is not None:
        if not doc_ids_allowed:
            return [], []
        stmt_where.append(KbChunk.doc_id.in_(doc_ids_allowed))
    rows = db.execute(
        select(KbChunk.id, KbChunk.embedding)
        .where(*stmt_where)
        .order_by(KbChunk.doc_id, KbChunk.seq)
        .limit(settings.kb_search_max_candidates + 1)
    ).all()
    _candidate_cap_warn("向量路", len(rows))
    rows = rows[: settings.kb_search_max_candidates]
    return [int(row[0]) for row in rows], [row[1] for row in rows]


# ---------------------------------------------------------------------------
# 主流水线
# ---------------------------------------------------------------------------

def search(
    db: Session,
    base_ids: List[int],
    query: str,
    top_k: int = settings.kb_top_k_default,
    doc_ids_allowed: Optional[List[int]] = None,
) -> SearchResult:
    """混合检索主流水线（模块 docstring 头部算法；调用方保证 base_ids 全 active）。

    052：doc_ids_allowed 非 None 时为 L3 文档级可见集（候选阶段过滤，两路一致）；
    None = 不限制（存量调用方零漂移）。
    degraded 触发（D7-15⑥/T04 降级矩阵）：模型未就绪 / embed 异常 / 零嵌入候选
    → 关键词单路 fused=kw_norm、vector_score 全 0。
    """
    started = time.perf_counter()
    top_k = max(1, min(int(top_k), settings.kb_top_k_max))
    terms = jieba_terms(query)

    engine = _select_engine(db)
    kw_raw = engine.score(db, base_ids, terms, query, doc_ids_allowed)

    # ---- 向量路（可降级跳过）----
    v_raw: Dict[int, float] = {}
    degraded = False
    if not embedding_service.check_ready():
        degraded = True
        logger.info("嵌入模型未就绪，检索降级为关键词单路（degraded=true）")
    else:
        try:
            query_blob = embedding_service.embed([query])[0]
            query_vec = np.frombuffer(query_blob, dtype="<f4")
        except Exception:  # noqa: BLE001 —— 就绪竞态/推理异常 → 降级单路不抛错
            degraded = True
            logger.warning("查询向量推理异常，检索降级为关键词单路", exc_info=True)
        else:
            ids, blobs = _vector_candidates(db, base_ids, doc_ids_allowed)
            if not ids:
                degraded = True
                logger.info("零嵌入候选（全 NULL），检索降级为关键词单路（D7-15⑥）")
            else:
                v_raw = _cosine_scores(ids, blobs, query_vec)

    # ---- 归一 + 融合（D7-15③④⑤）----
    v_norm = _minmax_normalize(v_raw)
    kw_norm = _minmax_normalize(kw_raw)
    candidate_ids = set(kw_raw) | set(v_raw)
    fused: Dict[int, float] = {}
    for chunk_id in candidate_ids:
        keyword_score = kw_norm.get(chunk_id, 0.0)
        if degraded:
            fused[chunk_id] = keyword_score
        else:
            fused[chunk_id] = (
                FUSION_VECTOR_WEIGHT * v_norm.get(chunk_id, 0.0)
                + FUSION_KEYWORD_WEIGHT * keyword_score
            )

    # 降序 top_k（同分 chunk_id 升序兜底，结果确定性）；零分候选不过滤会把无关条目
    # 当命中返回（与「零结果=items 空非错误」口径不符），故只保留 fused>0（2026-12-02）
    ranked = [
        cid for cid in sorted(fused, key=lambda cid: (-fused[cid], cid))
        if fused[cid] > 0
    ][:top_k]

    # ---- top_k 回查展示字段（≤20 行小查询，避免大字段随候选全量三读）----
    items: List[SearchItem] = []
    if ranked:
        display_rows = db.execute(
            select(
                KbChunk.id, KbChunk.doc_id, KbDoc.file_name, KbChunk.seq,
                KbChunk.content, KbChunk.token_count, KbChunk.meta_json,
            )
            .join(KbDoc, KbDoc.id == KbChunk.doc_id)
            .where(KbChunk.tenant_id == 1, KbChunk.id.in_(ranked))
        ).all()
        display = {int(row[0]): row for row in display_rows}
        for chunk_id in ranked:
            row = display.get(chunk_id)
            if row is None:  # 候选与回查间被删（重解析窗口竞态）→ 跳过（防御）
                continue
            meta: Optional[Dict[str, Any]] = None
            if row[6]:
                try:
                    parsed = json.loads(row[6])
                    meta = parsed if isinstance(parsed, dict) else None
                except (ValueError, TypeError):
                    meta = None
            items.append(SearchItem(
                chunk_id=chunk_id,
                doc_id=int(row[1]),
                doc_name=str(row[2]),
                seq=int(row[3]),
                content=str(row[4]),
                token_count=int(row[5]),
                meta=meta,
                vector_score=0.0 if degraded else round(v_norm.get(chunk_id, 0.0), 4),
                keyword_score=round(kw_norm.get(chunk_id, 0.0), 4),
                fused_score=round(fused[chunk_id], 4),
            ))

    return SearchResult(
        degraded=degraded,
        engine=engine.name,
        took_ms=max(0, int((time.perf_counter() - started) * 1000)),
        items=items,
    )


# ---------------------------------------------------------------------------
# 检索测试台封装（§7.4：base_ids 非空且全 active；查询类不落审计）
# ---------------------------------------------------------------------------

def search_api(db: Session, payload: KbSearchIn, user=None) -> Dict[str, Any]:
    """POST /kb/search 服务层：052 起带用户可见性——基座存在性（40401，无权同样
    40401 不泄露）+ 全 active（40001）校验 → L3 可见文档集 → search。"""
    base_ids = sorted({int(bid) for bid in payload.base_ids})
    bases = db.scalars(select(KbBase).where(KbBase.tenant_id == 1, KbBase.id.in_(base_ids))).all()
    found = {int(base.id): base for base in bases}
    if any(bid not in found for bid in base_ids):
        raise BizError(BizCode.NOT_FOUND, "资源不存在或已被删除", 404)
    if user is not None:
        from app.services import kb_access

        for bid in base_ids:
            if not kb_access.can_base(db, user, bid, "read"):
                # 无权库不回显存在性（052 不泄露原则，与 GET 详情 40401 同口径）；
                # 库行真实存在 → 记越权探测审计（P3 看板口径）
                if db.get(KbBase, bid) is not None:
                    kb_access._audit_denial(
                        "kb.search_denied", user, f"kb_base:{bid}",
                        {"query": payload.query[:100]},
                    )
                raise BizError(BizCode.NOT_FOUND, "资源不存在或已被删除", 404)
    if any(base.status != "active" for base in found.values()):
        raise BizError(BizCode.PARAM_INVALID, "参数校验失败：知识库已停用，不能检索", 400)
    doc_ids_allowed: Optional[List[int]] = None
    if user is not None:
        from app.services import kb_access

        doc_ids_allowed = sorted(kb_access.visible_doc_ids(db, user, base_ids))
    result = search(db, base_ids, payload.query, payload.top_k, doc_ids_allowed)
    return {
        "degraded": result.degraded,
        "took_ms": result.took_ms,
        "engine": result.engine,
        "items": [
            {
                "chunk_id": item.chunk_id,
                "doc_id": item.doc_id,
                "doc_name": item.doc_name,
                "seq": item.seq,
                "content": item.content,
                "token_count": item.token_count,
                "meta": item.meta,
                "vector_score": item.vector_score,
                "keyword_score": item.keyword_score,
                "fused_score": item.fused_score,
            }
            for item in result.items
        ],
    }
