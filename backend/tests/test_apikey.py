"""迭代 10 / T13：API 密钥用例（R10-14，契约 §7.8，D10-19）。

验收口径 ↔ 用例映射：
- 签发返明文一次 / 列表零回显 / 哈希落库核验 —— TestIssueAndEcho
  （响应仅 {id, api_key}；列表九字段无 api_key/key_hash；库内 key_hash=SHA-256 hex、
  key_prefix=明文前 12 字符；同名 40901；manage 端点权限闸 40301/未认证 40102）
- scope 越权勾选 40001 —— TestScopeValidation（不存在权限点 / 超创建人实时权限 /
  子集放行；受限用户 test.apikeymgr 仅持 apikey:manage）
- Key 调用成功 + api.call 审计 + call_count 递增 / scope 外 40301 —— TestKeyChannel
  （空 scope=全收缩 40301；无效 Key 40102；audit detail 零密钥材料）
- 吊销与过期 40102 —— TestRevokeExpire（吊销幂等返现态；不存在 40401；
  过期用例直接改库 expire_at，避免 API 语义预设）
- JWT 优先口径 —— TestJwtPriority（并存 Bearer 有效+Key 吊销 → 200 走 JWT；
  Bearer 无效+Key 有效 → 40102 不回退）
- 通用桶限流 ak:{id} 键（附录 B 第 4 条）—— TestRateLimit（阈值 monkeypatch=1，
  首放次拒 42901）

清理（conftest 零改动铁律）：模块级水位线——开局自愈合清 test.t13.% 残留行，
模块末删水位后 api_key 行与 apikey.*/api.call 审计行；测试用户 test.apikeymgr /
角色 r_testapikey 随 conftest cleanup_test_data 会话级回收（api_key.created_by
无 FK，模块末已清行，无悬挂引用）。
"""
from __future__ import annotations

import hashlib
import json

import pytest
from sqlalchemy import text

from app.core.config import settings
from app.core.database import SessionLocal
from tests.conftest import _ensure_test_user_with_role, clear_redis_keys, login

KEY_URL = "/api/v1/api-keys"
_NAME_LIKE = "test.t13.%"


@pytest.fixture(scope="module", autouse=True)
def _waterline():
    """模块级水位线：开局自愈合清理 + 模块末删水位后行（并行 worker 零交叉——
    api_key 表与 apikey.*/api.call 动作仅本任务写入）。"""
    db = SessionLocal()
    try:
        # 自愈合：前次中断残留的 test.t13.% 行（UQ(tenant_id,name) 防重名撞 40901）
        db.execute(
            text("DELETE FROM dbo.api_key WHERE name LIKE N'test.t13.%'")
        )
        db.execute(
            text(
                "DELETE FROM dbo.audit_log WHERE action IN "
                "(N'apikey.create', N'apikey.revoke', N'api.call')"
            )
        )
        db.commit()
        mark_key = db.execute(text("SELECT ISNULL(MAX(id), 0) FROM dbo.api_key")).scalar()
        mark_audit = db.execute(text("SELECT ISNULL(MAX(id), 0) FROM dbo.audit_log")).scalar()
    finally:
        db.close()
    yield
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM dbo.api_key WHERE id > :m"), {"m": mark_key})
        db.execute(
            text(
                "DELETE FROM dbo.audit_log WHERE id > :m AND action IN "
                "(N'apikey.create', N'apikey.revoke', N'api.call')"
            ),
            {"m": mark_audit},
        )
        db.commit()
    finally:
        db.close()


