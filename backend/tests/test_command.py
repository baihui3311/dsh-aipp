"""受控命令测试（迭代 10 / T07，R10-07/R10-08，契约 §7.5）。

覆盖（验收标准逐条）：
- 状态机全路径：draft → confirmed → executed / failed / cancelled（+超时扫描）
- 重复 confirm 不重放：demo_write_target 行数不变断言 + 直返首次结果
- token 缺失/不匹配 → 40001（CSRF 等价口径，D10-17：Bearer 架构无 Cookie 会话，
  X-Confirm-Token 一次性票据=语义等价，本文件用例即 PRD A2④「CSRF 缺失被拒」验收记录）
- 非发起人 confirm/cancel → 40301；无 command:confirm 点 → 40301
- 超时 → 40901；已取消 → 40901
- 白名单外 scene → 40001（起草期+执行期双闸，D10-24）
- expire 扫描：draft/confirmed 超期 → cancelled + 审计 command.expire；fresh 行不动
- 幂等双保险：idempotency_key UNIQUE（撞键 IntegrityError + 服务层查重直返）
  + 状态机 CAS（影响行数 1→0 机器断言）
- 超时小时数热读（D10-18/T04 联动闭合）：PUT 写路径改 sys_config → get_config
  即读新值 → 新起草 expire_at 即变
- 两模块联动实证（A1① 素材）：test_client 直改超时值 → expire_stale_drafts
  行为即变，全程落 logs/t07_linkage.log

造数口径：draft 一律经 command_service.create_draft（无公开 draft API，§7.5）；
发起人=demo（command:confirm 于 2026-10-03 从 r_user 收回，本模块经
demo_cmd_confirm_tmp 模块级临时授予、测后撤销，不污染种子）；admin=持点非发起人。
清理口径：模块级水位线（write_command/demo_write_target/audit_log command.*）
+ sys_config 原值恢复，种子铁律零污染。
"""
from __future__ import annotations

import json
import os
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.database import SessionLocal, utcnow
from app.models.command import WriteCommand
from app.services import command_executor, command_service
from app.services.scheduler_service import SchedulerService


@pytest.fixture(scope="module", autouse=True)
def demo_cmd_confirm_tmp():
    """2026-10-03 口径：command:confirm 已从 r_user 收回（业务用户只持企业应用态）。
    本模块专测受控命令链——模块级临时授予、测后撤销，不污染 009 种子口径。"""
    db = SessionLocal()
    try:
        db.execute(text(
            "INSERT INTO dbo.sys_role_permission (role_id, permission_id) "
            "SELECT r.id, p.id FROM dbo.sys_role r, dbo.sys_permission p "
            "WHERE r.tenant_id = 1 AND r.code = N'r_user' "
            "  AND p.code = N'command:confirm' "
            "  AND NOT EXISTS (SELECT 1 FROM dbo.sys_role_permission x "
            "    WHERE x.role_id = r.id AND x.permission_id = p.id)"))
        db.commit()
    finally:
        db.close()
    yield
    db = SessionLocal()
    try:
        db.execute(text(
            "DELETE rp FROM dbo.sys_role_permission rp "
            "JOIN dbo.sys_role r ON r.id = rp.role_id "
            "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
            "WHERE r.code = N'r_user' AND p.code = N'command:confirm'"))
        db.commit()
    finally:
        db.close()

DEMO_SCENE = "demo.report_write"
WO_PREFIX = "TEST-WO-"


# ---------------------------------------------------------------------------
# 模块级辅助与水位线清理
# ---------------------------------------------------------------------------


def _scalar(sql: str, **params):
    db = SessionLocal()
    try:
        return db.execute(text(sql), params).scalar()
    finally:
        db.close()


def _user_id(username: str) -> int:
    return int(_scalar("SELECT id FROM dbo.sys_user WHERE username = :u", u=username))


