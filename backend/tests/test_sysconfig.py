"""系统设置测试（迭代 10 / T04，契约 §7.6 + D10-18 热生效）。

覆盖：
- GET /configs 分组列表（4 种子 KV 在列，统一信封）
- PUT 更新 + 审计 config.update（detail 含旧值→新值）
- 类型校验 40001（int/bool/json 误值不进库不进缓存；string 任意值放行）
- 热生效：同进程改值后 get_config(key, default) 立即读新值（禁重启，D10-18）
- POST 创建 + UQ 冲突 40901 + DELETE 删除（审计 config.create/config.delete）
- 种子管控 4 键禁删 40001
- 无 config:manage 点 → 40301；不存在键 → 40401

隔离口径：测试键一律 group_code='test'；用例前后清 test 组行 + reset_cache；
config.* 审计行会话结束清理（种子铁律延伸——config.* 本期仅测试/演练产生）；
管控键改值用例 finally 恢复种子值（check_seed 207/207 不翻绿）。
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import text

from app.core.database import SessionLocal
from app.services import sys_config_service

_TEST_GROUP = "test"
_SEED_KEY = "command.confirm_expire_hours"
_SEED_GROUP = "command"
_SEED_VALUE = "24"

PROTECTED = (
    ("command", "command.confirm_expire_hours"),
    ("scope", "data_scope.enforce"),
    ("skill", "skill.upload_max_mb"),
    ("skill", "skill.zip_max_entries"),
)


def _cleanup_test_rows() -> None:
    """清 test 组配置行并复位进程内缓存（用例级隔离）。"""
    db = SessionLocal()
    try:
        db.execute(
            text("DELETE FROM dbo.sys_config WHERE tenant_id = 1 AND group_code = :g"),
            {"g": _TEST_GROUP},
        )
        db.commit()
    finally:
        db.close()
    sys_config_service.reset_cache()


@pytest.fixture(autouse=True)
def config_isolation():
    _cleanup_test_rows()
    yield
    _cleanup_test_rows()


@pytest.fixture(scope="session", autouse=True)
def cleanup_config_test_data():
    """会话结束清理 config.* 审计行（本期仅测试/演练产生，种子铁律延伸）。"""
    yield
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM dbo.audit_log WHERE action LIKE N'config.%'"))
        db.commit()
    finally:
        db.close()


def _audit_rows(action: str, target: str) -> list:
    db = SessionLocal()
    try:
        return db.execute(
            text(
                "SELECT detail_json FROM dbo.audit_log "
                "WHERE action = :a AND target = :t ORDER BY id"
            ),
            {"a": action, "t": target},
        ).all()
    finally:
        db.close()


def _db_value(group: str, key: str):
    db = SessionLocal()
    try:
        return db.execute(
            text(
                "SELECT cfg_value FROM dbo.sys_config "
                "WHERE tenant_id = 1 AND group_code = :g AND cfg_key = :k"
            ),
            {"g": group, "k": key},
        ).scalar()
    finally:
        db.close()


# ---------------------------------------------------------------------------
# GET /configs：分组列表
# ---------------------------------------------------------------------------


def test_list_configs_grouped(client, admin_headers):
    resp = client.get("/api/v1/configs", headers=admin_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["code"] == 0 and body["message"] == "ok"
    groups = {g["group_code"]: g["items"] for g in body["data"]}
    # 4 种子 KV 分组落位（009 种子 ⑤）
    assert groups["command"][0]["cfg_key"] == "command.confirm_expire_hours"
    assert groups["command"][0]["cfg_value"] == "24"
    assert groups["command"][0]["value_type"] == "int"
    assert groups["scope"][0]["cfg_key"] == "data_scope.enforce"
    assert {i["cfg_key"] for i in groups["skill"]} == {
        "skill.upload_max_mb",
        "skill.zip_max_entries",
    }
    # items 元素字段与契约 §7.6 一致
    item = groups["command"][0]
    assert set(item) == {
        "cfg_key", "cfg_value", "value_type", "description", "updated_by", "updated_at",
    }


# ---------------------------------------------------------------------------
# PUT 更新 + 审计（旧值→新值）
# ---------------------------------------------------------------------------


def test_update_config_and_audit(client, admin_headers):
    try:
        resp = client.put(
            f"/api/v1/configs/{_SEED_GROUP}/{_SEED_KEY}",
            json={"cfg_value": "48"},
            headers=admin_headers,
        )
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["cfg_value"] == "48" and data["value_type"] == "int"
        assert data["updated_by"] == 1  # admin
        assert _db_value(_SEED_GROUP, _SEED_KEY) == "48"
        # 审计 config.update：detail 含旧值→新值
        rows = _audit_rows("config.update", f"{_SEED_GROUP}:{_SEED_KEY}")
        assert rows, "config.update 审计行缺失"
        detail = json.loads(rows[-1][0])
        assert detail["old_value"] == "24" and detail["new_value"] == "48"
    finally:
        # 恢复种子值（check_seed 铁律）
        client.put(
            f"/api/v1/configs/{_SEED_GROUP}/{_SEED_KEY}",
            json={"cfg_value": _SEED_VALUE},
            headers=admin_headers,
        )
        sys_config_service.reset_cache()


# ---------------------------------------------------------------------------
# 类型校验（A3④：误值不进库不进缓存）
# ---------------------------------------------------------------------------


def test_type_validation_int(client, admin_headers):
    resp = client.put(
        f"/api/v1/configs/{_SEED_GROUP}/{_SEED_KEY}",
        json={"cfg_value": "abc"},
        headers=admin_headers,
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == 40001
    assert _db_value(_SEED_GROUP, _SEED_KEY) == _SEED_VALUE  # 误值不进库
    # 误值不进缓存：get_config 仍读旧值
    assert sys_config_service.get_config(_SEED_KEY) == 24


def test_type_validation_bool_json_string(client, admin_headers):
    # 建三种类型测试键
    for key, value, vtype in (
        ("test.bool_flag", "true", "bool"),
        ("test.json_obj", '{"a": 1}', "json"),
        ("test.plain", "hello", "string"),
    ):
        resp = client.post(
            "/api/v1/configs",
            json={
                "group_code": _TEST_GROUP, "cfg_key": key,
                "cfg_value": value, "value_type": vtype,
            },
            headers=admin_headers,
        )
        assert resp.status_code == 200, resp.text
    # bool 误值 → 40001
    resp = client.put(
        f"/api/v1/configs/{_TEST_GROUP}/test.bool_flag",
        json={"cfg_value": "maybe"},
        headers=admin_headers,
    )
    assert resp.status_code == 400 and resp.json()["code"] == 40001
    assert _db_value(_TEST_GROUP, "test.bool_flag") == "true"
    # json 误值 → 40001
    resp = client.put(
        f"/api/v1/configs/{_TEST_GROUP}/test.json_obj",
        json={"cfg_value": "{broken"},
        headers=admin_headers,
    )
    assert resp.status_code == 400 and resp.json()["code"] == 40001
    assert _db_value(_TEST_GROUP, "test.json_obj") == '{"a": 1}'
    # bool 合法值（大小写不敏感）→ 放行
    resp = client.put(
        f"/api/v1/configs/{_TEST_GROUP}/test.bool_flag",
        json={"cfg_value": "OFF"},
        headers=admin_headers,
    )
    assert resp.status_code == 200
    assert sys_config_service.get_config("test.bool_flag") is False
    # string 任意值放行
    resp = client.put(
        f"/api/v1/configs/{_TEST_GROUP}/test.plain",
        json={"cfg_value": "any thing 123!"},
        headers=admin_headers,
    )
    assert resp.status_code == 200


def test_create_bad_value_type_rejected(client, admin_headers):
    resp = client.post(
        "/api/v1/configs",
        json={
            "group_code": _TEST_GROUP, "cfg_key": "test.bad",
            "cfg_value": "1", "value_type": "float",
        },
        headers=admin_headers,
    )
    assert resp.status_code == 400 and resp.json()["code"] == 40001
    assert _db_value(_TEST_GROUP, "test.bad") is None


# ---------------------------------------------------------------------------
# 热生效（D10-18）：同进程改值后 get_config 立即读新值
# ---------------------------------------------------------------------------


def test_hot_reload_get_config(client, admin_headers):
    resp = client.post(
        "/api/v1/configs",
        json={
            "group_code": _TEST_GROUP, "cfg_key": "test.hot",
            "cfg_value": "10", "value_type": "int",
        },
        headers=admin_headers,
    )
    assert resp.status_code == 200
    # 首次读：查库回填缓存，按 int 解析
    assert sys_config_service.get_config("test.hot") == 10
    # 经 API 改值（另一请求/另一会话），同进程读取方立即得新值（禁重启）
    resp = client.put(
        f"/api/v1/configs/{_TEST_GROUP}/test.hot",
        json={"cfg_value": "99"},
        headers=admin_headers,
    )
    assert resp.status_code == 200
    assert sys_config_service.get_config("test.hot") == 99
    # default 语义：缺键返回 default；显式 db 会话同口径
    assert sys_config_service.get_config("test.missing", default=7) == 7
    assert sys_config_service.get_config("test.missing") is None
    db = SessionLocal()
    try:
        assert sys_config_service.get_config("test.hot", db=db) == 99
    finally:
        db.close()
    # 删除后缓存亦失效 → 回退 default
    resp = client.delete(f"/api/v1/configs/{_TEST_GROUP}/test.hot", headers=admin_headers)
    assert resp.status_code == 200
    assert sys_config_service.get_config("test.hot", default="gone") == "gone"


def test_get_config_seed_hot_read_for_t07(client, admin_headers):
    """T07 对接契约实证：get_config('command.confirm_expire_hours', 24) 语义冻结。"""
    assert sys_config_service.get_config(_SEED_KEY, 24) == 24
    try:
        client.put(
            f"/api/v1/configs/{_SEED_GROUP}/{_SEED_KEY}",
            json={"cfg_value": "1"},
            headers=admin_headers,
        )
        assert sys_config_service.get_config(_SEED_KEY, 24) == 1
    finally:
        client.put(
            f"/api/v1/configs/{_SEED_GROUP}/{_SEED_KEY}",
            json={"cfg_value": _SEED_VALUE},
            headers=admin_headers,
        )
        sys_config_service.reset_cache()


# ---------------------------------------------------------------------------
# POST 创建 / UQ 冲突 / DELETE 删除
# ---------------------------------------------------------------------------


def test_create_conflict_and_delete(client, admin_headers):
    payload = {
        "group_code": _TEST_GROUP,
        "cfg_key": "test.crud",
        "cfg_value": "v1",
        "value_type": "string",
        "description": "CRUD 用例",
    }
    resp = client.post("/api/v1/configs", json=payload, headers=admin_headers)
    assert resp.status_code == 200
    assert resp.json()["data"]["description"] == "CRUD 用例"
    # 审计 config.create
    rows = _audit_rows("config.create", f"{_TEST_GROUP}:test.crud")
    assert rows and json.loads(rows[-1][0])["new_value"] == "v1"
    # UQ(tenant, group, key) 冲突 → 40901
    resp = client.post("/api/v1/configs", json=payload, headers=admin_headers)
    assert resp.status_code == 409
    assert resp.json()["code"] == 40901
    # 删除 → deleted:true + 审计 config.delete
    resp = client.delete(f"/api/v1/configs/{_TEST_GROUP}/test.crud", headers=admin_headers)
    assert resp.status_code == 200
    assert resp.json()["data"] == {"deleted": True}
    rows = _audit_rows("config.delete", f"{_TEST_GROUP}:test.crud")
    assert rows and json.loads(rows[-1][0])["old_value"] == "v1"
    assert _db_value(_TEST_GROUP, "test.crud") is None


# ---------------------------------------------------------------------------
# 种子管控 4 键禁删（40001）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("group,key", PROTECTED)
def test_protected_keys_delete_forbidden(client, admin_headers, group, key):
    resp = client.delete(f"/api/v1/configs/{group}/{key}", headers=admin_headers)
    assert resp.status_code == 400
    assert resp.json()["code"] == 40001
    assert _db_value(group, key) is not None  # 行仍在库


# ---------------------------------------------------------------------------
# 权限与存在性
# ---------------------------------------------------------------------------


def test_no_permission_40301(client, noperm_headers):
    resp = client.get("/api/v1/configs", headers=noperm_headers)
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301
    resp = client.post(
        "/api/v1/configs",
        json={"group_code": _TEST_GROUP, "cfg_key": "test.x", "cfg_value": "1"},
        headers=noperm_headers,
    )
    assert resp.status_code == 403 and resp.json()["code"] == 40301


def test_not_found_40401(client, admin_headers):
    resp = client.put(
        f"/api/v1/configs/{_TEST_GROUP}/test.void",
        json={"cfg_value": "1"},
        headers=admin_headers,
    )
    assert resp.status_code == 404 and resp.json()["code"] == 40401
    resp = client.delete(f"/api/v1/configs/{_TEST_GROUP}/test.void", headers=admin_headers)
    assert resp.status_code == 404 and resp.json()["code"] == 40401
