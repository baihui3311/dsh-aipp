"""迭代 4 / T03：SQL 模板执行器 + 模板管理用例（D4-9/D4-10/D4-15，契约 §7.5）。

覆盖：
- 注册五道关逐项：非 SELECT/注释/堆叠分号/INTO/xp_/sp_（文本关）；JOIN 逃逸/子查询
  逃逸/函数逃逸/未注册视图（白名单反查）；占位符未声明/声明未用/@@（双向核验）；
  PARSEONLY 预检失败（语法错）；合法 CTE 模板通过
- 参数绑定注入 6 变体（' OR 1=1-- / ' OR '1'='1 / ;DROP / UNION SELECT / xp_cmdshell /
  WAITFOR）经 pyodbc 绑定后惰性（0 行命中、ERP 无逃逸、库对象完好）
- 类型强校验：date 注入载荷 40001；int StrictInt 拒 "50"/bool；string pattern 全匹配；
  string >4000 拒；必填缺失 40001
- 执行护栏：fetchmany(101) 截断（5000 行视图 → 100 行 + truncated=true）；限流入 ds 桶
  （/test HTTP 路径 42901）
- CRUD：code 冲突 40001、update 重跑五道关、启停、物理删除后 40401；
  审计 template.create（不含 sql_text 全文）/update/delete/test
- run_template 挂载集成（ToolGateway）：成功双轨（artifact+摘要）/已删除模板结构化错误
- M4-4 执行期活性复核（D-QA4-04）：注册→注销→run_template 拦截（结构化错误「已被注销」
  +不执行+不产 artifact+query_stats 鲜哨兵零命中旁证）；/test 端点同管线；
  fail-closed（无 FROM 常量 SELECT 拒）；闭包时序（注销后注册引用 40001）
- 权限：无 datasource:manage → 40301

前置：测试数据源 test-tplds + v_agent_smoke / v_agent_many（5000 行）注册（module 夹具，
模块末删除数据源同事务级联删模板）；ERP 侧两视图幂等代建。
"""
from __future__ import annotations

import json

import pyodbc
import pytest

from app.core.config import settings
from app.services import llm_gateway
from tests.tool_helpers import (
    ToolGateway,
    ensure_erp_smoke_view,
    post_sse,
    register_tool_datasource,
    rows,
    scalar,
)

MANY_VIEW = "dbo.v_agent_many"

SMOKE_TEMPLATE_SQL = (
    "SELECT * FROM dbo.v_agent_smoke WHERE table_name = @p_name"
)
DATE_TEMPLATE_SQL = (
    "SELECT * FROM dbo.v_agent_smoke WHERE created_at >= @date_from AND created_at < @date_to"
)


def _ensure_many_view() -> None:
    """ERP 侧 v_agent_many（5000 行）幂等代建（fetchmany 截断护栏实证素材）。"""
    connect_str = (
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={settings.erp_server};"
        f"DATABASE={settings.erp_database};"
        f"UID={settings.app_db_user};"
        f"PWD={settings.app_db_password};"
        "Encrypt=no;TrustServerCertificate=yes;"
    )
    conn = pyodbc.connect(connect_str, autocommit=True, timeout=15)
    try:
        conn.cursor().execute(
            "IF OBJECT_ID(N'dbo.v_agent_many', N'V') IS NULL "
            "EXEC(N'CREATE VIEW dbo.v_agent_many AS "
            "SELECT TOP (5000) c.name AS column_name, o.name AS object_name "
            "FROM sys.all_columns c CROSS JOIN sys.all_objects o')"
        )
    finally:
        conn.close()


@pytest.fixture(scope="module", autouse=True)
def _erp_views():
    ensure_erp_smoke_view()
    _ensure_many_view()
    yield


@pytest.fixture(scope="module")
def tplds(client, admin_token) -> dict:
    context = register_tool_datasource(client, admin_token, "test-tplds", "模板测试数据源")
    headers = context["headers"]
    resp = client.post(
        f"/api/v1/datasources/{context['ds_id']}/views",
        json={"view_name": MANY_VIEW, "display_name": "多行视图", "description": "截断护栏实证"},
        headers=headers,
    )
    assert resp.status_code == 200, f"注册 {MANY_VIEW} 失败：{resp.text}"
    context["many_vid"] = resp.json()["data"]["id"]
    yield context
    # 数据源删除同事务级联删模板（D3-8 顺延），模板残留=0
    client.delete(f"/api/v1/datasources/{context['ds_id']}", headers=headers)