def _bust_config_cache() -> None:
    """SQL 直改 sys_config 后强制读穿（T04 reset_cache，同 security_service 先例）。

    注意：正规写路径=PUT /configs/{group}/{key}（同事务落库+缓存即失效），
    本函数仅服务测试内 SQL 直改场景。
    """
    from app.services import sys_config_service

    sys_config_service.reset_cache()


def _make_draft(created_by: int, *, scene: str = DEMO_SCENE, params: dict | None = None,
                idempotency_key: str | None = None) -> dict:
    """服务层起草（内部入口，无公开 API）；返回含 confirm_token 的草稿视图。"""
    db = SessionLocal()
    try:
        return command_service.create_draft(
            db,
            scene_code=scene,
            params=params or {"work_order_no": f"{WO_PREFIX}001", "qty": 5,
                              "remark": "测试写入"},
            created_by=created_by,
            agent_code="test.agent",
            idempotency_key=idempotency_key,
        )
    finally:
        db.close()


def _get_row(pk: int) -> WriteCommand:
    db = SessionLocal()
    try:
        cmd = db.get(WriteCommand, int(pk))
        db.expunge(cmd)
        return cmd
    finally:
        db.close()


def _target_count(work_order_no: str) -> int:
    return int(_scalar(
        "SELECT COUNT(*) FROM dbo.demo_write_target WHERE work_order_no = :wo",
        wo=work_order_no))


def _audit_actions(command_id: str) -> list:
    db = SessionLocal()
    try:
        rows = db.execute(
            text("SELECT action FROM dbo.audit_log WHERE target = :t ORDER BY id"),
            {"t": command_id},
        ).all()
        return [r[0] for r in rows]
    finally:
        db.close()


def _set_expire_at(pk: int, dt) -> None:
    db = SessionLocal()
    try:
        db.execute(text("UPDATE dbo.write_command SET expire_at = :dt WHERE id = :id"),
                   {"dt": dt, "id": int(pk)})
        db.commit()
    finally:
        db.close()


def _set_status(pk: int, status: str) -> None:
    db = SessionLocal()
    try:
        db.execute(text("UPDATE dbo.write_command SET status = :s WHERE id = :id"),
                   {"s": status, "id": int(pk)})
        db.commit()
    finally:
        db.close()


@pytest.fixture(scope="module", autouse=True)
def command_test_watermark():
    """模块级水位线清理 + sys_config 原值恢复（种子铁律）。"""
    mark_wc = int(_scalar("SELECT ISNULL(MAX(id), 0) FROM dbo.write_command"))
    mark_dwt = int(_scalar("SELECT ISNULL(MAX(id), 0) FROM dbo.demo_write_target"))
    mark_audit = int(_scalar("SELECT ISNULL(MAX(id), 0) FROM dbo.audit_log"))
    original_cfg = _scalar(
        "SELECT cfg_value FROM dbo.sys_config WHERE tenant_id = 1 "
        "AND group_code = N'command' AND cfg_key = N'command.confirm_expire_hours'")
    yield
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM dbo.write_command WHERE id > :m"), {"m": mark_wc})
        db.execute(
            text("DELETE FROM dbo.demo_write_target WHERE id > :m "
                 "AND work_order_no LIKE N'TEST-WO-%'"), {"m": mark_dwt})
        db.execute(
            text("DELETE FROM dbo.audit_log WHERE id > :m AND action LIKE N'command.%'"),
            {"m": mark_audit})
        # 热读/联动用例经 PUT 写路径产生的 config.update 审计（target=本键）一并清
        db.execute(
            text("DELETE FROM dbo.audit_log WHERE id > :m AND action = N'config.update' "
                 "AND target = N'command:command.confirm_expire_hours'"),
            {"m": mark_audit})
        if original_cfg is not None:
            db.execute(
                text("UPDATE dbo.sys_config SET cfg_value = :v WHERE tenant_id = 1 "
                     "AND group_code = N'command' "
                     "AND cfg_key = N'command.confirm_expire_hours'"),
                {"v": original_cfg})
        db.commit()
    finally:
        db.close()
    _bust_config_cache()


