"""数据查询失败原因回传契约（GLM 大屏批次 #157/#158）。

企业场景红线：失败必须回答「哪个对象失败 / 为什么 / 哪条语句」，
既不允许「查询未完成」这类零信息文案，也不允许连接期原始报文外泄
（D-QA-01：18456/实例名属脱敏红线，共享约定 5 禁堆栈）。

本模块全部为纯单测（构造伪异常/伪引擎，不打 ERP、不占限流桶）。
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pyodbc
import pytest
from sqlalchemy.exc import DBAPIError

from app.core.errors import BizCode, BizError
from app.services import chat_service, preview_executor, template_executor, tool_service

# 真实形态的 pyodbc 报错（驱动包装令牌 + SQL Server 正文 + 原生码）
INVALID_OBJECT = pyodbc.Error(
    "42S02",
    "[42S02] [Microsoft][ODBC Driver 18 for SQL Server][SQL Server]"
    "Invalid object name 'dbo.T_PRD_MOENTRY_L'. (208) (SQLExecDirectW)",
)
LOGIN_FAILED = pyodbc.OperationalError(
    "28000",
    "[28000] [Microsoft][ODBC Driver 18 for SQL Server][SQL Server]"
    "Login failed for user 'm10agent_ro'. (18456) (SQLDriverConnect)",
)


class TestDbReason:
    """执行期驱动报错：剥驱动包装令牌，保留用户可自助修正的 SQL Server 正文。"""

    def test_keeps_object_name_and_native_code(self):
        reason = preview_executor._db_reason(INVALID_OBJECT)
        assert "Invalid object name" in reason
        assert "dbo.T_PRD_MOENTRY_L" in reason
        assert "错误号 208" in reason
        assert "SQL Server 状态 42S02" in reason

    def test_strips_odbc_wrapper_tokens(self):
        reason = preview_executor._db_reason(INVALID_OBJECT)
        for token in ("[Microsoft]", "[ODBC Driver 18", "[SQL Server]", "(SQLExecDirectW)", "[42S02]"):
            assert token not in reason, reason

    def test_redacts_secret_like_text(self):
        exc = pyodbc.Error("HY000", "[HY000] failed api_key=sk-abcdefghijklmnopqrst connection leak")
        reason = preview_executor._db_reason(exc)
        assert "sk-abcdefghijklmnopqrst" not in reason
        assert "***" in reason

    def test_plain_exception_has_no_fake_state(self):
        assert preview_executor._db_reason(Exception("boom")) == "boom"

    def test_empty_args_has_fallback_text(self):
        assert preview_executor._db_reason(pyodbc.Error()) == "数据库未返回错误详情"

    def test_capped_length(self):
        exc = pyodbc.Error("HY000", "[HY000] " + "x" * 600)
        reason = preview_executor._db_reason(exc)
        assert len(reason) <= 200
        assert reason.endswith("（SQL Server 状态 HY000）")


class TestConnectReason:
    """连接期报错：只出三分类固定文案，原始报文（含 18456/实例名）一律不外传。"""

    def test_auth_failed_text_and_no_native_code(self):
        reason = preview_executor._connect_reason(LOGIN_FAILED)
        assert reason == preview_executor._CONNECT_REASON_TEXT["auth_failed"]
        assert "18456" not in reason
        assert "m10agent_ro" not in reason

    def test_non_pyodbc_maps_to_unreachable(self):
        assert preview_executor._connect_reason(RuntimeError("boom")) == (
            preview_executor._CONNECT_REASON_TEXT["unreachable"]
        )

    def test_three_branches_are_distinct(self):
        texts = preview_executor._CONNECT_REASON_TEXT
        assert len(set(texts.values())) == 3
        assert all("请" in text for text in texts.values())  # 每条都给出下一步动作


class TestEchoStmt:
    def test_flattens_whitespace(self):
        assert preview_executor._echo_stmt("SELECT *\n  FROM [dbo].[t]\n WHERE a = ?") == (
            "SELECT * FROM [dbo].[t] WHERE a = ?"
        )

    def test_truncates_with_ellipsis(self):
        echoed = preview_executor._echo_stmt("SELECT " + "c," * 200, limit=200)
        assert len(echoed) == 201
        assert echoed.endswith("…")


class TestTableQueryErrors:
    """表直查失败：40401/50402 必须带 target + 实际执行语句（预览执行器路径）。"""

    def _engine(self, *, connect_exc=None, obj_id=None):
        class _Result:
            def scalar(self):
                return obj_id

        class _Conn:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def execute(self, stmt, params=None):
                if obj_id is None and "OBJECT_ID" in str(stmt):
                    return _Result()
                raise AssertionError(f"unexpected execute: {stmt}")

            def close(self):
                pass

        class _Engine:
            def connect(self):
                if connect_exc is not None:
                    raise connect_exc
                return _Conn()

        return _Engine()

    def test_missing_object_names_table_and_statement(self, monkeypatch):
        ds = SimpleNamespace(code="NBSLM2021", id=1, type="mssql")
        monkeypatch.setattr(preview_executor.engine_registry, "get_engine", lambda _ds: self._engine())
        with pytest.raises(BizError) as got:
            preview_executor._run_table_query(ds, "dbo.T_PRD_MOENTRY_L", top_n=2, detect_overflow=False)
        err = got.value
        assert err.code == BizCode.NOT_FOUND
        assert "dbo.T_PRD_MOENTRY_L" in err.message
        assert err.data["target"] == "NBSLM2021 · dbo.T_PRD_MOENTRY_L"
        assert err.data["statement"] == "SELECT TOP (2) * FROM [dbo].[T_PRD_MOENTRY_L]"

    def test_connect_failure_keeps_red_line(self, monkeypatch):
        ds = SimpleNamespace(code="NBSLM2021", id=1, type="mssql")
        engine = self._engine(connect_exc=LOGIN_FAILED)
        monkeypatch.setattr(preview_executor.engine_registry, "get_engine", lambda _ds: engine)
        with pytest.raises(BizError) as got:
            preview_executor._run_table_query(ds, "dbo.T_X", top_n=3, detect_overflow=False)
        err = got.value
        assert err.code == BizCode.DS_UNREACHABLE
        assert "连接失败" in err.message
        assert "18456" not in err.message
        assert err.data["statement"] == "SELECT TOP (3) * FROM [dbo].[T_X]"


class TestTemplateQueryErrors:
    """模板执行失败：指名「数据源 · 模板 code」，语句回显为 ? 占位（零参数值）。"""

    def _engine(self, *, connect_exc=None, execute_exc=None):
        class _Cursor:
            description = [("p_name",)]

            def execute(self, sql, *values):
                if execute_exc is not None:
                    raise execute_exc
                raise AssertionError("execute_exc required")

            def fetchmany(self, _n):
                return []

            def close(self):
                pass

        class _Conn:
            def cursor(self):
                return _Cursor()

            def close(self):
                pass

        class _Engine:
            def raw_connection(self):
                if connect_exc is not None:
                    raise connect_exc
                return _Conn()

        return _Engine()

    def test_query_failure_names_target_and_echoes_statement(self, monkeypatch):
        ds = SimpleNamespace(code="NBSLM2021", id=1, type="mssql")
        engine = self._engine(execute_exc=INVALID_OBJECT)
        monkeypatch.setattr(template_executor.engine_registry, "get_engine", lambda _ds: engine)
        with pytest.raises(BizError) as got:
            template_executor._run_template_query(
                ds,
                "SELECT Fnumber FROM dbo.v_x WHERE FName = ?",
                ["张三"],
                target="NBSLM2021 · 模板 tpl-mo-list",
            )
        err = got.value
        assert err.code == BizCode.INTERNAL_ERROR
        assert "模板 tpl-mo-list 查询失败" in err.message
        assert "Invalid object name" in err.message
        assert err.data["target"] == "NBSLM2021 · 模板 tpl-mo-list"
        assert err.data["statement"] == "SELECT Fnumber FROM dbo.v_x WHERE FName = ?"
        assert "张三" not in json.dumps(err.data, ensure_ascii=False)

    def test_connect_failure_maps_unreachable(self, monkeypatch):
        ds = SimpleNamespace(code="NBSLM2021", id=1, type="mssql")
        engine = self._engine(connect_exc=LOGIN_FAILED)
        monkeypatch.setattr(template_executor.engine_registry, "get_engine", lambda _ds: engine)
        with pytest.raises(BizError) as got:
            template_executor._run_template_query(ds, "SELECT 1", [], target="NBSLM2021 · 模板 tpl-a")
        assert got.value.code == BizCode.DS_UNREACHABLE
        assert "18456" not in got.value.message
        assert got.value.data["target"] == "NBSLM2021 · 模板 tpl-a"


def _preview(name: str = "query_table", **args):
    return tool_service.CallPreview(
        name=name, args=args, display=f"正在查询 {name}…", args_public=args
    )


class TestErrorOutcomeContract:
    """_error_outcome：执行器 BizError.data 直通 LLM 载荷与 tool_end.error。"""

    def test_detail_flows_to_both_channels(self):
        preview = _preview(datasource_id=1, table="dbo.T_X")
        outcome = tool_service._error_outcome(
            preview,
            code=BizCode.NOT_FOUND,
            message="数据源 NBSLM2021 中不存在名为 dbo.T_X 的表或视图",
            retryable=False,
            latency_ms=12,
            detail={
                "target": "NBSLM2021 · dbo.T_X",
                "statement": "SELECT TOP (2) * FROM [dbo].[T_X]",
            },
        )
        assert outcome.error["target"] == "NBSLM2021 · dbo.T_X"
        assert outcome.error["statement"] == "SELECT TOP (2) * FROM [dbo].[T_X]"
        assert outcome.error["retryable"] is False
        payload = json.loads(outcome.content_for_llm)
        assert payload["error"]["target"] == "NBSLM2021 · dbo.T_X"
        assert payload["error"]["statement"] == "SELECT TOP (2) * FROM [dbo].[T_X]"

    def test_blank_and_non_dict_detail_ignored(self):
        preview = _preview()
        outcome = tool_service._error_outcome(
            preview, code=BizCode.RATE_LIMITED, message="限流", retryable=True,
            latency_ms=0, detail={"target": "   ", "statement": 42},
        )
        assert "target" not in outcome.error and "statement" not in outcome.error
        outcome = tool_service._error_outcome(
            preview, code=BizCode.RATE_LIMITED, message="限流", retryable=True,
            latency_ms=0, detail="NBSLM2021 · dbo.T_X",
        )
        assert set(outcome.error) == {"code", "message", "retryable"}

    def test_detail_redacted_and_capped(self):
        preview = _preview()
        outcome = tool_service._error_outcome(
            preview, code=BizCode.INTERNAL_ERROR, message="失败", retryable=False,
            latency_ms=0,
            detail={"statement": "SELECT * FROM t WHERE k = 'sk-abcdefghijklmnopqrst' " + "1" * 500},
        )
        assert "sk-abcdefghijklmnopqrst" not in outcome.error["statement"]
        assert len(outcome.error["statement"]) <= 400

    def test_message_redacted(self):
        preview = _preview()
        outcome = tool_service._error_outcome(
            preview, code=BizCode.INTERNAL_ERROR,
            message="上游返回 api_key=sk-abcdefghijklmnopqrst", retryable=False, latency_ms=0,
        )
        assert "sk-abcdefghijklmnopqrst" not in outcome.error["message"]
        assert outcome.error["message"].startswith("上游返回 api_key=")


class TestToolTimeoutOutcome:
    def test_names_tool_and_public_args(self):
        preview = _preview(datasource_id=1, table="dbo.T_PRD_MOENTRY", limit=50)
        outcome = chat_service._tool_timeout_outcome(preview, timeout_seconds=60)
        assert outcome.error["code"] == BizCode.PREVIEW_TIMEOUT
        assert outcome.error["retryable"] is True
        assert "query_table" in outcome.error["message"]
        assert "dbo.T_PRD_MOENTRY" in outcome.error["message"]
        assert outcome.error["target"].startswith("query_table(")
        assert "60 秒" in outcome.error["message"]


class TestFailureRuleInPrompt:
    """模型侧口径：失败说明守则随 DS_TOOLS 段每次装配注入（改代码即生效，无需重新种子）。"""

    def test_segment_carries_failure_rule(self):
        from app.services.agent_service import DS_TOOLS_SEGMENT

        assert "【失败说明守则】" in DS_TOOLS_SEGMENT
        for key in ("error.message", "error.target", "error.statement"):
            assert key in DS_TOOLS_SEGMENT
        assert "严禁只说" in DS_TOOLS_SEGMENT
