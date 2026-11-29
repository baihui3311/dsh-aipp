"""智能体管理测试（迭代 6 / T02，契约 §7.2 + 共享约定 46）。

覆盖：
- CRUD 闭环：创建（draft/version=1/v1 快照）→ PUT 改提示词 → version+1 + v2 快照
  definition_json 与库内当前定义逐字段一致（不含 status）
- code 重复 40901 / code 非法 40001 / PUT 改 code 40001 / guardrails 非法 40001
- 标记段自动注入（004 同文模板；已含标记段幂等不重复追加）
- publish/offline 状态流转不产新快照；general-agent offline 40303（内置保护）
- 无变更 PUT 不升版本不产快照；版本历史倒序；entry_count 联动
- 技能预绑定 skill_ids（agent_skill_binding）；网页绑定 webapp_ids（012，同口径）
- demo / r_testnoperm 直调 6 接口全 40301（A2① 后端半）
- 审计 agent.create/update/publish/offline 六要素落库

数据纪律：测试智能体 code 统一 test-* 前缀，模块结束自动清理（agent/agent_version/
agent_skill_binding/agent_webapp_binding/app_entry/audit agent.*），绑定用例直插的
webapp 行按标题标记清理，不污染种子铁律（check_seed 可随时复核）；
general-agent 不做内容编辑用例（避免种子 version 漂移）。
"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.database import SessionLocal
from app.models.webapp import WebApp
from app.services import agent_service

AGENTS_URL = "/api/v1/agents"

# 004 种子标记段关键句（同文断言锚点，R6-02）
_DS_TOOLS_ANCHOR = "【数据查询能力】你可以调用数据查询工具回答数据类问题"
_NO_DS_PERM_ANCHOR = "【数据查询权限说明】当前账号未开通数据查询权限"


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


@pytest.fixture(scope="module", autouse=True)
def cleanup_module_data():
    """模块结束清理本模块测试资产（test-* 智能体四件套 + agent.*/app.* 审计行）。"""
    yield
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM dbo.app_entry WHERE agent_code LIKE N'test-%'"))
        db.execute(
            text(
                "DELETE b FROM dbo.agent_skill_binding b "
                "JOIN dbo.agent a ON a.id = b.agent_id WHERE a.code LIKE N'test-%'"
            )
        )
        db.execute(
            text(
                "DELETE b FROM dbo.agent_webapp_binding b "
                "JOIN dbo.agent a ON a.id = b.agent_id WHERE a.code LIKE N'test-%'"
            )
        )
        db.execute(text("DELETE FROM dbo.webapp WHERE title LIKE N'绑定测试网页%'"))
        db.execute(
            text(
                "DELETE av FROM dbo.agent_version av "
                "JOIN dbo.agent a ON a.id = av.agent_id WHERE a.code LIKE N'test-%'"
            )
        )
        db.execute(text("DELETE FROM dbo.agent WHERE code LIKE N'test-%'"))
        # agent.*/app.* 审计行为迭代 6 新 action，本期仅测试与人工演练产生
        db.execute(
            text("DELETE FROM dbo.audit_log WHERE action LIKE N'agent.%' OR action LIKE N'app.%'")
        )
        db.commit()
    finally:
        db.close()


def _create_agent(
    client: TestClient, headers: dict, code: str, name: str = "测试智能体",
    system_prompt: str = "你是测试助手。", **overrides,
) -> int:
    payload = {"code": code, "name": name, "system_prompt": system_prompt}
    payload.update(overrides)
    resp = client.post(AGENTS_URL, json=payload, headers=headers)
    assert resp.status_code == 200, resp.text
    return int(resp.json()["data"]["id"])


# ---------------------------------------------------------------------------
# 1. 创建 + 标记段注入 + v1 快照
# ---------------------------------------------------------------------------

class TestAgentCreate:
    def test_create_draft_with_v1_snapshot(self, client: TestClient, admin_headers: dict):
        agent_id = _create_agent(
            client, admin_headers, "test-ag-create", welcome_prompt="你好，我是测试助手"
        )
        data = client.get(
            f"{AGENTS_URL}?keyword=test-ag-create", headers=admin_headers
        ).json()["data"]
        item = next(i for i in data["items"] if i["id"] == agent_id)
        assert item["code"] == "test-ag-create"
        assert item["status"] == "draft"
        assert item["version"] == 1
        assert item["entry_count"] == 0

        # 库核验：v1 快照存在，definition_json=内容字段全量（不含 status，共享约定 46）
        snap = rows(
            "SELECT version, definition_json, change_note, created_by FROM dbo.agent_version "
            "WHERE agent_id = :aid", aid=agent_id,
        )
        assert len(snap) == 1
        assert snap[0]["version"] == 1
        assert snap[0]["created_by"] == 1
        definition = json.loads(snap[0]["definition_json"])
        assert "status" not in definition
        assert definition["code"] == "test-ag-create"
        assert definition["name"] == "测试智能体"
        assert definition["welcome_prompt"] == "你好，我是测试助手"
        assert definition["version"] == 1
        # 与库内 agent 行逐字段一致
        agent_row = rows(
            "SELECT code, name, category_code, model, system_prompt, welcome_prompt, "
            "guardrails_json, datasource_id, version FROM dbo.agent WHERE id = :aid",
            aid=agent_id,
        )[0]
        assert definition["system_prompt"] == agent_row["system_prompt"]
        assert definition["guardrails"] is None and agent_row["guardrails_json"] is None

    def test_marker_segments_auto_injected(self, client: TestClient, admin_headers: dict):
        """无标记段的 system_prompt 自动注入 DS_TOOLS/NO_DS_PERM 模板段（004 同文，R6-02）。"""
        agent_id = _create_agent(client, admin_headers, "test-ag-inject")
        prompt = scalar("SELECT system_prompt FROM dbo.agent WHERE id = :aid", aid=agent_id)
        assert "<!--DS_TOOLS:BEGIN-->" in prompt and "<!--DS_TOOLS:END-->" in prompt
        assert "<!--NO_DS_PERM:BEGIN-->" in prompt and "<!--NO_DS_PERM:END-->" in prompt
        assert _DS_TOOLS_ANCHOR in prompt and _NO_DS_PERM_ANCHOR in prompt
        # 与 agent_service 模板常量同文（004 种子同文模板的服务端形态）
        assert agent_service.DS_TOOLS_SEGMENT in prompt
        assert agent_service.NO_DS_PERM_SEGMENT in prompt
        # 每段恰出现一次（不重复追加）
        assert prompt.count("<!--DS_TOOLS:BEGIN-->") == 1

    def test_marker_segments_idempotent_when_present(self, client: TestClient, admin_headers: dict):
        """入参已含标记段 → 原样透传，不再追加（幂等守卫）。"""
        custom = f"自定义提示词\n\n{agent_service.DS_TOOLS_SEGMENT}\n{agent_service.NO_DS_PERM_SEGMENT}"
        agent_id = _create_agent(client, admin_headers, "test-ag-nomarker", system_prompt=custom)
        prompt = scalar("SELECT system_prompt FROM dbo.agent WHERE id = :aid", aid=agent_id)
        assert prompt == custom
        assert prompt.count("<!--DS_TOOLS:BEGIN-->") == 1

    def test_duplicate_code_40901(self, client: TestClient, admin_headers: dict):
        _create_agent(client, admin_headers, "test-ag-dup")
        resp = client.post(
            AGENTS_URL,
            json={"code": "test-ag-dup", "name": "重复", "system_prompt": "x"},
            headers=admin_headers,
        )
        assert resp.status_code == 409
        assert resp.json()["code"] == 40901

    def test_invalid_code_40001(self, client: TestClient, admin_headers: dict):
        resp = client.post(
            AGENTS_URL,
            json={"code": "Test.Bad_Code", "name": "非法", "system_prompt": "x"},
            headers=admin_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_invalid_guardrails_40001(self, client: TestClient, admin_headers: dict):
        resp = client.post(
            AGENTS_URL,
            json={
                "code": "test-ag-badguard", "name": "非法护栏",
                "system_prompt": "x", "guardrails_json": "{not-json",
            },
            headers=admin_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        assert scalar(
            "SELECT COUNT(*) FROM dbo.agent WHERE code = N'test-ag-badguard'"
        ) == 0


# ---------------------------------------------------------------------------
# 2. 更新 + 版本快照逐版核验（共享约定 46）
# ---------------------------------------------------------------------------

class TestAgentUpdate:
    def test_put_bumps_version_and_snapshots(self, client: TestClient, admin_headers: dict):
        agent_id = _create_agent(client, admin_headers, "test-ag-ver")
        # PUT 改提示词（不带标记段 → 注入后入库）+ name
        resp = client.put(
            f"{AGENTS_URL}/{agent_id}",
            json={
                "name": "测试智能体V2",
                "system_prompt": "你是升级后的测试助手。",
                "change_note": "调整提示词",
            },
            headers=admin_headers,
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["version"] == 2

        # v2 快照与库内当前定义逐字段一致（definition_json 全量，不含 status）
        snap = rows(
            "SELECT version, definition_json, change_note FROM dbo.agent_version "
            "WHERE agent_id = :aid ORDER BY version", aid=agent_id,
        )
        assert [s["version"] for s in snap] == [1, 2]
        assert snap[1]["change_note"] == "调整提示词"
        definition = json.loads(snap[1]["definition_json"])
        agent_row = rows(
            "SELECT code, name, category_code, model, system_prompt, welcome_prompt, "
            "guardrails_json, datasource_id, version FROM dbo.agent WHERE id = :aid",
            aid=agent_id,
        )[0]
        assert "status" not in definition
        assert definition["version"] == 2
        assert definition["name"] == "测试智能体V2" == agent_row["name"]
        assert definition["system_prompt"] == agent_row["system_prompt"]
        # 注入生效：v2 快照内 system_prompt 含标记段
        assert "<!--DS_TOOLS:BEGIN-->" in definition["system_prompt"]

        # 版本历史接口：倒序
        versions = client.get(
            f"{AGENTS_URL}/{agent_id}/versions", headers=admin_headers
        ).json()["data"]["items"]
        assert [v["version"] for v in versions] == [2, 1]
        assert versions[0]["change_note"] == "调整提示词"
        assert json.loads(versions[0]["definition_json"])["version"] == 2

    def test_put_without_changes_keeps_version(self, client: TestClient, admin_headers: dict):
        """同值重提（无实际变更）→ 不升版本不产新快照。"""
        agent_id = _create_agent(client, admin_headers, "test-ag-noop", name="原样")
        resp = client.put(
            f"{AGENTS_URL}/{agent_id}", json={"name": "原样"}, headers=admin_headers
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["version"] == 1
        assert scalar(
            "SELECT COUNT(*) FROM dbo.agent_version WHERE agent_id = :aid", aid=agent_id
        ) == 1

    def test_put_code_change_40001(self, client: TestClient, admin_headers: dict):
        agent_id = _create_agent(client, admin_headers, "test-ag-codelock")
        resp = client.put(
            f"{AGENTS_URL}/{agent_id}", json={"code": "test-ag-other"}, headers=admin_headers
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        # code 同值重提 → 容忍（幂等全量表单）
        resp = client.put(
            f"{AGENTS_URL}/{agent_id}", json={"code": "test-ag-codelock"}, headers=admin_headers
        )
        assert resp.status_code == 200, resp.text

    def test_put_not_found_40401(self, client: TestClient, admin_headers: dict):
        resp = client.put(f"{AGENTS_URL}/999999", json={"name": "x"}, headers=admin_headers)
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401


# ---------------------------------------------------------------------------
# 3. 状态流转（不产快照）+ 内置保护
# ---------------------------------------------------------------------------

class TestAgentStatusFlow:
    def test_publish_offline_no_new_snapshot(self, client: TestClient, admin_headers: dict):
        agent_id = _create_agent(client, admin_headers, "test-ag-flow")
        resp = client.post(f"{AGENTS_URL}/{agent_id}/publish", headers=admin_headers)
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["status"] == "published"
        # publish 幂等
        resp = client.post(f"{AGENTS_URL}/{agent_id}/publish", headers=admin_headers)
        assert resp.status_code == 200, resp.text
        resp = client.post(f"{AGENTS_URL}/{agent_id}/offline", headers=admin_headers)
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["status"] == "offline"
        # 状态流转不产新快照（共享约定 46）：仍只有 v1，version 不变
        assert scalar(
            "SELECT COUNT(*) FROM dbo.agent_version WHERE agent_id = :aid", aid=agent_id
        ) == 1
        assert scalar("SELECT version FROM dbo.agent WHERE id = :aid", aid=agent_id) == 1

    def test_general_agent_offline_40303(self, client: TestClient, admin_headers: dict):
        general_id = scalar("SELECT id FROM dbo.agent WHERE code = N'general-agent'")
        resp = client.post(f"{AGENTS_URL}/{general_id}/offline", headers=admin_headers)
        assert resp.status_code == 403
        assert resp.json()["code"] == 40303
        # 内置条目状态未被改动
        assert scalar("SELECT status FROM dbo.agent WHERE id = :aid", aid=general_id) == "published"


# ---------------------------------------------------------------------------
# 4. 列表过滤 + entry_count 联动
# ---------------------------------------------------------------------------

class TestAgentList:
    def test_keyword_status_filter_and_entry_count(self, client: TestClient, admin_headers: dict):
        agent_id = _create_agent(client, admin_headers, "test-ag-list")
        # 发一个应用条目（经 apps 接口，entry_count 联动断言）
        category_id = scalar("SELECT id FROM dbo.app_category WHERE code = N'cangchu'")
        resp = client.post(
            "/api/v1/apps",
            json={"agent_code": "test-ag-list", "category_id": category_id},
            headers=admin_headers,
        )
        assert resp.status_code == 200, resp.text

        data = client.get(
            f"{AGENTS_URL}?keyword=test-ag-list&status=draft", headers=admin_headers
        ).json()["data"]
        assert data["total"] == 1
        assert data["items"][0]["id"] == agent_id
        assert data["items"][0]["entry_count"] == 1
        # status 过滤不命中
        data = client.get(
            f"{AGENTS_URL}?keyword=test-ag-list&status=published", headers=admin_headers
        ).json()["data"]
        assert data["total"] == 0

    def test_versions_not_found_40401(self, client: TestClient, admin_headers: dict):
        resp = client.get(f"{AGENTS_URL}/999999/versions", headers=admin_headers)
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401


class TestAgentOptions:
    """对话智能体选择器（GET /agents/options；闸 agent:chat，仅 published）。"""

    def test_options_published_only_lifecycle(self, client: TestClient, admin_headers: dict):
        agent_id = _create_agent(client, admin_headers, "test-ag-options")

        def codes() -> set:
            data = client.get(f"{AGENTS_URL}/options", headers=admin_headers).json()["data"]
            assert all(set(item) == {"id", "code", "name"} for item in data)
            return {item["code"] for item in data}

        # 种子通用智能体在候选；draft 不在
        assert "general-agent" in codes()
        assert "test-ag-options" not in codes()
        # publish 后入候选；offline 后移除
        client.post(f"{AGENTS_URL}/{agent_id}/publish", headers=admin_headers)
        assert "test-ag-options" in codes()
        client.post(f"{AGENTS_URL}/{agent_id}/offline", headers=admin_headers)
        assert "test-ag-options" not in codes()

    def test_options_gate_is_chat_not_manage(self, client: TestClient, noperm_headers: dict):
        """持 agent:chat 无 agent:manage 的用户可取候选（选择器非管理点）。"""
        resp = client.get(f"{AGENTS_URL}/options", headers=noperm_headers)
        assert resp.status_code == 200
        assert any(item["code"] == "general-agent" for item in resp.json()["data"])

    def test_options_nochat_forbidden_40301(self, client: TestClient, nochat_headers: dict):
        resp = client.get(f"{AGENTS_URL}/options", headers=nochat_headers)
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301

    def test_options_unauthenticated_40102(self, client: TestClient):
        resp = client.get(f"{AGENTS_URL}/options")
        assert resp.status_code == 401
        assert resp.json()["code"] == 40102


# ---------------------------------------------------------------------------
# 5. 权限边界（A2① 后端半：直调全 40301）
# ---------------------------------------------------------------------------

class TestAgentPermission:
    @pytest.mark.parametrize(
        "method,path",
        [
            ("GET", "/api/v1/agents"),
            ("POST", "/api/v1/agents"),
            ("PUT", "/api/v1/agents/1"),
            ("POST", "/api/v1/agents/1/publish"),
            ("POST", "/api/v1/agents/1/offline"),
            ("GET", "/api/v1/agents/1/versions"),
        ],
    )
    def test_demo_forbidden_40301(self, client: TestClient, demo_headers: dict, method: str, path: str):
        resp = client.request(method, path, json={}, headers=demo_headers)
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301

    def test_noperm_forbidden_40301(self, client: TestClient, noperm_headers: dict):
        resp = client.get(AGENTS_URL, headers=noperm_headers)
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301

    def test_unauthenticated_40102(self, client: TestClient):
        resp = client.get(AGENTS_URL)
        assert resp.status_code == 401
        assert resp.json()["code"] == 40102


# ---------------------------------------------------------------------------
# 6. 审计六要素
# ---------------------------------------------------------------------------

class TestAgentAudit:
    def test_audit_actions_recorded(self, client: TestClient, admin_headers: dict):
        agent_id = _create_agent(client, admin_headers, "test-ag-audit")
        client.put(f"{AGENTS_URL}/{agent_id}", json={"name": "审计改名"}, headers=admin_headers)
        client.post(f"{AGENTS_URL}/{agent_id}/publish", headers=admin_headers)
        client.post(f"{AGENTS_URL}/{agent_id}/offline", headers=admin_headers)

        audit_rows = rows(
            "SELECT action, target, user_id, ip, detail_json FROM dbo.audit_log "
            "WHERE target = :target ORDER BY id", target=f"agent:{agent_id}",
        )
        assert [r["action"] for r in audit_rows] == [
            "agent.create", "agent.update", "agent.publish", "agent.offline",
        ]
        for row in audit_rows:
            assert row["user_id"] == 1
            assert row["ip"]
        # update 明细仅含实际变更字段（before/after 结构）
        update_detail = json.loads(audit_rows[1]["detail_json"])
        assert update_detail["changes"]["name"]["before"] == "测试智能体"
        assert update_detail["changes"]["name"]["after"] == "审计改名"


# ---------------------------------------------------------------------------
# 7. 技能预绑定（agent_skill_binding 管理面；运行期消费见 test_skill_runtime）
# ---------------------------------------------------------------------------

def _pick_skill_ids(count: int = 1) -> list:
    """取库内已启用且审核通过的技能 id（dev 库含 iter10-demo-skill / procurement-dashboard）。"""
    ids = [
        int(r["id"])
        for r in rows(
            "SELECT id FROM dbo.skill WHERE status = N'enabled' "
            "AND review_status = N'approved' ORDER BY id"
        )
    ]
    if len(ids) < count:
        pytest.skip("库内无足够 enabled+approved 技能，绑定用例跳过")
    return ids[:count]


class TestAgentSkillBindings:
    def test_create_with_skill_ids_binds(self, client: TestClient, admin_headers: dict):
        skill_id = _pick_skill_ids()[0]
        agent_id = _create_agent(
            client, admin_headers, "test-ag-skill", skill_ids=[skill_id]
        )
        data = client.get(
            f"{AGENTS_URL}?keyword=test-ag-skill", headers=admin_headers
        ).json()["data"]
        item = next(i for i in data["items"] if i["id"] == agent_id)
        assert [s["id"] for s in item["skills"]] == [skill_id]
        # 库核验：绑定行落库 + 审计 detail.skill_ids 留痕
        assert scalar(
            "SELECT COUNT(*) FROM dbo.agent_skill_binding "
            "WHERE agent_id = :aid AND skill_id = :sid",
            aid=agent_id, sid=skill_id,
        ) == 1
        audit = rows(
            "SELECT detail_json FROM dbo.audit_log WHERE action = N'agent.create' "
            "AND target = :tgt", tgt=f"agent:{agent_id}",
        )
        assert json.loads(audit[0]["detail_json"])["skill_ids"] == [skill_id]

    def test_create_invalid_skill_id_40001(self, client: TestClient, admin_headers: dict):
        resp = client.post(
            AGENTS_URL,
            json={
                "code": "test-ag-skillbad", "name": "坏技能",
                "system_prompt": "x", "skill_ids": [99999999],
            },
            headers=admin_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        assert scalar(
            "SELECT COUNT(*) FROM dbo.agent WHERE code = N'test-ag-skillbad'"
        ) == 0

    def test_create_with_auth_flags(self, client: TestClient, admin_headers: dict):
        """2.1.68：能力授权创建态可配——开关随 create 落库（None=模型默认）。"""
        agent_id = _create_agent(
            client, admin_headers, "test-ag-auth",
            report_enabled=False, kb_write_enabled=True, memory_enabled=True,
            skill_install_enabled=True,
        )
        row = rows(
            "SELECT report_enabled, kb_write_enabled, memory_enabled, skill_install_enabled "
            "FROM dbo.agent WHERE id = :aid", aid=agent_id,
        )
        assert row[0]["report_enabled"] is False   # 显式关（默认开）
        assert row[0]["kb_write_enabled"] is True
        assert row[0]["memory_enabled"] is True
        assert row[0]["skill_install_enabled"] is True

    def test_create_defaults_omit_auth(self, client: TestClient, admin_headers: dict):
        """不带授权字段 → 模型默认（report 开、其余关）。"""
        agent_id = _create_agent(client, admin_headers, "test-ag-auth-def")
        row = rows(
            "SELECT report_enabled, kb_write_enabled, user_pref_enabled, memory_enabled "
            "FROM dbo.agent WHERE id = :aid", aid=agent_id,
        )
        assert row[0]["report_enabled"] is True
        assert row[0]["kb_write_enabled"] is False
        assert row[0]["user_pref_enabled"] is False

    def test_create_duplicate_ids_dedup(self, client: TestClient, admin_headers: dict):
        skill_id = _pick_skill_ids()[0]
        agent_id = _create_agent(
            client, admin_headers, "test-ag-skilldup", skill_ids=[skill_id, skill_id]
        )
        assert scalar(
            "SELECT COUNT(*) FROM dbo.agent_skill_binding "
            "WHERE agent_id = :aid AND skill_id = :sid",
            aid=agent_id, sid=skill_id,
        ) == 1

    def test_put_replace_keeps_version_and_audits(self, client: TestClient, admin_headers: dict):
        """全量替换绑定：不升版本不产快照（运行期配置，同 channel_code 口径）。"""
        ids = _pick_skill_ids(2)  # 需两个技能做真替换（不足即 skip）
        agent_id = _create_agent(
            client, admin_headers, "test-ag-skillput", skill_ids=ids
        )
        new_ids = list(reversed(ids))
        resp = client.put(
            f"{AGENTS_URL}/{agent_id}", json={"skill_ids": new_ids}, headers=admin_headers
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["version"] == 1  # 不升版本
        assert sorted(s["id"] for s in data["skills"]) == sorted(new_ids)
        assert scalar(
            "SELECT COUNT(*) FROM dbo.agent_version WHERE agent_id = :aid", aid=agent_id
        ) == 1  # 不产快照
        audit = rows(
            "SELECT detail_json FROM dbo.audit_log WHERE action = N'agent.update' "
            "AND target = :tgt", tgt=f"agent:{agent_id}",
        )
        changes = json.loads(audit[0]["detail_json"])["changes"]
        assert changes["skill_ids"]["before"] == sorted(ids)  # before=库内升序
        assert changes["skill_ids"]["after"] == new_ids  # after=提交序（去重保序）

    def test_put_omit_keeps_bindings(self, client: TestClient, admin_headers: dict):
        skill_id = _pick_skill_ids()[0]
        agent_id = _create_agent(
            client, admin_headers, "test-ag-skillkeep", skill_ids=[skill_id]
        )
        resp = client.put(
            f"{AGENTS_URL}/{agent_id}", json={"name": "改名不动绑定"}, headers=admin_headers
        )
        assert resp.status_code == 200, resp.text
        assert [s["id"] for s in resp.json()["data"]["skills"]] == [skill_id]

    def test_put_empty_clears_bindings(self, client: TestClient, admin_headers: dict):
        skill_id = _pick_skill_ids()[0]
        agent_id = _create_agent(
            client, admin_headers, "test-ag-skillclear", skill_ids=[skill_id]
        )
        resp = client.put(
            f"{AGENTS_URL}/{agent_id}", json={"skill_ids": []}, headers=admin_headers
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["skills"] == []
        assert scalar(
            "SELECT COUNT(*) FROM dbo.agent_skill_binding WHERE agent_id = :aid",
            aid=agent_id,
        ) == 0

    def test_snapshot_excludes_skills(self, client: TestClient, admin_headers: dict):
        """definition_json 快照不含技能绑定（运行期能力配置，同 channel_code）。"""
        skill_id = _pick_skill_ids()[0]
        agent_id = _create_agent(
            client, admin_headers, "test-ag-skillsnap", skill_ids=[skill_id]
        )
        definition = json.loads(
            scalar(
                "SELECT definition_json FROM dbo.agent_version "
                "WHERE agent_id = :aid AND version = 1",
                aid=agent_id,
            )
        )
        assert "skills" not in definition
        assert "skill_ids" not in definition


# ---------------------------------------------------------------------------
# 8. 网页小程序预绑定（agent_webapp_binding，012 DDL；对称技能绑定口径）
# ---------------------------------------------------------------------------

def _make_webapp(title: str) -> int:
    """直插 webapp 行造数（标题统一「绑定测试网页」前缀，模块清理按前缀删）。"""
    db = SessionLocal()
    try:
        row = WebApp(title=title, html="<html><body>绑定测试</body></html>")
        db.add(row)
        db.commit()
        return int(row.id)
    finally:
        db.close()


class TestAgentWebappBindings:
    def test_create_with_webapp_ids_binds(self, client: TestClient, admin_headers: dict):
        webapp_id = _make_webapp("绑定测试网页创建")
        agent_id = _create_agent(
            client, admin_headers, "test-ag-web", webapp_ids=[webapp_id]
        )
        data = client.get(
            f"{AGENTS_URL}?keyword=test-ag-web", headers=admin_headers
        ).json()["data"]
        item = next(i for i in data["items"] if i["id"] == agent_id)
        assert [w["id"] for w in item["webapps"]] == [webapp_id]
        assert item["webapps"][0]["title"] == "绑定测试网页创建"
        # 库核验：绑定行落库 + 审计 detail.webapp_ids 留痕 + 快照不含绑定
        assert scalar(
            "SELECT COUNT(*) FROM dbo.agent_webapp_binding "
            "WHERE agent_id = :aid AND webapp_id = :wid",
            aid=agent_id, wid=webapp_id,
        ) == 1
        audit = rows(
            "SELECT detail_json FROM dbo.audit_log WHERE action = N'agent.create' "
            "AND target = :tgt", tgt=f"agent:{agent_id}",
        )
        assert json.loads(audit[0]["detail_json"])["webapp_ids"] == [webapp_id]
        definition = json.loads(
            scalar(
                "SELECT definition_json FROM dbo.agent_version "
                "WHERE agent_id = :aid AND version = 1",
                aid=agent_id,
            )
        )
        assert "webapp_ids" not in definition
        assert "webapps" not in definition

    def test_create_invalid_webapp_id_40001(self, client: TestClient, admin_headers: dict):
        resp = client.post(
            AGENTS_URL,
            json={
                "code": "test-ag-webbad", "name": "坏网页",
                "system_prompt": "x", "webapp_ids": [99999999],
            },
            headers=admin_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        assert scalar(
            "SELECT COUNT(*) FROM dbo.agent WHERE code = N'test-ag-webbad'"
        ) == 0

    def test_put_replace_keeps_version_and_audits(self, client: TestClient, admin_headers: dict):
        """全量替换网页绑定：不升版本不产快照（运行期展示配置，同 skill_ids 口径）。"""
        wid1 = _make_webapp("绑定测试网页A")
        wid2 = _make_webapp("绑定测试网页B")
        agent_id = _create_agent(
            client, admin_headers, "test-ag-webput", webapp_ids=[wid1, wid2]
        )
        resp = client.put(
            f"{AGENTS_URL}/{agent_id}", json={"webapp_ids": [wid2, wid1]},
            headers=admin_headers,
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["version"] == 1  # 不升版本
        assert [w["id"] for w in data["webapps"]] == [wid1, wid2]  # 回显按 id 升序
        assert scalar(
            "SELECT COUNT(*) FROM dbo.agent_version WHERE agent_id = :aid", aid=agent_id
        ) == 1  # 不产快照
        audit = rows(
            "SELECT detail_json FROM dbo.audit_log WHERE action = N'agent.update' "
            "AND target = :tgt", tgt=f"agent:{agent_id}",
        )
        changes = json.loads(audit[0]["detail_json"])["changes"]
        assert changes["webapp_ids"]["before"] == [wid1, wid2]  # before=库内升序
        assert changes["webapp_ids"]["after"] == [wid2, wid1]  # after=提交序

    def test_put_omit_keeps_bindings(self, client: TestClient, admin_headers: dict):
        webapp_id = _make_webapp("绑定测试网页保留")
        agent_id = _create_agent(
            client, admin_headers, "test-ag-webkeep", webapp_ids=[webapp_id]
        )
        resp = client.put(
            f"{AGENTS_URL}/{agent_id}", json={"name": "改名不动网页绑定"},
            headers=admin_headers,
        )
        assert resp.status_code == 200, resp.text
        assert [w["id"] for w in resp.json()["data"]["webapps"]] == [webapp_id]

    def test_put_empty_clears_bindings(self, client: TestClient, admin_headers: dict):
        webapp_id = _make_webapp("绑定测试网页清空")
        agent_id = _create_agent(
            client, admin_headers, "test-ag-webclear", webapp_ids=[webapp_id]
        )
        resp = client.put(
            f"{AGENTS_URL}/{agent_id}", json={"webapp_ids": []}, headers=admin_headers
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["webapps"] == []
        assert scalar(
            "SELECT COUNT(*) FROM dbo.agent_webapp_binding WHERE agent_id = :aid",
            aid=agent_id,
        ) == 0
