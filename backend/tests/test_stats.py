"""用量统计与系统状态用例（迭代 5 / T03 验收 1/2，D5-5/D5-10，契约 7.2/7.5）。

核心=A1① 机器化：接口响应与附录 C 对账 SQL 结果集**逐字段一致**（SQL 结果集为
期望值，非手算期望，R3 缓释）。覆盖：
- 四维度（day/user/model/agent）对账 + estimated 真实/估算分列与 est_ratio
- retry 成行计入（retry_of 行独立计入 calls）；agent 孤行/NULL 会话归「未知」
- UTC 日界边界（from 00:00:00 计入、to+1 天 00:00:00 剔除）；tool_calls 并入按日
- 范围参数 40001 矩阵（dim 枚举外/起止倒置/超 90 天/日期格式非法）
- /system/status 完整快照（8 表行数与直查一致）
- 权限矩阵：demo/r_noperm 直调 40301；r_user 授 stats:read 后即通（A2③ 后端半）

造数窗口 2026-08-25~2026-08-27（真实数据集中于 2026-08-30，窗口内零存量）；
llm/会话行用例内 finally 删除 + conftest 水位线夹具会话末双保险，tool.invoke
审计行随 chat 清理夹具会话末清理。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List

import pytest
from sqlalchemy import text

from app.core.config import settings
from app.core.database import SessionLocal
from app.services import stats_service

FROM = "2026-08-25"
TO = "2026-08-27"

# ---------------------------------------------------------------------------
# 附录 C 对账 SQL（逐字一致，A1① 判定基准；:frm/:to 为闭区间日期）
# ---------------------------------------------------------------------------

_AGG_COLS = """
       COUNT(*)                                           AS calls,
       SUM(CASE WHEN estimated = 0 THEN COALESCE(tokens_in, 0)  ELSE 0 END) AS tokens_in_real,
       SUM(CASE WHEN estimated = 1 THEN COALESCE(tokens_in, 0)  ELSE 0 END) AS tokens_in_est,
       SUM(CASE WHEN estimated = 0 THEN COALESCE(tokens_out, 0) ELSE 0 END) AS tokens_out_real,
       SUM(CASE WHEN estimated = 1 THEN COALESCE(tokens_out, 0) ELSE 0 END) AS tokens_out_est,
       SUM(CASE WHEN [status] = 'error' THEN 1 ELSE 0 END) AS error_count
"""
_RANGE = """
WHERE tenant_id = 1
  AND created_at >= CAST(:frm AS datetime2)
  AND created_at <  DATEADD(day, 1, CAST(:to AS datetime2))
"""
# 带别名变体（C.2~C.4 含 JOIN 时消歧：chat_session 亦有 status 列）
_AGG_COLS_L = """
       COUNT(*)                                           AS calls,
       SUM(CASE WHEN l.estimated = 0 THEN COALESCE(l.tokens_in, 0)  ELSE 0 END) AS tokens_in_real,
       SUM(CASE WHEN l.estimated = 1 THEN COALESCE(l.tokens_in, 0)  ELSE 0 END) AS tokens_in_est,
       SUM(CASE WHEN l.estimated = 0 THEN COALESCE(l.tokens_out, 0) ELSE 0 END) AS tokens_out_real,
       SUM(CASE WHEN l.estimated = 1 THEN COALESCE(l.tokens_out, 0) ELSE 0 END) AS tokens_out_est,
       SUM(CASE WHEN l.[status] = 'error' THEN 1 ELSE 0 END) AS error_count
"""
_RANGE_L = """
WHERE l.tenant_id = 1
  AND l.created_at >= CAST(:frm AS datetime2)
  AND l.created_at <  DATEADD(day, 1, CAST(:to AS datetime2))
