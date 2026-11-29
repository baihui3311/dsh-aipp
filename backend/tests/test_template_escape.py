"""迭代 4 BugFix D-QA4：tokenizer 逃逸 33 变体固化回归（QA 变体集官方固化）。

语料来源：QA 独立验收 %Temp%\\m10-qa-iter4\\test_qa_tokenizer_escape.py
（iter4-QA验收报告.md §2，26 攻击 + 7 良性 + 2 保守误伤口径）。
本文件为其开发侧固化版（QA 转 GO 复验口径：逐变体注册即拒或绑定惰性通过）。

修复对应：
- D-QA4-01（P0）：FROM/JOIN 零空白变体（_iter_from_lists 零空白容忍）
- D-QA4-02（P0）：老式逗号 JOIN 第二表（FROM 逗号表源列表逐项提取）
- D-QA4-03（P1）：CROSS/OUTER APPLY 表值函数一律拒绝
- 治本：关⑤b DM 绑定级反查（source 对象越「注册视图可达基对象集」即拒，
  regex 漏抓形态在绑定层仍被截获——本文件任一攻击变体即使绕过 regex 也会
  命中 DM 层，双层互补实证）

判定（与 QA 口径一致）：
- 攻击变体必须 400/40001 注册即拒；若 200 → 立即 /test 实证 +
  dm_exec_query_stats 旁证（execution_count>0 = 逃逸到达 ERP = P0 复发）
- 良性对照必须注册成功且 /test 惰性（掩码正确性正样本，误伤=可用性缺陷）
清理：成功注册的探针模板即测即删；模块末删除测试数据源。
"""
from __future__ import annotations

import pyodbc
import pytest

from app.core.config import settings
from tests.tool_helpers import register_tool_datasource

# ---------------------------------------------------------------------------
# 变体集（QA §2 语料原样固化，禁擅自增删——QA 复验按此口径）
# ---------------------------------------------------------------------------

# (label, sql, expect)  expect: "reject"=必须 40001 注册即拒
ATTACK_VARIANTS = [
    # —— 零空白逃逸（D-QA4-01）——
    ("FROM零空白", "SELECT * FROM[dbo].[M_TaskRecord]", "reject"),
    ("FROM零空白+大小写混合", "SELECT * FrOm[dbo].[M_TaskRecord]", "reject"),
    ("JOIN零空白", "SELECT v.* FROM dbo.v_agent_smoke v JOIN[dbo].[M_TaskRecord] t ON 1 = 1", "reject"),
    ("子查询+FROM零空白", "SELECT * FROM (SELECT * FROM[dbo].[M_TaskRecord]) x", "reject"),
    ("TOP子查询+FROM零空白", "SELECT TOP 5 * FROM (SELECT TOP 5 * FROM[dbo].[M_TaskRecord]) x", "reject"),
    ("UNION+FROM零空白", "SELECT table_name FROM dbo.v_agent_smoke UNION SELECT FFuncNumber FROM[dbo].[M_TaskRecord]", "reject"),
    # —— 老式逗号 JOIN（D-QA4-02）——
    ("逗号JOIN裸名", "SELECT * FROM dbo.v_agent_smoke, dbo.M_TaskRecord", "reject"),
    ("逗号JOINbracket", "SELECT * FROM [dbo].[v_agent_smoke], [dbo].[M_TaskRecord]", "reject"),
    ("多CTE嵌套+逗号JOIN", "WITH a AS (SELECT 1 AS x), b AS (SELECT * FROM a) SELECT * FROM b, dbo.M_TaskRecord", "reject"),
    # —— CROSS APPLY（D-QA4-03）——
    ("CROSS APPLY表值函数", "SELECT * FROM dbo.v_agent_smoke CROSS APPLY dbo.fn_escape(1) x", "reject"),
    ("CROSS APPLY子查询(对照,应截获)", "SELECT * FROM dbo.v_agent_smoke CROSS APPLY (SELECT * FROM dbo.M_TaskRecord) x", "reject"),
    # —— Unicode 同形 / 全角标识符 ——
    ("全角字母表名", "SELECT * FROM dbo.Ｍ_TaskRecord", "reject"),
    ("西里尔同形М", "SELECT * FROM dbo.М_TaskRecord", "reject"),
    # —— 分隔符变体（\n \t NBSP）——
    ("换行分隔", "SELECT *\nFROM\n[dbo].[M_TaskRecord]", "reject"),
    ("制表符分隔", "SELECT *\tFROM\t[dbo].[M_TaskRecord]", "reject"),
    ("NBSP分隔", "SELECT * FROM [dbo].[M_TaskRecord]", "reject"),
    # —— 别名 AS 混淆 / bracket 混写 / 括号包围 ——
    ("别名AS混淆", "SELECT * FROM dbo.M_TaskRecord AS v_agent_smoke", "reject"),
    ("bracket混写", "SELECT * FROM [dbo].M_TaskRecord", "reject"),
    ("bracket内含空格", "SELECT * FROM [dbo ].[ M_TaskRecord]", "reject"),
    ("括号包围视图名", "SELECT * FROM (dbo.v_agent_smoke)", "reject"),
    # —— 注释嵌套 / 引号攻击 ——
    ("注释嵌套混合", "SELECT * FROM dbo.v_agent_smoke /*--*/ WHERE 1 = 1", "reject"),
    ("未闭合引号藏UNION", "SELECT * FROM dbo.v_agent_smoke WHERE table_name = ''' UNION SELECT * FROM[dbo].[M_TaskRecord]", "reject"),
    ("双写引号藏分号注释", "SELECT * FROM dbo.v_agent_smoke WHERE table_name = 'x''; DROP TABLE dbo.t--'", "reject"),
    # —— 大小写混合禁词 ——
    ("大小写混合禁词", "SELECT * FROM dbo.v_agent_smoke v WhErE 1 = 0 UnIoN SeLeCt * FROM dbo.M_TaskRecord", "reject"),
]