@pytest.fixture(scope="module")
def demo_uid() -> int:
    return _user_id("demo")


@pytest.fixture(scope="module")
def admin_uid() -> int:
    return _user_id("admin")


# ---------------------------------------------------------------------------
# 起草（内部入口 create_draft）
# ---------------------------------------------------------------------------


class TestCreateDraft:
    def test_draft_fields_and_audit(self, demo_uid):
        before = utcnow()
        draft = _make_draft(demo_uid)
        assert draft["status"] == "draft"
        assert draft["command_id"].startswith("cmd-")
        assert draft["confirm_token"] and len(draft["confirm_token"]) >= 32
        assert draft["preview"]["table"] == "demo_write_target"
        assert draft["deduplicated"] is False
        row = _get_row(draft["id"])
        assert row.status == "draft"
        assert row.created_by == demo_uid
        assert row.session_id is None  # BIGINT 列（D10-13a 勘误）本路径不落会话
        stored = json.loads(row.draft_json)
        assert stored["confirm_token"] == draft["confirm_token"]
        assert stored["params"]["work_order_no"] == f"{WO_PREFIX}001"
        # expire_at ≈ now + 24h（种子 command.confirm_expire_hours='24'）
        delta = row.expire_at - before
        assert timedelta(hours=23, minutes=59) < delta < timedelta(hours=24, seconds=30)
        assert "command.draft" in _audit_actions(draft["command_id"])

    def test_whitelist_reject_unregistered_scene(self, demo_uid):
        """白名单注册制（D10-24）：ERP 写意图场景技术上不可注册 → 40001。"""
        db = SessionLocal()
        try:
            with pytest.raises(Exception) as exc_info:
                command_service.create_draft(
                    db, scene_code="erp.report_write",
                    params={"work_order_no": "X", "qty": 1}, created_by=demo_uid)
            assert getattr(exc_info.value, "code", None) == 40001
            assert "场景未注册" in str(exc_info.value)
        finally:
            db.close()

    def test_param_validation(self, demo_uid):
        db = SessionLocal()
        try:
            with pytest.raises(Exception) as exc_info:
                command_service.create_draft(
                    db, scene_code=DEMO_SCENE,
                    params={"work_order_no": f"{WO_PREFIX}BAD", "qty": -1},
                    created_by=demo_uid)
            assert getattr(exc_info.value, "code", None) == 40001
        finally:
            db.close()

    def test_idempotency_key_dedup(self, demo_uid):
        """幂等查重：同 idempotency_key 重复起草直返既有草稿（不产生新行）。"""
        key = f"idem-test-{utcnow().timestamp()}"
        first = _make_draft(demo_uid, idempotency_key=key)
        second = _make_draft(demo_uid, idempotency_key=key)
        assert second["deduplicated"] is True
        assert second["command_id"] == first["command_id"]
        cnt = int(_scalar("SELECT COUNT(*) FROM dbo.write_command "
                          "WHERE idempotency_key = :k", k=key))
        assert cnt == 1

    def test_idempotency_key_unique_db_constraint(self, demo_uid):
        """双保险之一：idempotency_key UNIQUE 数据库级约束（撞键 IntegrityError）。"""
        first = _make_draft(demo_uid)
        row = _get_row(first["id"])
        db = SessionLocal()
        try:
            dup = WriteCommand(
                tenant_id=1, command_id=f"cmd-dup-{utcnow().timestamp()}",
                scene_code=DEMO_SCENE, draft_json=row.draft_json, status="draft",
                idempotency_key=row.idempotency_key, created_by=demo_uid,
            )
            db.add(dup)
            with pytest.raises(IntegrityError):
                db.commit()
        finally:
            db.rollback()
            db.close()

    def test_cas_double_insurance(self, demo_uid):
        """双保险之二：状态机 CAS——首次影响行数=1，二次同前置态影响行数=0。"""
        from sqlalchemy import update as sa_update

        draft = _make_draft(demo_uid)
        db = SessionLocal()
        try:
            r1 = db.execute(
                sa_update(WriteCommand)
                .where(WriteCommand.id == draft["id"], WriteCommand.status == "draft")
                .values(status="confirmed", updated_at=utcnow()))
            assert int(r1.rowcount or 0) == 1
            r2 = db.execute(
                sa_update(WriteCommand)
                .where(WriteCommand.id == draft["id"], WriteCommand.status == "draft")
                .values(status="confirmed", updated_at=utcnow()))
            assert int(r2.rowcount or 0) == 0  # 已被处理 → 查现态返回（防重放语义）
            db.commit()
        finally:
            db.close()


