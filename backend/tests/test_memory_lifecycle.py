"""2.1.47：记忆生命周期用例（Codex memories 对照五特性①②③⑤）。

覆盖：
- ② 反馈闭环：recall 命中 → usage_count+1 / last_used_at 回填
- ① 面板数据面：list_memories 分页/关键词/墓碑过滤；deactivate_memory 归属双条件；
  deactivate_all；API 端点 GET/DELETE/clear/consolidate（低于阈值不调度）
- ③ 整合：apply_consolidation 合并落库+源墓碑、外来 id 归属过滤；
  _consolidate_user_memory LLM 输出 JSON 解析全链（替身网关）
- ④ 提炼：_maybe_schedule_memory_extract 调度闸（kill switch / memory_tool）；
  _extract_json_blob 容错
- ⑤ 溯源：注入段 [记忆#id] 前缀；recall_memory 工具 items 带 id
"""
from __future__ import annotations

import asyncio
import json

import numpy as np
import pytest
from sqlalchemy import text

from app.core.database import SessionLocal
from app.core.deps import CurrentUser
from app.services import chat_memory_service, chat_service, llm_gateway, tool_service
from app.services.llm_gateway import LlmUsage, StreamResult
from tests.tool_helpers import ToolGateway, post_sse, scalar

from tests.test_chat_memory import (  # noqa: E402
    FakeEmbedding,
    _exec_user,
    _recall_call,
    _seed_admin_memory,
    _set_agent_flag,
)


@pytest.fixture
def tool_gateway(monkeypatch) -> ToolGateway:
    gateway = ToolGateway()
    monkeypatch.setattr(llm_gateway, "stream_chat_completion", gateway.call)
    return gateway


@pytest.fixture
def fake_embedding(monkeypatch) -> FakeEmbedding:
    fake = FakeEmbedding()
    monkeypatch.setattr(chat_memory_service, "embedding_service", fake)
    return fake


@pytest.fixture
def clean_admin_memory():
    db = SessionLocal()
    try:
        db.execute(text(
            "DELETE FROM dbo.chat_memory WHERE user_id = "
            "(SELECT id FROM dbo.sys_user WHERE username = N'admin')"))
        db.commit()
    finally:
        db.close()
    yield
    db = SessionLocal()
    try:
        db.execute(text(
            "DELETE FROM dbo.chat_memory WHERE user_id = "
            "(SELECT id FROM dbo.sys_user WHERE username = N'admin')"))
        db.commit()
    finally:
        db.close()


def _other_user_id() -> int:
    db = SessionLocal()
    try:
        return int(db.execute(text(
            "SELECT TOP 1 id FROM dbo.sys_user "
            "WHERE username <> N'admin' ORDER BY id")).scalar())
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 1. ② 反馈闭环
# ---------------------------------------------------------------------------


class TestUsageFeedback:
    def test_recall_touches_usage(self, fake_embedding, clean_admin_memory):
        uid = _exec_user().id
        vec = np.zeros(1024, dtype="<f4"); vec[0] = 1.0
        content = "用户默认查看采购进度视图"
        fake_embedding.map = {content: vec, "采购进度": vec}
        mid = chat_memory_service.remember(1, uid, None, content)
        db = SessionLocal()
        try:
            hits = chat_memory_service.recall(db, 1, uid, "采购进度")
        finally:
            db.close()
        assert [h["id"] for h in hits] == [mid]
        assert scalar(
            "SELECT usage_count FROM dbo.chat_memory WHERE id = :m", m=mid) == 1
        assert scalar(
            "SELECT last_used_at FROM dbo.chat_memory WHERE id = :m", m=mid) is not None

    def test_recall_miss_no_touch(self, fake_embedding, clean_admin_memory):
        uid = _exec_user().id
        vec_a = np.zeros(1024, dtype="<f4"); vec_a[0] = 1.0
        vec_q = np.zeros(1024, dtype="<f4"); vec_q[1] = 1.0
        content = "用户默认查看采购进度视图"
        fake_embedding.map = {content: vec_a, "完全无关的问题": vec_q}
        mid = chat_memory_service.remember(1, uid, None, content)
        db = SessionLocal()
        try:
            hits = chat_memory_service.recall(
                db, 1, uid, "完全无关的问题",
                min_score=chat_memory_service.RECALL_MIN_SCORE)
        finally:
            db.close()
        assert hits == []
        assert scalar(
            "SELECT usage_count FROM dbo.chat_memory WHERE id = :m", m=mid) == 0
        assert scalar(
            "SELECT last_used_at FROM dbo.chat_memory WHERE id = :m", m=mid) is None


