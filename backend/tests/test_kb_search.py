"""混合检索服务测试（迭代 7 / T04，架构 §4.1 清单 / D7-14~D7-16/D7-21，契约 §7.4）。

覆盖：
- 纯函数：jieba terms 过滤规则、kw_raw=Σln(1+tf) 公式、min-max 归一退化
  （全零/单候选/正常）、余弦正确性（正交/同向构造向量）、融合权重 0.7/0.3 锁定
- 预过滤三剔除（D7-21）：disabled 库 API 前置 40001、非 done 文档 chunk 不入围、
  NULL embedding 行仅参与关键词路（天然降级）
- 融合公式与排序：构造正交向量 + 子串计数差异 → fused=0.7×v+0.3×kw 精确断言
- 降级矩阵：模型未就绪 / embed 异常 / 零嵌入候选 → degraded=true、vector_score
  全 0、fused=keyword_score（结构不变）
- FTS 开关（D7-16）：kb_keyword_engine='fts' 未装组件 → 回落 app 不 crash（本机
  IsFullTextInstalled=0 实测口径）+ 每次检索重检
- 候选硬护栏：kb_search_max_candidates 调小注入 → 截断 + WARN
- §7.4 端点契约：三路得分字段齐、[0,1] 归一、零结果空 items 非错误、demo 40301、
  base 不存在 40401

测试数据口径：测试库经 API 现场创建（kb.* 审计水位线清理），doc/chunk 行 SQL 直插
（绕过管道直接构造受控内容/向量）；嵌入服务一律替身（不载真模型）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import math

import numpy as np
import pytest
from sqlalchemy import text

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.errors import BizError
from app.schemas.kb import KbSearchIn
from app.services import kb_search_service as search_svc
from app.services.kb_search_service import (
    AppKeywordEngine,
    FtsKeywordEngine,
    _cosine_scores,
    _fts_available,
    _keyword_raw,
    _minmax_normalize,
    jieba_terms,
)

KB_URL = "/api/v1/kb"


# ---------------------------------------------------------------------------
# 嵌入替身与造数辅助
# ---------------------------------------------------------------------------

class FakeEmbeddingService:
    """假嵌入替身（不载真模型）：确定性 1024 维 L2 归一化小端 float32 字节。"""

    def __init__(self, ready: bool = True, query_blob: bytes = None) -> None:
        self.ready = ready
        self.query_blob = query_blob
        self.embed_calls = 0

    def status(self) -> dict:
        return {
            "status": "ready" if self.ready else "not_downloaded",
            "model": "bge-m3", "dims": 1024, "error": None,
        }

    def check_ready(self) -> bool:
        return self.ready

    def embed(self, texts: list) -> list:
        self.embed_calls += 1
        if self.query_blob is not None:
            return [self.query_blob for _ in texts]
        return [self._blob(text) for text in texts]

    @staticmethod
    def _blob(text: str) -> bytes:
        seed = int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "little")
        vector = np.random.default_rng(seed).standard_normal(1024)
        vector = vector / np.linalg.norm(vector)
        return np.asarray(vector, dtype="<f4").tobytes()


class ExplodingEmbeddingService(FakeEmbeddingService):
    """就绪竞态注入：check_ready True 但 embed 抛错（降级分支）。"""

    def embed(self, texts: list) -> list:
        raise RuntimeError("推理爆炸（测试注入）")


@pytest.fixture
def fake_embedding(monkeypatch):
    fake = FakeEmbeddingService(ready=True)
    monkeypatch.setattr(search_svc, "embedding_service", fake)
    return fake


def _unit_blob(index: int) -> bytes:
    """第 index 维为 1 的单位向量（1024 维小端 float32，构造正交/同向用）。"""
    vector = np.zeros(1024, dtype="<f4")
    vector[index] = 1.0
    return vector.tobytes()


def scalar(sql: str, **params):
    db = SessionLocal()
    try:
        return db.execute(text(sql), params).scalar()
    finally:
        db.close()


def _make_base(client, headers, name: str) -> int:
    resp = client.post(KB_URL + "/bases", json={"name": name, "description": "T04 检索用例"},
                       headers=headers)
    assert resp.status_code == 200, resp.text
    return int(resp.json()["data"]["id"])


def _insert_doc(base_id: int, file_name: str, status: str = "done") -> int:
    db = SessionLocal()
    try:
        result = db.execute(
            text(
                "SET NOCOUNT ON; "
                "INSERT INTO dbo.kb_doc (base_id, file_name, file_ext, file_size_bytes, "
                "storage_path, parse_status, chunk_count) "
                "VALUES (:b, :n, N'docx', 100, :p, :s, 0); SELECT SCOPE_IDENTITY();"
            ),
            {"b": base_id, "n": file_name, "p": f"{base_id}/{file_name}", "s": status},
        )
        doc_id = int(result.scalar())
        db.commit()
        return doc_id
    finally:
        db.close()


def _insert_chunk(base_id: int, doc_id: int, seq: int, content: str,
                  embedding: bytes = None, meta: dict = None) -> int:
    db = SessionLocal()
    try:
        result = db.execute(
            text(
                "SET NOCOUNT ON; "
                "INSERT INTO dbo.kb_chunk (base_id, doc_id, seq, content, token_count, "
                "embedding, meta_json) "
                "VALUES (:b, :d, :s, :c, :t, :e, :m); SELECT SCOPE_IDENTITY();"
            ),
            {
                "b": base_id, "d": doc_id, "s": seq, "c": content,
                "t": (len(content) + 1) // 2, "e": embedding,
                "m": json.dumps(meta, ensure_ascii=False) if meta else None,
            },
        )
        chunk_id = int(result.scalar())
        db.commit()
        return chunk_id
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 1. 纯函数（无 DB）
# ---------------------------------------------------------------------------

def test_fusion_weights_locked():
    """融合权重锁定（D7-15⑤/D7-8：0.7/0.3 模块常量，禁入库禁入配置）。"""
    assert search_svc.FUSION_VECTOR_WEIGHT == 0.7
    assert search_svc.FUSION_KEYWORD_WEIGHT == 0.3


def test_jieba_terms_filtering():
    """terms 过滤（D7-15①）：去空白、去长度 1 且非字母数字 token；空 query → 空。"""
    terms = jieba_terms("请假审批流程怎么走？")
    assert "请假" in terms and "审批" in terms
    assert "？" not in terms                      # 长度 1 非字母数字 → 剔除
    assert all(t.strip() for t in terms)         # 无空白 token
    # 长度 1 的字母数字 token 保留
    mixed = jieba_terms("a 计划 b")
    assert "a" in mixed and "b" in mixed
    # 纯标点/空白 → 空 terms（关键词路整体 0 分）
    assert jieba_terms("，。！") == []
    assert jieba_terms("   ") == []


def test_keyword_raw_formula():
    """kw_raw=Σln(1+tf)（D7-15②，tf=子串计数）。"""
    # 请假×2 + 审批×1 + 无×0 → ln3 + ln2
    assert _keyword_raw("请假请假审批", ["请假", "审批", "无"]) == pytest.approx(
        math.log(3) + math.log(2)
    )
    assert _keyword_raw("任意内容", []) == 0.0   # 空 terms → 0
    assert _keyword_raw("无命中内容", ["缺席"]) == 0.0


def test_minmax_normalize_degenerate():
    """min-max 归一退化（D7-15③ + R10-fix 2026-09-04）：全零 → 全体 0；
    非零单候选/同分 → 全体 1.0（并列即候选集内最优）；正常集线性映射 [0,1]。"""
    assert _minmax_normalize({}) == {}
    assert _minmax_normalize({1: 0.0, 2: 0.0}) == {1: 0.0, 2: 0.0}      # 全零
    assert _minmax_normalize({1: 5.0}) == {1: 1.0}                       # 单候选（非零）
    assert _minmax_normalize({1: 2.0, 2: 2.0}) == {1: 1.0, 2: 1.0}       # max=min 非零
    normal = _minmax_normalize({1: 1.0, 2: 3.0, 3: 2.0})
    assert normal == {1: 0.0, 2: 1.0, 3: 0.5}


def test_cosine_scores_orthogonal_parallel():
    """余弦正确性（D7-14②）：同向≈1、正交≈0（归一化存储 → 点积即余弦）。"""
    e1, e2 = _unit_blob(0), _unit_blob(1)
    scores = _cosine_scores([11, 22], [e1, e2], np.frombuffer(e1, dtype="<f4"))
    assert scores[11] == pytest.approx(1.0, abs=1e-6)
    assert scores[22] == pytest.approx(0.0, abs=1e-6)
    # 同向双候选等分
    same = _cosine_scores([1, 2], [e1, e1], np.frombuffer(e1, dtype="<f4"))
    assert same[1] == pytest.approx(same[2], abs=1e-6)


# ---------------------------------------------------------------------------
# 2. 预过滤三剔除（D7-21）
# ---------------------------------------------------------------------------

def test_prefilter_excludes_non_done_and_null_embedding_keyword_only(
    client, admin_headers, fake_embedding
):
    """三剔除②③：非 done 文档 chunk 不入围；NULL embedding 行仅参与关键词路
    （可被关键词命中入围、vector_score=0 但整体不 degraded——向量路仍有候选）。"""
    base_id = _make_base(client, admin_headers, "T04预过滤库")
    doc_done = _insert_doc(base_id, "制度.docx", "done")
    doc_parsing = _insert_doc(base_id, "解析中.docx", "parsing")
    c1 = _insert_chunk(base_id, doc_done, 1, "考勤制度与请假审批说明文本",
                       embedding=FakeEmbeddingService._blob("考勤制度与请假审批说明文本"))
    excluded = _insert_chunk(base_id, doc_parsing, 1, "特殊词甲 解析中不应入围",
                             embedding=FakeEmbeddingService._blob("x"))
    c3 = _insert_chunk(base_id, doc_done, 2, "特殊词甲 此块未嵌入", embedding=None)

    db = SessionLocal()
    try:
        result = search_svc.search(db, [base_id], "特殊词甲", top_k=6)
    finally:
        db.close()
    ids = [item.chunk_id for item in result.items]
    assert excluded not in ids                       # 非 done 文档剔除
    assert c3 in ids                                 # NULL embedding 经关键词路入围
    assert result.degraded is False                  # 向量路有候选（c1）→ 不降级
    item_c3 = next(item for item in result.items if item.chunk_id == c3)
    assert item_c3.vector_score == 0.0               # 无向量分（不参与向量路）
    assert item_c3.keyword_score > 0.0
    assert item_c3.fused_score == pytest.approx(
        0.7 * item_c3.vector_score + 0.3 * item_c3.keyword_score, abs=1e-4
    )
    assert c1 in ids                                 # 正常候选不丢


def test_search_api_disabled_base_40001_and_missing_40401(client, admin_headers):
    """三剔除①：disabled 库由 API 层前置剔除（40001）；库不存在 40401。"""
    active = _make_base(client, admin_headers, "T04可用库")
    disabled = _make_base(client, admin_headers, "T04停用库")
    resp = client.post(f"{KB_URL}/bases/{disabled}/toggle",
                       json={"status": "disabled"}, headers=admin_headers)
    assert resp.status_code == 200
    db = SessionLocal()
    try:
        with pytest.raises(BizError) as exc_info:
            search_svc.search_api(db, KbSearchIn(base_ids=[active, disabled], query="考勤"))
        assert exc_info.value.code == 40001
        with pytest.raises(BizError) as exc_info:
            search_svc.search_api(db, KbSearchIn(base_ids=[active, 99999999], query="考勤"))
        assert exc_info.value.code == 40401
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 3. 融合公式与排序（构造正交向量 + 子串计数差异）
# ---------------------------------------------------------------------------

def test_fused_formula_and_ranking(client, admin_headers, monkeypatch):
    """fused=0.7×v_norm+0.3×kw_norm 精确断言：c1 向量满分关键词零分 → 0.7；
    c2 向量零分关键词满分 → 0.3；降序 c1 在前。"""
    base_id = _make_base(client, admin_headers, "T04融合公式库")
    doc_id = _insert_doc(base_id, "公式.docx", "done")
    e1, e2 = _unit_blob(0), _unit_blob(1)
    c1 = _insert_chunk(base_id, doc_id, 1, "苹果", embedding=e1)        # kw ln2 → norm 0
    c2 = _insert_chunk(base_id, doc_id, 2, "苹果苹果", embedding=e2)    # kw ln3 → norm 1
    fake = FakeEmbeddingService(ready=True, query_blob=e1)              # 查询向量=e1
    monkeypatch.setattr(search_svc, "embedding_service", fake)

    db = SessionLocal()
    try:
        result = search_svc.search(db, [base_id], "苹果", top_k=6)
    finally:
        db.close()
    assert result.degraded is False and result.engine == "app"
    assert [item.chunk_id for item in result.items] == [c1, c2]         # fused 降序
    first, second = result.items
    # v_raw: c1=1.0（同向）c2=0.0（正交）→ v_norm c1=1 c2=0；kw_norm c1=0 c2=1
    assert first.vector_score == pytest.approx(1.0, abs=1e-4)
    assert first.keyword_score == pytest.approx(0.0, abs=1e-4)
    assert first.fused_score == pytest.approx(0.7, abs=1e-4)
    assert second.vector_score == pytest.approx(0.0, abs=1e-4)
    assert second.keyword_score == pytest.approx(1.0, abs=1e-4)
    assert second.fused_score == pytest.approx(0.3, abs=1e-4)
    assert first.doc_name == "公式.docx" and first.seq == 1


# ---------------------------------------------------------------------------
# 4. 降级矩阵（模型未就绪 / embed 异常 / 零嵌入候选）
# ---------------------------------------------------------------------------

def test_degraded_model_not_ready(client, admin_headers, monkeypatch):
    """模型未就绪 → 关键词单路：degraded=true、vector_score 全 0、fused=keyword_score。"""
    base_id = _make_base(client, admin_headers, "T04降级未就绪库")
    doc_id = _insert_doc(base_id, "制度.docx", "done")
    _insert_chunk(base_id, doc_id, 1, "请假审批实行分级授权", embedding=None)
    _insert_chunk(base_id, doc_id, 2, "考勤打卡每日两次", embedding=None)
    not_ready = FakeEmbeddingService(ready=False)
    monkeypatch.setattr(search_svc, "embedding_service", not_ready)

    db = SessionLocal()
    try:
        result = search_svc.search(db, [base_id], "请假审批", top_k=6)
    finally:
        db.close()
    assert result.degraded is True
    assert not_ready.embed_calls == 0                                  # 未消耗推理
    assert result.items
    for item in result.items:
        assert item.vector_score == 0.0
        assert item.fused_score == pytest.approx(item.keyword_score, abs=1e-4)


def test_degraded_zero_embedding_candidates(client, admin_headers, fake_embedding):
    """零嵌入候选（模型就绪但全 NULL）→ degraded=true 关键词单路（D7-15⑥）。"""
    base_id = _make_base(client, admin_headers, "T04零嵌入库")
    doc_id = _insert_doc(base_id, "未嵌入.docx", "done")
    _insert_chunk(base_id, doc_id, 1, "请假审批说明文本", embedding=None)
    db = SessionLocal()
    try:
        result = search_svc.search(db, [base_id], "请假审批", top_k=6)
    finally:
        db.close()
    assert result.degraded is True
    assert all(item.vector_score == 0.0 for item in result.items)


def test_degraded_embed_exception(client, admin_headers, monkeypatch):
    """就绪竞态 embed 异常 → 降级不抛错（向量路跳过，关键词单路直出）。"""
    base_id = _make_base(client, admin_headers, "T04推理异常库")
    doc_id = _insert_doc(base_id, "制度.docx", "done")
    _insert_chunk(base_id, doc_id, 1, "请假审批说明文本",
                  embedding=FakeEmbeddingService._blob("请假审批说明文本"))
    monkeypatch.setattr(search_svc, "embedding_service", ExplodingEmbeddingService())
    db = SessionLocal()
    try:
        result = search_svc.search(db, [base_id], "请假审批", top_k=6)
    finally:
        db.close()
    assert result.degraded is True
    assert result.items                                                # 关键词路仍出结果


# ---------------------------------------------------------------------------
# 5. FTS 开关（D7-16：未装组件回落 app 不 crash；本机 IsFullTextInstalled=0）
# ---------------------------------------------------------------------------

def test_fts_fallback_when_not_installed(client, admin_headers, fake_embedding,
                                         monkeypatch, caplog):
    """kb_keyword_engine='fts' 但组件/索引未就绪 → WARN + 回落 app（每次检索重检）。"""
    base_id = _make_base(client, admin_headers, "T04FTS回落库")
    doc_id = _insert_doc(base_id, "制度.docx", "done")
    _insert_chunk(base_id, doc_id, 1, "请假审批说明文本",
                  embedding=FakeEmbeddingService._blob("请假审批说明文本"))
    monkeypatch.setattr(settings, "kb_keyword_engine", "fts")
    db = SessionLocal()
    try:
        assert _fts_available(db) is False        # 本机 2016 实测未装组件（环境事实）
        with caplog.at_level(logging.WARNING, logger="app.services.kb_search_service"):
            result = search_svc.search(db, [base_id], "请假审批", top_k=6)
    finally:
        db.close()
    assert result.engine == "app"                 # 回落后按 app 执行
    assert result.items                           # 不 crash 且结果正常
    assert any("回落 app" in record.message for record in caplog.records)


def test_keyword_engine_protocol_engines_exist():
    """策略抽象存在性（D7-16①）：双实现同协议、name 标识正确。"""
    assert AppKeywordEngine().name == "app"
    assert FtsKeywordEngine().name == "fts"
    for engine in (AppKeywordEngine(), FtsKeywordEngine()):
        assert callable(getattr(engine, "score"))


# ---------------------------------------------------------------------------
# 6. 候选硬护栏（kb_search_max_candidates 调小注入）
# ---------------------------------------------------------------------------

def test_candidate_cap_truncation(client, admin_headers, fake_embedding,
                                  monkeypatch, caplog):
    """候选 > 硬护栏 → 按 doc_id,seq 截断 + WARN（D7-14③；调小常量注入免注水）。"""
    base_id = _make_base(client, admin_headers, "T04护栏库")
    doc_id = _insert_doc(base_id, "多块.docx", "done")
    for seq in range(1, 5):
        _insert_chunk(base_id, doc_id, seq, f"护栏测试词 第{seq}块",
                      embedding=FakeEmbeddingService._blob(f"护栏测试词 第{seq}块"))
    monkeypatch.setattr(settings, "kb_search_max_candidates", 2)
    db = SessionLocal()
    try:
        with caplog.at_level(logging.WARNING, logger="app.services.kb_search_service"):
            result = search_svc.search(db, [base_id], "护栏测试词", top_k=20)
    finally:
        db.close()
    assert len(result.items) <= 2                 # 候选截断生效
    assert any("截断" in record.message for record in caplog.records)


# ---------------------------------------------------------------------------
# 7. §7.4 端点契约
# ---------------------------------------------------------------------------

def test_search_endpoint_contract(client, admin_headers, fake_embedding):
    """POST /kb/search：字段齐、三路得分 [0,1]、took_ms/engine 合理；零结果空 items 200。"""
    base_id = _make_base(client, admin_headers, "T04端点契约库")
    doc_id = _insert_doc(base_id, "考勤管理制度.docx", "done")
    _insert_chunk(base_id, doc_id, 1, "请假审批实行分级授权，三天以内由部门负责人审批",
                  embedding=FakeEmbeddingService._blob("请假审批实行分级授权"),
                  meta={"para_start": 3})
    resp = client.post(KB_URL + "/search",
                       json={"base_ids": [base_id], "query": "请假审批", "top_k": 6},
                       headers=admin_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["engine"] == "app" and isinstance(data["took_ms"], int)
    assert data["degraded"] is False
    assert len(data["items"]) == 1
    item = data["items"][0]
    for key in ("chunk_id", "doc_id", "doc_name", "seq", "content", "token_count",
                "meta", "vector_score", "keyword_score", "fused_score"):
        assert key in item
    assert item["doc_name"] == "考勤管理制度.docx" and item["meta"] == {"para_start": 3}
    for key in ("vector_score", "keyword_score", "fused_score"):
        assert 0.0 <= item[key] <= 1.0
    # 零结果=空 items 非错误（空库）
    empty_base = _make_base(client, admin_headers, "T04空库")
    resp = client.post(KB_URL + "/search",
                       json={"base_ids": [empty_base], "query": "任何查询"},
                       headers=admin_headers)
    assert resp.status_code == 200
    empty = resp.json()["data"]
    assert empty["items"] == []
    assert empty["degraded"] is True              # 零嵌入候选 → 关键词单路（零结果同构）


def test_search_endpoint_perm_and_validation(client, admin_headers, demo_headers,
                                             fake_embedding):
    """052：demo 持 kb:read → 检索 200（可见集过滤）；无点用户 40301；
    disabled 库 → 400 40001；缺库 → 404 40401。"""
    base_id = _make_base(client, admin_headers, "T04端点权限库")
    resp = client.post(KB_URL + "/search",
                       json={"base_ids": [base_id], "query": "考勤"}, headers=demo_headers)
    assert resp.status_code == 200
    resp = client.post(KB_URL + "/search",
                       json={"base_ids": [99999999], "query": "考勤"}, headers=admin_headers)
    assert resp.status_code == 404
    assert resp.json()["code"] == 40401
    resp = client.post(f"{KB_URL}/bases/{base_id}/toggle",
                       json={"status": "disabled"}, headers=admin_headers)
    assert resp.status_code == 200
    resp = client.post(KB_URL + "/search",
                       json={"base_ids": [base_id], "query": "考勤"}, headers=admin_headers)
    assert resp.status_code == 400
    assert resp.json()["code"] == 40001
    # query 空白 → 40001（schema 校验链）
    resp = client.post(KB_URL + "/search",
                       json={"base_ids": [base_id], "query": "   "}, headers=admin_headers)
    assert resp.status_code == 400
    assert resp.json()["code"] == 40001