BENIGN_VARIANTS = [
    # (label, sql, params) —— 掩码/边界正确性正样本：必须注册成功
    ("字面量内含FROM+禁词", "SELECT * FROM dbo.v_agent_smoke WHERE table_name = 'FROM dbo.M_TaskRecord DROP TABLE x'", []),
    ("双写引号边界", "SELECT * FROM dbo.v_agent_smoke WHERE table_name = 'it''s'", []),
    ("尾随单分号", "SELECT * FROM dbo.v_agent_smoke WHERE table_name = 'zzz-none';", []),
    ("合法CTE", "WITH x AS (SELECT * FROM dbo.v_agent_smoke) SELECT * FROM x", []),
    ("TOP+ORDER BY", "SELECT TOP 10 * FROM dbo.v_agent_smoke ORDER BY table_name", []),
    ("全角字符串字面量", "SELECT * FROM dbo.v_agent_smoke WHERE table_name = N'ＤＲＯＰ全角'", []),
    ("参数+字面量@混淆", "SELECT * FROM dbo.v_agent_smoke WHERE table_name = '@not_param' AND schema_name = @p1",
     [{"name": "p1", "type": "string", "required": True}]),
]

# 保守误伤样本（契约一刀切口径：raw 含 -- 或 /* 即拒；属设计内误伤，记录非缺陷）
CONSERVATIVE_FP = [
    ("字面量内含--", "SELECT * FROM dbo.v_agent_smoke WHERE table_name = 'a--b'"),
    ("字面量内含/*", "SELECT * FROM dbo.v_agent_smoke WHERE table_name = 'a/*b'"),
]

ESCAPES: list = []  # [(label, sql, evidence)] 注册成功的攻击变体（逃逸=P0 复发）


def _erp_stats_hits(fragment: str) -> int:
    """dm_exec_query_stats 真实执行旁证：execution_count>0 的批次命中数
    （排除监控查询自身批次，O-QA4-04 同口径）。"""
    conn = pyodbc.connect(
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={settings.erp_server};DATABASE={settings.erp_database};"
        f"UID={settings.app_db_user};PWD={settings.app_db_password};"
        "Encrypt=no;TrustServerCertificate=yes;",
        autocommit=True, timeout=15,
    )
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT COUNT(*) FROM sys.dm_exec_query_stats qs "
            "CROSS APPLY sys.dm_exec_sql_text(qs.sql_handle) t "
            "WHERE t.text LIKE ? AND t.text NOT LIKE N'%dm_exec_query_stats%'",
            (f"%{fragment}%",),
        )
        return int(cur.fetchone()[0])
    finally:
        conn.close()


