"""2026-09-20：业务预警单据（036）——biz_alert/biz_alert_item 双表 + save_alert 工具链。

覆盖：
- alert_service：单号生成 YJ+日期+N2、新建（unaudited+open + 表体落行）、
  审核（unaudited→audited；重复审核 40901）、关闭（须已审核；未审核先关 40901；
  重复关闭 40901）、列表过滤/keyword、详情表体
- 端点矩阵：40301 无权限点 / 200 列表 / 40001 状态域 / 40401 详情
- describe_call save_alert 分支：title/items 必填 40001、items 行 content 必填、
  args_public 只含 title+item_count（防表体刷屏）
- execute 双向：闸关 40301；闸开落单（source_type=chat + 会话回填）
- readonly guard：save_alert 与命令/报告同列写副作用剔除清单
- 对话链路装配集成：general-agent 默认关不下发；alert_write_enabled=1 → 下发且
  required=[title, items]
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.core.database import SessionLocal, utcnow
from app.core.deps import CurrentUser
from app.services import alert_service, chat_service, llm_gateway, tool_service
from app.services.llm_gateway import ToolCall
from tests.tool_helpers import ToolGateway, post_sse


@pytest.fixture
def tool_gateway(monkeypatch) -> ToolGateway:
    gateway = ToolGateway()
    monkeypatch.setattr(llm_gateway, "stream_chat_completion", gateway.call)
    return gateway


_ALERT_TITLE = "测试完工率异常预警"


def _exec_user() -> CurrentUser:
    db = SessionLocal()
    try:
        uid = int(db.execute(
            text("SELECT id FROM dbo.sys_user WHERE username = N'admin'")
        ).scalar())
    finally:
        db.close()
    return CurrentUser(
        id=uid, username="admin", name="管理员", tenant_id=1,
        status="active", must_change_pwd=False, token_version=0,
        roles=["r_admin"], role_names=["系统管理员"],
        permissions={"datasource:read"}, jti="test",
        web_search_enabled=True,
    )


def _cleanup_rows() -> None:
    db = SessionLocal()
    try:
        db.execute(text(
            "DELETE FROM dbo.biz_alert_item WHERE alert_id IN "
            "(SELECT id FROM dbo.biz_alert WHERE title = :t)"),
            {"t": _ALERT_TITLE})
        db.execute(text("DELETE FROM dbo.biz_alert WHERE title = :t"), {"t": _ALERT_TITLE})
        db.commit()
    finally:
        db.close()


@pytest.fixture
def alert_rows():
    _cleanup_rows()
    yield
    _cleanup_rows()


def _preview(title=_ALERT_TITLE, items=None, summary=None):
    args: dict = {"title": title, "items": [
        {"content": "A 工单完工率 32% 低于阈值 60%", "detail": "口径：本月完工数/应完工数"},
        {"content": "B 工单待检积压 15 单"},
    ] if items is None else items}
    if summary is not None:
        args["summary"] = summary
    db = SessionLocal()
    try:
        return db, tool_service.describe_call(
            db, ToolCall(id="call_1", name="save_alert",
                         arguments_raw=json.dumps(args, ensure_ascii=False))
        )
    except BaseException:
        db.close()
        raise


# ---------------------------------------------------------------------------
# 1. alert_service 领域语义
# ---------------------------------------------------------------------------


class TestAlertService:
    def test_create_generates_code_and_defaults(self, alert_rows):
        db = SessionLocal()
        try:
            alert = alert_service.create_alert(
                db, title=_ALERT_TITLE,
                items=[{"content": "行一"}, {"content": "行二", "detail": "明细"}],
                operator_id=1,
            )
            db.commit()
            assert alert.code.startswith("YJ")
            # 单号日期段取服务端口径 alert_date=utcnow().date()，不能用 date.today()：
            # 本机 UTC+8 的 00:00–08:00 两者差一天，会让本用例每天假失败 8 小时
            assert alert.code.startswith(f"YJ{utcnow().date().strftime('%Y%m%d')}")
            assert alert.audit_status == "unaudited"
            assert alert.close_status == "open"
            detail = alert_service.get_alert(db, alert.id)
            assert detail["item_count"] == 2
            assert [i["seq"] for i in detail["items"]] == [1, 2]
            assert detail["items"][1]["detail"] == "明细"
        finally:
            db.close()

    def test_audit_then_close_lifecycle(self, alert_rows):
        db = SessionLocal()
        try:
            alert = alert_service.create_alert(
                db, title=_ALERT_TITLE, items=[{"content": "行一"}], operator_id=1)
            db.commit()
            # 未审核先关 → 40901
            with pytest.raises(Exception) as ei:
                alert_service.close_alert(db, alert.id, 1, None, "test")
            assert getattr(ei.value, "code", None) == 40901
            out = alert_service.audit_alert(db, alert.id, 1, "确认", "test")
            assert out["audit_status"] == "audited"
            # 重复审核 → 40901
            with pytest.raises(Exception) as ei2:
                alert_service.audit_alert(db, alert.id, 1, None, "test")
            assert getattr(ei2.value, "code", None) == 40901
            out2 = alert_service.close_alert(db, alert.id, 1, "已处理", "test")
            assert out2["close_status"] == "closed"
            # 重复关闭 → 40901
            with pytest.raises(Exception) as ei3:
                alert_service.close_alert(db, alert.id, 1, None, "test")
            assert getattr(ei3.value, "code", None) == 40901
        finally:
            db.close()

    def test_list_filters(self, alert_rows):
        db = SessionLocal()
        try:
            alert = alert_service.create_alert(
                db, title=_ALERT_TITLE, summary="keyword-xyz",
                items=[{"content": "行一"}], operator_id=1)
            db.commit()
            res = alert_service.list_alerts(db, "unaudited", "open", "keyword-xyz", 1, 20)
            assert any(r["id"] == alert.id for r in res["items"])
            res2 = alert_service.list_alerts(db, "audited", None, None, 1, 20)
            assert all(r["audit_status"] == "audited" for r in res2["items"])
            res3 = alert_service.list_alerts(db, None, None, None, 1, 20)
            assert all("item_count" in r for r in res3["items"])
        finally:
            db.close()


# ---------------------------------------------------------------------------
# 2. 端点矩阵
# ---------------------------------------------------------------------------


_ENDPOINT_TITLE = _ALERT_TITLE + "（端点）"


def _cleanup_endpoint_rows() -> None:
    db = SessionLocal()
    try:
        db.execute(text(
            "DELETE FROM dbo.biz_alert_item WHERE alert_id IN "
            "(SELECT id FROM dbo.biz_alert WHERE title = :t)"),
            {"t": _ENDPOINT_TITLE})
        db.execute(text("DELETE FROM dbo.biz_alert WHERE title = :t"), {"t": _ENDPOINT_TITLE})
        db.commit()
    finally:
        db.close()


class TestAlertEndpoints:
    def test_list_requires_perm(self, client, noperm_headers):
        # r_testnoperm 仅 menu:app+agent:chat，无 bizalert:manage → 403/40301
        resp = client.get("/api/v1/bizalerts", headers=noperm_headers)
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301

    def test_create_detail_audit_close_lifecycle(self, client, admin_headers):
        _cleanup_endpoint_rows()
        try:
            resp = client.post("/api/v1/bizalerts", headers=admin_headers, json={
                "title": _ENDPOINT_TITLE,
                "summary": "端点冒烟",
                "items": [{"content": "行一"}, {"content": "行二"}],
            })
            assert resp.status_code == 200
            data = resp.json()["data"]
            alert_id = data["id"]
            assert data["code"].startswith("YJ")
            assert data["audit_status"] == "unaudited"
            assert data["close_status"] == "open"
            assert data["item_count"] == 2

            # 状态域越界 → 400/40001
            resp2 = client.get(
                "/api/v1/bizalerts", headers=admin_headers,
                params={"audit_status": "bogus"})
            assert resp2.status_code == 400
            assert resp2.json()["code"] == 40001

            # 详情（表头+表体）
            resp3 = client.get(f"/api/v1/bizalerts/{alert_id}", headers=admin_headers)
            assert resp3.status_code == 200
            assert [i["seq"] for i in resp3.json()["data"]["items"]] == [1, 2]

            # 未审核先关 → 409/40901
            resp4 = client.post(
                f"/api/v1/bizalerts/{alert_id}/close", headers=admin_headers,
                json={"remark": "提前关"})
            assert resp4.status_code == 409
            assert resp4.json()["code"] == 40901

            # 审核 → 关闭
            resp5 = client.post(
                f"/api/v1/bizalerts/{alert_id}/audit", headers=admin_headers,
                json={"remark": "ok"})
            assert resp5.status_code == 200
            assert resp5.json()["data"]["audit_status"] == "audited"
            # 重复审核 → 409/40901
            resp6 = client.post(
                f"/api/v1/bizalerts/{alert_id}/audit", headers=admin_headers, json={})
            assert resp6.status_code == 409
            assert resp6.json()["code"] == 40901
            resp7 = client.post(
                f"/api/v1/bizalerts/{alert_id}/close", headers=admin_headers,
                json={"remark": "done"})
            assert resp7.status_code == 200
            assert resp7.json()["data"]["close_status"] == "closed"
            # 重复关闭 → 409/40901
            resp8 = client.post(
                f"/api/v1/bizalerts/{alert_id}/close", headers=admin_headers, json={})
            assert resp8.status_code == 409
            assert resp8.json()["code"] == 40901
        finally:
            _cleanup_endpoint_rows()

    def test_detail_404(self, client, admin_headers):
        resp = client.get("/api/v1/bizalerts/999999999", headers=admin_headers)
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401


# ---------------------------------------------------------------------------
# 3. describe_call / execute / readonly / 装配
# ---------------------------------------------------------------------------


class TestSaveAlertTool:
    def test_missing_title_pre_error(self):
        db = SessionLocal()
        try:
            preview = tool_service.describe_call(
                db, ToolCall(id="c", name="save_alert", arguments_raw="{}"))
            assert preview.pre_error is not None
            assert preview.pre_error["code"] == 40001
            assert "title" in preview.pre_error["message"]
        finally:
            db.close()

    def test_missing_items_pre_error(self):
        db, preview = _preview(items=[])
        try:
            assert preview.pre_error is not None
            assert "items" in preview.pre_error["message"]
        finally:
            db.close()

    def test_item_content_missing_pre_error(self):
        db, preview = _preview(items=[{"detail": "无 content"}])
        try:
            assert preview.pre_error is not None
            assert "content" in preview.pre_error["message"]
        finally:
            db.close()

    def test_ok_args_public_excludes_items(self):
        db, preview = _preview(summary="概述")
        try:
            assert preview.pre_error is None
            assert preview.args["title"] == _ALERT_TITLE
            assert len(preview.args["items"]) == 2
            assert preview.args_public == {"title": _ALERT_TITLE, "item_count": 2}
        finally:
            db.close()

    def test_gate_closed_40301(self, alert_rows):
        db, preview = _preview()
        try:
            outcome = asyncio.run(tool_service.execute(
                db, _exec_user(), 0, preview, alert_tool_enabled=False))
            assert outcome.status == "error"
            assert outcome.error["code"] == 40301
            assert "业务预警" in outcome.error["message"]
        finally:
            db.close()

    def test_execute_creates_chat_alert(self, alert_rows):
        db, preview = _preview()
        try:
            outcome = asyncio.run(tool_service.execute(
                db, _exec_user(), 424242, preview, alert_tool_enabled=True))
            assert outcome.status == "ok"
            payload = json.loads(outcome.content_for_llm)
            assert payload["status"] == "ok"
            assert payload["code"].startswith("YJ")
            assert payload["item_count"] == 2
        finally:
            db.close()
        db = SessionLocal()
        try:
            row = db.execute(text(
                "SELECT source_type, source_session_id, audit_status, close_status "
                "FROM dbo.biz_alert WHERE title = :t"), {"t": _ALERT_TITLE}).first()
            assert row is not None
            assert row.source_type == "chat"
            assert row.source_session_id == 424242
            assert row.audit_status == "unaudited"
            assert row.close_status == "open"
        finally:
            db.close()

    def test_save_alert_stripped_in_readonly(self):
        schema = {"type": "function", "function": {"name": tool_service.ALERT_TOOL_NAME,
                                                   "parameters": {}}}
        tools = [schema, {"type": "function", "function": {"name": "web_search"}}]
        out, _ = chat_service._apply_readonly_guard(tools, None)
        assert [t["function"]["name"] for t in out] == ["web_search"]


class TestAlertChatInjection:
    def test_default_off_not_injected(self, client, admin_headers, tool_gateway):
        # 共享库 general-agent 的 alert_write_enabled 可能被 E2E/其他用例置 1——
        # 本用例验证「关=不下发」，钉 0 消除状态依赖，finally 恢复原值
        db = SessionLocal()
        try:
            orig = db.execute(text(
                "SELECT alert_write_enabled FROM dbo.agent WHERE code = N'general-agent'"
            )).scalar()
            db.execute(text(
                "UPDATE dbo.agent SET alert_write_enabled = 0 WHERE code = N'general-agent'"))
            db.commit()
        finally:
            db.close()
        try:
            tool_gateway.set([{"type": "text", "text": "好的。", "t_in": 5, "t_out": 2}])
            status, events, _ = post_sse(
                client, admin_headers, {"agent_code": "general-agent", "input": "查数据"}
            )
            assert status == 200
            names = [t["function"]["name"] for call in tool_gateway.calls
                     for t in (call["tools"] or [])]
            assert "save_alert" not in names
        finally:
            db = SessionLocal()
            try:
                db.execute(text(
                    "UPDATE dbo.agent SET alert_write_enabled = :v WHERE code = N'general-agent'"),
                    {"v": orig})
                db.commit()
            finally:
                db.close()

    def test_enabled_injected_with_contract(self, client, admin_headers, tool_gateway):
        # 2026-09-20 批次3：恢复原值而非硬编码 0——036 种子已把 general-agent
        # alert_write_enabled 开为 1（新建对话可生成预警单），硬编码 0 会在回归后
        # 把现库配置抹掉
        db = SessionLocal()
        try:
            orig = db.execute(text(
                "SELECT alert_write_enabled FROM dbo.agent WHERE code = N'general-agent'"
            )).scalar()
            db.execute(text(
                "UPDATE dbo.agent SET alert_write_enabled = 1 WHERE code = N'general-agent'"))
            db.commit()
        finally:
            db.close()
        try:
            tool_gateway.set([{"type": "text", "text": "好的。", "t_in": 5, "t_out": 2}])
            status, events, _ = post_sse(
                client, admin_headers, {"agent_code": "general-agent", "input": "查数据"}
            )
            assert status == 200
            names = [t["function"]["name"] for call in tool_gateway.calls
                     for t in (call["tools"] or [])]
            assert "save_alert" in names
            schema = next(
                t["function"]
                for call in tool_gateway.calls for t in (call["tools"] or [])
                if t["function"]["name"] == "save_alert"
            )
            assert schema["parameters"]["required"] == ["title", "items"]
        finally:
            db = SessionLocal()
            try:
                db.execute(text(
                    "UPDATE dbo.agent SET alert_write_enabled = :v WHERE code = N'general-agent'"),
                    {"v": orig})
                db.commit()
            finally:
                db.close()


class TestAlertSegment:
    """步 8g【预警生成】段（2026-09-20 批次3）：save_alert 在场 → 追加预警生成守则
    ——点名生成预警单必须落单、逐行明细、告知单号与审核路径、报告+预警双动作预留轮次。"""

    def test_appended_when_alert_tool_on(self):
        ctx = SimpleNamespace(agent=SimpleNamespace(alert_write_enabled=True),
                              alert_tool_on=False, system_prompt="基座提示词",
                              tools=None)
        chat_service._asm_alert_tool(ctx)
        assert ctx.system_prompt.startswith("基座提示词")
        assert "【预警生成】" in ctx.system_prompt
        assert "save_alert" in ctx.system_prompt
        assert "未审核/未关闭" in ctx.system_prompt
        assert ctx.tools and ctx.tools[0]["function"]["name"] == "save_alert"

    def test_absent_when_alert_tool_off(self):
        ctx = SimpleNamespace(agent=SimpleNamespace(alert_write_enabled=False),
                              alert_tool_on=False, system_prompt="基座提示词",
                              tools=None)
        chat_service._asm_alert_tool(ctx)
        assert ctx.system_prompt == "基座提示词"
        assert ctx.tools is None