# ---------------------------------------------------------------------------
# 列表 / 详情 API（§7.5 逐端点机器断言）
# ---------------------------------------------------------------------------


class TestListAndDetail:
    def test_list_envelope_and_draft_not_leaked(self, client, demo_headers, demo_uid):
        draft = _make_draft(demo_uid)
        resp = client.get("/api/v1/commands?status=draft", headers=demo_headers)
        assert resp.status_code == 200
        body = resp.json()
        assert body["code"] == 0 and body["message"] == "ok"
        data = body["data"]
        assert {"items", "total", "page", "size"} <= set(data.keys())
        mine = [i for i in data["items"] if i["command_id"] == draft["command_id"]]
        assert len(mine) == 1
        item = mine[0]
        assert {"id", "command_id", "scene_code", "status", "agent_code",
                "created_by", "confirm_by", "created_at", "expire_at"} <= set(item.keys())
        # D10-17：draft_json/confirm_token 不回显于列表（响应全文零命中）
        assert "draft_json" not in resp.text
        assert draft["confirm_token"] not in resp.text
        # scene_code 过滤
        resp2 = client.get("/api/v1/commands?scene_code=demo.report_write",
                           headers=demo_headers)
        assert resp2.status_code == 200
        assert any(i["command_id"] == draft["command_id"]
                   for i in resp2.json()["data"]["items"])

    def test_list_requires_permission(self, client, noperm_headers):
        resp = client.get("/api/v1/commands", headers=noperm_headers)
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301

    def test_detail_strips_token_and_audit_trail(self, client, demo_headers, demo_uid):
        draft = _make_draft(demo_uid)
        resp = client.get(f"/api/v1/commands/{draft['id']}", headers=demo_headers)
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["command_id"] == draft["command_id"]
        assert data["status"] == "draft"
        assert data["draft"]["params"]["work_order_no"] == f"{WO_PREFIX}001"
        assert data["draft"]["preview"]["action"] == "INSERT"
        assert data["result"] is None
        actions = [t["action"] for t in data["audit_trail"]]
        assert "command.draft" in actions
        # confirm_token 服务端剥离（D10-17）
        assert "confirm_token" not in resp.text
        assert draft["confirm_token"] not in resp.text

    def test_detail_404(self, client, demo_headers):
        resp = client.get("/api/v1/commands/999999999", headers=demo_headers)
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401


# ---------------------------------------------------------------------------
# confirm（状态机主路径 + 幂等 + 安全闸）
# ---------------------------------------------------------------------------