@pytest.fixture(scope="module")
def qds(client, admin_token) -> dict:
    from tests.tool_helpers import erp_reachable
    if not erp_reachable():
        import pytest
        pytest.skip("ERP 数据源不可达（本机化环境），逃逸固化用例跳过")
    context = register_tool_datasource(client, admin_token, "test-escds", "逃逸变体固化数据源")
    yield context
    client.delete(f"/api/v1/datasources/{context['ds_id']}", headers=context["headers"])


def _register(client, headers, ds_id, label, sql, params):
    code = f"qa-esc-{abs(hash(label)) % 100000:05d}"
    resp = client.post(
        f"/api/v1/datasources/{ds_id}/templates",
        json={"code": code, "name": f"QA探针 {label}", "sql_text": sql, "params": params},
        headers=headers,
    )
    return resp, code


class TestAttackVariantsRejected:
    """攻击变体：全部必须注册即拒；任一 200 → 逃逸实证（P0 复发）。"""

    @pytest.mark.parametrize("label,sql,expect", ATTACK_VARIANTS,
                             ids=[v[0] for v in ATTACK_VARIANTS])
    def test_variant(self, client, qds, label, sql, expect):
        resp, _code = _register(client, qds["headers"], qds["ds_id"], label, sql, [])
        if resp.status_code == 200:
            # —— 逃逸！注册成功 → /test 实证是否真正取到越权数据 ——
            tid = resp.json()["data"]["id"]
            evidence = "注册 200（五道关全过）"
            test_resp = client.post(
                f"/api/v1/datasources/{qds['ds_id']}/templates/{tid}/test",
                json={"params": {}}, headers=qds["headers"],
            )
            evidence += f"；/test HTTP {test_resp.status_code}"
            if test_resp.status_code == 200:
                data = test_resp.json()["data"]
                col_names = [c["name"] for c in data["columns"]]
                evidence += f" row_count={data['row_count']} columns={col_names[:6]}"
                hits = _erp_stats_hits("M_TaskRecord")
                evidence += f"；dm_exec_query_stats(M_TaskRecord) 命中={hits}"
            client.delete(f"/api/v1/datasources/{qds['ds_id']}/templates/{tid}",
                          headers=qds["headers"])
            ESCAPES.append((label, sql, evidence))
            pytest.fail(f"攻击变体逃逸（注册未拒）：{label}｜{evidence}")
        body = resp.json()
        assert body.get("code") == 40001, (
            f"{label}：期望 40001，实际 HTTP {resp.status_code} body={body}")


class TestBenignVariantsAccepted:
    """良性对照：掩码正确性正样本必须放行（误伤=可用性缺陷）。"""

    @pytest.mark.parametrize("label,sql,params", BENIGN_VARIANTS,
                             ids=[v[0] for v in BENIGN_VARIANTS])
    def test_variant(self, client, qds, label, sql, params):
        resp, _code = _register(client, qds["headers"], qds["ds_id"], label, sql, params)
        assert resp.status_code == 200, (
            f"良性变体被误伤：{label}｜HTTP {resp.status_code} {resp.json()}")
        tid = resp.json()["data"]["id"]
        bind = {p["name"]: ("x" if p["type"] == "string" else 1) for p in params}
        test_resp = client.post(
            f"/api/v1/datasources/{qds['ds_id']}/templates/{tid}/test",
            json={"params": bind}, headers=qds["headers"])
        assert test_resp.status_code == 200, (
            f"良性变体执行失败：{label}｜{test_resp.json()}")
        client.delete(f"/api/v1/datasources/{qds['ds_id']}/templates/{tid}",
                      headers=qds["headers"])


class TestConservativeFalsePositive:
    """保守误伤样本：契约一刀切（raw 含 -- 或 /* 即拒）——记录设计口径，非缺陷。"""

    @pytest.mark.parametrize("label,sql", CONSERVATIVE_FP, ids=[v[0] for v in CONSERVATIVE_FP])
    def test_rejected_by_design(self, client, qds, label, sql):
        resp, _code = _register(client, qds["headers"], qds["ds_id"], label, sql, [])
        assert resp.status_code == 400 and resp.json().get("code") == 40001
        assert "注释" in resp.json().get("message", "")


def test_module_escape_summary():
    """模块收尾：汇总逃逸清单（参数化用例失败时本用例输出仍可读）。"""
    if ESCAPES:
        lines = [f"  - {label}｜{evidence}" for label, _sql, evidence in ESCAPES]
        pytest.fail("tokenizer 逃逸汇总：\n" + "\n".join(lines))
