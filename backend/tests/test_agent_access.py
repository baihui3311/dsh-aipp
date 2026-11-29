"""迭代 8 / T03：智能体作用域权限扩展用例（D8-9 书面例外四点，任务分解 §8 T03 验收口径）。

D8-9 四点 ↔ 用例映射：
① perm 可见性（app_publish_service/catalog_service）：
   TestPermVisibility —— visibility_hit perm 分支纯函数（命中/未持点/None 权限集/
   缺 code/解析失败/旧三模式零变化）、/app-catalog 面板持点见/无点不见、
   resolve_required_permission（单点/无闸/多 entry 多点）
② 使用点闸（chat_service.prepare_chat）：
   TestUsePointGate —— 无点直调 40301（§7.1 文案）、持点放行且工具下发+prompt 留
   DS_TOOLS 段、多 entry 多点任持一点放行、撤点后下一请求即 40301（permissions
   实时装配，A2② 顺延）、无 perm entry 智能体行为零变化（工具不下发+NO_DS_PERM 段）
③ 工具收口（tool_service scope_ds_id）：
   TestToolScoping —— 使用点用户 list_views 仅见本数据源视图、run_template description
   内嵌清单仅含本数据源模板、跨源 get_view_schema/query_view/run_template 结构化
   40301（不产 artifact）、本数据源 run_template 成功双轨、agent.datasource_id=NULL
   且仅使用点命中 → 工具不下发、datasource:read 用户不收口零变化
④ meta_json 工具留痕（stream_chat tool_hits，§7.4 格式）：
   TestMetaJsonTrace —— 工具轮五字段落库（tool/ds_code/tpl_code/row_count/outcome，
   与 kb_* 合并同列）、无工具调用轮空数组（perm entry agent 每轮均落）、
   无 perm entry 无工具 agent meta_json 恒 NULL（零开销回归）

D8-9a 补遗（方案 A，artifact 数据授权闸）：
   TestArtifactDataGate —— 仅使用点用户拉本人 artifact 200 / 本人无任何数据点 40301 /
   持使用点拉他人 artifact 仍 40401（归属在先）/ admin 兜底单点回归 200

前置（module 夹具，自造数不依赖 008 种子——T02 并行开发，铁律不碰 scripts/种子）：
- ERP 侧 v_agent_smoke 幂等代建（tool_helpers 同口径）
- 数据源 test-pods（使用点收口对象）+ test-otherds（跨源拒绝对象），各注册
  v_agent_smoke 并各建 1 模板（API 全链路，五道关同款），模块末 API 删除级联清模板
- 四智能体（模块末拆除，不跨模块污染 test_catalog 等断言）：
  test.po-agent（perm entry + 绑 test-pods）/ test.po-nods-agent（perm entry +
  数据源 NULL）/ test.po-multi-agent（双 perm entry 双使用点）/ test.plain-agent
  （all entry 无闸回归）；会话结束残余随 cleanup_chat_test_data 水位线兜底
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import select, text

from app.core.database import SessionLocal
from app.models.artifact import Artifact
from app.models.chat import ChatSession
from app.models.datasource import DatasourceGrant
from app.models.rbac import SysUser
from app.services import app_publish_service, llm_gateway
from tests.tool_helpers import (
    CHAT_URL,
    ToolGateway,
    ensure_erp_smoke_view,
    post_sse,
    register_tool_datasource,
    scalar,
)

BIZ_PERM = "biz:po-tracking:use"
MULTI_PERM = "biz:test-multi:use"  # 第二使用点（多 entry 多点用例；无需落 sys_permission）
PO_AGENT = "test.po-agent"
PO_AGENT_NAME = "测试采购跟踪"
NODS_AGENT = "test.po-nods-agent"
MULTI_AGENT = "test.po-multi-agent"
PLAIN_AGENT = "test.plain-agent"
TEST_AGENT_CODES = (PO_AGENT, NODS_AGENT, MULTI_AGENT, PLAIN_AGENT)

_PROMPT = (
    "你是采购订单进度跟踪测试智能体。\n"
    "<!--DS_TOOLS:BEGIN-->\n【数据查询能力】你可以调用数据查询工具。\n<!--DS_TOOLS:END-->\n"
    "<!--NO_DS_PERM:BEGIN-->\n【数据查询权限说明】当前账号未开通数据查询。\n<!--NO_DS_PERM:END-->"
)


@pytest.fixture(scope="module", autouse=True)
def _erp_view():
    ensure_erp_smoke_view()
    yield


def _purge_agent_rows(db, code: str) -> None:
    """按 FK 依赖序拆除指定 agent 的全部行（重建前与模块末共用）。

    顺序：会话下游（artifact/chat_message → chat_session，本模块用例会真实发起
    对话产生引用行，不清则删 agent 撞 FK）→ agent_kb_binding（同迭代 7 残留
    教训 FK_akb_agent）→ app_entry → agent_version → agent。
    """
    db.execute(
        text("DELETE a FROM dbo.artifact a "
             "JOIN dbo.chat_session s ON s.id = a.session_id "
             "JOIN dbo.ag g ON g.id = s.agent_id WHERE g.code = :c"),
        {"c": code},
    ) if False else None  # artifact 表无 agent 维度列，按会话归属清
    db.execute(
        text("DELETE a FROM dbo.artifact a "
             "JOIN dbo.chat_session s ON s.id = a.session_id "
             "JOIN dbo.agent g ON g.id = s.agent_id WHERE g.code = :c"),
        {"c": code},
    )
    db.execute(
        text("DELETE m FROM dbo.chat_message m "
             "JOIN dbo.chat_session s ON s.id = m.session_id "
             "JOIN dbo.agent g ON g.id = s.agent_id WHERE g.code = :c"),
        {"c": code},
    )
    db.execute(
        text("DELETE s FROM dbo.chat_session s "
             "JOIN dbo.agent g ON g.id = s.agent_id WHERE g.code = :c"),
        {"c": code},
    )
    db.execute(
        text("DELETE b FROM dbo.agent_kb_binding b "
             "JOIN dbo.agent g ON g.id = b.agent_id WHERE g.code = :c"),
        {"c": code},
    )
    db.execute(text("DELETE FROM dbo.app_entry WHERE agent_code = :c"), {"c": code})
    db.execute(
        text("DELETE av FROM dbo.agent_version av "
             "JOIN dbo.agent a ON a.id = av.agent_id WHERE a.code = :c"),
        {"c": code},
    )
    db.execute(text("DELETE FROM dbo.agent WHERE code = :c"), {"c": code})


def _create_template(client, headers: dict, ds_id: int, *, code: str, name: str) -> None:
    resp = client.post(
        f"/api/v1/datasources/{ds_id}/templates",
        json={
            "code": code,
            "name": name,
            "description": f"{name}（迭代 8 工具收口用例）",
            "sql_text": "SELECT * FROM dbo.v_agent_smoke WHERE table_name LIKE N'%'+@p_name+N'%'",
            "params": [{"name": "p_name", "type": "string", "required": True,
                        "pattern": r"^[\w .-]{1,128}$", "example": "sys"}],
        },
        headers=headers,
    )
    assert resp.status_code == 200, f"创建模板 {code} 失败：{resp.text}"


def _seed_grant(username: str, ds_id: int) -> None:
    """第二道闸素材（021）：无 datasource:manage 用户须有授权行方可使用数据源。
    随数据源模块末删除级联清除（服务层 bulk delete + 021 DB 级联双保险）。"""
    db = SessionLocal()
    try:
        uid = db.scalar(select(SysUser.id).where(SysUser.username == username))
        assert uid, f"{username} 用户未落库"
        exists = db.scalar(
            select(DatasourceGrant).where(
                DatasourceGrant.user_id == int(uid),
                DatasourceGrant.datasource_id == ds_id,
            )
        )
        if exists is None:
            db.add(DatasourceGrant(user_id=int(uid), datasource_id=ds_id, created_by=1))
            db.commit()
    finally:
        db.close()


@pytest.fixture(scope="module")
def scope_assets(client, admin_token, bizuse_token, bizds_token) -> dict:
    """双数据源+双模板：pods=使用点收口对象，other=跨源拒绝对象；模块末删除。
    使用点/双点用户按 021 闸预授权（bizuse→pods；bizds→pods+other 不授 other 保跨源拒绝语义）。"""
    pods = register_tool_datasource(client, admin_token, "test-pods", "迭代8使用点数据源")
    other = register_tool_datasource(client, admin_token, "test-otherds", "迭代8跨源数据源")
    _create_template(client, pods["headers"], pods["ds_id"], code="tpl-po-smoke", name="使用点模糊查烟测")
    _create_template(client, other["headers"], other["ds_id"], code="tpl-other-smoke", name="跨源烟测模板")
    _seed_grant("test.bizuse", pods["ds_id"])
    _seed_grant("test.bizds", pods["ds_id"])
    _seed_grant("test.bizds", other["ds_id"])
    yield {"pods": pods, "other": other}
    client.delete(f"/api/v1/datasources/{pods['ds_id']}", headers=pods["headers"])
    client.delete(f"/api/v1/datasources/{other['ds_id']}", headers=other["headers"])


@pytest.fixture(scope="module")
def agents(scope_assets) -> dict:
    """四测试智能体（published+entry published）；模块末拆除（防跨模块目录断言污染）。"""
    pods_ds_id = scope_assets["pods"]["ds_id"]
    db = SessionLocal()
    try:
        category_ids = [
            int(row[0])
            for row in db.execute(
                text("SELECT TOP (2) id FROM dbo.app_category WHERE enabled = 1 ORDER BY sort, id")
            ).all()
        ]
        assert category_ids, "种子分类缺失"
        defs = [
            # (code, name, datasource_id, [visibility 规则…])——多 entry 按列表逐条建
            (PO_AGENT, PO_AGENT_NAME, pods_ds_id,
             [{"mode": "perm", "permission_code": BIZ_PERM}]),
            (NODS_AGENT, "测试无数据源采购", None,
             [{"mode": "perm", "permission_code": BIZ_PERM}]),
            (MULTI_AGENT, "测试多使用点采购", None,
             [{"mode": "perm", "permission_code": BIZ_PERM},
              {"mode": "perm", "permission_code": MULTI_PERM}]),
            (PLAIN_AGENT, "测试无闸智能体", None,
             [{"mode": "all"}]),
        ]
        for code, name, ds_id, visibilities in defs:
            db.execute(text("DELETE FROM dbo.app_entry WHERE agent_code = :c"), {"c": code})
            db.execute(
                text("DELETE av FROM dbo.agent_version av "
                     "JOIN dbo.agent a ON a.id = av.agent_id WHERE a.code = :c"),
                {"c": code},
            )
            db.execute(text("DELETE FROM dbo.agent WHERE code = :c"), {"c": code})
            db.execute(
                text(
                    "INSERT INTO dbo.agent (code, name, system_prompt, datasource_id, status, "
                    "version, created_by) "
                    "VALUES (:code, :name, :prompt, :ds, N'published', 1, 1)"
                ),
                {"code": code, "name": name, "prompt": _PROMPT, "ds": ds_id},
            )
            for sort, visibility in enumerate(visibilities, start=1):
                # UQ_app_entry=(tenant,category,agent_code)：多 entry 须挂不同分类
                db.execute(
                    text(
                        "INSERT INTO dbo.app_entry (category_id, agent_code, sort, "
                        "visibility_json, publish_status, published_at, tools_enabled) "
                        "VALUES (:cat, :code, :sort, :vis, N'published', SYSUTCDATETIME(), 1)"
                    ),
                    {"cat": category_ids[(sort - 1) % len(category_ids)], "code": code,
                     "sort": sort,
                     "vis": json.dumps(visibility, ensure_ascii=False)},
                )
        db.commit()
    finally:
        db.close()
    yield {"category_id": category_ids[0]}
    db = SessionLocal()
    try:
        for code in TEST_AGENT_CODES:
            db.execute(text("DELETE FROM dbo.app_entry WHERE agent_code = :c"), {"c": code})
            db.execute(text("DELETE FROM dbo.agent WHERE code = :c"), {"c": code})
        db.commit()
    finally:
        db.close()


@pytest.fixture
def tool_gateway(monkeypatch) -> ToolGateway:
    gateway = ToolGateway()
    monkeypatch.setattr(llm_gateway, "stream_chat_completion", gateway.call)
    return gateway


def _events_of(events, name):
    return [e for e in events if e["event"] == name]


def _done_session_id(events) -> int:
    return int(_events_of(events, "done")[0]["data"]["session_id"])


def _assistant_meta(session_id: int):
    """终态 assistant 行 meta_json（None=未落库/NULL）。"""
    raw = scalar(
        "SELECT TOP (1) meta_json FROM dbo.chat_message "
        "WHERE session_id = :sid AND role = N'assistant' ORDER BY seq DESC",
        sid=session_id,
    )
    return json.loads(raw) if raw else None


def _catalog_entry_codes(resp) -> set:
    return {
        entry["agent_code"]
        for category in resp.json()["data"]["app_panel"]["categories"]
        for entry in category["entries"]
    }


# ---------------------------------------------------------------------------
# D8-9①：perm 可见性
# ---------------------------------------------------------------------------

class TestPermVisibility:
    def test_visibility_hit_perm_branch(self):
        perm_json = json.dumps({"mode": "perm", "permission_code": BIZ_PERM})
        assert app_publish_service.visibility_hit(perm_json, set(), {BIZ_PERM}) is True
        assert app_publish_service.visibility_hit(perm_json, set(), {"other:perm"}) is False
        assert app_publish_service.visibility_hit(perm_json, set(), set()) is False
        # user_permissions=None → perm 模式按不可见（安全口径）
        assert app_publish_service.visibility_hit(perm_json, set(), None) is False
        # 角色不顶使用点
        assert app_publish_service.visibility_hit(perm_json, {"r_admin"}, None) is False
        # 缺 permission_code → 不可见
        assert app_publish_service.visibility_hit('{"mode":"perm"}', set(), {BIZ_PERM}) is False

    def test_visibility_hit_legacy_modes_zero_change(self):
        """旧三模式行为零变化（第三参缺省与传参两形态均回归）。"""
        assert app_publish_service.visibility_hit('{"mode":"all"}', set()) is True
        assert app_publish_service.visibility_hit('{"mode":"all"}', set(), {"x:y"}) is True
        assert app_publish_service.visibility_hit(None, set()) is True
        assert app_publish_service.visibility_hit(
            '{"mode":"roles","role_codes":["r_user"]}', {"r_user"}) is True
        assert app_publish_service.visibility_hit(
            '{"mode":"roles","role_codes":["r_user"]}', {"r_admin"}, {BIZ_PERM}) is False
        assert app_publish_service.visibility_hit(
            '{"mode":"all_except","exclude_role_codes":["r_admin"]}', {"r_user"}) is True
        assert app_publish_service.visibility_hit(
            '{"mode":"all_except","exclude_role_codes":["r_admin"]}', {"r_admin"}) is False
        # 解析失败/未知 mode 安全口径顺延
        assert app_publish_service.visibility_hit("not-json", {"r_user"}, {BIZ_PERM}) is False
        assert app_publish_service.visibility_hit('{"mode":"unknown"}', {"r_user"}, {BIZ_PERM}) is False

    def test_resolve_required_permission(self, agents):
        db = SessionLocal()
        try:
            # 单 entry 单点
            assert app_publish_service.resolve_required_permission(db, PO_AGENT) == [BIZ_PERM]
            # 多 entry 多点：全量返回（调用方任持一点即放行）
            assert app_publish_service.resolve_required_permission(db, MULTI_AGENT) == [
                BIZ_PERM, MULTI_PERM,
            ]
            # 无 perm 模式 → None（无闸）
            assert app_publish_service.resolve_required_permission(db, PLAIN_AGENT) is None
            assert app_publish_service.resolve_required_permission(db, "general-agent") is None
        finally:
            db.close()

    def test_catalog_perm_entry_holder_visible(self, client, bizuse_headers, agents):
        resp = client.get("/api/v1/app-catalog", headers=bizuse_headers)
        assert resp.status_code == 200
        codes = _catalog_entry_codes(resp)
        assert PO_AGENT in codes       # 持使用点 → 可见
        assert PLAIN_AGENT in codes    # all 模式直发

    def test_catalog_perm_entry_non_holder_hidden(self, client, nodsread_headers, agents):
        resp = client.get("/api/v1/app-catalog", headers=nodsread_headers)
        assert resp.status_code == 200
        codes = _catalog_entry_codes(resp)
        assert PO_AGENT not in codes   # 无使用点 → 面板不见（A2①）
        assert PLAIN_AGENT in codes


# ---------------------------------------------------------------------------
# D8-9②：使用点闸
# ---------------------------------------------------------------------------

class TestUsePointGate:
    def test_gate_40301_without_point(self, client, nodsread_headers, agents):
        resp = client.post(
            CHAT_URL,
            json={"agent_code": PO_AGENT, "input": "查一下 CGDD000005 的进度"},
            headers=nodsread_headers,
        )
        assert resp.status_code == 403
        body = resp.json()
        assert body["code"] == 40301
        # §7.1 复用文案（按 agent.name 组装）
        assert body["message"] == f"当前账号未开通「{PO_AGENT_NAME}」，请联系管理员"

    def test_gate_pass_with_point_and_tools_issued(
        self, client, bizuse_headers, tool_gateway, agents
    ):
        tool_gateway.set([{"type": "text", "text": "好的，我来帮您查。"}])
        status, events, _ = post_sse(
            client, bizuse_headers, {"agent_code": PO_AGENT, "input": "你好"}
        )
        assert status == 200
        assert _events_of(events, "done")
        # 使用点命中 → 无 datasource:read 也照常下发 6 数据工具 + save_report
        # （迭代 12 解耦：save_report 智能体维度闸默认开；scope 收口见 TestToolScoping）
        call = tool_gateway.calls[0]
        assert call["tools"] is not None
        assert [t["function"]["name"] for t in call["tools"]] == [
            "list_views", "get_view_schema", "query_view", "run_template",
            "list_tables", "query_table", "save_report",
            "read_local_file",  # 049：无授权闸恒下发
        ]
        # build_system_prompt 传 effective 值：保留 DS_TOOLS 段、剔除 NO_DS_PERM 段
        system_prompt = call["messages"][0]["content"]
        assert "【数据查询能力】" in system_prompt
        assert "【数据查询权限说明】" not in system_prompt

    def test_multi_entry_multi_point_any_one_grants(
        self, client, bizuse_headers, tool_gateway, agents
    ):
        """多 entry 多点：bizuse 仅持 biz:po-tracking:use（不持 MULTI_PERM）→ 任持一点即放行。"""
        tool_gateway.set([{"type": "text", "text": "在的。"}])
        status, events, _ = post_sse(
            client, bizuse_headers, {"agent_code": MULTI_AGENT, "input": "在吗"}
        )
        assert status == 200
        assert _events_of(events, "done")

    def test_revoke_point_immediate_40301(self, client, bizuse_headers, tool_gateway, agents):
        """撤点即时性（A2② 顺延）：permissions 实时装配，撤点后下一请求即 40301。"""
        tool_gateway.set([{"type": "text", "text": "第一次正常。"}])
        status, _, _ = post_sse(
            client, bizuse_headers, {"agent_code": PO_AGENT, "input": "第一次问"}
        )
        assert status == 200
        db = SessionLocal()
        try:
            db.execute(
                text(
                    "DELETE rp FROM dbo.sys_role_permission rp "
                    "JOIN dbo.sys_role r ON r.id = rp.role_id "
                    "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
                    "WHERE r.code = N'r_testbizuse' AND p.code = :p"
                ),
                {"p": BIZ_PERM},
            )
            db.commit()
            # 同一 token 下一请求（旧 token 窗口外实时装配口径）：认证通过但即 40301
            resp = client.post(
                CHAT_URL,
                json={"agent_code": PO_AGENT, "input": "撤点后再问"},
                headers=bizuse_headers,
            )
            assert resp.status_code == 403
            assert resp.json()["code"] == 40301
        finally:
            db.execute(
                text(
                    "INSERT INTO dbo.sys_role_permission (role_id, permission_id) "
                    "SELECT r.id, p.id FROM dbo.sys_role r, dbo.sys_permission p "
                    "WHERE r.code = N'r_testbizuse' AND p.code = :p AND NOT EXISTS ("
                    "  SELECT 1 FROM dbo.sys_role_permission rp "
                    "  WHERE rp.role_id = r.id AND rp.permission_id = p.id)"
                ),
                {"p": BIZ_PERM},
            )
            db.commit()
            db.close()

    def test_plain_agent_no_gate_zero_change(self, client, bizuse_headers, tool_gateway, agents):
        """无 perm entry 智能体零变化回归：无 datasource:read 用户对话放行、
        工具不下发、prompt 保留 NO_DS_PERM 段（迭代 4 口径顺延）。"""
        tool_gateway.set([{"type": "text", "text": "可以聊。"}])
        status, events, _ = post_sse(
            client, bizuse_headers, {"agent_code": PLAIN_AGENT, "input": "聊聊"}
        )
        assert status == 200
        assert _events_of(events, "done")
        call = tool_gateway.calls[0]
        # 数据工具不下发（无 datasource:read）；save_report 走智能体维度闸
        # （fixture 建行吃 DDL 默认 1）→ 仍下发（迭代 12 解耦）
        assert [t["function"]["name"] for t in (call["tools"] or [])] == [
            "save_report", "read_local_file",  # 049：无授权闸恒下发
        ]
        system_prompt = call["messages"][0]["content"]
        assert "【数据查询权限说明】" in system_prompt
        assert "【数据查询能力】" not in system_prompt


# ---------------------------------------------------------------------------
# D8-9③：工具收口（scope_ds_id）
# ---------------------------------------------------------------------------

class TestToolScoping:
    def test_scoped_list_views_and_template_brief(
        self, client, bizuse_headers, tool_gateway, agents, scope_assets
    ):
        tool_gateway.set([
            {"type": "tools", "tool_calls": [{"name": "list_views", "args": {}}]},
            {"type": "text", "text": "视图如上。"},
        ])
        status, events, _ = post_sse(
            client, bizuse_headers, {"agent_code": PO_AGENT, "input": "有哪些视图"}
        )
        assert status == 200
        end = _events_of(events, "tool_end")[0]["data"]
        assert end["status"] == "ok"
        # list_views 仅暴露本数据源（test-pods）视图；跨源 test-otherds 对象不可见
        content = json.loads(tool_gateway.calls[1]["messages"][-1]["content"])
        assert [v["view_name"] for v in content["views"]] == ["dbo.v_agent_smoke"]
        assert [v["view_id"] for v in content["views"]] == [scope_assets["pods"]["smoke_vid"]]
        # run_template description 内嵌模板清单同口径收口
        desc = tool_gateway.calls[0]["tools"][3]["function"]["description"]
        assert "tpl-po-smoke" in desc
        assert "tpl-other-smoke" not in desc

    def test_scoped_run_template_ok(
        self, client, bizuse_headers, tool_gateway, agents, scope_assets
    ):
        """本数据源模板执行成功（双轨：artifact + 摘要）；meta_json 断言在 ④ 类。"""
        tool_gateway.set([
            {"type": "tools", "tool_calls": [{
                "name": "run_template",
                "args": {"template_code": "tpl-po-smoke", "params": {"p_name": "_"}},
            }]},
            {"type": "text", "text": "查询结果如下。"},
        ])
        status, events, _ = post_sse(
            client, bizuse_headers, {"agent_code": PO_AGENT, "input": "按模板查烟测"}
        )
        assert status == 200
        end = _events_of(events, "tool_end")[0]["data"]
        assert end["status"] == "ok" and end["row_count"] >= 1
        assert _events_of(events, "artifact"), "成功执行应产出 artifact"

    def test_cross_scope_tools_rejected(
        self, client, bizuse_headers, tool_gateway, agents, scope_assets
    ):
        """跨源三工具执行复核：get_view_schema/query_view/run_template 均结构化 40301
        回填（对话不中断、不产 artifact、不打 ERP）。"""
        other = scope_assets["other"]
        tool_gateway.set([
            {"type": "tools", "tool_calls": [
                {"name": "get_view_schema",
                 "args": {"view_id": other["smoke_vid"]}, "id": "call_0_cross1"},
                {"name": "query_view",
                 "args": {"view_id": other["smoke_vid"], "limit": 5}, "id": "call_0_cross2"},
                {"name": "run_template",
                 "args": {"template_code": "tpl-other-smoke", "params": {"p_name": "_"}},
                 "id": "call_0_cross3"},
            ]},
            {"type": "text", "text": "这些对象不在授权范围内。"},
        ])
        status, events, _ = post_sse(
            client, bizuse_headers, {"agent_code": PO_AGENT, "input": "查另一个数据源"}
        )
        assert status == 200
        ends = _events_of(events, "tool_end")
        assert len(ends) == 3
        for end in ends:
            assert end["data"]["status"] == "error"
            assert end["data"]["error"]["code"] == 40301
        assert not _events_of(events, "artifact"), "跨源拒绝不得产出 artifact"

    def test_dsread_user_unscoped_zero_change(
        self, client, bizds_headers, tool_gateway, agents, scope_assets
    ):
        """持 datasource:read 用户行为零变化：不收口——list_views 见全部数据源视图、
        模板清单含两个测试数据源模板。"""
        tool_gateway.set([
            {"type": "tools", "tool_calls": [{"name": "list_views", "args": {}}]},
            {"type": "text", "text": "全量视图如上。"},
        ])
        status, events, _ = post_sse(
            client, bizds_headers, {"agent_code": PO_AGENT, "input": "有哪些视图"}
        )
        assert status == 200
        content = json.loads(tool_gateway.calls[1]["messages"][-1]["content"])
        assert content["status"] == "ok"
        # 不收口零变化：list_views 未按授权过滤 → tool_end.row_count = 库内全部活跃
        # 视图数（共享库视图资产超过 LLM 摘要 4000 字符截断线后，D4-6 尾部采样会把
        # 新注册视图砍出 content，成员断言不可用，改以未过滤计数证明不收口）
        end = _events_of(events, "tool_end")[0]["data"]
        total = scalar("SELECT COUNT(*) FROM dbo.datasource_view WHERE status = N'active'")
        assert end["tool"] == "list_views" and end["row_count"] == int(total)
        desc = tool_gateway.calls[0]["tools"][3]["function"]["description"]
        assert "tpl-po-smoke" in desc
        assert "tpl-other-smoke" in desc

    def test_nods_agent_tools_not_issued(self, client, bizuse_headers, tool_gateway, agents):
        """agent.datasource_id=NULL 且仅使用点命中 → 工具不下发（prompt 按无权限裁剪）。"""
        tool_gateway.set([{"type": "text", "text": "暂未绑定数据源。"}])
        status, events, _ = post_sse(
            client, bizuse_headers, {"agent_code": NODS_AGENT, "input": "查数"}
        )
        assert status == 200
        call = tool_gateway.calls[0]
        # 数据工具不下发（datasource_id=NULL 无权限面）；save_report 智能体闸默认开
        # → 仍下发（迭代 12 解耦）
        assert [t["function"]["name"] for t in (call["tools"] or [])] == [
            "save_report", "read_local_file",  # 049：无授权闸恒下发
        ]
        system_prompt = call["messages"][0]["content"]
        assert "【数据查询权限说明】" in system_prompt
        assert "【数据查询能力】" not in system_prompt


# ---------------------------------------------------------------------------
# D8-9④：meta_json 工具留痕（§7.4 格式）
# ---------------------------------------------------------------------------

class TestMetaJsonTrace:
    def test_tool_hits_ok_round(
        self, client, bizuse_headers, tool_gateway, agents, scope_assets
    ):
        """工具轮五字段落库：tool/ds_code/tpl_code/row_count/outcome（§7.4 契约）。"""
        tool_gateway.set([
            {"type": "tools", "tool_calls": [{
                "name": "run_template",
                "args": {"template_code": "tpl-po-smoke", "params": {"p_name": "_"}},
            }]},
            {"type": "text", "text": "结果如上。"},
        ])
        status, events, _ = post_sse(
            client, bizuse_headers, {"agent_code": PO_AGENT, "input": "按模板查"}
        )
        assert status == 200
        row_count = _events_of(events, "tool_end")[0]["data"]["row_count"]
        meta = _assistant_meta(_done_session_id(events))
        assert meta is not None, "工具轮 meta_json 必须落库（A1⑤）"
        assert meta["tool_hits"] == [{
            "tool": "run_template",
            "ds_code": "test-pods",
            "tpl_code": "tpl-po-smoke",
            "row_count": row_count,
            "outcome": "ok",
        }]
        # 无 KB 绑定 → kb_* 四字段不出现（两机制合并同列、各按口径出现）
        assert set(meta.keys()) == {"tool_hits"}

    def test_tool_hits_error_round(
        self, client, bizuse_headers, tool_gateway, agents, scope_assets
    ):
        """错误轮同样留痕：跨源拒绝 outcome='error' 且 tpl_code 可追。"""
        tool_gateway.set([
            {"type": "tools", "tool_calls": [{
                "name": "run_template",
                "args": {"template_code": "tpl-other-smoke", "params": {"p_name": "_"}},
            }]},
            {"type": "text", "text": "该模板不在授权范围内。"},
        ])
        status, events, _ = post_sse(
            client, bizuse_headers, {"agent_code": PO_AGENT, "input": "跑跨源模板"}
        )
        assert status == 200
        meta = _assistant_meta(_done_session_id(events))
        assert meta["tool_hits"] == [{
            "tool": "run_template",
            "ds_code": None,
            "tpl_code": "tpl-other-smoke",
            "row_count": 0,
            "outcome": "error",
        }]

    def test_tool_hits_empty_array_round(self, client, bizuse_headers, tool_gateway, agents):
        """无工具调用轮 tool_hits=[]（有 perm entry 的 agent 每轮均落，共享约定 56）。"""
        tool_gateway.set([{"type": "text", "text": "本轮不查数。"}])
        status, events, _ = post_sse(
            client, bizuse_headers, {"agent_code": PO_AGENT, "input": "随便聊聊"}
        )
        assert status == 200
        meta = _assistant_meta(_done_session_id(events))
        assert meta == {"tool_hits": []}

    def test_plain_agent_meta_null_zero_overhead(
        self, client, bizuse_headers, tool_gateway, agents
    ):
        """无 perm entry 无工具 agent → meta_json 恒 NULL（零开销回归，共享约定 56）。"""
        tool_gateway.set([{"type": "text", "text": "纯对话。"}])
        status, events, _ = post_sse(
            client, bizuse_headers, {"agent_code": PLAIN_AGENT, "input": "聊"}
        )
        assert status == 200
        assert _assistant_meta(_done_session_id(events)) is None


# ---------------------------------------------------------------------------
# D8-9a：artifact 数据授权闸补遗（方案 A）
# ---------------------------------------------------------------------------

@pytest.fixture
def artifact_factory():
    """直插会话+artifact（为指定用户造归属产物，不依赖工具链）；用例末按 id 清行。"""
    created = {"sessions": [], "artifacts": []}

    def _make(username: str, agent_code: str, title: str = "D8-9a 授权闸测试产物") -> int:
        db = SessionLocal()
        try:
            uid = db.execute(
                text("SELECT id FROM dbo.sys_user WHERE username = :u"), {"u": username}
            ).scalar()
            assert uid, f"测试用户 {username} 不存在"
            session = ChatSession(
                user_id=int(uid), agent_code=agent_code, title="D8-9a 授权闸测试会话"
            )
            db.add(session)
            db.flush()
            artifact = Artifact(
                session_id=session.id,
                message_id=None,
                kind="data_table",
                title=title,
                storage_key=None,
                rows_count=1,
                truncated=False,
                meta_json=json.dumps(
                    {"columns": [{"name": "c1"}], "rows": [[1]]}, ensure_ascii=False
                ),
                created_by=int(uid),
            )
            db.add(artifact)
            db.commit()
            created["sessions"].append(int(session.id))
            created["artifacts"].append(int(artifact.id))
            return int(artifact.id)
        finally:
            db.close()

    yield _make
    db = SessionLocal()
    try:
        for artifact_id in created["artifacts"]:
            db.execute(text("DELETE FROM dbo.artifact WHERE id = :i"), {"i": artifact_id})
        for session_id in created["sessions"]:
            db.execute(text("DELETE FROM dbo.chat_session WHERE id = :i"), {"i": session_id})
        db.commit()
    finally:
        db.close()


class TestArtifactDataGate:
    """D8-9a 补遗四用例：api 层只验 agent:chat；服务层归属校验（40401 在先）+
    数据授权闸（datasource:read 或会话 agent 使用点任一点放行）。"""

    def test_use_point_holder_pulls_own_artifact_200(
        self, client, bizuse_headers, tool_gateway, agents, scope_assets
    ):
        """仅持使用点（biz:po-tracking:use，无 datasource:read）用户拉本人在
        PO_AGENT 会话产生的 artifact → 200（D8-9a 核心补遗场景）。"""
        tool_gateway.set([
            {"type": "tools", "tool_calls": [{
                "name": "run_template",
                "args": {"template_code": "tpl-po-smoke", "params": {"p_name": "_"}},
            }]},
            {"type": "text", "text": "查询结果如下。"},
        ])
        status, events, _ = post_sse(
            client, bizuse_headers, {"agent_code": PO_AGENT, "input": "按模板查烟测"}
        )
        assert status == 200
        artifact_id = int(_events_of(events, "artifact")[0]["data"]["artifact_id"])
        resp = client.get(f"/api/v1/chat/artifacts/{artifact_id}", headers=bizuse_headers)
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["id"] == artifact_id
        assert data["kind"] == "data_table" and data["row_count"] >= 1

    def test_owner_without_any_data_point_40301(
        self, client, nodsread_headers, artifact_factory
    ):
        """本人但无任何数据点（无 datasource:read、agent 无 perm entry）→ 40301
        （归属校验通过后被授权闸拦截）。"""
        artifact_id = artifact_factory("test.nodsread", PLAIN_AGENT)
        resp = client.get(f"/api/v1/chat/artifacts/{artifact_id}", headers=nodsread_headers)
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301

    def test_use_point_holder_pulls_others_artifact_40401(
        self, client, bizuse_headers, nodsread_token, artifact_factory
    ):
        """持使用点拉他人 artifact → 仍 40401（归属校验在授权闸之前，不暴露存在性）。"""
        artifact_id = artifact_factory("test.nodsread", PO_AGENT)
        resp = client.get(f"/api/v1/chat/artifacts/{artifact_id}", headers=bizuse_headers)
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401

    def test_admin_pulls_own_artifact_200(self, client, admin_headers, artifact_factory):
        """admin（持 datasource:read）拉本人 artifact 回归 200（兜底单点向后兼容）。"""
        artifact_id = artifact_factory("admin", "general-agent")
        resp = client.get(f"/api/v1/chat/artifacts/{artifact_id}", headers=admin_headers)
        assert resp.status_code == 200
        assert resp.json()["data"]["id"] == artifact_id