# ---------------------------------------------------------------------------
# 2. ① 面板数据面
# ---------------------------------------------------------------------------


class TestPanelDataPlane:
    def test_list_pagination_and_keyword(self, fake_embedding, clean_admin_memory):
        uid = _exec_user().id
        vec = np.zeros(1024, dtype="<f4"); vec[0] = 1.0
        fake_embedding.map = {f"记忆条目{i}": vec for i in range(7)}
        for i in range(7):
            chat_memory_service.remember(1, uid, None, f"记忆条目{i}")
        db = SessionLocal()
        try:
            total, page1 = chat_memory_service.list_memories(db, 1, uid, page=1, size=5)
            _, page2 = chat_memory_service.list_memories(db, 1, uid, page=2, size=5)
            total_kw, kw_items = chat_memory_service.list_memories(
                db, 1, uid, keyword="条目1")
        finally:
            db.close()
        assert total == 7
        assert len(page1) == 5 and len(page2) == 2
        assert not any("embedding" in it for it in page1)
        assert total_kw == 1 and {it["content"] for it in kw_items} == {"记忆条目1"}

    def test_list_excludes_tombstones(self, fake_embedding, clean_admin_memory):
        uid = _exec_user().id
        vec = np.zeros(1024, dtype="<f4"); vec[0] = 1.0
        fake_embedding.map = {"存活记忆": vec, "墓碑记忆": vec}
        mid_alive = chat_memory_service.remember(1, uid, None, "存活记忆")
        mid_dead = chat_memory_service.remember(1, uid, None, "墓碑记忆")
        assert chat_memory_service.deactivate_memory(1, uid, mid_dead) is True
        db = SessionLocal()
        try:
            total, items = chat_memory_service.list_memories(db, 1, uid)
        finally:
            db.close()
        assert total == 1
        assert [it["id"] for it in items] == [mid_alive]

    def test_deactivate_ownership_double_condition(self, fake_embedding, clean_admin_memory):
        """他人记忆（tenant/user 双条件）不可删。"""
        uid = _exec_user().id
        other = _other_user_id()
        vec = np.zeros(1024, dtype="<f4"); vec[0] = 1.0
        fake_embedding.map = {"他人记忆": vec}
        foreign_id = chat_memory_service.remember(1, other, None, "他人记忆")
        try:
            assert chat_memory_service.deactivate_memory(1, uid, foreign_id) is False
            row = scalar(
                "SELECT is_active FROM dbo.chat_memory WHERE id = :m", m=foreign_id)
            assert row == 1
        finally:
            db = SessionLocal()
            try:
                db.execute(text("DELETE FROM dbo.chat_memory WHERE id = :m"), {"m": foreign_id})
                db.commit()
            finally:
                db.close()

    def test_deactivate_all_and_count(self, fake_embedding, clean_admin_memory):
        uid = _exec_user().id
        vec = np.zeros(1024, dtype="<f4"); vec[0] = 1.0
        fake_embedding.map = {f"条目{i}": vec for i in range(3)}
        for i in range(3):
            chat_memory_service.remember(1, uid, None, f"条目{i}")
        assert chat_memory_service.count_active(1, uid) == 3
        removed = chat_memory_service.deactivate_all(1, uid)
        assert removed == 3
        assert chat_memory_service.count_active(1, uid) == 0