"""

# C.1 按日维度
C1_SQL = (
    "SELECT CONVERT(date, created_at) AS [key]," + _AGG_COLS
    + "FROM dbo.llm_call_log" + _RANGE
    + "GROUP BY CONVERT(date, created_at) ORDER BY [key]"
)
# C.2 按用户维度
C2_SQL = (
    "SELECT l.user_id AS [key]," + _AGG_COLS_L
    + "FROM dbo.llm_call_log l" + _RANGE_L
    + "GROUP BY l.user_id ORDER BY calls DESC"
)
# C.3 按模型维度
C3_SQL = (
    "SELECT l.model AS [key]," + _AGG_COLS_L
    + "FROM dbo.llm_call_log l" + _RANGE_L
    + "GROUP BY l.model ORDER BY calls DESC"
)
# C.4 按智能体维度（悬挂/NULL 归「未知」）
C4_SQL = (
    "SELECT COALESCE(s.agent_code, N'unknown') AS [key]," + _AGG_COLS_L
    + "FROM dbo.llm_call_log l LEFT JOIN dbo.chat_session s ON s.id = l.session_id"
    + _RANGE_L
    + "GROUP BY COALESCE(s.agent_code, N'unknown') ORDER BY calls DESC"
)
# C.5 tool_calls（并入按日维度）
C5_SQL = (
    "SELECT CONVERT(date, created_at) AS [key], COUNT(*) AS tool_calls "
    "FROM dbo.audit_log WHERE tenant_id = 1 AND action = N'tool.invoke'"
    " AND created_at >= CAST(:frm AS datetime2)"
    " AND created_at < DATEADD(day, 1, CAST(:to AS datetime2))"
    " GROUP BY CONVERT(date, created_at)"
)
# 汇总（C.1 无 GROUP BY 同式）
C_SUM_SQL = "SELECT" + _AGG_COLS + "FROM dbo.llm_call_log" + _RANGE


# ---------------------------------------------------------------------------
# 造数（窗口 2026-08-25~27；边界行 08-25 00:00:00 计入 / 08-28 00:00:00 剔除）
# ---------------------------------------------------------------------------


def _insert_llm(db, *, user_id: int, model: str, session_id, created_at: datetime,
                estimated: int = 0, tokens_in=None, tokens_out=None,
                status: str = "ok", retry_of=None, error_type=None) -> int:
    return int(db.execute(
        text(
            "INSERT INTO dbo.llm_call_log (tenant_id, user_id, session_id, message_id, "
            "provider, model, attempt, round_no, retry_of, tokens_in, tokens_out, "
            "estimated, latency_ms, status, error_type, created_at) "
            "OUTPUT INSERTED.id "
            "VALUES (1, :uid, :sid, NULL, N'deepseek', :model, 1, 1, :retry, :tin, "
            ":tout, :est, 120, :status, :etype, :cat)"
        ),
        {"uid": user_id, "sid": session_id, "model": model, "retry": retry_of,
         "tin": tokens_in, "tout": tokens_out, "est": estimated, "status": status,
         "etype": error_type, "cat": created_at},
    ).scalar())


def _insert_tool_invoke(db, created_at: datetime) -> int:
    return int(db.execute(
        text(
            "INSERT INTO dbo.audit_log (tenant_id, user_id, action, target, detail_json, "
            "ip, created_at) OUTPUT INSERTED.id "
            "VALUES (1, 1, N'tool.invoke', N'tool:list_views', N'{}', N'127.0.0.1', :cat)"
        ),
        {"cat": created_at},
    ).scalar())


@pytest.fixture
def stats_seed():
    """造数：2 天 6 行有效（真实/估算/retry 错误/孤儿/NULL 会话混合）+ 1 行窗外界。"""
    db = SessionLocal()
    llm_ids: List[int] = []
    audit_ids: List[int] = []
    session_id = None
    try:
        session_id = int(db.execute(
            text(
                "INSERT INTO dbo.chat_session (tenant_id, user_id, agent_code, title, "
                "status, created_at, updated_at) OUTPUT INSERTED.id "
                "VALUES (1, 1, N'test.statsagent', N'test.stats', N'active', "
                "SYSUTCDATETIME(), SYSUTCDATETIME())"
            )
        ).scalar())
        d0 = datetime(2026, 8, 25, 12, 0, 0)
        d1 = datetime(2026, 8, 26, 9, 0, 0)
        # d0：真实行 / 估算行 / retry 错误行（tokens NULL、retry_of 链）/ 00:00:00 边界行
        row1 = _insert_llm(db, user_id=1, model="deepseek-v4-flash", session_id=session_id,
                           created_at=d0, tokens_in=100, tokens_out=50)
        llm_ids.append(row1)
        llm_ids.append(_insert_llm(db, user_id=1, model="deepseek-v4-flash",
                                   session_id=session_id, created_at=d0, estimated=1,
                                   tokens_in=200, tokens_out=80))
        llm_ids.append(_insert_llm(db, user_id=1, model="deepseek-v4-pro",
                                   session_id=session_id, created_at=d0, status="error",
                                   retry_of=row1, error_type="timeout"))
        llm_ids.append(_insert_llm(db, user_id=1, model="deepseek-v4-flash",
                                   session_id=session_id,
                                   created_at=datetime(2026, 8, 25, 0, 0, 0),
                                   tokens_in=1, tokens_out=1))
        # d1：NULL 会话估算行（→ agent 未知）/ 悬挂会话真实行（→ agent 未知）
        llm_ids.append(_insert_llm(db, user_id=2, model="deepseek-v4-flash",
                                   session_id=None, created_at=d1, estimated=1,
                                   tokens_in=10, tokens_out=5))
        llm_ids.append(_insert_llm(db, user_id=2, model="deepseek-v4-flash",
                                   session_id=999999999, created_at=d1,
                                   tokens_in=30, tokens_out=20))
        # 窗外界：to+1 天 00:00:00 整（巨额 tokens，泄漏即破对账）
        llm_ids.append(_insert_llm(db, user_id=1, model="deepseek-v4-flash",
                                   session_id=session_id,
                                   created_at=datetime(2026, 8, 28, 0, 0, 0),
                                   tokens_in=999999, tokens_out=999999))
        # tool_calls：d0×2 / d1×1 / 窗外 08-28×1
        audit_ids.append(_insert_tool_invoke(db, d0))
        audit_ids.append(_insert_tool_invoke(db, d0))
        audit_ids.append(_insert_tool_invoke(db, d1))
        audit_ids.append(_insert_tool_invoke(db, datetime(2026, 8, 28, 0, 0, 0)))
        db.commit()
        yield {"session_id": session_id}
    finally:
        db.execute(
            text("DELETE FROM dbo.audit_log WHERE id IN "
                 + f"({','.join(str(i) for i in audit_ids)})")
            if audit_ids else text("SELECT 1 WHERE 1 = 0")
        )
        db.execute(
            text("DELETE FROM dbo.llm_call_log WHERE id IN "
                 + f"({','.join(str(i) for i in llm_ids)})")
            if llm_ids else text("SELECT 1 WHERE 1 = 0")
        )
        if session_id is not None:
            db.execute(
                text("DELETE FROM dbo.chat_session WHERE id = :sid"), {"sid": session_id}
            )
        db.commit()
        db.close()


# ---------------------------------------------------------------------------
# 对账断言辅助（SQL 结果集为期望值，逐字段比对）
# ---------------------------------------------------------------------------


def _ratios(calls: int, errors: int, tin_r: int, tin_e: int, tout_r: int, tout_e: int):
    """与 D5-5③④ 同式（应用层与对账同式计算）。"""
    total = tin_r + tin_e + tout_r + tout_e
    return (
        round((tin_e + tout_e) / total, 3) if total else 0.0,
        round(errors / calls, 3) if calls else 0.0,
    )


def _assert_row(api_row: Dict[str, Any], sql_row: Any, key) -> None:
    """单行逐字段对账：五列 + calls + error_count 直等，比率同式重算。"""
    assert api_row["key"] == key
    for field in ("calls", "tokens_in_real", "tokens_in_est",
                  "tokens_out_real", "tokens_out_est", "error_count"):
        assert api_row[field] == int(sql_row[field]), (
            f"字段 {field} 不一致：接口={api_row[field]} SQL={int(sql_row[field])}"
        )
    est_ratio, fail_rate = _ratios(
        int(sql_row["calls"]), int(sql_row["error_count"]),
        int(sql_row["tokens_in_real"]), int(sql_row["tokens_in_est"]),
        int(sql_row["tokens_out_real"]), int(sql_row["tokens_out_est"]),
    )
    assert api_row["est_ratio"] == est_ratio
    assert api_row["fail_rate"] == fail_rate


def _assert_summary(api_summary: Dict[str, Any], sql_row: Any) -> None:
    """summary 逐字段对账（无 GROUP BY 同式汇总）。"""
    for field in ("calls", "tokens_in_real", "tokens_in_est",
                  "tokens_out_real", "tokens_out_est", "error_count"):
        assert api_summary[field] == int(sql_row[field] or 0)
    est_ratio, fail_rate = _ratios(
        int(sql_row["calls"] or 0), int(sql_row["error_count"] or 0),
        int(sql_row["tokens_in_real"] or 0), int(sql_row["tokens_in_est"] or 0),
        int(sql_row["tokens_out_real"] or 0), int(sql_row["tokens_out_est"] or 0),
    )
    assert api_summary["est_ratio"] == est_ratio
    assert api_summary["fail_rate"] == fail_rate


def _get_usage(client, headers, **params) -> Dict[str, Any]:
    resp = client.get("/api/v1/stats/usage", headers=headers, params=params)
    assert resp.status_code == 200, f"usage 调用失败：{resp.text}"
    return resp.json()["data"]


class TestUsageReconciliation:
    """四维度对账（A1① 机器化：接口 vs 附录 C SQL 逐字段 100% 一致）。"""

    def test_dim_day_matches_c1(self, client, admin_headers, stats_seed):
        data = _get_usage(client, admin_headers, dim="day", **{"from": FROM, "to": TO})
        assert data["dim"] == "day" and data["from"] == FROM and data["to"] == TO
        db = SessionLocal()
        try:
            exp = list(db.execute(text(C1_SQL), {"frm": FROM, "to": TO}).mappings())
            assert [r["key"] for r in data["rows"]] == [str(r["key"]) for r in exp]
            for api_row, sql_row in zip(data["rows"], exp):
                _assert_row(api_row, sql_row, str(sql_row["key"]))
                assert api_row["label"] is None
            # tool_calls 并入（C.5）：d0=2 / d1=1；窗外 08-28 行不并入
            tc = {str(r["key"]): int(r["tool_calls"])
                  for r in db.execute(text(C5_SQL), {"frm": FROM, "to": TO}).mappings()}
            assert tc == {"2026-08-25": 2, "2026-08-26": 1}
            for api_row in data["rows"]:
                assert api_row["tool_calls"] == tc.get(api_row["key"], 0)
            # summary 对账 + 窗外界 999999 行未泄漏
            _assert_summary(data["summary"], db.execute(
                text(C_SUM_SQL), {"frm": FROM, "to": TO}).mappings().one())
            assert all(r["tokens_in_real"] < 999999 for r in data["rows"])
            # 手算锚点：d0 4 行（含 00:00:00 边界行与 retry 行），est 分列
            d0 = next(r for r in data["rows"] if r["key"] == "2026-08-25")
            assert d0["calls"] == 4 and d0["tokens_in_est"] == 200
            assert d0["tokens_in_real"] == 101 and d0["fail_rate"] == 0.25
            assert d0["est_ratio"] == round(280 / 432, 3)
        finally:
            db.close()

    def test_dim_user_matches_c2(self, client, admin_headers, stats_seed):
        data = _get_usage(client, admin_headers, dim="user", **{"from": FROM, "to": TO})
        db = SessionLocal()
        try:
            exp = list(db.execute(text(C2_SQL), {"frm": FROM, "to": TO}).mappings())
            assert len(data["rows"]) == len(exp) == 2
            for api_row, sql_row in zip(data["rows"], exp):
                _assert_row(api_row, sql_row, int(sql_row["key"]))
            labels = {r["key"]: r["label"] for r in data["rows"]}
            assert labels[1] == "系统管理员（admin）"
            assert labels[2] == "演示用户（demo）"
            _assert_summary(data["summary"], db.execute(
                text(C_SUM_SQL), {"frm": FROM, "to": TO}).mappings().one())
        finally:
            db.close()

    def test_dim_model_matches_c3(self, client, admin_headers, stats_seed):
        data = _get_usage(client, admin_headers, dim="model", **{"from": FROM, "to": TO})
        db = SessionLocal()
        try:
            exp = list(db.execute(text(C3_SQL), {"frm": FROM, "to": TO}).mappings())
            assert [r["key"] for r in data["rows"]] == [str(r["key"]) for r in exp]
            for api_row, sql_row in zip(data["rows"], exp):
                _assert_row(api_row, sql_row, str(sql_row["key"]))
                assert api_row["label"] is None
            by_key = {r["key"]: r for r in data["rows"]}
            assert by_key["deepseek-v4-flash"]["calls"] == 5  # retry 行独立计入
            assert by_key["deepseek-v4-pro"]["calls"] == 1
            assert by_key["deepseek-v4-pro"]["error_count"] == 1
        finally:
            db.close()

    def test_dim_agent_matches_c4_unknown_bucket(self, client, admin_headers, stats_seed):
        data = _get_usage(client, admin_headers, dim="agent", **{"from": FROM, "to": TO})
        db = SessionLocal()
        try:
            exp = list(db.execute(text(C4_SQL), {"frm": FROM, "to": TO}).mappings())
            assert [r["key"] for r in data["rows"]] == [str(r["key"]) for r in exp]
            for api_row, sql_row in zip(data["rows"], exp):
                _assert_row(api_row, sql_row, str(sql_row["key"]))
            by_key = {r["key"]: r for r in data["rows"]}
            assert by_key["test.statsagent"]["calls"] == 4
            assert by_key["test.statsagent"]["label"] is None
            # NULL 会话 + 悬挂会话（999999999）归「未知」
            assert by_key["unknown"]["calls"] == 2
            assert by_key["unknown"]["label"] == "未知"
        finally:
            db.close()


class TestUsageBoundaryAndValidation:
    """UTC 日界边界 + 范围参数 40001 矩阵（D5-5⑦）。"""

    def test_utc_day_boundary(self, client, admin_headers, stats_seed):
        # 单日 from=to=08-25：含 00:00:00.000 整点边界行，共 4 行
        day = _get_usage(client, admin_headers, dim="day", **{"from": FROM, "to": FROM})
        assert len(day["rows"]) == 1 and day["rows"][0]["calls"] == 4
        # 单日 08-27：窗口内无数据（08-28 00:00:00 行被 < to+1 天谓词剔除）
        empty = _get_usage(client, admin_headers, dim="day", **{"from": TO, "to": TO})
        assert empty["rows"] == []
        assert empty["summary"]["calls"] == 0
        assert empty["summary"]["est_ratio"] == 0.0
        assert empty["summary"]["fail_rate"] == 0.0

    def test_default_range_is_last_7_days(self, client, admin_headers):
        data = _get_usage(client, admin_headers, dim="day")
        from datetime import date, timedelta
        today = date.today()  # 与 utcnow 同日界（测试环境时钟 UTC 对齐）
        assert data["to"] >= (today - timedelta(days=1)).isoformat()
        assert data["from"] <= data["to"]

    @pytest.mark.parametrize("params", [
        {"dim": "hour"},                                        # dim 枚举外
        {"dim": "day", "from": TO, "to": FROM},                 # 起止倒置
        {"dim": "day", "from": "2026-06-01", "to": "2026-08-31"},  # 跨度 92 天 >90
        {"dim": "day", "from": "2026/08/01"},                   # 日期格式非法
        {"dim": "day", "from": "2026-13-01"},                   # 月份越界
    ])
    def test_invalid_params_40001(self, client, admin_headers, params):
        resp = client.get("/api/v1/stats/usage", headers=admin_headers, params=params)
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_span_exactly_90_days_ok(self, client, admin_headers):
        resp = client.get("/api/v1/stats/usage", headers=admin_headers,
                          params={"dim": "day", "from": "2026-06-03", "to": "2026-08-31"})
        assert resp.status_code == 200


class TestUserLabelFallback:
    """删用户兜底「用户#id」（D5-5⑥；FK 约束下无法构造真实悬挂 user_id，纯函数覆盖）。"""

    def test_deleted_user_fallback(self):
        assert stats_service._user_label(999999, None, None) == "用户#999999"
        assert stats_service._user_label(1, "admin", "系统管理员") == "系统管理员（admin）"


