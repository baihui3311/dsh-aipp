"""模型通道测试（迭代 10 / T09，契约 §7.11，D10-20，约定 62/63/70）。

覆盖（arch 任务卡口径）：
- CRUD / code 40901 / 无 model:manage 点 40301 / base_url 协议面 422
- 密钥零回显（响应体任意接口不含明文；库内 DPAPI 信封非明文且可往返解密）
- set_default 事务清旧置新（默认唯一）+ 审计 model.set_default
- 默认通道禁删 40001 / 被 agent 引用 40902
- chat 接线：指定通道对话 llm_call_log.channel_code 核验 + 网关透传
  base_url/api_key（FakeGateway 捕获）；默认通道轮 channel_code=deepseek-main
  且 meta_json 零漂移；agent.model > channel.model_name 优先级
- 通道 disabled / 不存在 → 50301 明确报错，**不静默换路**（网关零调用、零日志行）
- 调优参数（R-codex-fix B-2）：stream_idle_timeout_ms/request_max_retries 建改回显、
  422 钳制、显式 null 重置；_build_retry_plan/_channel_read_timeout 纯函数直测；
  chat 链路网关收到 read_timeout（秒），NULL 通道不传（零漂移）
- 连通测试端点（MockTransport：200→active/401→error+脱敏 reason；disabled 不翻盘）
- resolve_channel 60s 缓存语义（TTL 内读缓存、reset_cache 后读穿）
- 用量 dim=channel 聚合（接口 vs 附录 C 同构 SQL 逐字段对账；NULL 归「未知」）
- **双通道实证**（验收硬项）：MockTransport 分流——默认通道（api.deepseek.com）
  与测试备用通道（backup-mock.t09.local）各发一轮真实网关对话，按请求 host 与
  Authorization 断言走向，证据落盘 logs/t09_dual_channel.log

清理口径：测试通道 code 统一 test-mc-* 前缀（会话结束自清）；agent 行用
test.mc-* 前缀（conftest 既有 chat 清理夹具覆盖）；会话结束强制复位
deepseek-main 为 is_default=1/status=active（set_default 用例翻页防护）。
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import List, Optional

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import bindparam, text

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.dpapi import unprotect
from app.services import llm_gateway, model_channel_service
from app.services.llm_gateway import LlmUsage, StreamResult

CHAT_URL = "/api/v1/chat/completions"
CHANNELS_URL = "/api/v1/model-channels"

BACKUP_CODE = "test-mc-backup"
BACKUP_BASE_URL = "https://backup-mock.t09.local/v1"
BACKUP_KEY = "sk-t09-backup-key-123456"
BACKUP_MODEL = "test-mc-model-x"

_LOG_PATH = Path(__file__).resolve().parents[2] / "logs" / "t09_dual_channel.log"


# ---------------------------------------------------------------------------
# 通用辅助
# ---------------------------------------------------------------------------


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


def parse_sse(lines) -> List[dict]:
    events: List[dict] = []
    current_event: Optional[str] = None
    for line in lines:
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            current_event = line[len("event:"):].strip()
        elif line.startswith("data:") and current_event:
            events.append({"event": current_event, "data": json.loads(line[len("data:"):].strip())})
            current_event = None
    return events


def post_sse(client: TestClient, headers: dict, payload: dict) -> tuple:
    with client.stream("POST", CHAT_URL, json=payload, headers=headers) as resp:
        raw = "".join(resp.iter_text())
    return resp.status_code, parse_sse(raw.splitlines()), raw


def _purge_channel(code: str) -> None:
    """DB 直清同名通道残留（用例级幂等）：解 agent 引用、删行；若无默认行
    则把 deepseek-main 翻回默认，保证任何中断残留都不污染种子态。"""
    db = SessionLocal()
    try:
        db.execute(
            text("UPDATE dbo.agent SET channel_code = NULL WHERE channel_code = :code"),
            {"code": code},
        )
        db.execute(text("DELETE FROM dbo.model_channel WHERE code = :code"), {"code": code})
        db.execute(
            text(
                "UPDATE dbo.model_channel SET is_default = 1 WHERE code = N'deepseek-main' "
                "AND NOT EXISTS (SELECT 1 FROM dbo.model_channel WHERE is_default = 1)"
            )
        )
        db.commit()
    finally:
        db.close()
    model_channel_service.reset_cache()


def _create_channel(client: TestClient, headers: dict, code: str, **overrides) -> dict:
    _purge_channel(code)
    payload = {
        "code": code,
        "name": f"测试通道 {code}",
        "provider": "deepseek",
        "base_url": BACKUP_BASE_URL,
        "model_name": BACKUP_MODEL,
        "api_key": BACKUP_KEY,
    }
    payload.update(overrides)
    resp = client.post(CHANNELS_URL, json=payload, headers=headers)
    assert resp.status_code == 200, f"建通道失败：{resp.text}"
    return resp.json()["data"]


def _make_agent(code: str, channel_code: Optional[str] = None, model: Optional[str] = None) -> None:
    """现场造 published 测试智能体 + published entry（test_chat.py 同款 DB 直插；
    code 前缀 test.mc-* → conftest chat 清理夹具会话末回收）。"""
    db = SessionLocal()
    try:
        db.execute(
            text(
                "INSERT INTO dbo.agent (code, name, system_prompt, status, version, "
                "channel_code, model) "
                "VALUES (:code, N'通道测试智能体', N'prompt', N'published', 1, :cc, :model)"
            ),
            {"code": code, "cc": channel_code, "model": model},
        )
        category_id = db.execute(text("SELECT MIN(id) FROM dbo.app_category")).scalar()
        db.execute(
            text(
                "INSERT INTO dbo.app_entry (category_id, agent_code, publish_status, visibility_json) "
                "VALUES (:cid, :code, N'published', N'{\"mode\":\"all\"}')"
            ),
            {"cid": category_id, "code": code},
        )
        db.commit()
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 夹具：缓存/传输复位 + 会话级通道清理与默认通道复位
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def channel_state_isolation():
    """用例级隔离：解析缓存清空（SQL 直改不泄漏）+ transport_override 复位。"""
    model_channel_service.reset_cache()
    model_channel_service.transport_override = None
    yield
    model_channel_service.transport_override = None
    model_channel_service.reset_cache()


@pytest.fixture(scope="session", autouse=True)
def cleanup_channel_test_data():
    """会话结束清理 test-mc-* 通道行与 model.* 审计行，并复位默认通道种子态
    （deepseek-main is_default=1 / status=active）——set_default 用例翻页后
    任何中断残留都不污染种子铁律（check_seed 可随时复核）。"""
    yield
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM dbo.model_channel WHERE code LIKE N'test-mc%'"))
        db.execute(
            text(
                "UPDATE dbo.model_channel SET is_default = 1, status = N'active', "
                "last_error = NULL, stream_idle_timeout_ms = NULL, "
                "request_max_retries = NULL WHERE code = N'deepseek-main'"
            )
        )
        db.execute(text("DELETE FROM dbo.audit_log WHERE action LIKE N'model.%'"))
        db.commit()
    finally:
        db.close()
    model_channel_service.reset_cache()


# ---------------------------------------------------------------------------
# mock 网关（test_chat.py 同款 + 透传参数捕获）
# ---------------------------------------------------------------------------


class FakeGateway:
    """捕获 model/base_url/api_key/read_timeout 并逐字 delta 返回固定文本。"""

    def __init__(self) -> None:
        self.calls: List[dict] = []

    async def call(self, *, model, messages, on_delta, base_url=None, api_key=None, **kwargs) -> StreamResult:
        self.calls.append({
            "model": model,
            "base_url": base_url,
            "api_key": api_key,
            "read_timeout": kwargs.get("read_timeout"),
        })
        for piece in "通道应答":
            await on_delta(piece)
        return StreamResult(
            text="通道应答",
            usage=LlmUsage(prompt_tokens=10, completion_tokens=5),
            latency_ms=7,
        )


@pytest.fixture
def mock_gateway(monkeypatch) -> FakeGateway:
    fake = FakeGateway()
    monkeypatch.setattr(llm_gateway, "stream_chat_completion", fake.call)
    return fake


# ---------------------------------------------------------------------------
# 1. CRUD / 密钥零回显 / 权限
# ---------------------------------------------------------------------------


class TestChannelCRUD:
    def test_crud_roundtrip(self, client: TestClient, admin_headers: dict):
        created = _create_channel(client, admin_headers, "test-mc-crud")
        assert created["code"] == "test-mc-crud"
        assert created["has_key"] is True
        assert created["is_default"] is False
        assert created["status"] == "active"

        listing = client.get(CHANNELS_URL, headers=admin_headers).json()["data"]
        assert any(item["code"] == "test-mc-crud" for item in listing)

        resp = client.put(
            f"{CHANNELS_URL}/{created['id']}",
            json={"name": "测试通道改名", "model_name": "test-mc-model-y"},
            headers=admin_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["data"]["name"] == "测试通道改名"
        assert resp.json()["data"]["model_name"] == "test-mc-model-y"

        resp = client.delete(f"{CHANNELS_URL}/{created['id']}", headers=admin_headers)
        assert resp.status_code == 200
        assert resp.json()["data"] == {"deleted": True}
        assert scalar("SELECT COUNT(*) FROM dbo.model_channel WHERE code = N'test-mc-crud'") == 0

    def test_duplicate_code_40901(self, client: TestClient, admin_headers: dict):
        resp = client.post(
            CHANNELS_URL,
            json={
                "code": "deepseek-main",
                "name": "撞码",
                "provider": "deepseek",
                "base_url": "https://x.example.com/v1",
                "model_name": "m",
                "api_key": "sk-x",
            },
            headers=admin_headers,
        )
        assert resp.status_code == 409
        assert resp.json()["code"] == 40901

    def test_invalid_base_url_422(self, client: TestClient, admin_headers: dict):
        resp = client.post(
            CHANNELS_URL,
            json={
                "code": "test-mc-badurl",
                "name": "非法地址",
                "provider": "deepseek",
                "base_url": "file:///etc/passwd",
                "model_name": "m",
                "api_key": "sk-x",
            },
            headers=admin_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001  # 自定义校验处理器：统一 400+40001

    def test_noperm_40301(self, client: TestClient, noperm_headers: dict):
        assert client.get(CHANNELS_URL, headers=noperm_headers).json()["code"] == 40301
        resp = client.post(
            CHANNELS_URL,
            json={
                "code": "test-mc-noperm",
                "name": "无点",
                "provider": "deepseek",
                "base_url": "https://x.example.com/v1",
                "model_name": "m",
                "api_key": "sk-x",
            },
            headers=noperm_headers,
        )
        assert resp.json()["code"] == 40301

    def test_key_zero_echo(self, client: TestClient, admin_headers: dict):
        """密钥零回显：创建/列表/编辑响应均不含明文；库内为 DPAPI 信封且可往返。"""
        secret = "sk-t09-zero-echo-secret-778899"
        created = _create_channel(client, admin_headers, "test-mc-echo", api_key=secret)
        channel_id = created["id"]

        assert secret not in json.dumps(created, ensure_ascii=False)
        assert "key_encrypted" not in created
        list_body = client.get(CHANNELS_URL, headers=admin_headers).text
        assert secret not in list_body
        resp = client.put(f"{CHANNELS_URL}/{channel_id}", json={"name": "回显核验"}, headers=admin_headers)
        assert secret not in resp.text

        row = rows(
            "SELECT key_encrypted FROM dbo.model_channel WHERE id = :id", id=channel_id
        )[0]
        assert row["key_encrypted"] != secret
        assert not row["key_encrypted"].startswith("sk-")
        assert unprotect(row["key_encrypted"]).decode("utf-8") == secret  # DPAPI 可往返

        # 编辑重置密钥 → 新明文同样零回显且库内信封更新
        secret2 = "sk-t09-zero-echo-second-001122"
        resp = client.put(
            f"{CHANNELS_URL}/{channel_id}", json={"api_key": secret2}, headers=admin_headers
        )
        assert resp.status_code == 200 and secret2 not in resp.text
        row = rows(
            "SELECT key_encrypted FROM dbo.model_channel WHERE id = :id", id=channel_id
        )[0]
        assert unprotect(row["key_encrypted"]).decode("utf-8") == secret2


# ---------------------------------------------------------------------------
# 2. set_default 唯一 / 删除双保护
# ---------------------------------------------------------------------------


class TestSetDefaultAndDelete:
    def test_set_default_unique_transaction(self, client: TestClient, admin_headers: dict):
        backup = _create_channel(client, admin_headers, BACKUP_CODE)
        main_id = scalar("SELECT id FROM dbo.model_channel WHERE code = N'deepseek-main'")
        try:
            resp = client.post(f"{CHANNELS_URL}/{backup['id']}/set-default", headers=admin_headers)
            assert resp.status_code == 200
            assert resp.json()["data"]["is_default"] is True
            defaults = rows("SELECT code FROM dbo.model_channel WHERE is_default = 1")
            assert [r["code"] for r in defaults] == [BACKUP_CODE]  # 清旧置新，唯一行
            audit = rows(
                "SELECT TOP 1 action, target FROM dbo.audit_log "
                "WHERE action = N'model.set_default' ORDER BY id DESC"
            )
            assert audit and audit[0]["target"] == f"model_channel:{BACKUP_CODE}"
        finally:
            client.post(f"{CHANNELS_URL}/{main_id}/set-default", headers=admin_headers)
        assert scalar(
            "SELECT COUNT(*) FROM dbo.model_channel WHERE is_default = 1 AND code = N'deepseek-main'"
        ) == 1

    def test_delete_default_40001(self, client: TestClient, admin_headers: dict):
        main_id = scalar("SELECT id FROM dbo.model_channel WHERE code = N'deepseek-main'")
        resp = client.delete(f"{CHANNELS_URL}/{main_id}", headers=admin_headers)
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_delete_referenced_40902(self, client: TestClient, admin_headers: dict):
        backup = _create_channel(client, admin_headers, BACKUP_CODE)
        _make_agent("test.mc-ref-agent", channel_code=BACKUP_CODE)
        try:
            resp = client.delete(f"{CHANNELS_URL}/{backup['id']}", headers=admin_headers)
            assert resp.status_code == 409
            assert resp.json()["code"] == 40902
        finally:
            db = SessionLocal()
            try:
                db.execute(
                    text("UPDATE dbo.agent SET channel_code = NULL WHERE code = N'test.mc-ref-agent'")
                )
                db.commit()
            finally:
                db.close()
        resp = client.delete(f"{CHANNELS_URL}/{backup['id']}", headers=admin_headers)
        assert resp.status_code == 200

    def test_agent_bind_channel_validation(self, client: TestClient, admin_headers: dict):
        """PUT /agents/{id} +channel_code：不存在 40001；显式 null 回退平台默认。"""
        agent_id = scalar("SELECT id FROM dbo.agent WHERE code = N'receive-tracking'")
        try:
            resp = client.put(
                f"/api/v1/agents/{agent_id}", json={"channel_code": "test-mc-ghost"}, headers=admin_headers
            )
            assert resp.status_code == 400
            assert resp.json()["code"] == 40001

            backup = _create_channel(client, admin_headers, BACKUP_CODE)
            resp = client.put(
                f"/api/v1/agents/{agent_id}", json={"channel_code": BACKUP_CODE}, headers=admin_headers
            )
            assert resp.status_code == 200
            assert resp.json()["data"]["channel_code"] == BACKUP_CODE
            version_after_bind = resp.json()["data"]["version"]

            resp = client.put(
                f"/api/v1/agents/{agent_id}", json={"channel_code": None}, headers=admin_headers
            )
            assert resp.status_code == 200
            assert resp.json()["data"]["channel_code"] is None
            # channel_code 非内容字段：绑定/解绑不升版本
            assert resp.json()["data"]["version"] == version_after_bind
        finally:
            db = SessionLocal()
            try:
                db.execute(
                    text("UPDATE dbo.agent SET channel_code = NULL WHERE id = :id"), {"id": agent_id}
                )
                db.commit()
            finally:
                db.close()


# ---------------------------------------------------------------------------
# 3. chat 接线（mock 网关捕获透传 + llm_call_log.channel_code + 50301 不换路）
# ---------------------------------------------------------------------------


class TestChannelChat:
    def test_explicit_channel_chat(self, client: TestClient, demo_headers: dict, mock_gateway):
        """指定通道对话：网关收到通道 base_url/api_key；日志落 channel_code；
        meta_json 留痕 channel_code（显式轮）。"""
        _purge_channel(BACKUP_CODE)
        # 建通道（DB 直插免 token 依赖——本用例焦点在 chat 链路）
        db = SessionLocal()
        try:
            from app.core.dpapi import protect

            db.execute(
                text(
                    "INSERT INTO dbo.model_channel (code, name, provider, base_url, model_name, "
                    "key_encrypted, is_default, status) "
                    "VALUES (:code, N'备用通道', N'deepseek', :url, :model, :key, 0, N'active')"
                ),
                {
                    "code": BACKUP_CODE,
                    "url": BACKUP_BASE_URL,
                    "model": BACKUP_MODEL,
                    "key": protect(BACKUP_KEY.encode("utf-8")),
                },
            )
            db.commit()
        finally:
            db.close()
        model_channel_service.reset_cache()
        _make_agent("test.mc-chat-agent", channel_code=BACKUP_CODE)

        mark = scalar("SELECT ISNULL(MAX(id), 0) FROM dbo.llm_call_log")
        status, events, _ = post_sse(
            client, demo_headers, {"agent_code": "test.mc-chat-agent", "input": "你好"}
        )
        assert status == 200
        assert events[-1]["event"] == "done"

        assert mock_gateway.calls, "网关未被调用"
        call = mock_gateway.calls[0]
        assert call["base_url"] == BACKUP_BASE_URL
        assert call["api_key"] == BACKUP_KEY
        assert call["model"] == BACKUP_MODEL

        log = rows(
            "SELECT channel_code, model FROM dbo.llm_call_log WHERE id > :mark ORDER BY id",
            mark=mark,
        )
        assert log and all(r["channel_code"] == BACKUP_CODE for r in log)
        assert log[-1]["model"] == BACKUP_MODEL

        message_id = events[-1]["data"]["message_id"]
        meta = scalar(
            "SELECT meta_json FROM dbo.chat_message WHERE id = :id", id=message_id
        )
        assert meta is not None and json.loads(meta)["channel_code"] == BACKUP_CODE

    def test_default_channel_chat(self, client: TestClient, demo_headers: dict, mock_gateway):
        """默认通道轮：channel_code=deepseek-main；meta_json 不含 channel_code（零漂移）。"""
        _make_agent("test.mc-def-agent")
        mark = scalar("SELECT ISNULL(MAX(id), 0) FROM dbo.llm_call_log")
        status, events, _ = post_sse(
            client, demo_headers, {"agent_code": "test.mc-def-agent", "input": "你好"}
        )
        assert status == 200
        assert events[-1]["event"] == "done"

        call = mock_gateway.calls[0]
        # 2026-10-03 环境漂移适配：base_url 断言改为读库内 deepseek-main 当前值
        # （共享库默认通道 base_url 被管理面修改过——行为断言=走该通道现配置，
        # 不再钉 settings 种子值；model_name 已由 conftest 隔离 fixture 复位）
        chan_base = scalar(
            "SELECT base_url FROM dbo.model_channel WHERE code = N'deepseek-main'"
        )
        assert call["base_url"] == (chan_base or settings.deepseek_base_url)
        assert call["api_key"] == settings.deepseek_api_key
        assert call["model"] == settings.llm_default_model  # 通道种子=settings 口径

        log = rows(
            "SELECT channel_code FROM dbo.llm_call_log WHERE id > :mark ORDER BY id", mark=mark
        )
        assert log and all(r["channel_code"] == "deepseek-main" for r in log)

        message_id = events[-1]["data"]["message_id"]
        meta = scalar("SELECT meta_json FROM dbo.chat_message WHERE id = :id", id=message_id)
        assert meta is None or "channel_code" not in json.loads(meta)

    def test_agent_model_overrides_channel(self, client: TestClient, demo_headers: dict, mock_gateway):
        """模型解析顺序：agent.model 显式非空 > channel.model_name（D10-20/D10-22 T09 部分）。"""
        _make_agent("test.mc-model-agent", model="test-mc-agent-model")
        post_sse(client, demo_headers, {"agent_code": "test.mc-model-agent", "input": "你好"})
        assert mock_gateway.calls[0]["model"] == "test-mc-agent-model"

    def test_disabled_channel_50301_no_fallback(self, client: TestClient, demo_headers: dict, mock_gateway):
        """指定通道 disabled → 50301 明确报错，不静默换路：网关零调用、零新日志行。"""
        _purge_channel("test-mc-off")
        db = SessionLocal()
        try:
            from app.core.dpapi import protect

            db.execute(
                text(
                    "INSERT INTO dbo.model_channel (code, name, provider, base_url, model_name, "
                    "key_encrypted, is_default, status) "
                    "VALUES (N'test-mc-off', N'停用通道', N'deepseek', :url, N'm', :key, 0, N'disabled')"
                ),
                {"url": BACKUP_BASE_URL, "key": protect(BACKUP_KEY.encode("utf-8"))},
            )
            db.commit()
        finally:
            db.close()
        model_channel_service.reset_cache()
        _make_agent("test.mc-off-agent", channel_code="test-mc-off")

        mark_log = scalar("SELECT ISNULL(MAX(id), 0) FROM dbo.llm_call_log")
        mark_session = scalar("SELECT ISNULL(MAX(id), 0) FROM dbo.chat_session")
        resp = client.post(
            CHAT_URL, json={"agent_code": "test.mc-off-agent", "input": "你好"}, headers=demo_headers
        )
        assert resp.status_code == 503
        assert resp.json()["code"] == 50301
        assert not mock_gateway.calls, "通道停用仍调网关=静默换路嫌疑"
        assert scalar("SELECT ISNULL(MAX(id), 0) FROM dbo.llm_call_log") == mark_log
        # 流前闸口径：不留孤儿会话
        assert scalar("SELECT ISNULL(MAX(id), 0) FROM dbo.chat_session") == mark_session

    def test_missing_channel_50301(self, client: TestClient, demo_headers: dict, mock_gateway):
        """指定通道不存在（悬挂 code）→ 50301 不静默换路。"""
        _make_agent("test.mc-ghost-agent", channel_code="test-mc-ghost")
        resp = client.post(
            CHAT_URL, json={"agent_code": "test.mc-ghost-agent", "input": "你好"}, headers=demo_headers
        )
        assert resp.status_code == 503
        assert resp.json()["code"] == 50301
        assert not mock_gateway.calls


# ---------------------------------------------------------------------------
# 3.5 调优参数（R-codex-fix B-2：回显/钳制 + 回退链与读超时接线）
# ---------------------------------------------------------------------------


class TestChannelTuningParams:
    def test_retry_plan_and_read_timeout_pure(self):
        from types import SimpleNamespace

        from app.services.chat_service import _build_retry_plan, _channel_read_timeout

        # 回退链：NULL=现行零漂移 [主,主,回退]；N → [主]*(N+1)+[回退]；越界钳 0..4
        assert _build_retry_plan("m1", "m2", None) == ["m1", "m1", "m2"]
        assert _build_retry_plan("m1", "m2", 0) == ["m1", "m2"]
        assert _build_retry_plan("m1", "m2", 2) == ["m1", "m1", "m1", "m2"]
        assert _build_retry_plan("m1", "m2", 4) == ["m1", "m1", "m1", "m1", "m1", "m2"]
        assert _build_retry_plan("m1", "m2", 9) == ["m1", "m1", "m1", "m1", "m1", "m2"], "越上界钳 4"
        assert _build_retry_plan("m1", "m2", -1) == ["m1", "m2"], "越下界钳 0"
        # 读超时：NULL/无通道 → None（网关自回退 settings）；ms→s，下限钳 1s
        assert _channel_read_timeout(None) is None
        assert _channel_read_timeout(SimpleNamespace(stream_idle_timeout_ms=None)) is None
        assert _channel_read_timeout(SimpleNamespace(stream_idle_timeout_ms=45000)) == 45.0
        assert _channel_read_timeout(SimpleNamespace(stream_idle_timeout_ms=500)) == 1.0

    def test_crud_tuning_params(self, client: TestClient, admin_headers: dict):
        """建通道带参数 → 回显；越界 422；PUT 缺省=保持、显式 null=重置平台口径。"""
        _purge_channel("test-mc-tune-bad")
        resp = client.post(
            CHANNELS_URL,
            json={
                "code": "test-mc-tune-bad", "name": "越界通道", "provider": "deepseek",
                "base_url": BACKUP_BASE_URL, "model_name": BACKUP_MODEL, "api_key": BACKUP_KEY,
                "stream_idle_timeout_ms": 999, "request_max_retries": 5,
            },
            headers=admin_headers,
        )
        assert resp.status_code == 400, "超时下限/重试上界越界须校验拒绝"
        assert resp.json()["code"] == 40001  # 自定义校验处理器：统一 400+40001

        created = _create_channel(
            client, admin_headers, "test-mc-tune",
            stream_idle_timeout_ms=45000, request_max_retries=3,
        )
        assert created["stream_idle_timeout_ms"] == 45000
        assert created["request_max_retries"] == 3

        # 缺省=保持
        resp = client.put(
            f"{CHANNELS_URL}/{created['id']}", json={"name": "调优改名"}, headers=admin_headers
        )
        data = resp.json()["data"]
        assert data["stream_idle_timeout_ms"] == 45000
        assert data["request_max_retries"] == 3

        # 显式 null=重置回平台口径（NULL）
        resp = client.put(
            f"{CHANNELS_URL}/{created['id']}",
            json={"stream_idle_timeout_ms": None, "request_max_retries": None},
            headers=admin_headers,
        )
        data = resp.json()["data"]
        assert data["stream_idle_timeout_ms"] is None
        assert data["request_max_retries"] is None

    def test_chat_wires_read_timeout(
        self, client: TestClient, demo_headers: dict, mock_gateway, admin_headers: dict
    ):
        """通道设流式超时/重试档位 → 网关收到 read_timeout（秒）；NULL 通道不传。"""
        _create_channel(
            client, admin_headers, "test-mc-tune-chat",
            stream_idle_timeout_ms=45000, request_max_retries=0,
        )
        _make_agent("test.mc-tune-agent", channel_code="test-mc-tune-chat")
        status, events, _ = post_sse(
            client, demo_headers, {"agent_code": "test.mc-tune-agent", "input": "你好"}
        )
        assert status == 200
        assert events[-1]["event"] == "done"
        call = mock_gateway.calls[0]
        assert call["read_timeout"] == 45.0, "45s 超时按秒传网关"
        assert call["base_url"] == BACKUP_BASE_URL

        # 默认通道（参数全 NULL）→ read_timeout 不传（None=网关回退 settings）
        _make_agent("test.mc-tune-def")
        status, events, _ = post_sse(
            client, demo_headers, {"agent_code": "test.mc-tune-def", "input": "你好"}
        )
        assert status == 200
        assert mock_gateway.calls[1]["read_timeout"] is None


# ---------------------------------------------------------------------------
# 4. 连通测试端点（MockTransport）
# ---------------------------------------------------------------------------


class TestChannelTestEndpoint:
    def _new_channel(self, code: str, status: str = "active") -> int:
        from app.core.dpapi import protect

        _purge_channel(code)
        db = SessionLocal()
        try:
            db.execute(
                text(
                    "INSERT INTO dbo.model_channel (code, name, provider, base_url, model_name, "
                    "key_encrypted, is_default, status) "
                    "VALUES (:code, N'探测通道', N'deepseek', :url, N'm', :key, 0, :status)"
                ),
                {
                    "code": code,
                    "url": BACKUP_BASE_URL,
                    "key": protect(BACKUP_KEY.encode("utf-8")),
                    "status": status,
                },
            )
            db.commit()
            return int(
                db.execute(
                    text("SELECT id FROM dbo.model_channel WHERE code = :code"), {"code": code}
                ).scalar()
            )
        finally:
            db.close()

    def test_probe_ok(self, client: TestClient, admin_headers: dict, monkeypatch):
        channel_id = self._new_channel("test-mc-probe-ok")
        seen: List[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, json={"data": [{"id": "m1"}]})

        monkeypatch.setattr(
            model_channel_service, "transport_override", httpx.MockTransport(handler)
        )
        resp = client.post(f"{CHANNELS_URL}/{channel_id}/test", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["ok"] is True
        assert isinstance(data["latency_ms"], int)
        assert seen and seen[0].url.path == "/v1/models"
        assert seen[0].headers["Authorization"] == f"Bearer {BACKUP_KEY}"
        row = rows(
            "SELECT status, last_test_at, last_error FROM dbo.model_channel WHERE id = :id",
            id=channel_id,
        )[0]
        assert row["status"] == "active"
        assert row["last_test_at"] is not None
        assert row["last_error"] is None

    def test_probe_auth_failed(self, client: TestClient, admin_headers: dict, monkeypatch):
        channel_id = self._new_channel("test-mc-probe-401")

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(401, json={"detail": "raw secret upstream detail"})

        monkeypatch.setattr(
            model_channel_service, "transport_override", httpx.MockTransport(handler)
        )
        resp = client.post(f"{CHANNELS_URL}/{channel_id}/test", headers=admin_headers)
        data = resp.json()["data"]
        assert data["ok"] is False
        assert data["reason"] == "密钥无效或已过期"  # 脱敏，上游原文不透出
        assert "raw secret" not in resp.text
        row = rows("SELECT status, last_error FROM dbo.model_channel WHERE id = :id", id=channel_id)[0]
        assert row["status"] == "error"
        assert row["last_error"] == "密钥无效或已过期"

    def test_probe_disabled_not_flipped(self, client: TestClient, admin_headers: dict, monkeypatch):
        """disabled 行探测成功不回写 status（管理员硬停用不被测试副作用翻盘）。"""
        channel_id = self._new_channel("test-mc-probe-off", status="disabled")
        monkeypatch.setattr(
            model_channel_service,
            "transport_override",
            httpx.MockTransport(lambda request: httpx.Response(200, json={"data": []})),
        )
        resp = client.post(f"{CHANNELS_URL}/{channel_id}/test", headers=admin_headers)
        assert resp.json()["data"]["ok"] is True
        assert scalar(
            "SELECT status FROM dbo.model_channel WHERE id = :id", id=channel_id
        ) == "disabled"


# ---------------------------------------------------------------------------
# 5. resolve_channel 缓存语义（60s TTL + reset 读穿）
# ---------------------------------------------------------------------------


class TestResolveCache:
    def test_cache_ttl_and_reset(self):
        db = SessionLocal()
        try:
            agent = db.query(model_channel_service.Agent).filter_by(code="general-agent").first()
            ctx1 = model_channel_service.resolve_channel(db, agent)
            assert ctx1.code == "deepseek-main"
            # SQL 直改（不经写路径）→ TTL 内仍读缓存
            db.execute(
                text("UPDATE dbo.model_channel SET model_name = N'test-mc-cached' WHERE code = N'deepseek-main'")
            )
            db.commit()
            ctx2 = model_channel_service.resolve_channel(db, agent)
            assert ctx2.model_name != "test-mc-cached"
            # reset 后读穿
            model_channel_service.reset_cache()
            ctx3 = model_channel_service.resolve_channel(db, agent)
            assert ctx3.model_name == "test-mc-cached"
        finally:
            db.execute(
                text("UPDATE dbo.model_channel SET model_name = :m WHERE code = N'deepseek-main'"),
                {"m": settings.llm_default_model},
            )
            db.commit()
            db.close()
            model_channel_service.reset_cache()


# ---------------------------------------------------------------------------
# 6. 用量 dim=channel 聚合（接口 vs SQL 逐字段对账）
# ---------------------------------------------------------------------------


class TestStatsChannel:
    FROM = "2026-08-20"
    TO = "2026-08-21"

    _CHANNEL_SQL = (
        "SELECT COALESCE(channel_code, N'unknown') AS [key], "
        "COUNT(*) AS calls, "
        "SUM(CASE WHEN estimated = 0 THEN COALESCE(tokens_in, 0) ELSE 0 END) AS tokens_in_real, "
        "SUM(CASE WHEN estimated = 1 THEN COALESCE(tokens_in, 0) ELSE 0 END) AS tokens_in_est, "
        "SUM(CASE WHEN estimated = 0 THEN COALESCE(tokens_out, 0) ELSE 0 END) AS tokens_out_real, "
        "SUM(CASE WHEN estimated = 1 THEN COALESCE(tokens_out, 0) ELSE 0 END) AS tokens_out_est, "
        "SUM(CASE WHEN [status] = 'error' THEN 1 ELSE 0 END) AS error_count "
        "FROM dbo.llm_call_log "
        "WHERE tenant_id = 1 "
        "AND created_at >= CAST(:frm AS datetime2) "
        "AND created_at < DATEADD(day, 1, CAST(:to AS datetime2)) "
        "GROUP BY COALESCE(channel_code, N'unknown')"
    )

    def test_dim_channel_aggregation(self, client: TestClient, admin_headers: dict):
        db = SessionLocal()
        inserted_ids: List[int] = []
        try:
            for channel_code, status, estimated, t_in, t_out in (
                ("test-mc-stat", "ok", 0, 100, 50),
                ("test-mc-stat", "error", 0, None, None),
                (None, "ok", 1, 40, 20),  # NULL → 「未知」桶
            ):
                result = db.execute(
                    text(
                        "INSERT INTO dbo.llm_call_log (tenant_id, user_id, model, channel_code, "
                        "attempt, round_no, status, estimated, tokens_in, tokens_out, created_at) "
                        "OUTPUT INSERTED.id "
                        "VALUES (1, 1, N'test-mc-model', :cc, 1, 1, :status, :est, :tin, :tout, "
                        "CAST(:ts AS datetime2))"
                    ),
                    {
                        "cc": channel_code,
                        "status": status,
                        "est": 1 if estimated else 0,
                        "tin": t_in,
                        "tout": t_out,
                        "ts": f"{self.FROM} 10:00:00",
                    },
                )
                inserted_ids.append(int(result.scalar()))
            db.commit()
        finally:
            db.close()

        try:
            resp = client.get(
                f"/api/v1/stats/usage?dim=channel&from={self.FROM}&to={self.TO}",
                headers=admin_headers,
            )
            assert resp.status_code == 200
            data = resp.json()["data"]
            assert data["dim"] == "channel"

            expected = {
                r["key"]: r for r in rows(self._CHANNEL_SQL, frm=self.FROM, to=self.TO)
            }
            actual = {r["key"]: r for r in data["rows"]}
            assert set(actual.keys()) == set(expected.keys())
            assert "test-mc-stat" in actual and "unknown" in actual
            for key, exp in expected.items():
                act = actual[key]
                for field in (
                    "calls",
                    "tokens_in_real",
                    "tokens_in_est",
                    "tokens_out_real",
                    "tokens_out_est",
                    "error_count",
                ):
                    assert int(act[field]) == int(exp[field] or 0), f"{key}.{field}"
            assert actual["unknown"]["label"] == "未知"
            assert actual["test-mc-stat"]["calls"] == 2
            assert actual["test-mc-stat"]["error_count"] == 1
        finally:
            db = SessionLocal()
            try:
                db.execute(
                    text("DELETE FROM dbo.llm_call_log WHERE id IN :ids").bindparams(
                        bindparam("ids", expanding=True)
                    ),
                    {"ids": inserted_ids},
                )
                db.commit()
            finally:
                db.close()


# ---------------------------------------------------------------------------
# 7. 双通道实证（MockTransport 分流，真实网关路径；证据落盘 logs/t09_dual_channel.log）
# ---------------------------------------------------------------------------


def _sse_body(text_out: str, t_in: int = 12, t_out: int = 6) -> str:
    chunk1 = json.dumps({"choices": [{"delta": {"content": text_out}}]}, ensure_ascii=False)
    chunk2 = json.dumps(
        {"choices": [], "usage": {"prompt_tokens": t_in, "completion_tokens": t_out}}
    )
    return f"data: {chunk1}\n\ndata: {chunk2}\n\ndata: [DONE]\n\n"


class TestDualChannelEvidence:
    def test_dual_channel_mock_transport_split(
        self, client: TestClient, demo_headers: dict, monkeypatch
    ):
        """双通道实证：默认通道与备用通道各一轮真实网关对话（httpx MockTransport
        分流），按请求 host 与 Authorization 断言走向；证据写 logs/t09_dual_channel.log。"""
        from app.core.dpapi import protect

        # 备用通道落库（密钥 DPAPI 信封，解析时内存解密透传）；先清同名残留
        _purge_channel(BACKUP_CODE)
        db = SessionLocal()
        try:
            db.execute(
                text(
                    "INSERT INTO dbo.model_channel (code, name, provider, base_url, model_name, "
                    "key_encrypted, is_default, status) "
                    "VALUES (:code, N'双通道实证备用', N'deepseek', :url, :model, :key, 0, N'active')"
                ),
                {
                    "code": BACKUP_CODE,
                    "url": BACKUP_BASE_URL,
                    "model": BACKUP_MODEL,
                    "key": protect(BACKUP_KEY.encode("utf-8")),
                },
            )
            db.commit()
        finally:
            db.close()
        model_channel_service.reset_cache()
        _make_agent("test.mc-dual-backup", channel_code=BACKUP_CODE)
        _make_agent("test.mc-dual-default")

        seen: List[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            host = request.url.host
            if host == "backup-mock.t09.local":
                return httpx.Response(
                    200, text=_sse_body("备用通道应答"), headers={"Content-Type": "text/event-stream"}
                )
            if host == "api.deepseek.com":
                return httpx.Response(
                    200, text=_sse_body("主通道应答"), headers={"Content-Type": "text/event-stream"}
                )
            return httpx.Response(500, text=f"unexpected host {host}")

        transport = httpx.MockTransport(handler)
        real_async_client = httpx.AsyncClient

        def client_factory(*args, **kwargs):
            kwargs["transport"] = transport
            return real_async_client(*args, **kwargs)

        monkeypatch.setattr(llm_gateway.httpx, "AsyncClient", client_factory)

        evidence: List[str] = []
        mark = scalar("SELECT ISNULL(MAX(id), 0) FROM dbo.llm_call_log")

        # 轮次 1：默认通道（agent 未绑 channel_code）
        status1, events1, _ = post_sse(
            client, demo_headers, {"agent_code": "test.mc-dual-default", "input": "走默认通道"}
        )
        assert status1 == 200 and events1[-1]["event"] == "done"
        text1 = "".join(e["data"]["content"] for e in events1 if e["event"] == "delta")
        assert text1 == "主通道应答"

        # 轮次 2：指定备用通道
        status2, events2, _ = post_sse(
            client, demo_headers, {"agent_code": "test.mc-dual-backup", "input": "走备用通道"}
        )
        assert status2 == 200 and events2[-1]["event"] == "done"
        text2 = "".join(e["data"]["content"] for e in events2 if e["event"] == "delta")
        assert text2 == "备用通道应答"

        # 走向断言：host 分流 + Authorization 按通道密钥
        assert len(seen) == 2
        req_default, req_backup = seen[0], seen[1]
        assert req_default.url.host == "api.deepseek.com"
        assert req_default.headers["Authorization"] == f"Bearer {settings.deepseek_api_key}"
        assert req_backup.url.host == "backup-mock.t09.local"
        assert req_backup.headers["Authorization"] == f"Bearer {BACKUP_KEY}"
        body_backup = json.loads(req_backup.content.decode("utf-8"))
        assert body_backup["model"] == BACKUP_MODEL

        logs = rows(
            "SELECT channel_code, model, status FROM dbo.llm_call_log WHERE id > :mark ORDER BY id",
            mark=mark,
        )
        assert [r["channel_code"] for r in logs] == ["deepseek-main", BACKUP_CODE]

        evidence.append("T09 双通道实证（MockTransport 分流，真实网关路径）")
        evidence.append(f"轮次1 默认通道: host={req_default.url.host} auth=Bearer <deepseek-main 密钥> "
                        f"text={text1!r} llm_call_log.channel_code={logs[0]['channel_code']}")
        evidence.append(f"轮次2 备用通道: host={req_backup.url.host} auth=Bearer <{BACKUP_CODE} 密钥> "
                        f"model={body_backup['model']} text={text2!r} llm_call_log.channel_code={logs[1]['channel_code']}")
        evidence.append("断言: host 分流一致 / Authorization 按通道密钥 / 模型名取通道 model_name / "
                        "日志 channel_code 双值核验 —— 全部 PASS")
        _LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with _LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(f"\n=== {datetime.now().isoformat(timespec='seconds')} pytest 双通道实证 ===\n")
            for line in evidence:
                fh.write(line + "\n")


# ---------------------------------------------------------------------------
# 4. 会话级通道选择（2026-09-12 / 027 DDL：新建对话可选模型通道）
# ---------------------------------------------------------------------------


USER_CHANNEL_MODEL = "test-mc-user-model"
USER_CHANNEL_URL = "https://user-pick.t09.local/v1"
USER_CHANNEL_KEY = "sk-t09-user-pick-key"


class TestUserChannelSelection:
    def _setup_channel(self, client: TestClient, admin_headers: dict, code: str) -> dict:
        created = _create_channel(
            client, admin_headers, code,
            base_url=USER_CHANNEL_URL, model_name=USER_CHANNEL_MODEL,
        )
        # api_key 换专属值便于网关透传断言
        resp = client.put(
            f"{CHANNELS_URL}/{created['id']}", json={"api_key": USER_CHANNEL_KEY},
            headers=admin_headers,
        )
        assert resp.status_code == 200, resp.text
        return resp.json()["data"]

    def test_options_endpoint(self, client: TestClient, admin_headers: dict,
                              demo_headers: dict, nochat_headers: dict):
        """通道选项端点：用户级 agent:chat 闸（无点 40301）；{items} 白名单
        （id/code/name/provider/model_name/is_default）零 base_url/零密钥回显。"""
        self._setup_channel(client, admin_headers, "test-mc-opt")

        # 无 model:manage 也无须管理权限：普通对话用户可读
        resp = client.get(f"{CHANNELS_URL}/options", headers=demo_headers)
        assert resp.status_code == 200, resp.text
        items = resp.json()["data"]  # 选项端点=裸数组（/agents/options、/experts/options 同构）
        assert isinstance(items, list) and items
        by_code = {it["code"]: it for it in items}
        assert "deepseek-main" in by_code and "test-mc-opt" in by_code
        assert by_code["deepseek-main"]["is_default"] is True
        assert by_code["test-mc-opt"]["is_default"] is False
        # 默认通道置顶（is_default desc, id asc）
        assert items[0]["code"] == "deepseek-main"
        # 白名单字段：零 base_url、零密钥材料
        assert set(by_code["test-mc-opt"].keys()) == {
            "id", "code", "name", "provider", "model_name", "is_default",
        }

        # 无 agent:chat → 40301
        resp = client.get(f"{CHANNELS_URL}/options", headers=nochat_headers)
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301

    def test_user_selected_channel_chat(self, client: TestClient, admin_headers: dict,
                                        demo_headers: dict, mock_gateway):
        """新建会话显式选通道：网关收通道 base_url/api_key/model；llm_call_log 与
        meta_json 留痕；chat_session.channel_code 落库；会话详情回显 code+name。"""
        self._setup_channel(client, admin_headers, "test-mc-user")
        model_channel_service.reset_cache()
        _make_agent("test.mc-user-pick")

        mark_session = scalar("SELECT ISNULL(MAX(id), 0) FROM dbo.chat_session")
        mark_log = scalar("SELECT ISNULL(MAX(id), 0) FROM dbo.llm_call_log")
        status, events, _ = post_sse(
            client, demo_headers,
            {"agent_code": "test.mc-user-pick", "input": "你好", "channel_code": "test-mc-user"},
        )
        assert status == 200
        assert events[-1]["event"] == "done"

        call = mock_gateway.calls[0]
        assert call["base_url"] == USER_CHANNEL_URL
        assert call["api_key"] == USER_CHANNEL_KEY
        assert call["model"] == USER_CHANNEL_MODEL

        logs = rows(
            "SELECT channel_code, model FROM dbo.llm_call_log WHERE id > :mark ORDER BY id",
            mark=mark_log,
        )
        assert logs and all(r["channel_code"] == "test-mc-user" for r in logs)
        assert logs[-1]["model"] == USER_CHANNEL_MODEL

        session_id = scalar("SELECT MAX(id) FROM dbo.chat_session")
        assert session_id > mark_session
        assert scalar(
            "SELECT channel_code FROM dbo.chat_session WHERE id = :sid", sid=session_id
        ) == "test-mc-user"

        message_id = events[-1]["data"]["message_id"]
        meta = scalar("SELECT meta_json FROM dbo.chat_message WHERE id = :id", id=message_id)
        assert meta is not None and json.loads(meta)["channel_code"] == "test-mc-user"

        # 会话详情回显（additive）：code 恒回显 + 实时 name
        resp = client.get(f"/api/v1/chat/sessions/{session_id}", headers=demo_headers)
        data = resp.json()["data"]
        assert data["channel_code"] == "test-mc-user"
        assert data["channel_name"] == "测试通道 test-mc-user"

    def test_user_selection_overrides_agent_model(self, client: TestClient, admin_headers: dict,
                                                  demo_headers: dict, mock_gateway):
        """用户显式选通道压过 agent.model（选通道即选该通道模型）；无选择时
        agent.model 优先级不受影响（由 TestChannelChat.test_agent_model_overrides_channel 覆盖）。"""
        self._setup_channel(client, admin_headers, "test-mc-user")
        model_channel_service.reset_cache()
        _make_agent("test.mc-user-model", model="test-mc-agent-model")
        mark = scalar("SELECT ISNULL(MAX(id), 0) FROM dbo.llm_call_log")
        status, events, _ = post_sse(
            client, demo_headers,
            {"agent_code": "test.mc-user-model", "input": "你好", "channel_code": "test-mc-user"},
        )
        assert status == 200 and events[-1]["event"] == "done"
        assert mock_gateway.calls[0]["model"] == USER_CHANNEL_MODEL
        logs = rows(
            "SELECT channel_code FROM dbo.llm_call_log WHERE id > :mark ORDER BY id", mark=mark
        )
        assert all(r["channel_code"] == "test-mc-user" for r in logs)

    def test_user_selected_missing_40001(self, client: TestClient, demo_headers: dict,
                                         mock_gateway):
        """手选通道不存在 → 40001（请求参数语义，区别于 agent 绑定的 50301）；
        网关零调用、不留孤儿会话。"""
        _make_agent("test.mc-user-ghost")
        mark_session = scalar("SELECT ISNULL(MAX(id), 0) FROM dbo.chat_session")
        mark_log = scalar("SELECT ISNULL(MAX(id), 0) FROM dbo.llm_call_log")
        resp = client.post(
            CHAT_URL,
            json={"agent_code": "test.mc-user-ghost", "input": "你好",
                  "channel_code": "test-mc-nope"},
            headers=demo_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        assert not mock_gateway.calls
        assert scalar("SELECT ISNULL(MAX(id), 0) FROM dbo.chat_session") == mark_session
        assert scalar("SELECT ISNULL(MAX(id), 0) FROM dbo.llm_call_log") == mark_log

    def test_user_selected_disabled_40001(self, client: TestClient, admin_headers: dict,
                                          demo_headers: dict, mock_gateway):
        """手选通道 disabled → 40001 不静默换路；停用后新建对话不可再选。"""
        created = self._setup_channel(client, admin_headers, "test-mc-user-off")
        resp = client.put(
            f"{CHANNELS_URL}/{created['id']}", json={"status": "disabled"}, headers=admin_headers
        )
        assert resp.status_code == 200
        model_channel_service.reset_cache()
        _make_agent("test.mc-user-off")

        mark_session = scalar("SELECT ISNULL(MAX(id), 0) FROM dbo.chat_session")
        resp = client.post(
            CHAT_URL,
            json={"agent_code": "test.mc-user-off", "input": "你好",
                  "channel_code": "test-mc-user-off"},
            headers=demo_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        assert not mock_gateway.calls
        assert scalar("SELECT ISNULL(MAX(id), 0) FROM dbo.chat_session") == mark_session

        # options 端点不再透出 disabled 通道
        resp = client.get(f"{CHANNELS_URL}/options", headers=demo_headers)
        codes = [it["code"] for it in resp.json()["data"]]
        assert "test-mc-user-off" not in codes

    def test_continuation_inherits_ignoring_payload(self, client: TestClient,
                                                    admin_headers: dict, demo_headers: dict,
                                                    mock_gateway):
        """续聊继承 chat_session.channel_code：payload 传别的通道/悬挂 code/不传
        均以会话持久值生效（channel_code 仅新建会话消费，同 expert_id 先例）。"""
        self._setup_channel(client, admin_headers, "test-mc-user")
        model_channel_service.reset_cache()
        _make_agent("test.mc-user-inherit")

        status, events, _ = post_sse(
            client, demo_headers,
            {"agent_code": "test.mc-user-inherit", "input": "第一轮",
             "channel_code": "test-mc-user"},
        )
        assert status == 200 and events[-1]["event"] == "done"
        session_id = scalar("SELECT MAX(id) FROM dbo.chat_session")

        # 轮 2：payload 传不存在通道 → 续聊忽略 payload，仍走会话绑定通道（不 40001）
        status, events, _ = post_sse(
            client, demo_headers,
            {"agent_code": "test.mc-user-inherit", "input": "第二轮", "session_id": session_id,
             "channel_code": "test-mc-nope"},
        )
        assert status == 200 and events[-1]["event"] == "done"
        # 轮 3：payload 不传 → 同样继承
        status, events, _ = post_sse(
            client, demo_headers,
            {"agent_code": "test.mc-user-inherit", "input": "第三轮", "session_id": session_id},
        )
        assert status == 200 and events[-1]["event"] == "done"

        assert len(mock_gateway.calls) == 3
        assert all(c["model"] == USER_CHANNEL_MODEL for c in mock_gateway.calls)
        assert all(c["base_url"] == USER_CHANNEL_URL for c in mock_gateway.calls)
        assert scalar(
            "SELECT channel_code FROM dbo.chat_session WHERE id = :sid", sid=session_id
        ) == "test-mc-user"