# ---------------------------------------------------------------------------
# 3. ③ 整合
# ---------------------------------------------------------------------------


class TestConsolidation:
    def test_apply_merge_and_tombstone(self, fake_embedding, clean_admin_memory):
        uid = _exec_user().id
        vec = np.zeros(1024, dtype="<f4"); vec[0] = 1.0
        fake_embedding.map = {"合并产物": vec}
        id1 = chat_memory_service.remember(1, uid, None, "用户偏好每周一开例会")
        id2 = chat_memory_service.remember(1, uid, None, "用户例会固定在每周一")
        out = chat_memory_service.apply_consolidation(
            1, uid, None,
            merge_groups=[{"content": "合并产物", "source_ids": [id1, id2]}],
            delete_ids=[])
        assert out["added"] == 1 and out["removed"] == 2
        assert chat_memory_service.count_active(1, uid) == 1
        db = SessionLocal()
        try:
            total, items = chat_memory_service.list_memories(db, 1, uid)
        finally:
            db.close()
        assert items[0]["content"] == "合并产物"

    def test_apply_filters_foreign_ids(self, fake_embedding, clean_admin_memory):
        """LLM 幻觉出他人/不存在 id → 归属过滤静默丢弃，不落不墓碑。"""
        uid = _exec_user().id
        other = _other_user_id()
        vec = np.zeros(1024, dtype="<f4"); vec[0] = 1.0
        fake_embedding.map = {"存活": vec, "外来": vec}
        own_id = chat_memory_service.remember(1, uid, None, "存活")
        foreign_id = chat_memory_service.remember(1, other, None, "外来")
        try:
            out = chat_memory_service.apply_consolidation(
                1, uid, None, merge_groups=[], delete_ids=[foreign_id, 987654])
            assert out["delete_ids"] == 0 and out["removed"] == 0
            assert chat_memory_service.count_active(1, uid) == 1
            row = scalar(
                "SELECT is_active FROM dbo.chat_memory WHERE id = :m", m=foreign_id)
            assert row == 1
            _ = own_id
        finally:
            db = SessionLocal()
            try:
                db.execute(text("DELETE FROM dbo.chat_memory WHERE id = :m"), {"m": foreign_id})
                db.commit()
            finally:
                db.close()

    def test_consolidate_user_memory_llm_chain(self, fake_embedding, clean_admin_memory,
                                               monkeypatch):
        """_consolidate_user_memory 全链：清单→LLM JSON→落地。"""
        uid = _exec_user().id
        vec = np.zeros(1024, dtype="<f4"); vec[0] = 1.0
        fake_embedding.map = {"合并产物": vec}
        id1 = chat_memory_service.remember(1, uid, None, "用户偏好每周一开例会")
        id2 = chat_memory_service.remember(1, uid, None, "用户例会固定在每周一")

        captured: dict = {}

        async def _fake_llm(**kwargs):
            captured["messages"] = kwargs["messages"]
            return StreamResult(
                text=json.dumps({"merge": [
                    {"content": "合并产物", "source_ids": [id1, id2]}]},
                    ensure_ascii=False),
                usage=LlmUsage(prompt_tokens=50, completion_tokens=10),
                latency_ms=5,
            )

        monkeypatch.setattr(llm_gateway, "stream_chat_completion", _fake_llm)
        out = asyncio.run(chat_service._consolidate_user_memory(1, uid, None))
        assert out == {"removed": 2, "added": 1, "merge_groups": 1, "delete_ids": 0}
        listing = captured["messages"][1]["content"]
        assert f"[{id1}]" in listing and f"[{id2}]" in listing
        assert chat_memory_service.count_active(1, uid) == 1

    def test_consolidate_llm_garbage_fail_silent(self, fake_embedding, clean_admin_memory,
                                                 monkeypatch):
        uid = _exec_user().id
        vec = np.zeros(1024, dtype="<f4"); vec[0] = 1.0
        fake_embedding.map = {"条目A": vec}
        chat_memory_service.remember(1, uid, None, "条目A")
        chat_memory_service.remember(1, uid, None, "条目B")

        async def _fake_llm(**kwargs):
            return StreamResult(text="抱歉我无法输出 JSON",
                                usage=LlmUsage(prompt_tokens=10, completion_tokens=5),
                                latency_ms=3)

        monkeypatch.setattr(llm_gateway, "stream_chat_completion", _fake_llm)
        assert asyncio.run(chat_service._consolidate_user_memory(1, uid, None)) is None
        assert chat_memory_service.count_active(1, uid) == 2