class TestSystemStatus:
    """/system/status 完整快照（D5-10，契约 7.5）。"""

    def test_full_snapshot(self, client, admin_headers):
        resp = client.get("/api/v1/system/status", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["version"] == settings.app_version
        assert isinstance(data["uptime_seconds"], int) and data["uptime_seconds"] >= 0
        assert data["db"]["status"] == "up" and isinstance(data["db"]["latency_ms"], int)
        assert data["redis"]["status"] == "up"
        assert isinstance(data["redis"]["latency_ms"], int)
        assert data["generated_at"].endswith("Z")
        # 8 表行数与直查 COUNT(*) 一致
        expected_tables = {"sys_user", "chat_session", "chat_message", "llm_call_log",
                           "audit_log", "artifact", "sql_template", "security_policy"}
        assert set(data["tables"].keys()) == expected_tables
        db = SessionLocal()
        try:
            for table in expected_tables:
                direct = db.execute(
                    text(f"SELECT COUNT(*) FROM dbo.{table}")  # noqa: S608（表白名单字面量）
                ).scalar()
                assert data["tables"][table] == int(direct), f"表 {table} 行数不一致"
        finally:
            db.close()


class TestStatsPermission:
    """权限矩阵（A2①②）：无 stats:read 直调 stats/system 全 40301。"""

    @pytest.mark.parametrize("path", ["/api/v1/stats/usage", "/api/v1/system/status"])
    def test_demo_forbidden(self, client, demo_headers, path):
        resp = client.get(path, headers=demo_headers)
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301

    @pytest.mark.parametrize("path", ["/api/v1/stats/usage", "/api/v1/system/status"])
    def test_noperm_forbidden(self, client, noperm_headers, path):
        resp = client.get(path, headers=noperm_headers)
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301


class TestRUserGrantStatsRead:
    """r_user 授 stats:read 后 usage 与 system/status 即通（A2③ 后端半）。

    授权动作走既有角色权限 API（PUT /roles/{id}/permissions 全量覆盖），
    demo（r_user）token 不换——权限点实时取自库内关联（deps 口径），finally 恢复原状。
    """

    def test_grant_then_access_then_restore(self, client, admin_headers, demo_headers):
        db = SessionLocal()
        try:
            role_id = int(db.execute(
                text("SELECT id FROM dbo.sys_role WHERE code = N'r_user'")).scalar())
            perm_id = int(db.execute(
                text("SELECT id FROM dbo.sys_permission WHERE code = N'stats:read'")).scalar())
        finally:
            db.close()
        role = client.get(f"/api/v1/roles/{role_id}", headers=admin_headers)
        assert role.status_code == 200
        original = role.json()["data"]["permission_ids"]
        assert perm_id not in original  # r_user 零新点（check_seed 同口径）
        try:
            grant = client.put(
                f"/api/v1/roles/{role_id}/permissions", headers=admin_headers,
                json={"permission_ids": original + [perm_id]},
            )
            assert grant.status_code == 200
            # 授权即生效（无需重新登录）
            usage = client.get("/api/v1/stats/usage", headers=demo_headers,
                               params={"dim": "day"})
            assert usage.status_code == 200
            assert usage.json()["data"]["dim"] == "day"
            status = client.get("/api/v1/system/status", headers=demo_headers)
            assert status.status_code == 200
            # audit:read 未授 → 仍 40301（矩阵完整性）
            audit = client.get("/api/v1/audit/logs", headers=demo_headers)
            assert audit.status_code == 403 and audit.json()["code"] == 40301
        finally:
            restore = client.put(
                f"/api/v1/roles/{role_id}/permissions", headers=admin_headers,
                json={"permission_ids": original},
            )
            assert restore.status_code == 200
        # 恢复后 demo 直调重回 40301
        again = client.get("/api/v1/stats/usage", headers=demo_headers)
        assert again.status_code == 403 and again.json()["code"] == 40301
