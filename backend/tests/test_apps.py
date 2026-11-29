"""应用发布 + catalog 扩展 + chat entry_id 闸口测试（迭代 6 / T02，契约 §7.3/§7.5 + D6-12/D6-13）。

覆盖：
- 应用 CRUD：创建即 draft → publish（前置 agent published，否则 40001）→ offline
- visibility：role_ids→role_codes 翻译与库内核验 / 非法 role_id 40001 /
  roles 模式三视角过滤（admin 可见、demo/appuser 不可见）/ mode=all 全员可见
- 预置提示词护栏：>4 条 / 单条 >50 字 → 40001
- catalog 扩展（D6-13）：display_name/welcome_prompt/preset_prompts 覆盖下发；
  存量 general-agent 条目全字段回落 agent 值（零漂移断言，A1⑥ 后端半）
- 上下架目录增减 + 下架后新会话 40304（双表校验口径，R2-11 顺延）
- chat entry_id 闸口（D6-12）：tools_enabled=0 应用 → 工具不下发 + prompt 按无权限
  裁剪；entry 下线/归属不符 → 回落 agent 级默认；带 entry_id 正常对话闭环
- demo / r_testnoperm 直调 5 接口全 40301；审计 app.* 六要素落库

数据纪律：测试智能体 code 统一 test-* 前缀，模块结束自动清理（agent/agent_version/
app_entry/audit agent.*&app.*），种子「收料跟踪助手」示范应用零触碰（只读断言）。
"""
from __future__ import annotations

import json
from types import SimpleNamespace
from typing import List, Optional

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.database import SessionLocal
from app.schemas.chat import ChatSendIn
from app.services import chat_service, llm_gateway
from app.services.chat_inflight import inflight_registry
from app.services.llm_gateway import LlmUsage, StreamResult
from tests.conftest import login

AGENTS_URL = "/api/v1/agents"
APPS_URL = "/api/v1/apps"
CHAT_URL = "/api/v1/chat/completions"
CATALOG_URL = "/api/v1/app-catalog"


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
    """模块结束清理本模块测试资产（test-* 智能体三件套 + agent.*/app.* 审计行）。"""
    yield
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM dbo.app_entry WHERE agent_code LIKE N'test-%'"))
        db.execute(
            text(
                "DELETE av FROM dbo.agent_version av "
                "JOIN dbo.agent a ON a.id = av.agent_id WHERE a.code LIKE N'test-%'"
            )
        )
        db.execute(text("DELETE FROM dbo.agent WHERE code LIKE N'test-%'"))
        db.execute(
            text("DELETE FROM dbo.audit_log WHERE action LIKE N'agent.%' OR action LIKE N'app.%'")
        )
        db.commit()
    finally:
        db.close()