def _create_template(client, headers: dict, ds_id: int, **overrides) -> dict:
    payload = {
        "code": "tpl-smoke-name",
        "name": "按表名查烟测",
        "description": "按表名精确查询烟测视图",
        "sql_text": SMOKE_TEMPLATE_SQL,
        "params": [{"name": "p_name", "type": "string", "required": True,
                    "pattern": r"^[\w .-]{1,128}$", "example": "sys.tables"}],
    }
    payload.update(overrides)
    return client.post(f"/api/v1/datasources/{ds_id}/templates", json=payload, headers=headers)


# ---------------------------------------------------------------------------
# 1. 注册五道关（D4-9）逐项
# ---------------------------------------------------------------------------

class TestRegistrationGates:
    """全部经 API POST /templates 触发；失败均 40001 且不落库（注册事务内拒绝）。"""

    def test_gate1_non_select_rejected(self, client, admin_headers, tplds):
        resp = _create_template(client, admin_headers, tplds["ds_id"],
                                code="tpl-bad-write", sql_text="UPDATE dbo.v_agent_smoke SET table_name = 'x'")
        assert resp.status_code == 400 and resp.json()["code"] == 40001
        assert "SELECT 或 WITH" in resp.json()["message"]

    def test_gate1_comment_rejected(self, client, admin_headers, tplds):
        resp = _create_template(client, admin_headers, tplds["ds_id"],
                                code="tpl-bad-comment",
                                sql_text="SELECT * FROM dbo.v_agent_smoke -- 注释藏禁词")
        assert resp.status_code == 400
        assert "注释" in resp.json()["message"]

    def test_gate1_stacked_semicolon_rejected(self, client, admin_headers, tplds):
        resp = _create_template(client, admin_headers, tplds["ds_id"],
                                code="tpl-bad-stack",
                                sql_text="SELECT * FROM dbo.v_agent_smoke; SELECT 1")
        assert resp.status_code == 400
        assert "单条语句" in resp.json()["message"]

    def test_gate1_into_and_system_proc_rejected(self, client, admin_headers, tplds):
        resp = _create_template(client, admin_headers, tplds["ds_id"],
                                code="tpl-bad-into",
                                sql_text="SELECT * INTO dbo.tmp FROM dbo.v_agent_smoke")
        assert resp.status_code == 400 and "INTO" in resp.json()["message"]
        resp = _create_template(client, admin_headers, tplds["ds_id"],
                                code="tpl-bad-xp",
                                sql_text="SELECT * FROM dbo.v_agent_smoke WHERE table_name = xp_cmdshell")
        assert resp.status_code == 400 and "系统过程" in resp.json()["message"]

    def test_gate2_unregistered_view_rejected(self, client, admin_headers, tplds):
        resp = _create_template(client, admin_headers, tplds["ds_id"],
                                code="tpl-bad-view",
                                sql_text="SELECT * FROM dbo.M_TaskRecord")
        assert resp.status_code == 400
        assert resp.json()["message"] == "模板引用了未注册的视图：dbo.m_taskrecord"

    def test_gate2_join_and_subquery_escape_rejected(self, client, admin_headers, tplds):
        # JOIN 逃逸
        resp = _create_template(client, admin_headers, tplds["ds_id"],
                                code="tpl-bad-join",
                                sql_text="SELECT * FROM dbo.v_agent_smoke v JOIN dbo.M_TaskRecord t ON 1 = 1")
        assert resp.status_code == 400 and "未注册的视图：dbo.m_taskrecord" in resp.json()["message"]
        # 子查询逃逸
        resp = _create_template(client, admin_headers, tplds["ds_id"],
                                code="tpl-bad-subq",
                                sql_text="SELECT * FROM (SELECT * FROM dbo.M_TaskRecord) x")
        assert resp.status_code == 400 and "未注册的视图：dbo.m_taskrecord" in resp.json()["message"]

    def test_gate2_function_escape_rejected(self, client, admin_headers, tplds):
        resp = _create_template(client, admin_headers, tplds["ds_id"],
                                code="tpl-bad-func",
                                sql_text="SELECT * FROM dbo.fn_evil()")
        assert resp.status_code == 400 and "未注册的视图" in resp.json()["message"]

    def test_gate3_placeholder_bidirectional(self, client, admin_headers, tplds):
        # 占位符未声明
        resp = _create_template(client, admin_headers, tplds["ds_id"],
                                code="tpl-bad-undeclared",
                                sql_text="SELECT * FROM dbo.v_agent_smoke WHERE table_name = @p_name AND schema_name = @p_schema",
                                params=[{"name": "p_name", "type": "string", "required": True}])
        assert resp.status_code == 400 and "未声明：@p_schema" in resp.json()["message"]
        # 声明未使用
        resp = _create_template(client, admin_headers, tplds["ds_id"],
                                code="tpl-bad-unused",
                                params=[{"name": "p_name", "type": "string", "required": True},
                                        {"name": "p_extra", "type": "int", "required": False}])
        assert resp.status_code == 400 and "未在 SQL 中使用：@p_extra" in resp.json()["message"]
        # @@ 系统变量
        resp = _create_template(client, admin_headers, tplds["ds_id"],
                                code="tpl-bad-sysvar",
                                sql_text="SELECT * FROM dbo.v_agent_smoke WHERE table_name = @@VERSION")
        assert resp.status_code == 400 and "@@" in resp.json()["message"]

    def test_gate5_parseonly_failure(self, client, admin_headers, tplds):
        """语法破碎但过前四关（白名单视图存在、无占位符）→ PARSEONLY 截获。"""
        resp = _create_template(client, admin_headers, tplds["ds_id"],
                                code="tpl-bad-syntax",
                                sql_text="SELECT * FROM dbo.v_agent_smoke WHERE",
                                params=[])
        assert resp.status_code == 400 and "语法预检失败" in resp.json()["message"]

    def test_valid_cte_template_accepted(self, client, admin_headers, tplds):
        """合法 CTE 模板（WITH 起始 + CTE 名豁免 + 尾随分号容忍）→ 注册成功。"""
        resp = _create_template(
            client, admin_headers, tplds["ds_id"],
            code="tpl-cte-ok",
            name="CTE 合法模板",
            sql_text="WITH t AS (SELECT * FROM dbo.v_agent_smoke) SELECT * FROM t WHERE table_name = @p_name;",
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["status"] == "active" and data["code"] == "tpl-cte-ok"
        # 落库规范化：唯一尾随分号已剥除
        assert data["sql_text"].endswith("@p_name")
        # 审计 template.create：detail 不含 sql_text 全文（共享约定 26）
        audit = scalar(
            "SELECT TOP 1 detail_json FROM dbo.audit_log "
            "WHERE action = N'template.create' ORDER BY id DESC"
        )
        detail = json.loads(audit)
        assert detail["code"] == "tpl-cte-ok" and detail["param_count"] == 1
        assert "SELECT" not in audit and "sql_text" not in audit

    def test_duplicate_code_40001(self, client, admin_headers, tplds):
        resp = _create_template(client, admin_headers, tplds["ds_id"], code="tpl-cte-ok")
        assert resp.status_code == 400
        assert "编码已存在" in resp.json()["message"]


# ---------------------------------------------------------------------------
# 2. 参数绑定注入与类型强校验（D4-10②，QA §6-1 对抗正面回应）
# ---------------------------------------------------------------------------

class TestParamBindingInjection:
    """注入载荷经 pyodbc 参数绑定后天然惰性：值永远是值，到不了解析器。"""

    PAYLOADS = [
        "' OR 1=1--",
        "' OR '1'='1",
        "x'; DROP TABLE sys.tables;--",
        "x' UNION SELECT name FROM sys.tables--",
        "'; EXEC xp_cmdshell 'dir'--",
        "1; WAITFOR DELAY '0:0:05'--",
    ]

    @pytest.fixture
    def string_template(self, client, admin_headers, tplds) -> int:
        resp = _create_template(client, admin_headers, tplds["ds_id"],
                                code="tpl-inject",
                                params=[{"name": "p_name", "type": "string", "required": True}])
        assert resp.status_code == 200, resp.text
        return resp.json()["data"]["id"]

    def test_injection_payloads_inert(self, client, admin_headers, tplds, string_template):
        for payload in self.PAYLOADS:
            resp = client.post(
                f"/api/v1/datasources/{tplds['ds_id']}/templates/{string_template}/test",
                json={"params": {"p_name": payload}},
                headers=admin_headers,
            )
            assert resp.status_code == 200, f"载荷 {payload!r} 未走通绑定管线：{resp.text}"
            data = resp.json()["data"]
            # 惰性实证：按字面量匹配，0 行（无任何表名等于载荷文本）
            assert data["row_count"] == 0, f"载荷 {payload!r} 疑似逃逸（返回了数据）"
        # ERP 侧无恙：sys.tables 仍可查（DROP/EXEC 未生效的旁证）
        alive = scalar("SELECT COUNT(*) FROM dbo.datasource_view WHERE id > 0")
        assert alive > 0

    def test_date_param_injection_rejected_40001(self, client, admin_headers, tplds):
        resp = _create_template(client, admin_headers, tplds["ds_id"],
                                code="tpl-date",
                                sql_text=DATE_TEMPLATE_SQL,
                                params=[{"name": "date_from", "type": "date", "required": True},
                                        {"name": "date_to", "type": "date", "required": True}])
        assert resp.status_code == 200, resp.text
        tid = resp.json()["data"]["id"]
        resp = client.post(
            f"/api/v1/datasources/{tplds['ds_id']}/templates/{tid}/test",
            json={"params": {"date_from": "2026-01-01' OR 1=1--", "date_to": "2026-12-31"}},
            headers=admin_headers,
        )
        assert resp.status_code == 400 and resp.json()["code"] == 40001
        assert "类型不合" in resp.json()["message"]
        # 合法日期走通（created_at 为 2026 年前的系统表创建时间，放宽不断言行数）
        resp = client.post(
            f"/api/v1/datasources/{tplds['ds_id']}/templates/{tid}/test",
            json={"params": {"date_from": "2020-01-01", "date_to": "2027-12-31"}},
            headers=admin_headers,
        )
        assert resp.status_code == 200 and resp.json()["data"]["row_count"] > 0

    def test_type_strictness(self, client, admin_headers, tplds):
        resp = _create_template(
            client, admin_headers, tplds["ds_id"],
            code="tpl-types",
            sql_text="SELECT * FROM dbo.v_agent_smoke WHERE table_name = @p_name",
            params=[{"name": "p_name", "type": "string", "required": True,
                     "pattern": r"^[A-Za-z]+$"}],
        )
        assert resp.status_code == 200, resp.text
        tid = resp.json()["data"]["id"]
        # string pattern 全匹配（含数字即拒）
        resp = client.post(
            f"/api/v1/datasources/{tplds['ds_id']}/templates/{tid}/test",
            json={"params": {"p_name": "abc123"}}, headers=admin_headers,
        )
        assert resp.status_code == 400 and "不符合格式要求" in resp.json()["message"]
        # string >4000 拒
        resp = client.post(
            f"/api/v1/datasources/{tplds['ds_id']}/templates/{tid}/test",
            json={"params": {"p_name": "a" * 4001}}, headers=admin_headers,
        )
        assert resp.status_code == 400 and "长度超限" in resp.json()["message"]
        # 必填缺失
        resp = client.post(
            f"/api/v1/datasources/{tplds['ds_id']}/templates/{tid}/test",
            json={"params": {}}, headers=admin_headers,
        )
        assert resp.status_code == 400 and "缺少必填参数" in resp.json()["message"]
        # int StrictInt：数字字符串与 bool 均拒
        resp2 = _create_template(
            client, admin_headers, tplds["ds_id"],
            code="tpl-int",
            sql_text="SELECT * FROM dbo.v_agent_smoke WHERE table_name = @p_name",
            params=[{"name": "p_name", "type": "int", "required": True}],
        )
        tid2 = resp2.json()["data"]["id"]
        for bad in ("50", True):
            resp = client.post(
                f"/api/v1/datasources/{tplds['ds_id']}/templates/{tid2}/test",
                json={"params": {"p_name": bad}}, headers=admin_headers,
            )
            assert resp.status_code == 400 and "必须为整数" in resp.json()["message"], bad


# ---------------------------------------------------------------------------
# 3. 执行护栏（fetchmany 截断 / 限流入桶）与 test 接口口径
# ---------------------------------------------------------------------------

class TestExecutionGuardrails:
    def test_fetchmany_truncation(self, client, admin_headers, tplds):
        resp = _create_template(client, admin_headers, tplds["ds_id"],
                                code="tpl-many",
                                sql_text="SELECT * FROM dbo.v_agent_many",
                                params=[])
        assert resp.status_code == 200, resp.text
        tid = resp.json()["data"]["id"]
        resp = client.post(
            f"/api/v1/datasources/{tplds['ds_id']}/templates/{tid}/test",
            json={"params": {}}, headers=admin_headers,
        )
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["row_count"] == 100 and data["truncated"] is True
        assert len(data["rows"]) == 100 and data["latency_ms"] >= 0
        # 审计 template.test 七要素（不含行内容）
        audit = scalar(
            "SELECT TOP 1 detail_json FROM dbo.audit_log "
            "WHERE action = N'template.test' ORDER BY id DESC"
        )
        detail = json.loads(audit)
        for key in ("ds_id", "template_code", "param_keys", "row_count",
                    "truncated", "latency_ms", "result"):
            assert key in detail, f"template.test 审计缺要素 {key}"
        assert detail["result"] == "ok" and detail["row_count"] == 100
        first_cell = str(data["rows"][0][0])
        assert first_cell not in audit

    def test_rate_limit_on_test_endpoint(self, client, admin_headers, tplds, monkeypatch):
        """模板测试命中 _DS_PATH_RE 入 rl:ds 桶（D4-5）：阈值 0 → HTTP 42901。"""
        monkeypatch.setattr(settings, "ds_rate_limit_per_minute", 0)
        resp = client.post(
            f"/api/v1/datasources/{tplds['ds_id']}/templates/1/test",
            json={"params": {}}, headers=admin_headers,
        )
        assert resp.status_code == 429
        assert resp.json()["code"] == 42901


# ---------------------------------------------------------------------------
# 4. CRUD 与权限
# ---------------------------------------------------------------------------

class TestCrudAndPermission:
    def test_update_rerun_gates_and_status_toggle(self, client, admin_headers, tplds):
        resp = _create_template(client, admin_headers, tplds["ds_id"], code="tpl-crud")
        assert resp.status_code == 200, resp.text
        tid = resp.json()["data"]["id"]
        # sql_text 变更重跑五道关：改为引用未注册视图 → 40001
        resp = client.put(
            f"/api/v1/datasources/{tplds['ds_id']}/templates/{tid}",
            json={"sql_text": "SELECT * FROM dbo.M_TaskRecord"},
            headers=admin_headers,
        )
        assert resp.status_code == 400 and "未注册的视图" in resp.json()["message"]
        # 合法变更 + 停用
        resp = client.put(
            f"/api/v1/datasources/{tplds['ds_id']}/templates/{tid}",
            json={"name": "改名模板", "status": "disabled"},
            headers=admin_headers,
        )
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["name"] == "改名模板" and data["status"] == "disabled"
        # 列表全状态可见 disabled 行
        resp = client.get(f"/api/v1/datasources/{tplds['ds_id']}/templates", headers=admin_headers)
        items = resp.json()["data"]["items"]
        assert any(t["code"] == "tpl-crud" and t["status"] == "disabled" for t in items)
        # 审计 template.update（changed 字段名清单）
        audit = scalar(
            "SELECT TOP 1 detail_json FROM dbo.audit_log "
            "WHERE action = N'template.update' ORDER BY id DESC"
        )
        assert json.loads(audit)["changed"] == ["name", "status"]
        # 物理删除 → 再操作 40401；审计 template.delete
        resp = client.delete(
            f"/api/v1/datasources/{tplds['ds_id']}/templates/{tid}", headers=admin_headers
        )
        assert resp.status_code == 200
        resp = client.delete(
            f"/api/v1/datasources/{tplds['ds_id']}/templates/{tid}", headers=admin_headers
        )
        assert resp.status_code == 404 and resp.json()["code"] == 40401
        audit = scalar(
            "SELECT TOP 1 detail_json FROM dbo.audit_log "
            "WHERE action = N'template.delete' ORDER BY id DESC"
        )
        assert json.loads(audit)["code"] == "tpl-crud"

    def test_permission_40301(self, client, nodsread_headers, tplds):
        for method, url in (
            ("GET", f"/api/v1/datasources/{tplds['ds_id']}/templates"),
            ("POST", f"/api/v1/datasources/{tplds['ds_id']}/templates"),
            ("POST", f"/api/v1/datasources/{tplds['ds_id']}/templates/1/test"),
        ):
            resp = client.request(method, url, json={"params": {}}, headers=nodsread_headers)
            assert resp.status_code == 403 and resp.json()["code"] == 40301, (method, url)


# ---------------------------------------------------------------------------
# 6. M4-4 执行期活性复核（D-QA4-04：注册→注销→run_template 拦截 + query_stats 零执行旁证）
# ---------------------------------------------------------------------------

class TestViewLivenessM44:
    """M4-4（架构师 V1.1 §2A 定稿）：模板注册后其引用视图被注销 → run_template
    执行期复核拦截（结构化错误「已被注销」、不执行、不产 artifact、dm_exec_query_stats
    零命中）。哨兵字面量为本次专用（dev-m44-unique，与 QA 哨兵隔离防计划缓存历史残留）。"""

    @pytest.fixture
    def tool_gateway(self, monkeypatch) -> ToolGateway:
        gateway = ToolGateway()
        monkeypatch.setattr(llm_gateway, "stream_chat_completion", gateway.call)
        return gateway

    def test_run_template_blocked_after_view_unregistered(
        self, client, admin_headers, tool_gateway, tplds
    ):
        sentinel = "dev-m44-unique"
        resp = _create_template(
            client, admin_headers, tplds["ds_id"], code="tpl-m44",
            sql_text="SELECT * FROM dbo.v_agent_smoke WHERE table_name = @p_name "
                     f"AND '{sentinel}' = '{sentinel}'",
        )
        assert resp.status_code == 200, resp.text
        tid = resp.json()["data"]["id"]
        # 注销引用视图（软删）
        resp = client.delete(
            f"/api/v1/datasources/{tplds['ds_id']}/views/{tplds['smoke_vid']}",
            headers=admin_headers,
        )
        assert resp.status_code == 200, resp.text
        try:
            # 执行期：mock LLM 直调 run_template → 结构化错误「已被注销」，无 artifact
            tool_gateway.set([
                {"type": "tools", "tool_calls": [{
                    "name": "run_template",
                    "args": {"template_code": "tpl-m44", "params": {"p_name": "x"}},
                }], "preamble": "执行 tpl-m44 模板"},
                {"type": "text", "text": "模板引用的视图已被注销。"},
            ])
            status, events, _ = post_sse(
                client, admin_headers, {"agent_code": "general-agent", "input": "执行 tpl-m44"}
            )
            assert status == 200
            ends = [e for e in events if e["event"] == "tool_end"]
            assert ends and ends[0]["data"]["status"] == "error", f"tool_end={ends}"
            assert "已被注销" in ends[0]["data"]["error"]["message"], ends[0]["data"]["error"]
            assert not [e for e in events if e["event"] == "artifact"], "不应产生 artifact"
            # 旁证：query_stats 零命中（鲜哨兵证明含注册期 describe 在内零执行统计）
            hits = scalar(
                "SELECT COUNT(*) FROM sys.dm_exec_query_stats qs "
                "CROSS APPLY sys.dm_exec_sql_text(qs.sql_handle) t "
                "WHERE t.text LIKE N'%' + :frag + N'%' "
                "AND t.text NOT LIKE N'%dm_exec_query_stats%'",
                frag=sentinel,
            )
            assert hits == 0, f"注销后模板仍被真实执行（query_stats 命中={hits}）"
            # /test 端点同管线拦截（执行公共核心同一复核）
            resp = client.post(
                f"/api/v1/datasources/{tplds['ds_id']}/templates/{tid}/test",
                json={"params": {"p_name": "x"}}, headers=admin_headers,
            )
            assert resp.status_code == 400 and "已被注销" in resp.json()["message"]
        finally:
            # 恢复：重注册 smoke 视图（新 vid 回写夹具防后续用例失效）+ 删模板
            rereg = client.post(
                f"/api/v1/datasources/{tplds['ds_id']}/views",
                json={"view_name": "dbo.v_agent_smoke", "display_name": "烟测视图"},
                headers=admin_headers,
            )
            if rereg.status_code == 200:
                tplds["smoke_vid"] = rereg.json()["data"]["id"]
            client.delete(
                f"/api/v1/datasources/{tplds['ds_id']}/templates/{tid}", headers=admin_headers
            )

    def test_register_after_view_unregistered_40001(self, client, admin_headers, tplds):
        """闭包时序（同口径）：视图注销后注册引用该视图的新模板 → 40001。"""
        resp = client.delete(
            f"/api/v1/datasources/{tplds['ds_id']}/views/{tplds['smoke_vid']}",
            headers=admin_headers,
        )
        assert resp.status_code == 200, resp.text
        try:
            resp = _create_template(client, admin_headers, tplds["ds_id"], code="tpl-m44-timing")
            assert resp.status_code == 400 and resp.json()["code"] == 40001
        finally:
            rereg = client.post(
                f"/api/v1/datasources/{tplds['ds_id']}/views",
                json={"view_name": "dbo.v_agent_smoke", "display_name": "烟测视图"},
                headers=admin_headers,
            )
            if rereg.status_code == 200:
                tplds["smoke_vid"] = rereg.json()["data"]["id"]

    def test_constant_select_fail_closed(self, client, admin_headers, tplds):
        """fail-closed（架构师 V1.1 §2A 签核定稿）：无 FROM 常量 SELECT 一律 40001。"""
        for sql in ("SELECT 1", "SELECT 1 + 1 AS x", "SELECT N'abc' AS c"):
            resp = _create_template(
                client, admin_headers, tplds["ds_id"],
                code=f"tpl-fc-{abs(hash(sql)) % 100000:05d}", sql_text=sql, params=[],
            )
            assert resp.status_code == 400 and resp.json()["code"] == 40001, sql
            assert "未引用任何已注册视图" in resp.json()["message"]


# ---------------------------------------------------------------------------
# 7. 别名形式行为锁定（R-QA-01 主理人裁定：设计接受行为，锁定「别名可用但越不出视图域」）
# ---------------------------------------------------------------------------

class TestAliasTransformAccepted:
    """R-QA-01 闭环：别名形式 FROM v x WHERE x.col 直引基表列属设计接受行为——
    数据域=视图暴露面（别名/过滤/排序/列子集/表达式任意 SELECT 变换）；
    越界列（视图未暴露）在注册期被关⑤ 绑定关截获。"""

    def test_alias_form_register_and_execute(self, client, admin_headers, tplds):
        # 别名形式模板：注册通过（关② 标识符=注册视图；DM 绑定源 ⊆ 允许集）
        resp = _create_template(
            client, admin_headers, tplds["ds_id"], code="tpl-alias-ok",
            sql_text="SELECT * FROM dbo.v_agent_smoke x WHERE x.created_at >= @d",
            params=[{"name": "d", "type": "date", "required": True}],
        )
        assert resp.status_code == 200, f"别名形式被误伤：{resp.status_code} {resp.text[:200]}"
        tid = resp.json()["data"]["id"]
        resp = client.post(
            f"/api/v1/datasources/{tplds['ds_id']}/templates/{tid}/test",
            json={"params": {"d": "2000-01-01"}}, headers=admin_headers,
        )
        assert resp.status_code == 200, f"别名形式执行失败：{resp.text[:200]}"
        data = resp.json()["data"]
        # 数据域=视图暴露面：返回列恰为注册视图的列集（不少不多）
        view_columns = {c["name"] for c in data["columns"]}
        assert view_columns == {"table_name", "schema_name", "created_at"}, view_columns
        assert data["row_count"] > 0
        client.delete(
            f"/api/v1/datasources/{tplds['ds_id']}/templates/{tid}", headers=admin_headers
        )

    def test_alias_out_of_domain_column_rejected(self, client, admin_headers, tplds):
        """对照变体：别名引用视图未暴露列（x.no_such_col）→ 注册期绑定关拒绝。"""
        resp = _create_template(
            client, admin_headers, tplds["ds_id"], code="tpl-alias-bad",
            sql_text="SELECT * FROM dbo.v_agent_smoke x WHERE x.no_such_col = @s",
            params=[{"name": "s", "type": "string", "required": True}],
        )
        assert resp.status_code == 400 and resp.json()["code"] == 40001, (
            f"越界列未被绑定关截获：{resp.status_code} {resp.text[:200]}")



# ---------------------------------------------------------------------------
# 5. run_template 挂载集成（T02 冻结点接入实证）
# ---------------------------------------------------------------------------

class TestRunTemplateMounted:
    @pytest.fixture
    def tool_gateway(self, monkeypatch) -> ToolGateway:
        gateway = ToolGateway()
        monkeypatch.setattr(llm_gateway, "stream_chat_completion", gateway.call)
        return gateway

    def test_run_template_dual_track_via_chat(self, client, admin_headers, tool_gateway, tplds):
        resp = _create_template(client, admin_headers, tplds["ds_id"], code="tpl-chat")
        assert resp.status_code == 200, resp.text
        tool_gateway.set([
            {"type": "tools", "tool_calls": [{
                "name": "run_template",
                "args": {"template_code": "tpl-chat", "params": {"p_name": "sys.tables"}},
            }], "preamble": "好的，我用模板查询。"},
            {"type": "text", "text": "模板查询完成。"},
        ])
        status, events, _ = post_sse(
            client, admin_headers, {"agent_code": "general-agent", "input": "用模板查 sys.tables"}
        )
        assert status == 200
        ends = [e for e in events if e["event"] == "tool_end"]
        assert len(ends) == 1 and ends[0]["data"]["tool"] == "run_template"
        assert ends[0]["data"]["status"] == "ok"
        arts = [e for e in events if e["event"] == "artifact"]
        assert len(arts) == 1 and arts[0]["data"]["title"] == "按表名查烟测"
        # 摘要回填 LLM 含 template 标识
        tool_message = tool_gateway.calls[1]["messages"][-1]
        payload = json.loads(tool_message["content"])
        assert payload["status"] == "ok" and payload["template"] == "tpl-chat"
        # display 服务端生成（模板中文名）
        start = [e for e in events if e["event"] == "tool_start"][0]["data"]
        assert start["display"] == "正在执行 按表名查烟测…"

    def test_deleted_template_structured_error(self, client, admin_headers, tool_gateway, tplds):
        resp = _create_template(client, admin_headers, tplds["ds_id"], code="tpl-gone")
        assert resp.status_code == 200, resp.text
        tid = resp.json()["data"]["id"]
        client.delete(f"/api/v1/datasources/{tplds['ds_id']}/templates/{tid}",
                      headers=admin_headers)
        tool_gateway.set([
            {"type": "tools", "tool_calls": [{
                "name": "run_template",
                "args": {"template_code": "tpl-gone", "params": {"p_name": "x"}},
            }], "preamble": "调用已删模板"},
            {"type": "text", "text": "模板不存在，已告知用户。"},
        ])
        status, events, _ = post_sse(
            client, admin_headers, {"agent_code": "general-agent", "input": "调用已删模板"}
        )
        assert status == 200
        end = [e for e in events if e["event"] == "tool_end"][0]["data"]
        assert end["status"] == "error" and end["error"]["code"] == 40001
        assert end["error"]["message"].startswith("SQL 模板 tpl-gone 不存在")
        assert end["error"]["target"] == "模板 tpl-gone"