@pytest.fixture(scope="module")
def apikeymgr_headers(client) -> dict:
    """持 apikey:manage 的受限用户（r_testapikey：menu:app+apikey:manage；
    scope 越权勾选 40001 用——创建人实时权限为子集判定基准）。"""
    _ensure_test_user_with_role(
        "r_testapikey", "测试-密钥管理", ["menu:app", "apikey:manage"],
        "test.apikeymgr", "测试密钥管理",
    )
    token = login(client, "test.apikeymgr", "Test@1234")["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _create_key(client, headers: dict, name: str, scope: list, expire_at: str = None) -> dict:
    body: dict = {"name": name, "scope": scope}
    if expire_at is not None:
        body["expire_at"] = expire_at
    resp = client.post(KEY_URL, json=body, headers=headers)
    assert resp.status_code == 200, f"签发失败：{resp.text}"
    return resp.json()["data"]


def _db_one(sql: str, params: dict):
    db = SessionLocal()
    try:
        return db.execute(text(sql), params).first()
    finally:
        db.close()


class TestIssueAndEcho:
    """签发返明文一次 / 列表零回显 / 哈希落库 / 管理面权限闸。"""

    def test_create_returns_plaintext_once_and_db_stores_hash_only(self, client, admin_headers):
        data = _create_key(client, admin_headers, "test.t13.echo", ["apikey:manage"])
        plaintext = data["api_key"]
        # 契约 §7.8：签发响应={id, api_key:'m10ak_…'}，明文仅本次返回
        assert set(data.keys()) == {"id", "api_key"}
        assert plaintext.startswith("m10ak_")
        assert len(plaintext) == 6 + 43  # m10ak_ + token_urlsafe(32)
        # 哈希落库核验：key_hash=SHA-256(明文) hex；key_prefix=明文前 12 字符；零明文材料
        row = _db_one(
            "SELECT key_prefix, key_hash, scope_json, status, call_count, expire_at "
            "FROM dbo.api_key WHERE id = :i",
            {"i": data["id"]},
        )
        assert row[0] == plaintext[:12]
        assert row[1] == hashlib.sha256(plaintext.encode("utf-8")).hexdigest()
        assert row[1] != plaintext
        assert json.loads(row[2]) == ["apikey:manage"]
        assert row[3] == "active"
        assert row[4] == 0
        assert row[5] is None

    def test_list_zero_echo(self, client, admin_headers):
        data = _create_key(
            client, admin_headers, "test.t13.list", ["apikey:manage"],
            expire_at="2099-01-01T00:00:00Z",
        )
        resp = client.get(KEY_URL, headers=admin_headers)
        assert resp.status_code == 200, resp.text
        items = resp.json()["data"]
        item = next(i for i in items if i["id"] == data["id"])
        # 契约 §7.8 列表九字段；哈希/明文零回显
        assert set(item.keys()) == {
            "id", "name", "key_prefix", "scope", "expire_at", "status",
            "last_used_at", "call_count", "created_at",
        }
        assert item["key_prefix"] == data["api_key"][:12]
        assert item["scope"] == ["apikey:manage"]
        assert item["expire_at"] == "2099-01-01T00:00:00.000Z"  # aware 输入归一 naive UTC 输出
        assert item["last_used_at"] is None
        assert data["api_key"] not in json.dumps(items, ensure_ascii=False)

    def test_name_unique_40901(self, client, admin_headers):
        _create_key(client, admin_headers, "test.t13.dup", ["apikey:manage"])
        resp = client.post(
            KEY_URL, json={"name": "test.t13.dup", "scope": ["apikey:manage"]},
            headers=admin_headers,
        )
        assert resp.status_code == 409
        assert resp.json()["code"] == 40901

    def test_manage_endpoints_require_perm(self, client, noperm_headers):
        resp = client.get(KEY_URL, headers=noperm_headers)
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301
        anon = client.get(KEY_URL)
        assert anon.status_code == 401
        assert anon.json()["code"] == 40102


class TestScopeValidation:
    """scope 元素须为存在权限点且 ⊆ 创建人实时权限（越权勾选 40001）。"""

    def test_overgrant_40001(self, client, apikeymgr_headers):
        # test.apikeymgr 仅持 apikey:manage，勾选 agent:chat 越权
        resp = client.post(
            KEY_URL,
            json={"name": "test.t13.over", "scope": ["apikey:manage", "agent:chat"]},
            headers=apikeymgr_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_unknown_permission_40001(self, client, apikeymgr_headers):
        resp = client.post(
            KEY_URL,
            json={"name": "test.t13.unknown", "scope": ["perm:not-exist"]},
            headers=apikeymgr_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_subset_ok(self, client, apikeymgr_headers):
        data = _create_key(client, apikeymgr_headers, "test.t13.subset", ["apikey:manage"])
        assert data["api_key"].startswith("m10ak_")


class TestKeyChannel:
    """X-API-Key 鉴权通道：成功调用计量+审计；scope 收缩语义；无效 Key 40102。"""

    def test_key_call_success_audit_and_callcount(self, client, admin_headers):
        data = _create_key(client, admin_headers, "test.t13.call", ["apikey:manage"])
        key = data["api_key"]
        for expected in (1, 2):
            resp = client.get(KEY_URL, headers={"X-API-Key": key})
            assert resp.status_code == 200, resp.text
            row = _db_one(
                "SELECT call_count, last_used_at FROM dbo.api_key WHERE id = :i",
                {"i": data["id"]},
            )
            assert row[0] == expected          # 行级计数逐次递增
            assert row[1] is not None          # last_used_at 已写
        # api.call 审计逐调用留痕（target=path，detail 含 apikey_id 且零密钥材料）
        db = SessionLocal()
        try:
            calls = db.execute(
                text(
                    "SELECT target, detail_json FROM dbo.audit_log "
                    "WHERE action = N'api.call' AND detail_json LIKE :p ORDER BY id"
                ),
                {"p": f'%"apikey_id": {data["id"]},%'},
            ).all()
        finally:
            db.close()
        assert len(calls) == 2
        assert all(c[0] == "/api/v1/api-keys" for c in calls)
        for _target, detail in calls:
            assert key not in (detail or "")
            assert hashlib.sha256(key.encode("utf-8")).hexdigest() not in (detail or "")

    def test_scope_outside_40301(self, client, admin_headers):
        # scope={apikey:manage}（admin 实时权限 ⊇ scope）→ 调 role:manage 端点越 scope
        data = _create_key(client, admin_headers, "test.t13.outside", ["apikey:manage"])
        resp = client.get("/api/v1/roles", headers={"X-API-Key": data["api_key"]})
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301

    def test_empty_scope_fully_shrunk_40301(self, client, admin_headers):
        # scope 是收缩不是扩大：空 scope → permissions=∅ → 一切持点端点 40301
        data = _create_key(client, admin_headers, "test.t13.emptyscope", [])
        resp = client.get(KEY_URL, headers={"X-API-Key": data["api_key"]})
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301

    def test_invalid_key_40102(self, client):
        resp = client.get(KEY_URL, headers={"X-API-Key": "m10ak_" + "x" * 43})
        assert resp.status_code == 401
        assert resp.json()["code"] == 40102


class TestRevokeExpire:
    """吊销/过期即 40102（与令牌无效同码）。"""

    def test_revoke_then_40102(self, client, admin_headers):
        data = _create_key(client, admin_headers, "test.t13.revoke", ["apikey:manage"])
        resp = client.post(f"{KEY_URL}/{data['id']}/revoke", headers=admin_headers)
        assert resp.status_code == 200, resp.text
        row = resp.json()["data"]
        assert row["status"] == "revoked"
        assert "api_key" not in row and "key_hash" not in row  # 吊销响应同零回显
        use = client.get(KEY_URL, headers={"X-API-Key": data["api_key"]})
        assert use.status_code == 401
        assert use.json()["code"] == 40102
        # 审计 apikey.revoke 留痕
        audit = _db_one(
            "SELECT action, target FROM dbo.audit_log "
            "WHERE action = N'apikey.revoke' AND target = :t",
            {"t": f"apikey:{data['id']}"},
        )
        assert audit is not None

    def test_revoke_not_found_40401(self, client, admin_headers):
        resp = client.post(f"{KEY_URL}/999999/revoke", headers=admin_headers)
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401

    def test_expired_40102(self, client, admin_headers):
        data = _create_key(client, admin_headers, "test.t13.expire", ["apikey:manage"])
        db = SessionLocal()
        try:
            db.execute(
                text(
                    "UPDATE dbo.api_key SET expire_at = DATEADD(second, -5, SYSUTCDATETIME()) "
                    "WHERE id = :i"
                ),
                {"i": data["id"]},
            )
            db.commit()
        finally:
            db.close()
        resp = client.get(KEY_URL, headers={"X-API-Key": data["api_key"]})
        assert resp.status_code == 401
        assert resp.json()["code"] == 40102


class TestJwtPriority:
    """JWT 优先口径（D10-19）：两头并存以 JWT 为准，JWT 失败不回退 Key 通道。"""

    def test_bearer_wins_when_both_present(self, client, admin_headers):
        data = _create_key(client, admin_headers, "test.t13.jwtwin", ["apikey:manage"])
        client.post(f"{KEY_URL}/{data['id']}/revoke", headers=admin_headers)
        # 有效 Bearer + 已吊销 Key 并存 → 200（Key 通道未被咨询，否则 40102）
        resp = client.get(
            KEY_URL,
            headers={
                "Authorization": admin_headers["Authorization"],
                "X-API-Key": data["api_key"],
            },
        )
        assert resp.status_code == 200, resp.text

    def test_invalid_bearer_no_fallback_to_key(self, client, admin_headers):
        data = _create_key(client, admin_headers, "test.t13.jwtnofb", ["apikey:manage"])
        # 无效 Bearer + 有效 Key 并存 → 40102（走 JWT 且失败，不回退）
        resp = client.get(
            KEY_URL,
            headers={
                "Authorization": "Bearer invalid.token.here",
                "X-API-Key": data["api_key"],
            },
        )
        assert resp.status_code == 401
        assert resp.json()["code"] == 40102


class TestUniformFailureMessage:
    """AK-07：失败文案不泄露 Key 存在性——伪造/吊销/过期 Key 同码同文案 40102。"""

    def test_forged_and_revoked_responses_identical(self, client, admin_headers):
        data = _create_key(client, admin_headers, "test.t13.uniform", ["apikey:manage"])
        client.post(f"{KEY_URL}/{data['id']}/revoke", headers=admin_headers)
        forged = client.get(KEY_URL, headers={"X-API-Key": "m10ak_" + "y" * 43})
        revoked = client.get(KEY_URL, headers={"X-API-Key": data["api_key"]})
        # 三要素逐字一致：status_code / body code / body message
        assert forged.status_code == revoked.status_code == 401
        assert forged.json()["code"] == revoked.json()["code"] == 40102
        assert forged.json()["message"] == revoked.json()["message"]


class TestRateLimit:
    """通用限流桶 ak:{id} 键（附录 B 第 4 条）：阈值复用 api_rate_limit_per_minute。"""

    def test_ak_bucket_42901(self, client, admin_headers, monkeypatch):
        data = _create_key(client, admin_headers, "test.t13.ratelimit", ["apikey:manage"])
        bucket = f"rl:api:ak:{data['id']}"
        clear_redis_keys(bucket)
        monkeypatch.setattr(settings, "api_rate_limit_per_minute", 1)
        try:
            first = client.get(KEY_URL, headers={"X-API-Key": data["api_key"]})
            assert first.status_code == 200, first.text
            second = client.get(KEY_URL, headers={"X-API-Key": data["api_key"]})
            assert second.status_code == 429
            assert second.json()["code"] == 42901
        finally:
            clear_redis_keys(bucket)
