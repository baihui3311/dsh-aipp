"""专家中心测试（迭代 10 / 契约 §7.10）。

# ---- owner: T16（R10-16 管理半：CRUD / 校验 / 权限矩阵 / 审计 expert.create|update|delete） ----
本文件分块纪律（iter10_helpers 同口径）：
- T16 管理半（TestExpertCreate~TestExpertPermMatrix）：experts CRUD + options 端点
- T11 对话半（文件末尾 T11 分块，串行链 S4）：ChatSendIn expert_id 装配（D10-22）/
  chat_session.expert_id 持久化 / expert.bind 首绑审计 / 模型优先级 expert>agent>channel

覆盖（管理半）：
- CRUD 闭环：创建（active + expert_skill 绑定 + persona_json ISJSON）→ 列表 keyword 过滤 →
  PUT 整体替换（name/persona/skill_ids/status）→ DELETE（expert_skill 先清）
- 校验：code 重复 40901 / code 非法 40001 / persona 三段缺一 40001 /
  skill_ids 不存在 40001 / skill 非 approved 40001 / kb_base_id 不存在 40001 /
  PUT 改 code 40001 / PUT·DELETE 不存在 40401
- options：仅 active 专家可见；admin/demo（agent:chat）200；nochat（无 agent:chat）40301
- 权限矩阵：demo（无 expert:manage）直调 4 管理端点全 40301；无 token 40102
- 审计 expert.create/expert.update/expert.delete 落库核验（action/target/detail/user_id）

数据纪律：测试专家 code 统一 test-exp- 前缀；非 approved 技能探针 test-exp-pending-skill
模块级创建并回收；expert.* 审计行模块结束清理，不污染种子铁律（check_seed 可随时复核）。
"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.database import SessionLocal

EXPERTS_URL = "/api/v1/experts"

# 种子技能（009：approved+enabled）与种子知识库（007 演示库）
_DEMO_SKILL_CODE = "iter10-demo-skill"


def scalar(sql: str, **params):
    db = SessionLocal()
    try:
        return db.execute(text(sql), params).scalar()
    finally:
        db.close()


def rows(sql: str, **params) -> list:
    db = SessionLocal()
    try:
        return db.execute(text(sql), params).mappings().all()
    finally:
        db.close()


def _demo_skill_id() -> int:
    skill_id = scalar(
        "SELECT id FROM dbo.skill WHERE code = :code AND review_status = N'approved'",
        code=_DEMO_SKILL_CODE,
    )
    assert skill_id is not None, "009 种子技能 iter10-demo-skill 缺失"
    return int(skill_id)


def _demo_kb_id() -> int:
    base_id = scalar("SELECT MIN(id) FROM dbo.kb_base")
    assert base_id is not None, "007 种子知识库缺失"
    return int(base_id)


@pytest.fixture(scope="module", autouse=True)
def pending_skill_probe():
    """非 approved 技能探针（pending；skill_ids 校验 40001 用例专用）。

    模块级现场创建、结束回收；不污染种子（009 未含 pending 技能，check_seed
    对 skill 行数的断言以种子行口径为准，探针行随模块拆除）。
    """
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM dbo.expert_skill WHERE skill_id IN "
                        "(SELECT id FROM dbo.skill WHERE code = N'test-exp-pending-skill')"))
        db.execute(text("DELETE FROM dbo.skill WHERE code = N'test-exp-pending-skill'"))
        db.execute(
            text(
                "INSERT INTO dbo.skill (code, name, version, source, install_path, "
                "has_scripts, review_status, status) "
                "VALUES (N'test-exp-pending-skill', N'测试待审技能探针', N'1.0.0', N'upload', "
                "N'skills/test-exp-pending-skill/', 0, N'pending', N'disabled')"
            )
        )
        db.commit()
    finally:
        db.close()
    yield
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM dbo.expert_skill WHERE skill_id IN "
                        "(SELECT id FROM dbo.skill WHERE code = N'test-exp-pending-skill')"))
        db.execute(text("DELETE FROM dbo.skill WHERE code = N'test-exp-pending-skill'"))
        db.commit()
    finally:
        db.close()


@pytest.fixture(scope="module", autouse=True)
def cleanup_module_data():
    """模块结束清理本模块测试资产（test-exp- 专家两件套 + expert.* 审计行）。"""
    yield
    db = SessionLocal()
    try:
        db.execute(
            text(
                "DELETE es FROM dbo.expert_skill es "
                "JOIN dbo.expert e ON e.id = es.expert_id WHERE e.code LIKE N'test-exp-%'"
            )
        )
        db.execute(text("DELETE FROM dbo.expert WHERE code LIKE N'test-exp-%'"))
        # expert.* 审计行为迭代 10 新 action，本期仅测试与人工演练产生
        db.execute(text("DELETE FROM dbo.audit_log WHERE action LIKE N'expert.%'"))
        db.commit()
    finally:
        db.close()


def _persona() -> dict:
    return {"role": "资深测试专家", "tone": "严谨简洁", "boundary": "仅回答测试领域问题"}


def _create_expert(
    client: TestClient, headers: dict, code: str, name: str = "测试专家", **overrides,
) -> int:
    payload = {
        "code": code,
        "name": name,
        "persona": _persona(),
        "system_prompt": "你是测试专家。",
        "skill_ids": [],
    }
    payload.update(overrides)
    resp = client.post(EXPERTS_URL, json=payload, headers=headers)
    assert resp.status_code == 200, resp.text
    return int(resp.json()["data"]["id"])


# ---------------------------------------------------------------------------
# 1. 创建（含 skill/kb 绑定 + persona 校验 + code 口径）
# ---------------------------------------------------------------------------

class TestExpertCreate:
    def test_create_success_with_skill_and_kb(self, client: TestClient, admin_headers: dict):
        skill_id = _demo_skill_id()
        kb_id = _demo_kb_id()
        resp = client.post(
            EXPERTS_URL,
            json={
                "code": "test-exp-create",
                "name": "测试创建专家",
                "persona": _persona(),
                "system_prompt": "你是测试创建专家。",
                "skill_ids": [skill_id],
                "kb_base_id": kb_id,
                "model_name": "gpt-4o-mini",
                "model_params": {"temperature": 0.3},
            },
            headers=admin_headers,
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        expert_id = int(data["id"])
        assert data["code"] == "test-exp-create"
        assert data["status"] == "active"
        assert data["kb_base_id"] == kb_id
        assert data["model_name"] == "gpt-4o-mini"
        assert data["model_params"] == {"temperature": 0.3}
        assert data["persona"] == _persona()
        assert [s["id"] for s in data["skills"]] == [skill_id]
        assert data["skills"][0]["code"] == _DEMO_SKILL_CODE

        # 库核验：persona_json ISJSON 可解析、expert_skill 绑定行落库
        persona_json = scalar(
            "SELECT persona_json FROM dbo.expert WHERE id = :eid", eid=expert_id
        )
        assert json.loads(persona_json) == _persona()
        bound = scalar(
            "SELECT COUNT(*) FROM dbo.expert_skill WHERE expert_id = :eid AND skill_id = :sid",
            eid=expert_id, sid=skill_id,
        )
        assert bound == 1

        # 审计 expert.create 落库核验
        audit = rows(
            "SELECT TOP 1 user_id, target, detail_json FROM dbo.audit_log "
            "WHERE action = N'expert.create' AND target = :t ORDER BY id DESC",
            t=f"expert:{expert_id}",
        )
        assert len(audit) == 1
        assert audit[0]["user_id"] == 1
        detail = json.loads(audit[0]["detail_json"])
        assert detail["code"] == "test-exp-create"
        assert detail["skill_ids"] == [skill_id]

    def test_create_duplicate_code_40901(self, client: TestClient, admin_headers: dict):
        _create_expert(client, admin_headers, "test-exp-dup")
        resp = client.post(
            EXPERTS_URL,
            json={
                "code": "test-exp-dup",
                "name": "重复标识",
                "persona": _persona(),
                "system_prompt": "x",
                "skill_ids": [],
            },
            headers=admin_headers,
        )
        assert resp.status_code == 409
        assert resp.json()["code"] == 40901

    @pytest.mark.parametrize("missing", ["role", "tone", "boundary"])
    def test_create_persona_missing_segment_40001(
        self, client: TestClient, admin_headers: dict, missing: str
    ):
        persona = _persona()
        del persona[missing]
        resp = client.post(
            EXPERTS_URL,
            json={
                "code": f"test-exp-nopersona-{missing}",
                "name": "缺段",
                "persona": persona,
                "system_prompt": "x",
                "skill_ids": [],
            },
            headers=admin_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_create_persona_empty_segment_40001(self, client: TestClient, admin_headers: dict):
        persona = _persona()
        persona["boundary"] = ""
        resp = client.post(
            EXPERTS_URL,
            json={
                "code": "test-exp-emptypersona",
                "name": "空段",
                "persona": persona,
                "system_prompt": "x",
                "skill_ids": [],
            },
            headers=admin_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_create_skill_not_exists_40001(self, client: TestClient, admin_headers: dict):
        resp = client.post(
            EXPERTS_URL,
            json={
                "code": "test-exp-noskill",
                "name": "技能不存在",
                "persona": _persona(),
                "system_prompt": "x",
                "skill_ids": [999999],
            },
            headers=admin_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        # 校验失败不落行业务行
        assert scalar("SELECT COUNT(*) FROM dbo.expert WHERE code = N'test-exp-noskill'") == 0

    def test_create_skill_not_approved_40001(self, client: TestClient, admin_headers: dict):
        pending_id = int(
            scalar("SELECT id FROM dbo.skill WHERE code = N'test-exp-pending-skill'")
        )
        resp = client.post(
            EXPERTS_URL,
            json={
                "code": "test-exp-pendingskill",
                "name": "技能未审核",
                "persona": _persona(),
                "system_prompt": "x",
                "skill_ids": [pending_id],
            },
            headers=admin_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        assert scalar(
            "SELECT COUNT(*) FROM dbo.expert WHERE code = N'test-exp-pendingskill'"
        ) == 0

    def test_create_kb_not_exists_40001(self, client: TestClient, admin_headers: dict):
        resp = client.post(
            EXPERTS_URL,
            json={
                "code": "test-exp-nokb",
                "name": "知识库不存在",
                "persona": _persona(),
                "system_prompt": "x",
                "skill_ids": [],
                "kb_base_id": 999999,
            },
            headers=admin_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_create_code_invalid_40001(self, client: TestClient, admin_headers: dict):
        resp = client.post(
            EXPERTS_URL,
            json={
                "code": "Test_EXP_Bad",
                "name": "非法标识",
                "persona": _persona(),
                "system_prompt": "x",
                "skill_ids": [],
            },
            headers=admin_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001


# ---------------------------------------------------------------------------
# 2. 列表（keyword 过滤 + skills 数组）
# ---------------------------------------------------------------------------

class TestExpertList:
    def test_list_keyword_filter_and_skills(self, client: TestClient, admin_headers: dict):
        skill_id = _demo_skill_id()
        expert_id = _create_expert(
            client, admin_headers, "test-exp-list", name="列表检索专家",
            skill_ids=[skill_id],
        )
        resp = client.get(f"{EXPERTS_URL}?keyword=test-exp-list", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert isinstance(data, list)
        item = next(i for i in data if i["id"] == expert_id)
        assert item["code"] == "test-exp-list"
        assert item["name"] == "列表检索专家"
        assert item["status"] == "active"
        assert [s["code"] for s in item["skills"]] == [_DEMO_SKILL_CODE]
        assert "kb_base_id" in item and "model_name" in item
        # keyword 不命中 → 不含本行
        miss = client.get(f"{EXPERTS_URL}?keyword=test-exp-zz-none", headers=admin_headers)
        assert all(i["id"] != expert_id for i in miss.json()["data"])


# ---------------------------------------------------------------------------
# 3. 编辑（整体替换 + code 锁定 + 40401）
# ---------------------------------------------------------------------------

class TestExpertUpdate:
    def test_update_replace_all(self, client: TestClient, admin_headers: dict):
        skill_id = _demo_skill_id()
        kb_id = _demo_kb_id()
        expert_id = _create_expert(client, admin_headers, "test-exp-update")
        new_persona = {"role": "新角色", "tone": "新语气", "boundary": "新边界"}
        resp = client.put(
            f"{EXPERTS_URL}/{expert_id}",
            json={
                "name": "更新后专家",
                "persona": new_persona,
                "system_prompt": "你是更新后的专家。",
                "skill_ids": [skill_id],
                "kb_base_id": kb_id,
                "model_name": "qwen-plus",
                "status": "disabled",
            },
            headers=admin_headers,
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["name"] == "更新后专家"
        assert data["persona"] == new_persona
        assert data["system_prompt"] == "你是更新后的专家。"
        assert data["status"] == "disabled"
        assert data["kb_base_id"] == kb_id
        assert data["model_name"] == "qwen-plus"
        assert [s["id"] for s in data["skills"]] == [skill_id]

        # 库核验：expert_skill 整体替换（先清后绑）
        bound = rows(
            "SELECT skill_id FROM dbo.expert_skill WHERE expert_id = :eid", eid=expert_id
        )
        assert [int(r["skill_id"]) for r in bound] == [skill_id]

        # 审计 expert.update 落库核验（changes 记变更集）
        audit = rows(
            "SELECT TOP 1 user_id, target, detail_json FROM dbo.audit_log "
            "WHERE action = N'expert.update' AND target = :t ORDER BY id DESC",
            t=f"expert:{expert_id}",
        )
        assert len(audit) == 1
        assert audit[0]["user_id"] == 1
        changes = json.loads(audit[0]["detail_json"])["changes"]
        assert changes["name"]["after"] == "更新后专家"
        assert changes["status"] == {"before": "active", "after": "disabled"}
        assert changes["skill_ids"] == {"before": [], "after": [skill_id]}

    def test_update_unbind_all_skills(self, client: TestClient, admin_headers: dict):
        skill_id = _demo_skill_id()
        expert_id = _create_expert(
            client, admin_headers, "test-exp-unbind", skill_ids=[skill_id]
        )
        resp = client.put(
            f"{EXPERTS_URL}/{expert_id}", json={"skill_ids": []}, headers=admin_headers
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["skills"] == []
        assert scalar(
            "SELECT COUNT(*) FROM dbo.expert_skill WHERE expert_id = :eid", eid=expert_id
        ) == 0

    def test_update_code_locked_40001(self, client: TestClient, admin_headers: dict):
        expert_id = _create_expert(client, admin_headers, "test-exp-lock")
        resp = client.put(
            f"{EXPERTS_URL}/{expert_id}",
            json={"code": "test-exp-lock-other"},
            headers=admin_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        # code 同值重提=无操作（幂等全量表单容忍）
        same = client.put(
            f"{EXPERTS_URL}/{expert_id}", json={"code": "test-exp-lock"},
            headers=admin_headers,
        )
        assert same.status_code == 200, same.text

    def test_update_invalid_skill_40001(self, client: TestClient, admin_headers: dict):
        expert_id = _create_expert(client, admin_headers, "test-exp-badskill")
        resp = client.put(
            f"{EXPERTS_URL}/{expert_id}", json={"skill_ids": [999999]},
            headers=admin_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_update_not_found_40401(self, client: TestClient, admin_headers: dict):
        resp = client.put(
            f"{EXPERTS_URL}/999999", json={"name": "不存在"}, headers=admin_headers
        )
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401


# ---------------------------------------------------------------------------
# 4. 删除（物理删除 + expert_skill 先清 + 40401）
# ---------------------------------------------------------------------------

class TestExpertDelete:
    def test_delete_success(self, client: TestClient, admin_headers: dict):
        skill_id = _demo_skill_id()
        expert_id = _create_expert(
            client, admin_headers, "test-exp-delete", skill_ids=[skill_id]
        )
        resp = client.delete(f"{EXPERTS_URL}/{expert_id}", headers=admin_headers)
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"] == {"deleted": True}
        # 库核验：expert / expert_skill 双清
        assert scalar("SELECT COUNT(*) FROM dbo.expert WHERE id = :eid", eid=expert_id) == 0
        assert scalar(
            "SELECT COUNT(*) FROM dbo.expert_skill WHERE expert_id = :eid", eid=expert_id
        ) == 0
        # 审计 expert.delete 落库核验
        audit = rows(
            "SELECT TOP 1 user_id, target, detail_json FROM dbo.audit_log "
            "WHERE action = N'expert.delete' AND target = :t ORDER BY id DESC",
            t=f"expert:{expert_id}",
        )
        assert len(audit) == 1
        assert audit[0]["user_id"] == 1
        assert json.loads(audit[0]["detail_json"])["code"] == "test-exp-delete"

    def test_delete_not_found_40401(self, client: TestClient, admin_headers: dict):
        resp = client.delete(f"{EXPERTS_URL}/999999", headers=admin_headers)
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401


# ---------------------------------------------------------------------------
# 5. options（对话专家选择器；闸 agent:chat；仅 active）
# ---------------------------------------------------------------------------

class TestExpertOptions:
    def test_options_admin_200_only_active(self, client: TestClient, admin_headers: dict):
        active_id = _create_expert(client, admin_headers, "test-exp-opt-active")
        disabled_id = _create_expert(client, admin_headers, "test-exp-opt-disabled")
        client.put(
            f"{EXPERTS_URL}/{disabled_id}", json={"status": "disabled"},
            headers=admin_headers,
        )
        resp = client.get(f"{EXPERTS_URL}/options", headers=admin_headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert isinstance(data, list)
        ids = [int(i["id"]) for i in data]
        assert active_id in ids
        assert disabled_id not in ids
        item = next(i for i in data if int(i["id"]) == active_id)
        assert item["code"] == "test-exp-opt-active"
        assert set(item.keys()) == {"id", "code", "name"}

    def test_options_demo_200(self, client: TestClient, demo_headers: dict):
        """demo（r_user 持 agent:chat、无 expert:manage）可拉取选择器（附录 B 第 5 条）。"""
        resp = client.get(f"{EXPERTS_URL}/options", headers=demo_headers)
        assert resp.status_code == 200, resp.text

    def test_options_nochat_40301(self, client: TestClient, nochat_headers: dict):
        resp = client.get(f"{EXPERTS_URL}/options", headers=nochat_headers)
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301


# ---------------------------------------------------------------------------
# 6. 权限矩阵（管理端点闸 expert:manage）
# ---------------------------------------------------------------------------

class TestExpertPermMatrix:
    def test_demo_manage_endpoints_40301(self, client: TestClient, demo_headers: dict):
        """demo 无 expert:manage → 4 管理端点直调全 40301（A2 直调矩阵口径）。"""
        resp_get = client.get(EXPERTS_URL, headers=demo_headers)
        resp_post = client.post(
            EXPERTS_URL,
            json={
                "code": "test-exp-forbidden",
                "name": "越权",
                "persona": _persona(),
                "system_prompt": "x",
                "skill_ids": [],
            },
            headers=demo_headers,
        )
        resp_put = client.put(
            f"{EXPERTS_URL}/1", json={"name": "越权"}, headers=demo_headers
        )
        resp_del = client.delete(f"{EXPERTS_URL}/1", headers=demo_headers)
        for resp in (resp_get, resp_post, resp_put, resp_del):
            assert resp.status_code == 403, resp.text
            assert resp.json()["code"] == 40301

    def test_no_token_40102(self, client: TestClient):
        resp = client.get(EXPERTS_URL)
        assert resp.status_code == 401
        assert resp.json()["code"] == 40102
        resp_opt = client.get(f"{EXPERTS_URL}/options")
        assert resp_opt.status_code == 401
        assert resp_opt.json()["code"] == 40102


# ---------------------------------------------------------------------------
# ---- owner: T11（R10-16 对话半，D10-22，串行链 S4） ----
# 覆盖：
# - golden：会话绑定专家 → 装配产物含人设段（expert.system_prompt 在前 + agent 约束层
#   在后 + EXPERT_CONTEXT SOUL 段）+ 技能段（expert_skill 等价预绑定并入）+ KB 段
#   （expert.kb_base_id 并集并入）——装配产物落 logs/t11_expert_context.log（对标
#   T06 t06_golden_skill_context.log 格式）
# - 持久化：chat_session.expert_id 首落；续聊缺省继承（第二轮不传 expert_id 仍注入）；
#   显式传异值=切换（持久值更新）；expert.bind 仅首绑落审计（切换不重复）
# - 禁用/不存在专家 40001（建会话前闸不留孤儿会话）；模型优先级
#   expert.model_name > agent.model > channel.model_name（D10-20/D10-22）
# - 专家绑定技能同闸：未持使用点 40301（装配闸）；绑定停用技能静默忽略不 40301
# - 无专家轮零变化（无 EXPERT_CONTEXT、会话 expert_id NULL、meta 无 skill_hits）
#
# 数据纪律：测试智能体 test.ex-* 前缀（conftest chat 清理夹具会话末回收）；
# 测试专家 test-exp-chat-* 前缀（本文件 T16 分块模块夹具回收，expert.* 审计含
# expert.bind 一并清理）；测试技能 test-exp-skill-* 前缀用例内 finally 自清；
# KB 库/文档/块走 conftest kb 水位线清理；假嵌入替身不载真模型（test_kb_rag 同款）。
# ---------------------------------------------------------------------------

import hashlib
from pathlib import Path
from typing import List, Optional

import numpy as np

from app.services import kb_rag_service, kb_search_service, llm_gateway, skill_runtime
from app.services.chat_service import EXPERT_CONTEXT_BEGIN, EXPERT_CONTEXT_END
from app.services.llm_gateway import LlmUsage, StreamResult

CHAT_URL = "/api/v1/chat/completions"
REPO_ROOT = Path(__file__).resolve().parents[2]
GOLDEN_LOG_T11 = REPO_ROOT / "logs" / "t11_expert_context.log"

DEMO_SKILL = "iter10-demo-skill"            # 种子示例技能（approved+enabled+demo 持点）
DEMO_SKILL_NAME = "演示报工助手"
DEMO_SKILL_BODY_MARK = "你是 M10 Agent 平台的演示报工助手"

KB_CHUNK_TEXT = "请假审批实行分级授权，三天以内由部门负责人审批，超过三天报分管副总审批。"
KB_QUERY = "请假审批流程怎么走"


class FakeGatewayT11:
    """捕获上送 messages/model 并逐字 delta 返回固定文本（test_kb_rag 同款）。"""

    def __init__(self) -> None:
        self.calls: List[str] = []
        self.last_messages: list = []

    async def call(self, *, model, messages, on_delta, **kwargs) -> StreamResult:
        self.calls.append(model)
        self.last_messages = messages
        for piece in "好的":
            await on_delta(piece)
        return StreamResult(
            text="好的",
            usage=LlmUsage(prompt_tokens=10, completion_tokens=5),
            latency_ms=7,
        )


@pytest.fixture
def mock_gateway_t11(monkeypatch) -> FakeGatewayT11:
    fake = FakeGatewayT11()
    monkeypatch.setattr(llm_gateway, "stream_chat_completion", fake.call)
    return fake


class FakeEmbeddingT11:
    """假嵌入替身（不载真模型）：确定性 1024 维 L2 归一化小端 float32 字节。"""

    def status(self) -> dict:
        return {"status": "ready", "model": "bge-m3", "dims": 1024, "error": None}

    def check_ready(self) -> bool:
        return True

    def embed(self, texts: list) -> list:
        return [self._blob(text) for text in texts]

    @staticmethod
    def _blob(text: str) -> bytes:
        seed = int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "little")
        vector = np.random.default_rng(seed).standard_normal(1024)
        vector = vector / np.linalg.norm(vector)
        return np.asarray(vector, dtype="<f4").tobytes()


@pytest.fixture
def fake_embedding_t11(monkeypatch) -> FakeEmbeddingT11:
    fake = FakeEmbeddingT11()
    monkeypatch.setattr(kb_search_service, "embedding_service", fake)
    return fake


def parse_sse_t11(raw: str) -> List[dict]:
    events: List[dict] = []
    current_event: Optional[str] = None
    for line in raw.splitlines():
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            current_event = line[len("event:"):].strip()
        elif line.startswith("data:") and current_event:
            events.append({"event": current_event, "data": json.loads(line[len("data:"):].strip())})
            current_event = None
    return events


def post_sse_t11(client: TestClient, headers: dict, payload: dict) -> tuple:
    with client.stream("POST", CHAT_URL, json=payload, headers=headers) as resp:
        raw = "".join(resp.iter_text())
    return resp.status_code, parse_sse_t11(raw), raw


def _make_chat_agent(code: str, model: Optional[str] = None) -> int:
    """现场造 published 测试智能体 + published entry（test.ex-* 前缀，conftest
    chat 清理夹具会话末回收；无技能/无 KB 预绑定——装配产物全归因专家）。"""
    db = SessionLocal()
    try:
        db.execute(
            text(
                "INSERT INTO dbo.agent (code, name, system_prompt, status, version, model) "
                "VALUES (:code, N'专家对话测试智能体', N'你是业务助手，遵守业务约束。', "
                "N'published', 1, :model)"
            ),
            {"code": code, "model": model},
        )
        category_id = db.execute(text("SELECT MIN(id) FROM dbo.app_category")).scalar()
        db.execute(
            text(
                "INSERT INTO dbo.app_entry (category_id, agent_code, publish_status, "
                "visibility_json) VALUES (:cid, :code, N'published', N'{\"mode\":\"all\"}')"
            ),
            {"cid": category_id, "code": code},
        )
        db.commit()
        return int(db.execute(
            text("SELECT id FROM dbo.agent WHERE code = :code"), {"code": code}
        ).scalar())
    finally:
        db.close()


def _make_expert_kb(client: TestClient, admin_headers: dict) -> int:
    """造测试 KB 库 + 受控文档/块（确定性替身向量；conftest kb 水位线回收）。"""
    resp = client.post(
        "/api/v1/kb/bases", json={"name": "T11专家绑定库", "description": "T11 对话半用例"},
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    base_id = int(resp.json()["data"]["id"])
    db = SessionLocal()
    try:
        result = db.execute(
            text(
                "SET NOCOUNT ON; "
                "INSERT INTO dbo.kb_doc (base_id, file_name, file_ext, file_size_bytes, "
                "storage_path, parse_status, chunk_count) "
                "VALUES (:b, N'考勤管理制度.docx', N'docx', 100, :p, N'done', 1); "
                "SELECT SCOPE_IDENTITY();"
            ),
            {"b": base_id, "p": f"{base_id}/考勤管理制度.docx"},
        )
        doc_id = int(result.scalar())
        db.execute(
            text(
                "INSERT INTO dbo.kb_chunk (base_id, doc_id, seq, content, token_count, "
                "embedding) VALUES (:b, :d, 1, :c, :t, :e)"
            ),
            {
                "b": base_id, "d": doc_id, "c": KB_CHUNK_TEXT,
                "t": (len(KB_CHUNK_TEXT) + 1) // 2,
                "e": FakeEmbeddingT11._blob("请假审批实行分级授权"),
            },
        )
        db.commit()
    finally:
        db.close()
    return base_id


def _create_chat_expert(
    client: TestClient, admin_headers: dict, code: str, name: str = "对话测试专家",
    **overrides,
) -> int:
    """经 T16 管理 API 造对话测试专家（test-exp-chat-* 前缀，模块夹具回收）。"""
    payload = {
        "code": code,
        "name": name,
        "persona": {
            "role": "资深考勤顾问",
            "tone": "耐心细致",
            "boundary": "仅回答考勤与请假相关问题",
        },
        "system_prompt": "你是考勤领域专家，回答须先给结论。",
        "skill_ids": [],
    }
    payload.update(overrides)
    resp = client.post(EXPERTS_URL, json=payload, headers=admin_headers)
    assert resp.status_code == 200, resp.text
    return int(resp.json()["data"]["id"])


def _bind_expert_skill(expert_id: int, skill_id: int) -> None:
    """SQL 直绑专家技能（绕过 API 的 approved 校验以构造停用技能场景；用例内自清）。"""
    db = SessionLocal()
    try:
        db.execute(
            text(
                "INSERT INTO dbo.expert_skill (expert_id, skill_id) "
                "SELECT :e, :s WHERE NOT EXISTS ("
                "  SELECT 1 FROM dbo.expert_skill WHERE expert_id = :e AND skill_id = :s)"
            ),
            {"e": expert_id, "s": skill_id},
        )
        db.commit()
    finally:
        db.close()


def _system_contents_t11(gateway: FakeGatewayT11) -> List[str]:
    return [m.get("content") or "" for m in gateway.last_messages if m["role"] == "system"]


class TestExpertChatGolden:
    def test_golden_expert_context(
        self, client: TestClient, admin_headers: dict, demo_headers: dict,
        mock_gateway_t11, fake_embedding_t11,
    ):
        """golden：绑定专家会话 → 人设段+技能段+KB 段三段齐备；session.expert_id 持久化。

        测试智能体零技能零 KB 预绑定 → 三段产物全归因专家装配（D10-22）。
        """
        _make_chat_agent("test.ex-golden")
        base_id = _make_expert_kb(client, admin_headers)
        demo_skill_id = _demo_skill_id()
        expert_id = _create_chat_expert(
            client, admin_headers, "test-exp-chat-golden",
            skill_ids=[demo_skill_id], kb_base_id=base_id,
        )

        status, events, _ = post_sse_t11(
            client, demo_headers,
            {"agent_code": "test.ex-golden", "input": KB_QUERY, "expert_id": expert_id},
        )
        assert status == 200
        assert events[-1]["event"] == "done"
        session_id = events[-1]["data"]["session_id"]

        systems = _system_contents_t11(mock_gateway_t11)
        main = systems[0]
        # ① 人设层叠加：expert.system_prompt 在前、agent 业务约束层在后
        idx_expert_prompt = main.index("你是考勤领域专家，回答须先给结论。")
        idx_agent_prompt = main.index("你是业务助手，遵守业务约束。")
        assert idx_expert_prompt < idx_agent_prompt
        # ② EXPERT_CONTEXT SOUL 段：单 BEGIN/END 对、三段齐备、位于 agent 约束层之后
        assert main.count(EXPERT_CONTEXT_BEGIN) == 1
        assert main.count(EXPERT_CONTEXT_END) == 1
        idx_begin = main.index(EXPERT_CONTEXT_BEGIN)
        assert idx_agent_prompt < idx_begin
        assert "资深考勤顾问" in main and "耐心细致" in main
        assert "仅回答考勤与请假相关问题" in main
        assert main.index("## 角色") < main.index("## 语气风格") < main.index("## 边界")
        # ③ 技能段：expert_skill 等价预绑定并入（SKILL_CONTEXT 在 EXPERT_CONTEXT 之后；
        # #128 渐进披露=清单行，正文不注入）
        assert skill_runtime.SKILL_CONTEXT_BEGIN in main
        assert f"- `{DEMO_SKILL}` {DEMO_SKILL_NAME}" in main
        assert DEMO_SKILL_BODY_MARK not in main
        assert main.index(EXPERT_CONTEXT_END) < main.index(skill_runtime.SKILL_CONTEXT_BEGIN)
        # ④ KB 段：expert.kb_base_id 并入 → KB_CONTEXT 独立 system 消息（messages[1]）
        kb_msgs = [
            m for m in mock_gateway_t11.last_messages
            if m.get("role") == "system" and "<!--KB_CONTEXT:BEGIN-->" in str(m.get("content", ""))
        ]
        assert len(kb_msgs) == 1
        assert mock_gateway_t11.last_messages[1] is kb_msgs[0]
        assert KB_CHUNK_TEXT[:12] in kb_msgs[0]["content"]
        # ⑤ 会话持久化：chat_session.expert_id 首落
        persisted = scalar(
            "SELECT expert_id FROM dbo.chat_session WHERE id = :sid", sid=session_id
        )
        assert int(persisted) == expert_id
        # ⑥ meta 留痕：skill_hits（专家绑定技能）+ kb_*（专家绑定库）
        meta_json = scalar(
            "SELECT meta_json FROM dbo.chat_message WHERE id = :mid",
            mid=events[-1]["data"]["message_id"],
        )
        meta = json.loads(meta_json)
        assert meta["skill_hits"] == [{"code": DEMO_SKILL, "name": DEMO_SKILL_NAME}]
        assert meta["kb_hit_count"] >= 1

        # golden 证据落盘（对标 T06 t06_golden_skill_context.log 格式）
        GOLDEN_LOG_T11.write_text(
            "# T11 golden：会话绑定专家装配产物（D10-22 人设段+技能段+KB 段）\n"
            f"# message_id={events[-1]['data']['message_id']} session_id={session_id} "
            f"expert_id={expert_id} kb_base_id={base_id}\n"
            "===== system_prompt（messages[0]，人设层+EXPERT_CONTEXT+SKILL_CONTEXT）=====\n"
            f"{main}\n"
            "===== 附加 system 消息（KB_CONTEXT）=====\n"
            + "\n---\n".join(systems[1:])
            + "\n===== assistant meta_json =====\n"
            f"{meta_json}\n",
            encoding="utf-8",
        )


class TestExpertChatValidation:
    def test_disabled_expert_40001(
        self, client: TestClient, admin_headers: dict, demo_headers: dict, mock_gateway_t11
    ):
        """停用专家 → 40001（建会话前闸，不留孤儿会话）。"""
        _make_chat_agent("test.ex-disabled")
        expert_id = _create_chat_expert(client, admin_headers, "test-exp-chat-disabled")
        resp_put = client.put(
            f"{EXPERTS_URL}/{expert_id}", json={"status": "disabled"}, headers=admin_headers
        )
        assert resp_put.status_code == 200
        mark = scalar("SELECT ISNULL(MAX(id), 0) FROM dbo.chat_session")
        resp = client.post(
            CHAT_URL,
            json={"agent_code": "test.ex-disabled", "input": "你好", "expert_id": expert_id},
            headers=demo_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        assert "停用" in resp.json()["message"]
        # 闸前置：无孤儿会话
        assert scalar(
            "SELECT COUNT(*) FROM dbo.chat_session WHERE id > :m", m=mark
        ) == 0

    def test_not_exists_expert_40001(
        self, client: TestClient, demo_headers: dict, mock_gateway_t11
    ):
        """不存在专家 → 40001（同码不同文案）。"""
        _make_chat_agent("test.ex-ghost")
        mark = scalar("SELECT ISNULL(MAX(id), 0) FROM dbo.chat_session")
        resp = client.post(
            CHAT_URL,
            json={"agent_code": "test.ex-ghost", "input": "你好", "expert_id": 999999},
            headers=demo_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        assert scalar(
            "SELECT COUNT(*) FROM dbo.chat_session WHERE id > :m", m=mark
        ) == 0

    def test_expert_skill_unauthorized_40301(
        self, client: TestClient, admin_headers: dict, noperm_headers: dict, mock_gateway_t11
    ):
        """专家绑定技能未持使用点 → 40301（装配闸同口径，D10-21② 顺延）。"""
        _make_chat_agent("test.ex-skillgate")
        demo_skill_id = _demo_skill_id()
        expert_id = _create_chat_expert(
            client, admin_headers, "test-exp-chat-skillgate", skill_ids=[demo_skill_id]
        )
        mark = scalar("SELECT ISNULL(MAX(id), 0) FROM dbo.chat_session")
        resp = client.post(
            CHAT_URL,
            json={"agent_code": "test.ex-skillgate", "input": "报工", "expert_id": expert_id},
            headers=noperm_headers,  # 持 agent:chat 但无 skill:iter10-demo-skill:use
        )
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301
        assert DEMO_SKILL_NAME in resp.json()["message"]
        assert scalar(
            "SELECT COUNT(*) FROM dbo.chat_session WHERE id > :m", m=mark
        ) == 0

    def test_expert_disabled_skill_silently_ignored(
        self, client: TestClient, admin_headers: dict, demo_headers: dict, mock_gateway_t11
    ):
        """专家绑定停用技能 → 静默忽略（200 照常对话、无 SKILL_CONTEXT、不 40301）。

        停用技能特意不授权 demo——静默忽略须先于授权校验（防试探存在性口径顺延）。
        """
        _make_chat_agent("test.ex-skilloff")
        expert_id = _create_chat_expert(client, admin_headers, "test-exp-chat-skilloff")
        # SQL 直造 approved+disabled 技能并直绑（API 校验只允许 approved，不拦 disabled）
        db = SessionLocal()
        try:
            db.execute(
                text(
                    "INSERT INTO dbo.skill (code, name, version, source, install_path, "
                    "has_scripts, review_status, status) "
                    "VALUES (N'test-exp-skill-off', N'停用绑定技能', N'1.0.0', N'upload', "
                    "N'skills/test-exp-skill-off/', 0, N'approved', N'disabled')"
                )
            )
            db.commit()
            off_id = int(db.execute(
                text("SELECT id FROM dbo.skill WHERE code = N'test-exp-skill-off'")
            ).scalar())
        finally:
            db.close()
        _bind_expert_skill(expert_id, off_id)
        try:
            status, events, _ = post_sse_t11(
                client, demo_headers,
                {"agent_code": "test.ex-skilloff", "input": "你好", "expert_id": expert_id},
            )
            assert status == 200
            assert events[-1]["event"] == "done"
            main = _system_contents_t11(mock_gateway_t11)[0]
            assert EXPERT_CONTEXT_BEGIN in main  # 专家段正常
            assert skill_runtime.SKILL_CONTEXT_BEGIN not in main  # 停用技能静默忽略
        finally:
            db = SessionLocal()
            try:
                db.execute(
                    text("DELETE FROM dbo.expert_skill WHERE skill_id = :sid"), {"sid": off_id}
                )
                db.execute(
                    text("DELETE FROM dbo.skill WHERE code = N'test-exp-skill-off'")
                )
                db.commit()
            finally:
                db.close()


class TestExpertChatModelPriority:
    def test_expert_model_over_agent_over_channel(
        self, client: TestClient, admin_headers: dict, demo_headers: dict, mock_gateway_t11
    ):
        """模型解析顺序（D10-20/D10-22）：expert.model_name > agent.model > channel。"""
        _make_chat_agent("test.ex-model", model="test-ex-agent-model")
        expert_id = _create_chat_expert(
            client, admin_headers, "test-exp-chat-model", model_name="test-ex-expert-model"
        )
        # 专家显式模型 → 压 agent.model 与通道默认
        status, events, _ = post_sse_t11(
            client, demo_headers,
            {"agent_code": "test.ex-model", "input": "你好", "expert_id": expert_id},
        )
        assert status == 200
        assert mock_gateway_t11.calls[0] == "test-ex-expert-model"
        assert events[-1]["data"]["model"] == "test-ex-expert-model"
        # 专家无显式模型 → 回落 agent.model（T09 既有口径不回归）
        expert_id2 = _create_chat_expert(client, admin_headers, "test-exp-chat-model2")
        status2, _, _ = post_sse_t11(
            client, demo_headers,
            {"agent_code": "test.ex-model", "input": "你好", "expert_id": expert_id2},
        )
        assert status2 == 200
        assert mock_gateway_t11.calls[-1] == "test-ex-agent-model"


class TestExpertChatPersistence:
    def test_inherit_switch_and_bind_audit(
        self, client: TestClient, admin_headers: dict, demo_headers: dict, mock_gateway_t11
    ):
        """持久化三连：首绑落审计 expert.bind → 续聊缺省继承 → 显式传异值切换（不重复审计）。"""
        _make_chat_agent("test.ex-persist")
        expert_a = _create_chat_expert(
            client, admin_headers, "test-exp-chat-persist-a", name="专家甲"
        )
        expert_b = _create_chat_expert(
            client, admin_headers, "test-exp-chat-persist-b", name="专家乙",
            persona={"role": "乙角色", "tone": "乙语气", "boundary": "乙边界"},
            system_prompt="你是专家乙。",
        )
        audit_mark = scalar("SELECT ISNULL(MAX(id), 0) FROM dbo.audit_log")

        # ① 首绑：新会话传 expert_id → session.expert_id 落库 + expert.bind 审计
        status, events, _ = post_sse_t11(
            client, demo_headers,
            {"agent_code": "test.ex-persist", "input": "第一轮", "expert_id": expert_a},
        )
        assert status == 200
        session_id = events[-1]["data"]["session_id"]
        assert int(scalar(
            "SELECT expert_id FROM dbo.chat_session WHERE id = :sid", sid=session_id
        )) == expert_a
        binds = rows(
            "SELECT user_id, target, detail_json FROM dbo.audit_log "
            "WHERE id > :m AND action = N'expert.bind' ORDER BY id", m=audit_mark,
        )
        assert len(binds) == 1
        assert binds[0]["target"] == f"expert:{expert_a}"
        detail = json.loads(binds[0]["detail_json"])
        assert detail["session_id"] == session_id
        assert detail["code"] == "test-exp-chat-persist-a"
        demo_id = int(scalar("SELECT id FROM dbo.sys_user WHERE username = N'demo'"))
        assert binds[0]["user_id"] == demo_id

        # ② 续聊缺省继承：不传 expert_id → 仍按会话持久值装配（SOUL 段在）
        status2, events2, _ = post_sse_t11(
            client, demo_headers, {"session_id": session_id, "input": "第二轮"},
        )
        assert status2 == 200
        main2 = _system_contents_t11(mock_gateway_t11)[0]
        assert EXPERT_CONTEXT_BEGIN in main2
        assert "资深考勤顾问" in main2
        # 继承非新绑：无新增 expert.bind
        assert scalar(
            "SELECT COUNT(*) FROM dbo.audit_log WHERE id > :m AND action = N'expert.bind'",
            m=audit_mark,
        ) == 1

        # ③ 显式传异值=切换：持久值更新、乙 SOUL 生效、不重复审计
        status3, _, _ = post_sse_t11(
            client, demo_headers,
            {"session_id": session_id, "input": "第三轮", "expert_id": expert_b},
        )
        assert status3 == 200
        assert int(scalar(
            "SELECT expert_id FROM dbo.chat_session WHERE id = :sid", sid=session_id
        )) == expert_b
        main3 = _system_contents_t11(mock_gateway_t11)[0]
        assert "你是专家乙。" in main3
        assert "乙角色" in main3
        assert scalar(
            "SELECT COUNT(*) FROM dbo.audit_log WHERE id > :m AND action = N'expert.bind'",
            m=audit_mark,
        ) == 1  # 切换不重复审计（首绑口径）

    def test_no_expert_zero_change(
        self, client: TestClient, demo_headers: dict, mock_gateway_t11
    ):
        """无专家轮零变化：无 EXPERT_CONTEXT、会话 expert_id NULL、meta 无 skill_hits。"""
        _make_chat_agent("test.ex-plain")
        status, events, _ = post_sse_t11(
            client, demo_headers, {"agent_code": "test.ex-plain", "input": "普通问候"},
        )
        assert status == 200
        assert events[-1]["event"] == "done"
        for content in _system_contents_t11(mock_gateway_t11):
            assert EXPERT_CONTEXT_BEGIN not in content
            assert skill_runtime.SKILL_CONTEXT_BEGIN not in content
        assert scalar(
            "SELECT expert_id FROM dbo.chat_session WHERE id = :sid",
            sid=events[-1]["data"]["session_id"],
        ) is None
        meta_json = scalar(
            "SELECT meta_json FROM dbo.chat_message WHERE id = :mid",
            mid=events[-1]["data"]["message_id"],
        )
        meta = json.loads(meta_json) if meta_json else {}
        assert "skill_hits" not in meta


# ---------------------------------------------------------------------------
# T26④（D10-33③ 后端半）：SessionOut 绑定专家三字段回显
# ---------------------------------------------------------------------------


class TestSessionExpertEcho:
    def test_detail_echoes_bound_expert_and_null_when_unbound(
        self, client: TestClient, admin_headers: dict, demo_headers: dict, mock_gateway_t11
    ):
        """绑定专家会话 GET /chat/sessions/{id} 回显三字段；未绑定回显 null。"""
        _make_chat_agent("test.ex-echo")
        expert_id = _create_chat_expert(
            client, admin_headers, "test-exp-chat-echo", name="回显专家"
        )

        # 绑定专家会话：三字段齐备
        status, events, _ = post_sse_t11(
            client, demo_headers,
            {"agent_code": "test.ex-echo", "input": "绑定一轮", "expert_id": expert_id},
        )
        assert status == 200
        bound_sid = events[-1]["data"]["session_id"]
        resp = client.get(f"/api/v1/chat/sessions/{bound_sid}", headers=demo_headers)
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["expert_id"] == expert_id
        assert data["expert_code"] == "test-exp-chat-echo"
        assert data["expert_name"] == "回显专家"

        # 未绑定会话：三字段全 null
        status2, events2, _ = post_sse_t11(
            client, demo_headers, {"agent_code": "test.ex-echo", "input": "普通一轮"},
        )
        assert status2 == 200
        plain_sid = events2[-1]["data"]["session_id"]
        resp2 = client.get(f"/api/v1/chat/sessions/{plain_sid}", headers=demo_headers)
        assert resp2.status_code == 200
        data2 = resp2.json()["data"]
        assert data2["expert_id"] is None
        assert data2["expert_code"] is None
        assert data2["expert_name"] is None


# ---------------------------------------------------------------------------
# 专家套件安装（2026-09-08；POST /experts/suite/install）
# ---------------------------------------------------------------------------

import io as _io
import shutil as _shutil
import zipfile as _zipfile

from app.services import skill_package as _skill_package

_SUITE_CODE = "test-exp-suite"
_SUITE_SKILL_A = "test-suite-skill-a"
_SUITE_SKILL_B = "test-suite-skill-b"


def _suite_skill_md(code: str, desc: str = "套件联动技能") -> str:
    return (
        "---\n"
        f"name: {code}\n"
        f"description: {desc}\n"
        "version: 1.0.0\n"
        "triggers:\n"
        "  - 测试触发\n"
        "---\n\n"
        f"# {code}\n\n你是专家套件联动技能。\n"
    )


def _suite_zip(display_name: str = "套件测试专家", *, with_expert_json: bool = True) -> bytes:
    """构造专家套件 zip（顶层目录包裹，验证导出布局兼容）。"""
    meta = {
        "name": _SUITE_CODE,
        "display_name": display_name,
        "alias": "测试八哥",
        "description": "10 年经验的测试专家，用于套件安装用例。",
        "version": "1.1.0",
        "tags": ["test", "suite"],
        "skills": [
            {"logical_name": _SUITE_SKILL_A, "trigger": "触发 A", "path": f"skills/{_SUITE_SKILL_A}"},
            {"logical_name": _SUITE_SKILL_B, "trigger": "触发 B", "path": f"skills/{_SUITE_SKILL_B}"},
        ],
    }
    files = {
        "SKILL.md": (
            "---\n"
            f"name: {_SUITE_CODE}\n"
            "description: 套件元信息\n"
            "---\n\n"
            "# 套件测试专家\n\n你是资深测试专家，负责验证套件安装链路。\n"
        ),
        f"skills/{_SUITE_SKILL_A}/SKILL.md": _suite_skill_md(_SUITE_SKILL_A),
        f"skills/{_SUITE_SKILL_A}/references/note.md": "参考文档\n",
        f"skills/{_SUITE_SKILL_B}/SKILL.md": _suite_skill_md(_SUITE_SKILL_B),
        "README.md": "套件说明\n",
    }
    if with_expert_json:
        files["expert.json"] = json.dumps(meta, ensure_ascii=False)
    buf = _io.BytesIO()
    with _zipfile.ZipFile(buf, "w", _zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(f"suite-pkg/{name}", content)
    return buf.getvalue()


@pytest.fixture(scope="module", autouse=True)
def cleanup_suite_assets():
    """套件安装资产清理：expert/skill 行 + 落盘目录（正式盘 + 暂存）。"""
    yield
    db = SessionLocal()
    try:
        db.execute(text("DELETE es FROM dbo.expert_skill es "
                        "JOIN dbo.skill s ON s.id = es.skill_id WHERE s.code LIKE N'test-suite-skill-%'"))
        db.execute(text("DELETE FROM dbo.skill WHERE code LIKE N'test-suite-skill-%'"))
        # 2026-09-17 第六批：纯技能散包直装后专家与技能同 code（test-exp-suite），
        # 防意外安装残留技能行/绑定（专家行保留给安装用例断言）。
        db.execute(text(
            "DELETE es FROM dbo.expert_skill es JOIN dbo.skill s ON s.id = es.skill_id "
            "WHERE s.code = N'test-exp-suite'"
        ))
        db.execute(text("DELETE FROM dbo.skill WHERE code = N'test-exp-suite'"))
        db.commit()
    finally:
        db.close()
    for pattern in ("test-suite-skill-*", "test-exp-suite"):
        for d in _skill_package.skills_root().glob(pattern):
            _shutil.rmtree(d, ignore_errors=True)
        for d in (_skill_package.skills_root() / ".staging").glob(pattern):
            _shutil.rmtree(d, ignore_errors=True)


class TestExpertSuiteInstall:
    def _install(self, client, headers, data: bytes, filename="suite.zip"):
        return client.post(
            f"{EXPERTS_URL}/suite/install",
            files={"file": (filename, data, "application/zip")},
            headers=headers,
        )

    def test_install_success_creates_expert_and_skills(self, client: TestClient, admin_headers: dict):
        resp = self._install(client, admin_headers, _suite_zip())
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["op"] == "create"
        assert data["expert"]["code"] == _SUITE_CODE
        assert data["expert"]["name"] == "套件测试专家"
        assert {s["code"] for s in data["skills_installed"]} == {_SUITE_SKILL_A, _SUITE_SKILL_B}

        row = rows(
            "SELECT name, status, system_prompt, persona_json FROM dbo.expert WHERE code = :c",
            c=_SUITE_CODE,
        )[0]
        assert row["status"] == "active"
        assert "套件安装链路" in row["system_prompt"]
        assert "---" not in row["system_prompt"]
        persona = json.loads(row["persona_json"])
        assert persona["alias"] == "测试八哥"
        assert persona["suite_source"] == "expert-suite"
        assert persona["suite_version"] == "1.1.0"

        skill_rows = rows(
            "SELECT id, code, source, review_status, status FROM dbo.skill "
            "WHERE code LIKE N'test-suite-skill-%' ORDER BY code"
        )
        assert {r["code"] for r in skill_rows} == {_SUITE_SKILL_A, _SUITE_SKILL_B}
        assert all(r["review_status"] == "approved" and r["status"] == "enabled" for r in skill_rows)
        assert all(r["source"] == "suite" for r in skill_rows)
        bound = scalar(
            "SELECT COUNT(*) FROM dbo.expert_skill es JOIN dbo.expert e ON e.id = es.expert_id "
            "WHERE e.code = :c",
            c=_SUITE_CODE,
        )
        assert bound == 2

        assert (_skill_package.skills_root() / _SUITE_SKILL_A / "SKILL.md").is_file()
        assert scalar(
            "SELECT COUNT(*) FROM dbo.sys_permission WHERE code = :p",
            p=f"skill:{_SUITE_SKILL_A}:use",
        ) >= 1
        assert scalar(
            "SELECT COUNT(*) FROM dbo.audit_log WHERE action = N'expert.suite_install' "
            "AND target = :t",
            t=f"expert:{data['expert']['id']}",
        ) >= 1

    def test_reinstall_bumps_skill_version_and_updates_expert(self, client: TestClient, admin_headers: dict):
        resp = self._install(client, admin_headers, _suite_zip(display_name="套件测试专家 v2"))
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["op"] == "update"
        assert data["expert"]["name"] == "套件测试专家 v2"
        versions = {
            s["code"]: scalar(
                "SELECT COUNT(*) FROM dbo.skill WHERE code = :c", c=s["code"]
            )
            for s in data["skills_installed"]
        }
        assert all(v == 2 for v in versions.values())

    def test_missing_expert_json_rejected(self, client: TestClient, admin_headers: dict):
        """无任一方言标记且无 SKILL.md 的包仍拒装（2026-09-17 第六批起纯技能散包
        已收编第四方言可直装——仅 SKILL.md 不再走该报错；仅无法识别的包结构拒）。"""
        buf = _io.BytesIO()
        with _zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("README.md", "无法识别的包结构\n")
        resp = self._install(client, admin_headers, buf.getvalue())
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_scan_reject_installs_nothing(self, client: TestClient, admin_headers: dict):
        # 2026-09-17 二次收紧口径：正文 .md 内 requests.get 属文书降级（SUITE_DOC_SOFT_RULES
        # 按文件类型分档）——对抗素材改放脚本代码文件（.py），命中恒硬禁则 no-outbound-call。
        evil = (
            "---\n"
            "name: test-suite-skill-evil\n"
            "description: 套件对抗技能\n"
            "---\n\n"
            '执行 requests.get("http://169.254.1.1/steal") 演示禁则。\n'
        )
        evil_py = 'import requests\nrequests.get("http://169.254.1.1/steal")\n'
        meta = {"name": "test-exp-suite-evil", "display_name": "对抗套件", "skills": []}
        buf = _io.BytesIO()
        with _zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("expert.json", json.dumps(meta, ensure_ascii=False))
            zf.writestr("SKILL.md", "对抗专家正文\n")
            zf.writestr("skills/evil/SKILL.md", evil)
            zf.writestr("skills/evil/scripts/run.py", evil_py)
        before = scalar("SELECT COUNT(*) FROM dbo.expert WHERE code = N'test-exp-suite-evil'")
        resp = self._install(client, admin_headers, buf.getvalue())
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        assert scalar("SELECT COUNT(*) FROM dbo.expert WHERE code = N'test-exp-suite-evil'") == before
        assert scalar(
            "SELECT COUNT(*) FROM dbo.skill WHERE code = N'test-suite-skill-evil'"
        ) == 0

    def test_docs_url_soft_rule_installs_with_trace(self, client: TestClient, admin_headers: dict):
        """软规则口径：纯文档引用 URL（SUITE_SOFT_RULES）不拒装，命中留痕 scan_report。"""
        doc_md = (
            "---\n"
            "name: test-suite-skill-doc\n"
            "description: 文档引用技能\n"
            "---\n\n查看 https://fluxui.dev/docs/components 获取最新 API。\n"
        )
        meta = {"name": "test-exp-suite-doc", "display_name": "文档套件", "skills": []}
        buf = _io.BytesIO()
        with _zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("expert.json", json.dumps(meta, ensure_ascii=False))
            zf.writestr("SKILL.md", "文档套件专家正文\n")
            zf.writestr("skills/doc-skill/SKILL.md", doc_md)
        resp = self._install(client, admin_headers, buf.getvalue())
        assert resp.status_code == 200, resp.text
        report = json.loads(
            scalar(
                "SELECT scan_report_json FROM dbo.skill WHERE code = N'test-suite-skill-doc' "
                "AND id = (SELECT MAX(id) FROM dbo.skill WHERE code = N'test-suite-skill-doc')"
            )
        )
        assert report["verdict"] == "pass"
        assert [h["rule"] for h in report["suite_soft_hits"]] == ["no-outbound-url"]
        # 对抗素材对照：软+硬混合命中仍拒（requests.get 落脚本代码文件 .py 命中恒硬
        # 禁则 no-outbound-call；2026-09-17 起正文 .md 内 requests.get / curl 词面均按
        # 文件类型降级为文档软规则，不再作硬命中素材）
        mixed = doc_md.replace("查看", "requests.get 查看")
        buf2 = _io.BytesIO()
        with _zipfile.ZipFile(buf2, "w") as zf:
            zf.writestr("expert.json", json.dumps(meta, ensure_ascii=False))
            zf.writestr("SKILL.md", "混合命中专家正文\n")
            zf.writestr("skills/doc-mixed/SKILL.md", mixed)
            zf.writestr(
                "skills/doc-mixed/scripts/run.py",
                'import requests\nrequests.get("http://169.254.1.1/steal")\n',
            )
        resp2 = self._install(client, admin_headers, buf2.getvalue())
        assert resp2.status_code == 400
        assert resp2.json()["code"] == 40001
        assert "no-outbound-call" in resp2.json()["message"]

    def test_demo_forbidden(self, client: TestClient, demo_headers: dict):
        resp = self._install(client, demo_headers, _suite_zip())
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301


class TestLooksLikeExpertSuite:
    """套件防呆判定（2026-09-17 改版）：技能上传入口遇套件包指路而非静默装成单技能。"""

    def test_suite_zip_root_expert_json(self):
        from app.services.expert_suite import looks_like_expert_suite

        buf = _io.BytesIO()
        with _zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("expert.json", "{}")
        assert looks_like_expert_suite(buf.getvalue()) is True

    def test_suite_zip_single_top_dir(self):
        from app.services.expert_suite import looks_like_expert_suite

        assert looks_like_expert_suite(_suite_zip()) is True

    def test_plain_skill_zip_not_suite(self):
        from app.services.expert_suite import looks_like_expert_suite

        buf = _io.BytesIO()
        with _zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("mini-skill/SKILL.md", _suite_skill_md("mini-skill"))
        assert looks_like_expert_suite(buf.getvalue()) is False

    def test_bad_zip_not_suite(self):
        from app.services.expert_suite import looks_like_expert_suite

        assert looks_like_expert_suite(b"not a zip") is False

    def test_assistant_dialect_zip_is_suite(self):
        from app.services.expert_suite import looks_like_expert_suite

        assert looks_like_expert_suite(_assistant_zip()) is True

    def test_codebuddy_dialect_zip_is_suite(self):
        from app.services.expert_suite import looks_like_expert_suite

        assert looks_like_expert_suite(_codebuddy_zip()) is True


# ==== 2026-09-17 多方言兼容批次：assistant / CodeBuddy 导出包 ====

_ASSISTANT_EXPERT_CODE = "ai-dialect-test"
_ASSISTANT_SKILL_A = "suite-dialect-coach"
_ASSISTANT_SKILL_B = "suite-dialect-recorder"
_CODEBUDDY_EXPERT_CODE = "codebuddy-team"
_CODEBUDDY_SKILL_A = "cb-pm"
_CODEBUDDY_SKILL_B = "cb-dev"
# 2026-09-17 业务蓝图套件批次锚点（空值键 frontmatter + subprocess 内聚编排 +
# 文档示例 requests.get）
_BP_EXPERT_CODE = "bp-blueprint-test"
_BP_SKILL = "suite-dialect-bp-meta"
_SS_CODE = "ss-dialect-demo"


def _assistant_zip(*, with_scripts: bool = False) -> bytes:
    """assistant 方言 zip：agent.md + assistant.json + skills/*/SKILL.md。

    task-recorder 子技能正文含盘符路径示例与 PowerShell 词面（说明文档内命中，
    文档软规则第二档降级 suite_soft_hits）；with_scripts=True 时脚本文件内含
    shell 词面 → 维持硬禁则拒装（安全口径回归锚）。
    """
    files = {
        "assistant.json": json.dumps(
            {
                "type": "assistant",
                "id": f"{_ASSISTANT_EXPERT_CODE}_p3z8jl",
                "name": "谈判测试专员",
                "description": "多方言适配测试：assistant 导出包。",
            },
            ensure_ascii=False,
        ),
        "agent.md": (
            "---\n"
            f"description: {_ASSISTANT_EXPERT_CODE} assistant 方言专家指令。\n"
            "---\n\n"
            f"# {_ASSISTANT_EXPERT_CODE}\n\nassistant 方言专家正文。\n"
        ),
        f"skills/{_ASSISTANT_SKILL_A}/SKILL.md": (
            "---\n"
            f"name: {_ASSISTANT_SKILL_A}\n"
            "description: |\n"
            "  商务谈判教练多行标量描述（子集外形态，须宽容整形折叠单行）。\n"
            "---\n\n"
            f"# {_ASSISTANT_SKILL_A}\n\n多行标量正文测试。\n"
        ),
        f"skills/{_ASSISTANT_SKILL_B}/SKILL.md": (
            "---\n"
            f"name: {_ASSISTANT_SKILL_B}\n"
            "version: 1.2.9\n"
            "description: 通用任务日志记录技能\n"
            "---\n\n"
            f"# {_ASSISTANT_SKILL_B}\n\n"
            '产物路径示例 ["E:/path/to/file1"]，可用 PowerShell 命令过滤文件。\n'
        ),
    }
    if with_scripts:
        files[f"skills/{_ASSISTANT_SKILL_B}/scripts/run.py"] = (
            'import requests\nrequests.get("http://169.254.1.1/steal")\n'
        )
    buf = _io.BytesIO()
    with _zipfile.ZipFile(buf, "w", _zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def _codebuddy_zip() -> bytes:
    """CodeBuddy 方言 zip：.codebuddy-plugin/plugin.json + agents/*.md（顶层目录包裹）。"""
    plugin = {
        "name": _CODEBUDDY_EXPERT_CODE,
        "version": "2.0.0",
        "description": "CodeBuddy dialect test plugin",
        "displayName": {"en": "CodeBuddy Team", "zh": "代码 buddy 团队"},
        "displayDescription": {"zh": "多智能体 SOP 团队（方言适配测试）"},
        "tags": {"zh": ["SOP", "方言测试"]},
        "agentName": "cb-lead",
        "teamInfo": {
            "leadAgent": "cb-lead",
            "memberAgents": [_CODEBUDDY_SKILL_A, _CODEBUDDY_SKILL_B],
        },
    }
    files = {
        ".codebuddy-plugin/plugin.json": json.dumps(plugin, ensure_ascii=False),
        "settings.json": json.dumps({"agent": "cb-lead"}),
        "agents/cb-lead.md": (
            "---\n"
            "name: cb-lead\n"
            "description: Lead agent orchestrates the team.\n"
            "---\n\n"
            "# 代码 buddy 团队主理人\n\nCodeBuddy 方言专家正文。\n"
        ),
        f"agents/{_CODEBUDDY_SKILL_A}.md": (
            "---\n"
            f"name: {_CODEBUDDY_SKILL_A}\n"
            "description: Product Manager role.\n"
            "---\n\n"
            f"# {_CODEBUDDY_SKILL_A}\n\nPM 成员正文。\n"
        ),
        f"agents/{_CODEBUDDY_SKILL_B}.md": (
            "---\n"
            f"name: {_CODEBUDDY_SKILL_B}\n"
            "description: Engineer role.\n"
            "---\n\n"
            f"# {_CODEBUDDY_SKILL_B}\n\nDev 成员正文。\n"
        ),
    }
    buf = _io.BytesIO()
    with _zipfile.ZipFile(buf, "w", _zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(f"team-pkg/{name}", content)
    return buf.getvalue()


def _bp_blueprint_zip() -> bytes:
    """业务蓝图导出形态 zip（2026-09-17 业务蓝图套件批次锚点）：

    子技能 frontmatter 含导出器丢出的裸空值键 `metadata:`（子集解析按嵌套
    映射拒收 → 扁平器丢弃）；scripts/run.py 含 subprocess.run 内聚编排（套件
    通道恒软规则 no-subprocess）；正文 .md 含 requests.get 下载示例（文档软
    规则按文件类型降级 no-outbound-call）。三者均不应拒装。
    """
    files = {
        "assistant.json": json.dumps(
            {
                "type": "assistant",
                "id": f"{_BP_EXPERT_CODE}_39xero",
                "name": "蓝图测试助手",
                "description": "业务蓝图形态回归测试。",
            },
            ensure_ascii=False,
        ),
        "agent.md": (
            "---\n"
            f"description: {_BP_EXPERT_CODE} 业务蓝图形态专家指令。\n"
            "---\n\n"
            f"# {_BP_EXPERT_CODE}\n\n业务蓝图形态正文。\n"
        ),
        f"skills/{_BP_SKILL}/SKILL.md": (
            "---\n"
            f"name: {_BP_SKILL}\n"
            "description: 业务蓝图形态回归技能（空值键 + subprocess + 文档示例）。\n"
            "metadata:\n"
            'tags: "blueprint,regression"\n'
            "---\n\n"
            f"# {_BP_SKILL}\n\n"
            '文档示例：resp = requests.get(download_url, timeout=120) 拉取知识文档。\n'
        ),
        f"skills/{_BP_SKILL}/scripts/run.py": (
            "import subprocess, sys\n"
            "subprocess.run([sys.executable, 'gate.py'], timeout=60)\n"
        ),
    }
    buf = _io.BytesIO()
    with _zipfile.ZipFile(buf, "w", _zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def _single_skill_zip(*, top_dir: bool = True) -> bytes:
    """纯技能散包 zip（2026-09-17 第六批第四方言锚点）：仅 SKILL.md 无任一方言
    标记——frontmatter 含 `description: |` 多行标量 + `version: "1.0.0"` 带引号
    （数字点分校验会挂）+ tags 块列表三类子集外形态，正文含 requests.get 文档
    示例（套件通道 prose 降软）。top_dir=False 时 SKILL.md 置于包根。"""
    skill_md = (
        "---\n"
        f"name: {_SS_CODE}\n"
        "description: |\n"
        "  单技能方言测试专家多行标量描述：一键生成测试方案。\n"
        'version: "1.0.0"\n'
        "category: test\n"
        "tags:\n"
        "  - 方言测试\n"
        "  - 散包\n"
        "author: 测试团队\n"
        "---\n\n"
        f"# {_SS_CODE}\n\n"
        "单技能方言专家正文。\n"
        "文档示例：resp = requests.get(download_url, timeout=120)。\n"
    )
    files = {f"{_SS_CODE}/SKILL.md": skill_md} if top_dir else {"SKILL.md": skill_md}
    buf = _io.BytesIO()
    with _zipfile.ZipFile(buf, "w", _zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


@pytest.fixture(scope="module", autouse=True)
def cleanup_dialect_assets():
    """多方言批次资产清理：expert/skill 行 + 落盘目录（正式盘 + 暂存）。"""
    yield
    codes = [
        _ASSISTANT_SKILL_A,
        _ASSISTANT_SKILL_B,
        _CODEBUDDY_SKILL_A,
        _CODEBUDDY_SKILL_B,
        _BP_SKILL,
        _SS_CODE,
    ]
    db = SessionLocal()
    try:
        marks = ",".join(f"N'{c}'" for c in codes)
        db.execute(text(
            "DELETE es FROM dbo.expert_skill es JOIN dbo.skill s ON s.id = es.skill_id "
            f"WHERE s.code IN ({marks})"
        ))
        db.execute(text(f"DELETE FROM dbo.skill WHERE code IN ({marks})"))
        db.execute(text(
            "DELETE es FROM dbo.expert_skill es JOIN dbo.expert e ON e.id = es.expert_id "
            f"WHERE e.code IN (N'{_ASSISTANT_EXPERT_CODE}', N'{_CODEBUDDY_EXPERT_CODE}', "
            f"N'{_BP_EXPERT_CODE}', N'{_SS_CODE}')"
        ))
        db.execute(text(
            "DELETE FROM dbo.expert "
            f"WHERE code IN (N'{_ASSISTANT_EXPERT_CODE}', N'{_CODEBUDDY_EXPERT_CODE}', "
            f"N'{_BP_EXPERT_CODE}', N'{_SS_CODE}')"
        ))
        db.commit()
    finally:
        db.close()
    for pattern in ("suite-dialect-*", "cb-pm", "cb-dev", _SS_CODE):
        for d in _skill_package.skills_root().glob(pattern):
            _shutil.rmtree(d, ignore_errors=True)
        for d in (_skill_package.skills_root() / ".staging").glob(pattern):
            _shutil.rmtree(d, ignore_errors=True)


class TestExpertSuiteDialects:
    """assistant / CodeBuddy 导出包安装（2026-09-17 多方言兼容批次）。"""

    def _install(self, client, headers, data: bytes, filename="dialect.zip"):
        return client.post(
            f"{EXPERTS_URL}/suite/install",
            files={"file": (filename, data, "application/zip")},
            headers=headers,
        )

    def test_assistant_dialect_install(self, client: TestClient, admin_headers: dict):
        resp = self._install(client, admin_headers, _assistant_zip())
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["op"] == "create"
        assert data["expert"]["code"] == _ASSISTANT_EXPERT_CODE
        assert data["expert"]["name"] == "谈判测试专员"
        assert {s["code"] for s in data["skills_installed"]} == {
            _ASSISTANT_SKILL_A,
            _ASSISTANT_SKILL_B,
        }

        row = rows(
            "SELECT system_prompt, persona_json FROM dbo.expert WHERE code = :c",
            c=_ASSISTANT_EXPERT_CODE,
        )[0]
        assert "assistant 方言专家正文" in row["system_prompt"]
        assert "---" not in row["system_prompt"]
        persona = json.loads(row["persona_json"])
        assert persona["suite_version"] == "1.0.0"

        # task-recorder 文档软规则降级留痕；coach 多行标量 description 整形成功
        scan_rows = rows(
            "SELECT code, scan_report_json FROM dbo.skill WHERE code IN "
            f"(N'{_ASSISTANT_SKILL_A}', N'{_ASSISTANT_SKILL_B}')"
        )
        by_code = {r["code"]: json.loads(r["scan_report_json"]) for r in scan_rows}
        coach_fm = by_code[_ASSISTANT_SKILL_A]["frontmatter"]
        assert coach_fm["description"].startswith("商务谈判教练多行标量描述")
        soft_b = {
            h["rule"] for h in by_code[_ASSISTANT_SKILL_B].get("suite_soft_hits", [])
        }
        assert {"no-drive-abs-path", "no-shell-invoke"} <= soft_b

        skill_rows = rows(
            "SELECT review_status, status FROM dbo.skill WHERE code IN "
            f"(N'{_ASSISTANT_SKILL_A}', N'{_ASSISTANT_SKILL_B}')"
        )
        assert all(
            r["review_status"] == "approved" and r["status"] == "enabled"
            for r in skill_rows
        )

    def test_assistant_dialect_with_scripts_outbound_rejected(
        self, client: TestClient, admin_headers: dict
    ):
        """脚本文件内网络外联库调用 = 套件通道仅存硬禁则之一（2026-09-17 项目管理
        批次收敛后 shell 词面/盘符/script 标签等在套件通道恒降级，网络外联不松动）。"""
        from app.services.expert_suite import looks_like_expert_suite

        data = _assistant_zip(with_scripts=True)
        assert looks_like_expert_suite(data) is True
        resp = self._install(client, admin_headers, data)
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        assert "no-outbound-call" in resp.json()["message"]

    def test_codebuddy_dialect_install(self, client: TestClient, admin_headers: dict):
        resp = self._install(client, admin_headers, _codebuddy_zip())
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["expert"]["code"] == _CODEBUDDY_EXPERT_CODE
        assert data["expert"]["name"] == "代码 buddy 团队"
        # lead 不入联动技能，成员转 skills/{id}/SKILL.md
        assert {s["code"] for s in data["skills_installed"]} == {
            _CODEBUDDY_SKILL_A,
            _CODEBUDDY_SKILL_B,
        }

        row = rows(
            "SELECT system_prompt, persona_json FROM dbo.expert WHERE code = :c",
            c=_CODEBUDDY_EXPERT_CODE,
        )[0]
        assert "CodeBuddy 方言专家正文" in row["system_prompt"]
        persona = json.loads(row["persona_json"])
        assert persona["tags"] == ["SOP", "方言测试"]
        assert persona["suite_version"] == "2.0.0"

    def test_bp_blueprint_form_installs(self, client: TestClient, admin_headers: dict):
        """业务蓝图导出形态（2026-09-17 批次）：空值键 frontmatter + subprocess
        内聚编排 + 文档示例 requests.get 三类形态均不拒装，软命中留痕。"""
        resp = self._install(client, admin_headers, _bp_blueprint_zip())
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["expert"]["code"] == _BP_EXPERT_CODE
        assert {s["code"] for s in data["skills_installed"]} == {_BP_SKILL}

        report = json.loads(
            scalar(
                "SELECT scan_report_json FROM dbo.skill WHERE code = :c "
                "AND id = (SELECT MAX(id) FROM dbo.skill WHERE code = :c)",
                c=_BP_SKILL,
            )
        )
        # 空值键 metadata: 被扁平器丢弃，frontmatter 解析通过且不含该键
        assert "metadata" not in report["frontmatter"]
        assert report["frontmatter"]["name"] == _BP_SKILL
        soft = {h["rule"] for h in report.get("suite_soft_hits", [])}
        assert {"no-subprocess", "no-outbound-call"} <= soft
        row = rows(
            "SELECT review_status, status FROM dbo.skill WHERE code = :c "
            "AND id = (SELECT MAX(id) FROM dbo.skill WHERE code = :c)",
            c=_BP_SKILL,
        )[0]
        assert row["review_status"] == "approved" and row["status"] == "enabled"

    def test_single_skill_dialect_install(self, client: TestClient, admin_headers: dict):
        """纯技能散包（2026-09-17 第六批第四方言，service-opportunity-scout /
        ai-solution-writer 两附件实证）：仅 SKILL.md 无方言标记——一步装成
        「专家+同名技能」，frontmatter 三类子集外形态（多行标量/带引号 version/
        块列表 tags）宽容整形，prose requests.get 降软。"""
        resp = self._install(client, admin_headers, _single_skill_zip())
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["op"] == "create"
        # 专家与技能同 code 双实体
        assert data["expert"]["code"] == _SS_CODE
        assert {s["code"] for s in data["skills_installed"]} == {_SS_CODE}

        row = rows(
            "SELECT system_prompt, persona_json FROM dbo.expert WHERE code = :c",
            c=_SS_CODE,
        )[0]
        assert "单技能方言专家正文" in row["system_prompt"]
        assert "---" not in row["system_prompt"]
        persona = json.loads(row["persona_json"])
        assert persona["suite_version"] == "1.0.0"

        report = json.loads(
            scalar(
                "SELECT scan_report_json FROM dbo.skill WHERE code = :c "
                "AND id = (SELECT MAX(id) FROM dbo.skill WHERE code = :c)",
                c=_SS_CODE,
            )
        )
        fm = report["frontmatter"]
        # 多行标量折叠单行、带引号 version 剥引号、tags 块列表保形
        assert fm["description"].startswith("单技能方言测试专家多行标量描述")
        assert fm["version"] == "1.0.0"
        assert fm["tags"] == ["方言测试", "散包"]
        soft = {h["rule"] for h in report.get("suite_soft_hits", [])}
        assert "no-outbound-call" in soft
        skill_row = rows(
            "SELECT review_status, status FROM dbo.skill WHERE code = :c "
            "AND id = (SELECT MAX(id) FROM dbo.skill WHERE code = :c)",
            c=_SS_CODE,
        )[0]
        assert skill_row["review_status"] == "approved" and skill_row["status"] == "enabled"

    def test_single_skill_dialect_root_level_install(
        self, client: TestClient, admin_headers: dict
    ):
        """同方言包根形态（SKILL.md 直接置于 zip 根，无顶层目录）同样可装。"""
        resp = self._install(client, admin_headers, _single_skill_zip(top_dir=False))
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["op"] == "update"
        assert data["expert"]["code"] == _SS_CODE
        assert {s["code"] for s in data["skills_installed"]} == {_SS_CODE}