# ---------------------------------------------------------------------------
# 4. ④ 提炼调度闸 + JSON 提取
# ---------------------------------------------------------------------------


class TestExtractScheduling:
    def test_json_blob_variants(self):
        assert chat_service._extract_json_blob('前缀 ["a"] 后缀') == '["a"]'
        assert chat_service._extract_json_blob('```json\n{"merge":[]}\n```') == '{"merge":[]}'
        assert chat_service._extract_json_blob("没有结构化输出") is None
        assert chat_service._extract_json_blob("") is None

    def test_schedule_gate_memory_tool_off(self, monkeypatch):
        prepared = _fake_prepared(memory_tool=False)
        monkeypatch.delenv("M10_MEMORY_EXTRACT_DISABLED", raising=False)
        before = len(chat_service._MEMORY_TASKS)
        chat_service._maybe_schedule_memory_extract(prepared)
        assert len(chat_service._MEMORY_TASKS) == before

    def test_schedule_gate_kill_switch(self, monkeypatch):
        prepared = _fake_prepared(memory_tool=True)
        monkeypatch.setenv("M10_MEMORY_EXTRACT_DISABLED", "1")
        before = len(chat_service._MEMORY_TASKS)
        chat_service._maybe_schedule_memory_extract(prepared)
        assert len(chat_service._MEMORY_TASKS) == before

    def test_schedule_ok_creates_task(self, monkeypatch):
        prepared = _fake_prepared(memory_tool=True)
        monkeypatch.delenv("M10_MEMORY_EXTRACT_DISABLED", raising=False)

        async def _run():
            before = len(chat_service._MEMORY_TASKS)
            chat_service._maybe_schedule_memory_extract(prepared)
            assert len(chat_service._MEMORY_TASKS) == before + 1
            await asyncio.sleep(0)  # 让任务跑一拍（session 0 无回复 → 提前返回）

        asyncio.run(_run())


def _fake_prepared(*, memory_tool: bool):
    from app.services.chat_service import PreparedChat

    return PreparedChat(
        user_id=1, tenant_id=1, session_id=0, agent_code="general-agent",
        is_new_session=False, input_text="x", messages=[], context_truncated=False,
        prompt_est_tokens=0, memory_tool=memory_tool,
    )


# ---------------------------------------------------------------------------
# 5. ⑤ 溯源 + API 端点
# ---------------------------------------------------------------------------


class TestRecallToolTraceId:
    def test_recall_items_carry_id(self, fake_embedding, clean_admin_memory):
        uid = _exec_user().id
        vec = np.zeros(1024, dtype="<f4"); vec[0] = 1.0
        content = "用户默认查看采购进度视图"
        fake_embedding.map = {content: vec, "采购进度": vec}
        mid = chat_memory_service.remember(1, uid, None, content)
        db, preview = _recall_call(query="采购进度")
        try:
            outcome = asyncio.run(tool_service.execute(
                db, _exec_user(), 0, preview, memory_tool_enabled=True))
            payload = json.loads(outcome.content_for_llm)
            assert payload["items"][0]["id"] == mid
        finally:
            db.close()