class TestConfirm:
    def test_confirm_executed_and_target_row(self, client, demo_headers, demo_uid):
        wo = f"{WO_PREFIX}CONFIRM"
        draft = _make_draft(demo_uid, params={"work_order_no": wo, "qty": 7,
                                              "remark": "确认执行"})
        before_cnt = _target_count(wo)
        resp = client.post(f"/api/v1/commands/{draft['id']}/confirm",
                           headers={**demo_headers,
                                    "X-Confirm-Token": draft["confirm_token"]})
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["status"] == "executed"
        assert data["result"]["work_order_no"] == wo
        assert data["result"]["id"]
        assert _target_count(wo) == before_cnt + 1  # demo_write_target 实插一行
        row = _get_row(draft["id"])
        assert row.status == "executed"
        assert row.confirm_by == demo_uid
        assert row.confirm_at is not None and row.executed_at is not None
        actions = _audit_actions(draft["command_id"])
        assert "command.confirm" in actions and "command.execute" in actions

    def test_confirm_handler_sql_error_failed_receipt(self, client, demo_headers,
                                                      demo_uid):
        """D10-34 回归：handler 执行期抛 SQL 错误（qty=10^20 溢出 INT 列）→
        confirm 返回 200+code=0、status=failed、result_json 含 error 留痕（非 50000），
        目标表零写入、command.confirm/execute 审计在位。
        SQLite 口径：INTEGER 无 8 字节溢出报错（10^20 落 REAL），溢出路径为 MSSQL 特有。"""
        if (os.environ.get("APP_DB_KIND") or "sqlite").lower() != "mssql":
            import pytest
            pytest.skip("INT 溢出报错为 MSSQL 特有行为，SQLite 无此错误路径")
        wo = f"{WO_PREFIX}SQLERR"
        draft = _make_draft(demo_uid, params={"work_order_no": wo, "qty": 10**20})
        resp = client.post(f"/api/v1/commands/{draft['id']}/confirm",
                           headers={**demo_headers,
                                    "X-Confirm-Token": draft["confirm_token"]})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["code"] == 0
        data = body["data"]
        assert data["status"] == "failed"
        assert data["result"]["error"].startswith("执行失败：")
        row = _get_row(draft["id"])
        assert row.status == "failed"
        assert row.result_json and "error" in row.result_json
        assert row.executed_at is not None
        assert _target_count(wo) == 0  # 业务失败零写入
        actions = _audit_actions(draft["command_id"])
        assert "command.confirm" in actions and "command.execute" in actions

    def test_confirm_replay_no_reexecute(self, client, demo_headers, demo_uid):
        """重复 confirm 不重放（PRD §7）：直返首次结果，目标表行数不变。"""
        wo = f"{WO_PREFIX}REPLAY"
        draft = _make_draft(demo_uid, params={"work_order_no": wo, "qty": 3})
        headers = {**demo_headers, "X-Confirm-Token": draft["confirm_token"]}
        r1 = client.post(f"/api/v1/commands/{draft['id']}/confirm", headers=headers)
        assert r1.status_code == 200 and r1.json()["data"]["status"] == "executed"
        cnt_after_first = _target_count(wo)
        r2 = client.post(f"/api/v1/commands/{draft['id']}/confirm", headers=headers)
        assert r2.status_code == 200
        assert r2.json()["data"] == r1.json()["data"]  # 直返首次结果
        assert _target_count(wo) == cnt_after_first  # 行数不变=未重放
        # 重放不追加审计
        assert _audit_actions(draft["command_id"]).count("command.execute") == 1

    def test_confirm_token_missing_40001(self, client, demo_headers, demo_uid):
        """CSRF 等价口径（D10-17 验收记录）：X-Confirm-Token 缺失被拒 40001。"""
        draft = _make_draft(demo_uid)
        resp = client.post(f"/api/v1/commands/{draft['id']}/confirm",
                           headers=demo_headers)
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        assert "确认令牌" in resp.json()["message"]
        assert _get_row(draft["id"]).status == "draft"  # 拒执零状态变更

    def test_confirm_token_mismatch_40001(self, client, demo_headers, demo_uid):
        draft = _make_draft(demo_uid)
        resp = client.post(f"/api/v1/commands/{draft['id']}/confirm",
                           headers={**demo_headers, "X-Confirm-Token": "wrong-token"})
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        assert _get_row(draft["id"]).status == "draft"

    def test_confirm_non_initiator_40301(self, client, admin_headers, demo_uid):
        """越权确认双防（D10-17）：admin 持点且持 token，但非发起人 → 40301。"""
        draft = _make_draft(demo_uid)
        resp = client.post(f"/api/v1/commands/{draft['id']}/confirm",
                           headers={**admin_headers,
                                    "X-Confirm-Token": draft["confirm_token"]})
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301
        assert _get_row(draft["id"]).status == "draft"

    def test_confirm_expired_40901(self, client, demo_headers, demo_uid):
        """超时 40901：expire_at 过期的 draft confirm → 置 cancelled + 审计 command.expire。"""
        draft = _make_draft(demo_uid)
        _set_expire_at(draft["id"], utcnow() - timedelta(hours=1))
        resp = client.post(f"/api/v1/commands/{draft['id']}/confirm",
                           headers={**demo_headers,
                                    "X-Confirm-Token": draft["confirm_token"]})
        assert resp.status_code == 409
        assert resp.json()["code"] == 40901
        assert _get_row(draft["id"]).status == "cancelled"
        assert "command.expire" in _audit_actions(draft["command_id"])

    def test_confirm_cancelled_40901(self, client, demo_headers, demo_uid):
        draft = _make_draft(demo_uid)
        client.post(f"/api/v1/commands/{draft['id']}/cancel",
                    headers={**demo_headers, "X-Confirm-Token": draft["confirm_token"]})
        resp = client.post(f"/api/v1/commands/{draft['id']}/confirm",
                           headers={**demo_headers,
                                    "X-Confirm-Token": draft["confirm_token"]})
        assert resp.status_code == 409
        assert resp.json()["code"] == 40901

    def test_confirm_unregistered_scene_40001(self, client, demo_headers, demo_uid):
        """执行期白名单闸（D10-24）：库里被塞入未注册 scene 的 draft → 40001 且状态不变。"""
        draft = _make_draft(demo_uid)
        db = SessionLocal()
        try:
            db.execute(text("UPDATE dbo.write_command SET scene_code = N'erp.hack' "
                            "WHERE id = :id"), {"id": draft["id"]})
            db.commit()
        finally:
            db.close()
        resp = client.post(f"/api/v1/commands/{draft['id']}/confirm",
                           headers={**demo_headers,
                                    "X-Confirm-Token": draft["confirm_token"]})
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        assert "场景未注册" in resp.json()["message"]
        assert _get_row(draft["id"]).status == "draft"  # 拒执零状态变更