@pytest.fixture(scope="module")
def appuser_headers(client: TestClient) -> dict:
    """种子业务用户 appuser（r_app_user，拍板②/D6-11 第二视角载体）。"""
    token = login(client, "appuser", "Appuser@123")["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="module")
def cangchu_id() -> int:
    return int(scalar("SELECT id FROM dbo.app_category WHERE code = N'cangchu'"))


@pytest.fixture(scope="module")
def r_admin_id() -> int:
    return int(scalar("SELECT id FROM dbo.sys_role WHERE code = N'r_admin'"))


def _create_agent(client: TestClient, headers: dict, code: str, publish: bool = True) -> int:
    resp = client.post(
        AGENTS_URL,
        json={"code": code, "name": f"应用测试-{code}", "system_prompt": "你是应用测试助手。"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    agent_id = int(resp.json()["data"]["id"])
    if publish:
        resp = client.post(f"{AGENTS_URL}/{agent_id}/publish", headers=headers)
        assert resp.status_code == 200, resp.text
    return agent_id


def _create_app(
    client: TestClient, headers: dict, agent_code: str, category_id: int, **overrides
) -> int:
    payload = {"agent_code": agent_code, "category_id": category_id, "visibility": {"mode": "all"}}
    payload.update(overrides)
    resp = client.post(APPS_URL, json=payload, headers=headers)
    assert resp.status_code == 200, resp.text
    return int(resp.json()["data"]["id"])


def _publish_app(client: TestClient, headers: dict, entry_id: int) -> None:
    resp = client.post(f"{APPS_URL}/{entry_id}/publish", headers=headers)
    assert resp.status_code == 200, resp.text


def _catalog_entries(client: TestClient, headers: dict) -> List[dict]:
    """拉目录并展开全部应用卡片。"""
    resp = client.get(CATALOG_URL, headers=headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    return [
        entry
        for category in data["app_panel"]["categories"]
        for entry in category["entries"]
    ]


def _find_entry(entries: List[dict], agent_code: str) -> Optional[dict]:
    return next((e for e in entries if e["agent_code"] == agent_code), None)


# ---------------------------------------------------------------------------
# mock 网关与 SSE 辅助（带 entry_id 对话闭环用；与 test_chat 同形制）
# ---------------------------------------------------------------------------

class _FakeGateway:
    async def call(self, *, model, messages, on_delta, **kwargs) -> StreamResult:
        for piece in "好的":
            await on_delta(piece)
        return StreamResult(
            text="好的", usage=LlmUsage(prompt_tokens=5, completion_tokens=3), latency_ms=7
        )


@pytest.fixture
def mock_gateway(monkeypatch) -> _FakeGateway:
    fake = _FakeGateway()
    monkeypatch.setattr(llm_gateway, "stream_chat_completion", fake.call)
    return fake


def _parse_sse(raw: str) -> List[dict]:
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


def _post_sse(client: TestClient, headers: dict, payload: dict) -> tuple:
    with client.stream("POST", CHAT_URL, json=payload, headers=headers) as resp:
        raw = "".join(resp.iter_text())
    return resp.status_code, _parse_sse(raw), raw


# ---------------------------------------------------------------------------
# 1. 应用 CRUD 闭环 + 发布前置
# ---------------------------------------------------------------------------

class TestAppCrud:
    def test_create_draft_then_publish(self, client: TestClient, admin_headers: dict, cangchu_id: int):
        _create_agent(client, admin_headers, "test-app-crud")
        entry_id = _create_app(
            client, admin_headers, "test-app-crud", cangchu_id,
            display_name="收料小助手（测试）",
            welcome_prompt="欢迎语覆盖",
            preset_prompts=["查收料", "本周汇总", "供应商统计"],
            sort=5,
        )
        # 创建即 draft；列表回读字段完整
        data = client.get(
            f"{APPS_URL}?agent_code=test-app-crud", headers=admin_headers
        ).json()["data"]
        assert data["total"] == 1
        item = data["items"][0]
        assert item["id"] == entry_id
        assert item["publish_status"] == "draft"
        assert item["published_at"] is None
        assert item["display_name"] == "收料小助手（测试）"
        assert item["welcome_prompt"] == "欢迎语覆盖"
        assert item["preset_prompts"] == ["查收料", "本周汇总", "供应商统计"]
        assert item["tools_enabled"] is True
        assert item["visibility"] == {"mode": "all", "role_codes": None}
        assert item["agent_name"] == "应用测试-test-app-crud"
        assert item["category_name"] == "仓储中心"
        assert item["sort"] == 5

        _publish_app(client, admin_headers, entry_id)
        item = client.get(
            f"{APPS_URL}?agent_code=test-app-crud&publish_status=published", headers=admin_headers
        ).json()["data"]["items"][0]
        assert item["publish_status"] == "published"
        assert item["published_at"] is not None

        # 下架
        resp = client.post(f"{APPS_URL}/{entry_id}/offline", headers=admin_headers)
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["publish_status"] == "offline"

    def test_create_same_key_reuses_entry(self, client: TestClient, admin_headers: dict, cangchu_id: int):
        """UQ_app_entry 同键重发（发布中断遗留草稿）→ 复用原行替换，不撞唯一键 50000。"""
        _create_agent(client, admin_headers, "test-app-retry")
        first_id = _create_app(client, admin_headers, "test-app-retry", cangchu_id, sort=1)
        # 模拟「发布失败后重试」：同 tenant+category+agent 再次 create
        second_id = _create_app(
            client, admin_headers, "test-app-retry", cangchu_id,
            display_name="重试覆盖", sort=2,
        )
        assert second_id == first_id
        data = client.get(
            f"{APPS_URL}?agent_code=test-app-retry", headers=admin_headers
        ).json()["data"]
        assert data["total"] == 1
        item = data["items"][0]
        assert item["publish_status"] == "draft"
        assert item["display_name"] == "重试覆盖"
        assert item["sort"] == 2

    def test_publish_requires_published_agent(self, client: TestClient, admin_headers: dict, cangchu_id: int):
        """draft 智能体的应用 publish → 40001「智能体未发布，请先发布智能体」。"""
        _create_agent(client, admin_headers, "test-app-draft", publish=False)
        entry_id = _create_app(client, admin_headers, "test-app-draft", cangchu_id)
        resp = client.post(f"{APPS_URL}/{entry_id}/publish", headers=admin_headers)
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_agent_or_category_invalid(self, client: TestClient, admin_headers: dict, cangchu_id: int):
        # agent 不存在 → 40401
        resp = client.post(
            APPS_URL, json={"agent_code": "no-such-agent", "category_id": cangchu_id},
            headers=admin_headers,
        )
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401
        # category 不存在 → 40001
        _create_agent(client, admin_headers, "test-app-badcat")
        resp = client.post(
            APPS_URL, json={"agent_code": "test-app-badcat", "category_id": 999999},
            headers=admin_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_update_full_replace(self, client: TestClient, admin_headers: dict, cangchu_id: int):
        _create_agent(client, admin_headers, "test-app-upd")
        entry_id = _create_app(
            client, admin_headers, "test-app-upd", cangchu_id, display_name="旧名"
        )
        general_cat = int(scalar("SELECT id FROM dbo.app_category WHERE code = N'general'"))
        resp = client.put(
            f"{APPS_URL}/{entry_id}",
            json={
                "agent_code": "test-app-upd",
                "category_id": general_cat,
                "display_name": "新名",
                "icon_svg": "<path d='M0 0h1v1z'/>",
                "welcome_prompt": None,
                "preset_prompts": ["一句"],
                "tools_enabled": False,
                "visibility": {"mode": "all"},
                "sort": 9,
            },
            headers=admin_headers,
        )
        assert resp.status_code == 200, resp.text
        item = resp.json()["data"]
        assert item["display_name"] == "新名"
        assert item["icon_svg"] == "<path d='M0 0h1v1z'/>"
        assert item["welcome_prompt"] is None
        assert item["preset_prompts"] == ["一句"]
        assert item["tools_enabled"] is False
        assert item["category_id"] == general_cat
        assert item["sort"] == 9
        assert item["publish_status"] == "draft"  # 编辑不改状态

    def test_preset_prompts_guard(self, client: TestClient, admin_headers: dict, cangchu_id: int):
        _create_agent(client, admin_headers, "test-app-preset")
        # 超 4 条 → 40001
        resp = client.post(
            APPS_URL,
            json={
                "agent_code": "test-app-preset", "category_id": cangchu_id,
                "preset_prompts": ["一", "二", "三", "四", "五"],
            },
            headers=admin_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        # 单条超 50 字 → 40001
        resp = client.post(
            APPS_URL,
            json={
                "agent_code": "test-app-preset", "category_id": cangchu_id,
                "preset_prompts": ["长" * 51],
            },
            headers=admin_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001


# ---------------------------------------------------------------------------
# 2. visibility 翻译与三视角过滤（A2③ 后端半）
# ---------------------------------------------------------------------------

class TestAppVisibility:
    def test_role_ids_translated_to_role_codes(
        self, client: TestClient, admin_headers: dict, cangchu_id: int, r_admin_id: int
    ):
        _create_agent(client, admin_headers, "test-app-roles")
        entry_id = _create_app(
            client, admin_headers, "test-app-roles", cangchu_id,
            visibility={"mode": "roles", "role_ids": [r_admin_id]},
        )
        # 库内核验：visibility_json 存 role_codes（既有 catalog 解析零改动，D6-13）
        stored = scalar(
            "SELECT visibility_json FROM dbo.app_entry WHERE id = :eid", eid=entry_id
        )
        assert json.loads(stored) == {"mode": "roles", "role_codes": ["r_admin"]}
        # API 出参回读 role_codes
        item = client.get(
            f"{APPS_URL}?agent_code=test-app-roles", headers=admin_headers
        ).json()["data"]["items"][0]
        assert item["visibility"] == {"mode": "roles", "role_codes": ["r_admin"]}

    def test_invalid_role_id_40001(self, client: TestClient, admin_headers: dict, cangchu_id: int):
        _create_agent(client, admin_headers, "test-app-badrole")
        resp = client.post(
            APPS_URL,
            json={
                "agent_code": "test-app-badrole", "category_id": cangchu_id,
                "visibility": {"mode": "roles", "role_ids": [999999]},
            },
            headers=admin_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_roles_mode_three_views(
        self, client: TestClient, admin_headers: dict, demo_headers: dict,
        appuser_headers: dict, cangchu_id: int, r_admin_id: int,
    ):
        """r_admin 专属应用：admin 可见、demo/appuser 不可见；改 mode=all 后全员可见。"""
        _create_agent(client, admin_headers, "test-app-views")
        entry_id = _create_app(
            client, admin_headers, "test-app-views", cangchu_id,
            visibility={"mode": "roles", "role_ids": [r_admin_id]},
        )
        _publish_app(client, admin_headers, entry_id)

        admin_entries = _catalog_entries(client, admin_headers)
        assert _find_entry(admin_entries, "test-app-views") is not None
        demo_entries = _catalog_entries(client, demo_headers)
        assert _find_entry(demo_entries, "test-app-views") is None
        appuser_entries = _catalog_entries(client, appuser_headers)
        assert _find_entry(appuser_entries, "test-app-views") is None

        # 改全员可见 → demo/appuser 立即可见（改库即生效）
        client.put(
            f"{APPS_URL}/{entry_id}",
            json={
                "agent_code": "test-app-views", "category_id": cangchu_id,
                "display_name": None, "icon_svg": None, "welcome_prompt": None,
                "preset_prompts": None, "tools_enabled": True,
                "visibility": {"mode": "all"}, "sort": 0,
            },
            headers=admin_headers,
        )
        demo_entries = _catalog_entries(client, demo_headers)
        assert _find_entry(demo_entries, "test-app-views") is not None
        appuser_entries = _catalog_entries(client, appuser_headers)
        assert _find_entry(appuser_entries, "test-app-views") is not None

    def test_seed_receive_tracking_visible_to_demo_and_appuser(
        self, client: TestClient, demo_headers: dict, appuser_headers: dict
    ):
        """种子「收料跟踪助手」示范应用（只读断言，零触碰）：demo/appuser 均可见、
        3 条预置提示词、tools_enabled=true（R6-11/D6-11）。"""
        for headers in (demo_headers, appuser_headers):
            entry = _find_entry(_catalog_entries(client, headers), "receive-tracking")
            assert entry is not None
            assert entry["name"] == "收料跟踪助手"
            assert entry["preset_prompts"] == ["查 8 月收料记录", "本周收料汇总", "按供应商统计到货"]
            assert entry["tools_enabled"] is True


# ---------------------------------------------------------------------------
# 3. catalog 扩展（D6-13）：覆盖语义 + 零漂移
# ---------------------------------------------------------------------------

class TestCatalogExtension:
    def test_entry_override_semantics(
        self, client: TestClient, admin_headers: dict, demo_headers: dict, cangchu_id: int
    ):
        """display_name/welcome_prompt/preset_prompts 覆盖 agent 定义下发（服务端 COALESCE）。"""
        _create_agent(client, admin_headers, "test-app-cover")
        entry_id = _create_app(
            client, admin_headers, "test-app-cover", cangchu_id,
            display_name="覆盖后的应用名",
            welcome_prompt="覆盖后的欢迎语",
            preset_prompts=["预设一", "预设二"],
            icon_svg="<path d='M1 1h2v2z'/>",
        )
        _publish_app(client, admin_headers, entry_id)
        entry = _find_entry(_catalog_entries(client, demo_headers), "test-app-cover")
        assert entry is not None
        assert entry["name"] == "覆盖后的应用名"           # entry.display_name 覆盖 agent.name
        assert entry["welcome_prompt"] == "覆盖后的欢迎语"  # entry.welcome_prompt 覆盖
        assert entry["preset_prompts"] == ["预设一", "预设二"]
        assert entry["icon_svg"] == "<path d='M1 1h2v2z'/>"
        assert entry["tools_enabled"] is True

    def test_general_agent_zero_drift(self, client: TestClient, demo_headers: dict):
        """存量 general-agent 条目扩列全 NULL → 全字段回落 agent 值（渲染零漂移，A1⑥）。"""
        entry = _find_entry(_catalog_entries(client, demo_headers), "general-agent")
        assert entry is not None
        agent_row = rows(
            "SELECT name, welcome_prompt FROM dbo.agent WHERE code = N'general-agent'"
        )[0]
        assert entry["name"] == agent_row["name"]
        assert entry["welcome_prompt"] == agent_row["welcome_prompt"]
        assert entry["icon_svg"] is None        # 前端回落分类图标
        assert entry["preset_prompts"] == []     # NULL → 解析为 []
        assert entry["tools_enabled"] is True    # DEFAULT 回填

    def test_offline_removes_card_and_blocks_new_chat(
        self, client: TestClient, admin_headers: dict, demo_headers: dict,
        cangchu_id: int, mock_gateway,
    ):
        """上下架目录增减：上架出现 → 下线消失 + 新会话 40304（双表校验，R2-11 顺延）。"""
        _create_agent(client, admin_headers, "test-app-toggle")
        entry_id = _create_app(client, admin_headers, "test-app-toggle", cangchu_id)
        _publish_app(client, admin_headers, entry_id)

        # 上架 → demo 目录出现卡片；带 entry_id 正常对话闭环（欢迎语/预置提示词经目录下发）
        assert _find_entry(_catalog_entries(client, demo_headers), "test-app-toggle") is not None
        status, events, _ = _post_sse(
            client, demo_headers,
            {"agent_code": "test-app-toggle", "input": "你好", "entry_id": entry_id},
        )
        assert status == 200
        assert events[-1]["event"] == "done"

        # 下线 → demo 目录消失 + 新会话 40304（agent 仍 published，无 published entry）
        client.post(f"{APPS_URL}/{entry_id}/offline", headers=admin_headers)
        assert _find_entry(_catalog_entries(client, demo_headers), "test-app-toggle") is None
        resp = client.post(
            CHAT_URL,
            json={"agent_code": "test-app-toggle", "input": "再来", "entry_id": entry_id},
            headers=demo_headers,
        )
        assert resp.status_code == 403
        assert resp.json()["code"] == 40304


# ---------------------------------------------------------------------------
# 4. chat entry_id 闸口（D6-12）
# ---------------------------------------------------------------------------

class TestEntryGate:
    def _prepare(self, agent_code: str, entry_id: Optional[int]):
        """以持 datasource:read 用户身份走 prepare_chat（闸口唯一生效单点）。"""
        db = SessionLocal()
        user = SimpleNamespace(
            id=1, username="admin", tenant_id=1, permissions={"datasource:read"}
        )
        try:
            prepared = chat_service.prepare_chat(
                db, user, ChatSendIn(agent_code=agent_code, input="查一下数据", entry_id=entry_id)
            )
        finally:
            db.close()
        # prepare_chat 已 acquire 在飞位，无 stream_chat 消费须手动释放（防互斥残留）
        inflight_registry.release(prepared.session_id)
        return prepared

    def test_tools_disabled_app_blocks_tools(
        self, client: TestClient, admin_headers: dict, cangchu_id: int
    ):
        """tools_enabled=0 纯对话应用：工具不下发 + system prompt 按无权限裁剪
        （与 owner 有无 datasource:read 无关，D6-12）。"""
        _create_agent(client, admin_headers, "test-gate-off")
        entry_id = _create_app(
            client, admin_headers, "test-gate-off", cangchu_id, tools_enabled=False
        )
        _publish_app(client, admin_headers, entry_id)

        prepared = self._prepare("test-gate-off", entry_id)
        # 数据工具不下发（tools_enabled=0 闸 effective_ds_perm，D6-12）；save_report
        # 与 web_search 同为正交工具面、不受 entry 闸管（智能体维度闸默认开）
        assert [t["function"]["name"] for t in (prepared.tools or [])] == [
            "save_report", "read_local_file",  # 049：read_local_file 无授权闸恒下发
        ]
        system_content = prepared.messages[0]["content"]
        assert "【数据查询权限说明】" in system_content      # NO_DS_PERM 段保留
        assert "【数据查询能力】" not in system_content       # DS_TOOLS 段剔除

    def test_default_path_delivers_tools(
        self, client: TestClient, admin_headers: dict, cangchu_id: int
    ):
        """同智能体不带 entry_id（老调用方零变化）→ 工具照常下发 + DS_TOOLS 段保留。"""
        _create_agent(client, admin_headers, "test-gate-on")
        entry_id = _create_app(client, admin_headers, "test-gate-on", cangchu_id)
        _publish_app(client, admin_headers, entry_id)

        prepared = self._prepare("test-gate-on", None)
        assert prepared.tools is not None
        system_content = prepared.messages[0]["content"]
        assert "【数据查询能力】" in system_content
        assert "【数据查询权限说明】" not in system_content

    def test_offline_entry_falls_back_to_agent_default(
        self, client: TestClient, admin_headers: dict, cangchu_id: int
    ):
        """entry 已下线 → 忽略 entry 上下文回落 agent 级默认（工具照常下发）。"""
        _create_agent(client, admin_headers, "test-gate-fb")
        entry_id = _create_app(
            client, admin_headers, "test-gate-fb", cangchu_id, tools_enabled=False
        )
        _publish_app(client, admin_headers, entry_id)
        # 再发一条 tools_enabled=1 的条目保持 agent 在线（双表口径；UQ_app_entry=
        # (tenant, category, agent_code) 一智能体每分类仅一条目，故换分类），原条目下线
        general_cat = int(scalar("SELECT id FROM dbo.app_category WHERE code = N'general'"))
        fallback_entry = _create_app(client, admin_headers, "test-gate-fb", general_cat)
        _publish_app(client, admin_headers, fallback_entry)
        client.post(f"{APPS_URL}/{entry_id}/offline", headers=admin_headers)

        prepared = self._prepare("test-gate-fb", entry_id)
        assert prepared.tools is not None
        assert "【数据查询能力】" in prepared.messages[0]["content"]


# ---------------------------------------------------------------------------
# 5. 权限边界 + 审计
# ---------------------------------------------------------------------------

class TestAppPermission:
    @pytest.mark.parametrize(
        "method,path",
        [
            ("GET", "/api/v1/apps"),
            ("POST", "/api/v1/apps"),
            ("PUT", "/api/v1/apps/1"),
            ("POST", "/api/v1/apps/1/publish"),
            ("POST", "/api/v1/apps/1/offline"),
        ],
    )
    def test_demo_forbidden_40301(self, client: TestClient, demo_headers: dict, method: str, path: str):
        resp = client.request(method, path, json={}, headers=demo_headers)
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301

    def test_noperm_forbidden_40301(self, client: TestClient, noperm_headers: dict):
        resp = client.get(APPS_URL, headers=noperm_headers)
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301


class TestAppAudit:
    def test_audit_actions_recorded(
        self, client: TestClient, admin_headers: dict, cangchu_id: int
    ):
        _create_agent(client, admin_headers, "test-app-audit")
        entry_id = _create_app(client, admin_headers, "test-app-audit", cangchu_id)
        client.put(
            f"{APPS_URL}/{entry_id}",
            json={
                "agent_code": "test-app-audit", "category_id": cangchu_id,
                "display_name": "审计改名", "icon_svg": None, "welcome_prompt": None,
                "preset_prompts": None, "tools_enabled": True,
                "visibility": {"mode": "all"}, "sort": 0,
            },
            headers=admin_headers,
        )
        client.post(f"{APPS_URL}/{entry_id}/publish", headers=admin_headers)
        client.post(f"{APPS_URL}/{entry_id}/offline", headers=admin_headers)

        audit_rows = rows(
            "SELECT action, target, user_id, ip, detail_json FROM dbo.audit_log "
            "WHERE target = :target ORDER BY id", target=f"app:{entry_id}",
        )
        assert [r["action"] for r in audit_rows] == [
            "app.create", "app.update", "app.publish", "app.offline",
        ]
        for row in audit_rows:
            assert row["user_id"] == 1
            assert row["ip"]
        update_detail = json.loads(audit_rows[1]["detail_json"])
        assert update_detail["changes"]["display_name"]["after"] == "审计改名"