class TestMemoryApi:
    def test_list_delete_clear_roundtrip(self, client, admin_headers, fake_embedding,
                                         clean_admin_memory):
        uid = _exec_user().id
        vec = np.zeros(1024, dtype="<f4"); vec[0] = 1.0
        fake_embedding.map = {"面板可见记忆": vec}
        mid = chat_memory_service.remember(1, uid, None, "面板可见记忆")

        resp = client.get("/api/v1/memory", headers=admin_headers)
        assert resp.status_code == 200
        body = resp.json()
        assert body["code"] == 0
        ids = [it["id"] for it in body["data"]["items"]]
        assert mid in ids

        resp = client.delete(f"/api/v1/memory/{mid}", headers=admin_headers)
        assert resp.status_code == 200
        assert resp.json()["data"]["deleted"] is True
        # 墓碑后列表消失，重复删除 False
        resp = client.delete(f"/api/v1/memory/{mid}", headers=admin_headers)
        assert resp.json()["data"]["deleted"] is False

        resp = client.get("/api/v1/memory?keyword=面板可见", headers=admin_headers)
        assert resp.json()["data"]["total"] == 0

    def test_clear_endpoint(self, client, admin_headers, fake_embedding,
                            clean_admin_memory):
        uid = _exec_user().id
        vec = np.zeros(1024, dtype="<f4"); vec[0] = 1.0
        fake_embedding.map = {f"待清空{i}": vec for i in range(3)}
        for i in range(3):
            chat_memory_service.remember(1, uid, None, f"待清空{i}")
        resp = client.post("/api/v1/memory/clear", headers=admin_headers)
        assert resp.status_code == 200
        assert resp.json()["data"]["removed"] == 3

    def test_consolidate_below_threshold_not_scheduled(self, client, admin_headers,
                                                       clean_admin_memory):
        uid = _exec_user().id
        assert chat_memory_service.count_active(1, uid) < chat_memory_service.CONSOLIDATE_THRESHOLD
        resp = client.post("/api/v1/memory/consolidate", headers=admin_headers)
        assert resp.status_code == 200
        body = resp.json()["data"]
        assert body["scheduled"] is False

    def test_requires_login(self, client):
        assert client.get("/api/v1/memory").status_code == 401


# ---------------------------------------------------------------------------
# 6. ⑤ 注入段 [记忆#id] 前缀（SSE 集成）
# ---------------------------------------------------------------------------


class TestInjectionTraceId:
    def test_injection_carries_memory_id(self, client, admin_headers, tool_gateway,
                                         fake_embedding, clean_admin_memory, monkeypatch):
        monkeypatch.setenv("M10_MEMORY_EXTRACT_DISABLED", "1")  # 隔离 ④ 后台链
        vec = np.zeros(1024, dtype="<f4"); vec[0] = 1.0
        content = "用户默认查看采购进度视图，口径为完工口径"
        fake_embedding.map = {"采购进度怎么看": vec}
        _seed_admin_memory(content, vec)
        # _seed_admin_memory 走裸 SQL，需拿到 id 校验前缀编号
        mid = scalar(
            "SELECT TOP 1 id FROM dbo.chat_memory WHERE content = :c ORDER BY id DESC",
            c=content)
        db = SessionLocal()
        try:
            orig = db.execute(text(
                "SELECT memory_enabled FROM dbo.agent WHERE code = N'general-agent'"
            )).scalar()
            _set_agent_flag(1)
        finally:
            db.close()
        try:
            tool_gateway.set([{"type": "text", "text": "好的。", "t_in": 5, "t_out": 2}])
            status, events, _ = post_sse(
                client, admin_headers, {"agent_code": "general-agent",
                                        "input": "采购进度怎么看"}
            )
            assert status == 200
            system_text = tool_gateway.calls[0]["messages"][0]["content"]
            assert "【历史记忆】" in system_text
            assert f"[记忆#{mid}]" in system_text
        finally:
            _set_agent_flag(orig)