# ---------------------------------------------------------------------------
# cancel
# ---------------------------------------------------------------------------


class TestCancel:
    def test_cancel_happy_and_idempotent(self, client, demo_headers, demo_uid):
        wo = f"{WO_PREFIX}CANCEL"
        draft = _make_draft(demo_uid, params={"work_order_no": wo, "qty": 1})
        headers = {**demo_headers, "X-Confirm-Token": draft["confirm_token"]}
        before_cnt = _target_count(wo)
        r1 = client.post(f"/api/v1/commands/{draft['id']}/cancel", headers=headers)
        assert r1.status_code == 200
        assert r1.json()["data"] == {"status": "cancelled"}
        assert _get_row(draft["id"]).status == "cancelled"
        assert _target_count(wo) == before_cnt  # 取消路径零变更（R10-08）
        r2 = client.post(f"/api/v1/commands/{draft['id']}/cancel", headers=headers)
        assert r2.status_code == 200 and r2.json()["data"] == {"status": "cancelled"}
        assert "command.cancel" in _audit_actions(draft["command_id"])

    def test_cancel_token_and_owner_gates(self, client, demo_headers, admin_headers,
                                          demo_uid):
        draft = _make_draft(demo_uid)
        r_no_token = client.post(f"/api/v1/commands/{draft['id']}/cancel",
                                 headers=demo_headers)
        assert r_no_token.json()["code"] == 40001
        r_other = client.post(f"/api/v1/commands/{draft['id']}/cancel",
                              headers={**admin_headers,
                                       "X-Confirm-Token": draft["confirm_token"]})
        assert r_other.status_code == 403 and r_other.json()["code"] == 40301
        assert _get_row(draft["id"]).status == "draft"

    def test_cancel_executed_40901(self, client, demo_headers, demo_uid):
        draft = _make_draft(demo_uid)
        headers = {**demo_headers, "X-Confirm-Token": draft["confirm_token"]}
        client.post(f"/api/v1/commands/{draft['id']}/confirm", headers=headers)
        resp = client.post(f"/api/v1/commands/{draft['id']}/cancel", headers=headers)
        assert resp.status_code == 409 and resp.json()["code"] == 40901


