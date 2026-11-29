"""智能体定义包（manifest v1）导出/导入测试（ADK 对照 #129：声明式装配）。

覆盖：
- 导出：manifest 形态（kind/version/exported_at/agent 内容字段/guardrails 对象/
  skill_codes 为 code 列表）+ Content-Disposition 附件下载 + agent.export 审计
- 导入新建：draft + version=1 + v1 快照 + 标记段注入 + skill_codes→id 绑定 +
  审计 agent.import/agent.create
- 导入更新：内容变更升版本产快照；仅绑定变更不升版本（运行期配置口径顺延）；
  零变更往返（导出→原样导入）version/快照数不变、agent.update changes 无内容键
  （零变更保存语义验收锚点，#129 承重断言）
- 失败路径：未知技能 code 40001 且零孤儿行；kind/manifest_version/未知键/code
  非法 → 40001；40401；demo 直调 40301；未认证 40102

数据纪律：测试智能体 code 统一 test-mf-* 前缀，模块结束清理（agent 四件套 +
本模块起始时刻之后的 agent.* 审计行），不污染种子铁律。
"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.database import SessionLocal

AGENTS_URL = "/api/v1/agents"
_CODE_LIKE = "test-mf-%"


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


def _pick_skill_codes(count: int = 1) -> list:
    """取库内 enabled+approved 且全表 code 唯一的技能 code。

    2026-09-17 修正：套件安装会为同 code 落多行（版本递增新行，digital-hunter/
    task-log-recorder 等已多行），code→id 唯一映射不再成立——限定
    GROUP BY code HAVING COUNT(*)=1，避免 scalar 取 id 与导入绑定 id 错位。
    """
    codes = [
        r["code"]
        for r in rows(
            "SELECT code FROM dbo.skill WHERE status = N'enabled' "
            "AND review_status = N'approved' GROUP BY code HAVING COUNT(*) = 1 "
            "ORDER BY MIN(id)"
        )
    ]
    if len(codes) < count:
        pytest.skip("库内无足够 enabled+approved 且 code 唯一的技能，用例跳过")
    return codes[:count]


def _manifest(code: str, **overrides) -> dict:
    agent = {
        "code": code,
        "name": "定义包测试智能体",
        "category_code": None,
        "model": None,
        "system_prompt": "你是定义包导入的测试助手。",
        "welcome_prompt": None,
        "guardrails": None,
        "skill_codes": [],
    }
    agent.update(overrides)
    return {"kind": "m10.agent", "manifest_version": 1, "agent": agent}


@pytest.fixture(scope="module", autouse=True)
def cleanup_module_data():
    """模块结束清理 test-mf-* 智能体四件套 + 本模块窗口内的 agent.* 审计行。"""
    started_at = scalar("SELECT GETUTCDATE()")
    yield
    db = SessionLocal()
    try:
        db.execute(
            text("DELETE FROM dbo.app_entry WHERE agent_code LIKE :like"), {"like": _CODE_LIKE}
        )
        db.execute(
            text(
                "DELETE b FROM dbo.agent_skill_binding b "
                "JOIN dbo.agent a ON a.id = b.agent_id WHERE a.code LIKE :like"
            ),
            {"like": _CODE_LIKE},
        )
        db.execute(
            text(
                "DELETE b FROM dbo.agent_webapp_binding b "
                "JOIN dbo.agent a ON a.id = b.agent_id WHERE a.code LIKE :like"
            ),
            {"like": _CODE_LIKE},
        )
        db.execute(
            text(
                "DELETE av FROM dbo.agent_version av "
                "JOIN dbo.agent a ON a.id = av.agent_id WHERE a.code LIKE :like"
            ),
            {"like": _CODE_LIKE},
        )
        db.execute(text("DELETE FROM dbo.agent WHERE code LIKE :like"), {"like": _CODE_LIKE})
        db.execute(
            text(
                "DELETE FROM dbo.audit_log WHERE action LIKE N'agent.%' "
                "AND created_at >= :started"
            ),
            {"started": started_at},
        )
        db.commit()
    finally:
        db.close()


def _snapshot_count(agent_id: int) -> int:
    return int(
        scalar("SELECT COUNT(*) FROM dbo.agent_version WHERE agent_id = :aid", aid=agent_id)
    )


class TestManifestExport:
    def test_export_shape(self, client: TestClient, admin_headers: dict):
        codes = _pick_skill_codes(1)
        create_resp = client.post(
            AGENTS_URL,
            json={
                "code": "test-mf-exp",
                "name": "导出形态",
                "system_prompt": "你是导出测试助手。",
                "welcome_prompt": "你好",
                "guardrails_json": '{"max_steps":8}',
                "skill_ids": [int(scalar("SELECT id FROM dbo.skill WHERE code = :c", c=codes[0]))],
            },
            headers=admin_headers,
        )
        assert create_resp.status_code == 200, create_resp.text
        agent_id = int(create_resp.json()["data"]["id"])

        resp = client.get(f"{AGENTS_URL}/{agent_id}/export", headers=admin_headers)
        assert resp.status_code == 200
        disposition = resp.headers["content-disposition"]
        assert "attachment" in disposition
        assert "test-mf-exp.agent.json" in disposition
        manifest = resp.json()
        assert manifest["kind"] == "m10.agent"
        assert manifest["manifest_version"] == 1
        assert isinstance(manifest["exported_at"], str)
        agent = manifest["agent"]
        assert agent["code"] == "test-mf-exp"
        assert agent["name"] == "导出形态"
        assert agent["system_prompt"].startswith("你是导出测试助手。")
        assert "<!--DS_TOOLS:BEGIN-->" in agent["system_prompt"]  # 存储值含注入段
        assert agent["welcome_prompt"] == "你好"
        assert agent["guardrails"] == {"max_steps": 8}
        assert agent["skill_codes"] == codes
        # agent.export 审计
        audit = rows(
            "SELECT detail_json FROM dbo.audit_log WHERE action = N'agent.export' "
            "AND target = :tgt",
            tgt=f"agent:{agent_id}",
        )
        assert len(audit) == 1
        assert json.loads(audit[0]["detail_json"])["code"] == "test-mf-exp"

    def test_export_unknown_40401(self, client: TestClient, admin_headers: dict):
        resp = client.get(f"{AGENTS_URL}/99999999/export", headers=admin_headers)
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401

    def test_export_permission_40301(self, client: TestClient, demo_headers: dict):
        resp = client.get(f"{AGENTS_URL}/1/export", headers=demo_headers)
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301

    def test_export_unauthenticated_40102(self, client: TestClient):
        resp = client.get(f"{AGENTS_URL}/1/export")
        assert resp.json()["code"] == 40102


class TestManifestImport:
    def test_import_create_full_chain(self, client: TestClient, admin_headers: dict):
        codes = _pick_skill_codes(1)
        manifest = _manifest(
            "test-mf-new",
            welcome_prompt="欢迎",
            guardrails={"max_steps": 8},
            skill_codes=codes,
        )
        resp = client.post(f"{AGENTS_URL}/import", json=manifest, headers=admin_headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["mode"] == "create"
        agent_id = int(data["agent"]["id"])
        assert data["agent"]["code"] == "test-mf-new"
        assert data["agent"]["status"] == "draft"
        assert data["agent"]["version"] == 1

        # 库核验：v1 快照 + 标记段注入 + 绑定行
        assert _snapshot_count(agent_id) == 1
        prompt = scalar("SELECT system_prompt FROM dbo.agent WHERE id = :aid", aid=agent_id)
        assert "<!--DS_TOOLS:BEGIN-->" in prompt
        guard = scalar("SELECT guardrails_json FROM dbo.agent WHERE id = :aid", aid=agent_id)
        assert guard == '{"max_steps":8}'
        sid = int(scalar("SELECT id FROM dbo.skill WHERE code = :c", c=codes[0]))
        assert scalar(
            "SELECT COUNT(*) FROM dbo.agent_skill_binding "
            "WHERE agent_id = :aid AND skill_id = :sid",
            aid=agent_id, sid=sid,
        ) == 1
        # 审计：agent.import + agent.create 同在
        actions = {
            r["action"]
            for r in rows(
                "SELECT action FROM dbo.audit_log WHERE target = :tgt "
                "AND action IN (N'agent.import', N'agent.create')",
                tgt=f"agent:{agent_id}",
            )
        }
        assert {"agent.import", "agent.create"} <= actions

    def test_import_content_change_bumps_version(self, client: TestClient, admin_headers: dict):
        client.post(
            f"{AGENTS_URL}/import",
            json=_manifest("test-mf-upd", name="首版名"),
            headers=admin_headers,
        )
        agent_id = int(
            scalar("SELECT id FROM dbo.agent WHERE code = N'test-mf-upd'")
        )
        resp = client.post(
            f"{AGENTS_URL}/import",
            json=_manifest("test-mf-upd", name="改版名"),
            headers=admin_headers,
        )
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["mode"] == "update"
        assert data["agent"]["version"] == 2
        assert _snapshot_count(agent_id) == 2
        snaps = rows(
            "SELECT version FROM dbo.agent_version WHERE agent_id = :aid ORDER BY version",
            aid=agent_id,
        )
        assert [s["version"] for s in snaps] == [1, 2]

    def test_import_zero_change_roundtrip(self, client: TestClient, admin_headers: dict):
        """导出→原样导入：零变更保存语义（version/快照数不变，changes 无内容键）。"""
        codes = _pick_skill_codes(1)
        create_resp = client.post(
            AGENTS_URL,
            json={
                "code": "test-mf-rt",
                "name": "往返测试",
                "system_prompt": "你是往返测试助手。",
                "welcome_prompt": "欢迎语",
                "guardrails_json": '{"max_steps":8,"timeout_sec":120}',
                "skill_ids": [int(scalar("SELECT id FROM dbo.skill WHERE code = :c", c=codes[0]))],
            },
            headers=admin_headers,
        )
        agent_id = int(create_resp.json()["data"]["id"])
        version_before = int(scalar("SELECT version FROM dbo.agent WHERE id = :aid", aid=agent_id))
        snaps_before = _snapshot_count(agent_id)

        exported = client.get(f"{AGENTS_URL}/{agent_id}/export", headers=admin_headers).json()
        resp = client.post(f"{AGENTS_URL}/import", json=exported, headers=admin_headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["mode"] == "update"
        assert data["agent"]["version"] == version_before
        assert _snapshot_count(agent_id) == snaps_before
        # 零内容变更（技能绑定同值替换=无差异也不产 changes.skill_ids）
        update_audits = rows(
            "SELECT detail_json FROM dbo.audit_log WHERE action = N'agent.update' "
            "AND target = :tgt",
            tgt=f"agent:{agent_id}",
        )
        assert update_audits, "agent.update 审计应照记"
        assert json.loads(update_audits[-1]["detail_json"])["changes"] == {}

    def test_import_binding_change_keeps_version(self, client: TestClient, admin_headers: dict):
        """仅技能绑定变更：不升版本不产快照（运行期配置口径），changes.skill_ids 留痕。"""
        codes = _pick_skill_codes(2)
        client.post(
            f"{AGENTS_URL}/import",
            json=_manifest("test-mf-bind", skill_codes=[codes[0]]),
            headers=admin_headers,
        )
        agent_id = int(scalar("SELECT id FROM dbo.agent WHERE code = N'test-mf-bind'"))
        version_before = int(scalar("SELECT version FROM dbo.agent WHERE id = :aid", aid=agent_id))
        resp = client.post(
            f"{AGENTS_URL}/import",
            json=_manifest("test-mf-bind", skill_codes=[codes[1]]),
            headers=admin_headers,
        )
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["agent"]["version"] == version_before
        assert _snapshot_count(agent_id) == 1
        sid1 = int(scalar("SELECT id FROM dbo.skill WHERE code = :c", c=codes[0]))
        sid2 = int(scalar("SELECT id FROM dbo.skill WHERE code = :c", c=codes[1]))
        assert scalar(
            "SELECT COUNT(*) FROM dbo.agent_skill_binding WHERE agent_id = :aid AND skill_id = :sid",
            aid=agent_id, sid=sid1,
        ) == 0
        assert scalar(
            "SELECT COUNT(*) FROM dbo.agent_skill_binding WHERE agent_id = :aid AND skill_id = :sid",
            aid=agent_id, sid=sid2,
        ) == 1

    def test_import_unknown_skill_40001_no_orphan(self, client: TestClient, admin_headers: dict):
        resp = client.post(
            f"{AGENTS_URL}/import",
            json=_manifest("test-mf-badskill", skill_codes=["no-such-skill-mf"]),
            headers=admin_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        assert "no-such-skill-mf" in resp.json()["message"]
        assert scalar("SELECT COUNT(*) FROM dbo.agent WHERE code = N'test-mf-badskill'") == 0

    @pytest.mark.parametrize(
        "body",
        [
            # kind 不符
            {**_manifest("test-mf-kind"), "kind": "other.tool"},
            # manifest_version 不支持
            {**_manifest("test-mf-ver"), "manifest_version": 2},
            # 顶层未知键（ADK blocked-keys 精神：未知即拒）
            {**_manifest("test-mf-extra"), "unexpected": True},
            # agent 段未知键
            {"kind": "m10.agent", "manifest_version": 1,
             "agent": {**_manifest("test-mf-ex2")["agent"], "args": "x"}},
            # code 非法
            _manifest("Bad_Code"),
        ],
    )
    def test_import_invalid_manifest_40001(self, client: TestClient, admin_headers: dict, body: dict):
        resp = client.post(f"{AGENTS_URL}/import", json=body, headers=admin_headers)
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_import_permission_40301(self, client: TestClient, demo_headers: dict):
        resp = client.post(
            f"{AGENTS_URL}/import", json=_manifest("test-mf-demo"), headers=demo_headers
        )
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301
        assert scalar("SELECT COUNT(*) FROM dbo.agent WHERE code = N'test-mf-demo'") == 0

    def test_import_unauthenticated_40102(self, client: TestClient):
        resp = client.post(f"{AGENTS_URL}/import", json=_manifest("test-mf-anon"))
        assert resp.json()["code"] == 40102