# ---------------------------------------------------------------------------
# 超时扫描（expire_stale_drafts）与配置热读
# ---------------------------------------------------------------------------


class TestExpireScan:
    def test_expire_stale_drafts(self, demo_uid):
        """扫描面=draft+confirmed 且 expire_at<now → cancelled + 审计；fresh 行不动。"""
        stale_draft = _make_draft(demo_uid)
        stale_confirmed = _make_draft(demo_uid)
        fresh = _make_draft(demo_uid)
        past = utcnow() - timedelta(minutes=5)
        _set_expire_at(stale_draft["id"], past)
        _set_expire_at(stale_confirmed["id"], past)
        _set_status(stale_confirmed["id"], "confirmed")  # confirmed 态同在扫描面
        db = SessionLocal()
        try:
            n = command_service.expire_stale_drafts(db)
        finally:
            db.close()
        assert n == 2
        assert _get_row(stale_draft["id"]).status == "cancelled"
        assert _get_row(stale_confirmed["id"]).status == "cancelled"
        assert _get_row(fresh["id"]).status == "draft"  # 未过期不动
        assert "command.expire" in _audit_actions(stale_draft["command_id"])
        assert "command.expire" in _audit_actions(stale_confirmed["command_id"])
        # 幂等：复扫零行
        db = SessionLocal()
        try:
            assert command_service.expire_stale_drafts(db) == 0
        finally:
            db.close()

    def test_expire_hours_hot_read(self, client, admin_headers, demo_uid):
        """超时小时数热读（D10-18/T04 联动）：PUT 改 sys_config 值 → get_config
        即读新值（缓存随写即清）→ 新起草 expire_at 即变；恢复 24h 同路径。"""
        put = client.put("/api/v1/configs/command/command.confirm_expire_hours",
                         json={"cfg_value": "1"}, headers=admin_headers)
        assert put.status_code == 200, put.text
        assert command_service._get_expire_hours() == 1  # 同进程写后即读新值
        before = utcnow()
        draft = _make_draft(demo_uid)
        row = _get_row(draft["id"])
        delta = row.expire_at - before
        assert timedelta(minutes=59) < delta < timedelta(hours=1, seconds=30)
        # 恢复种子值（同写路径）
        back = client.put("/api/v1/configs/command/command.confirm_expire_hours",
                          json={"cfg_value": "24"}, headers=admin_headers)
        assert back.status_code == 200, back.text
        assert command_service._get_expire_hours() == 24

    def test_expire_behavior_changes_with_config_linkage(self, client, admin_headers,
                                                         demo_uid):
        """两模块联动实证（A1① 素材，D10-24/D10-18）：test_client 直改 sys_config
        超时值 → expire_stale_drafts 行为即变。全程落 logs/t07_linkage.log。

        场景：draft 创建于 2h 前（created_at 回填）——24h 策略下未超期（扫描 0 行），
        PUT 改为 1h 后同一行即超期（扫描置 cancelled）；恢复 24h。
        """
        from pathlib import Path

        from app.services.sys_config_service import get_config

        log_path = Path(__file__).resolve().parents[2] / "logs" / "t07_linkage.log"
        lines = []

        def _log(msg: str) -> None:
            lines.append(f"[{utcnow().isoformat(timespec='milliseconds')}Z] {msg}")

        _log("T07×T04 联动实证开始：改 sys_config 超时值 → expire 行为即变")
        _log(f"step0 当前 get_config(command.confirm_expire_hours)="
             f"{get_config('command.confirm_expire_hours', 24)}")

        draft = _make_draft(demo_uid)
        _log(f"step1 起草 command_id={draft['command_id']} status=draft "
             f"expire_at={draft['expire_at']}")
        # 回填 created_at 至 2h 前（24h 策略下未超期；1h 策略下已超期）
        db = SessionLocal()
        try:
            db.execute(text("UPDATE dbo.write_command SET created_at = :ca WHERE id = :id"),
                       {"ca": utcnow() - timedelta(hours=2), "id": draft["id"]})
            db.commit()
        finally:
            db.close()
        _log("step2 created_at 回填为 2h 前（存储 expire_at 仍为 24h 策略未来时刻）")

        db = SessionLocal()
        try:
            n1 = command_service.expire_stale_drafts(db)
        finally:
            db.close()
        _log(f"step3 24h 策略下扫描：cancelled={n1}（预期 0——未超期）")
        assert n1 == 0
        assert _get_row(draft["id"]).status == "draft"

        put = client.put("/api/v1/configs/command/command.confirm_expire_hours",
                         json={"cfg_value": "1"}, headers=admin_headers)
        assert put.status_code == 200, put.text
        _log(f"step4 PUT /configs/command/command.confirm_expire_hours=1 → "
             f"{put.status_code}；get_config 即读={get_config('command.confirm_expire_hours', 24)}")

        db = SessionLocal()
        try:
            n2 = command_service.expire_stale_drafts(db)
        finally:
            db.close()
        row = _get_row(draft["id"])
        _log(f"step5 1h 策略下复扫：cancelled={n2}，目标行 status={row.status}"
             f"（预期 cancelled——行为即变）")
        assert n2 == 1
        assert row.status == "cancelled"
        assert "command.expire" in _audit_actions(draft["command_id"])

        back = client.put("/api/v1/configs/command/command.confirm_expire_hours",
                          json={"cfg_value": "24"}, headers=admin_headers)
        assert back.status_code == 200, back.text
        _log(f"step6 恢复 PUT=24 → {back.status_code}；get_config="
             f"{get_config('command.confirm_expire_hours', 24)}")
        _log("T07×T04 联动实证结束：PASS")

        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# scheduler_service 挂载点（D10-24：60s 间隔 job，T07 独占文件改动）
# ---------------------------------------------------------------------------


class _FakeScheduler:
    def __init__(self):
        self.jobs = {}

    def add_job(self, func, trigger=None, id=None, name=None, **kwargs):
        self.jobs[id] = {"func": func, "trigger": trigger, "name": name}

    def remove_all_jobs(self):
        self.jobs.clear()


class TestSchedulerMount:
    def test_expire_scan_job_registered(self):
        svc = SchedulerService()
        fake = _FakeScheduler()
        svc._scheduler = fake
        svc._add_command_expire_scan_job()
        job = fake.jobs.get(command_service.EXPIRE_SCAN_JOB_ID)
        assert job is not None
        assert job["func"] is command_service.run_expire_scan  # 模块级可导入（pickle 前提）
        assert job["trigger"].interval.total_seconds() == 60  # D10-24：每 60s
        # reconcile 补挂语义：remove_all 后同点重挂即恢复
        fake.remove_all_jobs()
        svc._add_command_expire_scan_job()
        assert command_service.EXPIRE_SCAN_JOB_ID in fake.jobs
