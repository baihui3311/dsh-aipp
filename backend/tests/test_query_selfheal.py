"""2026-09-11 数据自愈批次：翻页续查 + 自愈提示用例。

覆盖：
- _selfheal_fields：truncated → next_offset/hint；0 行 → hint；正常 → 零注入
- _optional_offset：缺省 0 / 合法 / 负数与非法类型 40001 / 超上限防呆
- describe_call：query_view/query_table 透传 offset（缺省 0），args_public 同步
- execute_view_query / execute_table_query 公共核心 offset 翻页（真实 ERP smoke 视图）：
  尾页行数、for_tool 溢出检测在翻页态仍生效、0 行页
- build_tools schema：query_view/query_table 含 offset 参数与自愈指引描述

前置：ERP 侧 v_agent_smoke（100 行）由 tool_helpers.ensure_erp_smoke_view 幂等代建；
测试自建数据源 test-selfhealds（DPAPI 上下文自洽，同 test_views_preview 口径）。
"""
from __future__ import annotations

import asyncio
import json
from unittest.mock import MagicMock

import pytest

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.errors import BizCode
from app.services import tool_service
from app.services.preview_executor import execute_table_query, execute_view_query
from tests.tool_helpers import SMOKE_VIEW, ensure_erp_smoke_view

# ---------------------------------------------------------------------------
# 单元层：自愈提示注入
# ---------------------------------------------------------------------------


class TestSelfhealFields:
    def test_truncated_injects_next_offset_and_hint(self):
        payload = {"truncated": True, "row_count": 20, "offset": 40}
        tool_service._selfheal_fields(payload)
        assert payload["next_offset"] == 60
        assert "第 41~60 行" in payload["hint"]
        assert "offset=60" in payload["hint"]

    def test_zero_rows_injects_retry_paths(self):
        payload = {"truncated": False, "row_count": 0, "offset": 0}
        tool_service._selfheal_fields(payload)
        assert "0 行" in payload["hint"]
        assert "get_view_schema" in payload["hint"]
        assert "run_template" in payload["hint"]
        assert "next_offset" not in payload

    def test_normal_result_untouched(self):
        payload = {"truncated": False, "row_count": 20, "offset": 0}
        tool_service._selfheal_fields(payload)
        assert "hint" not in payload
        assert "next_offset" not in payload


class TestOptionalOffset:
    def test_missing_defaults_zero(self):
        value, err = tool_service._optional_offset({})
        assert value == 0 and err is None

    def test_valid_value(self):
        value, err = tool_service._optional_offset({"offset": 120})
        assert value == 120 and err is None

    @pytest.mark.parametrize("raw", [-1, "20", 1.5, True, 100_000_001])
    def test_invalid_rejected(self, raw):
        value, err = tool_service._optional_offset({"offset": raw})
        assert value is None
        assert err["code"] == BizCode.PARAM_INVALID
        assert err["retryable"] is False


class TestDescribeCallOffset:
    def _call(self, name: str, args: dict):
        tool_call = MagicMock()
        tool_call.name = name
        tool_call.arguments_raw = json.dumps(args)
        db = MagicMock()
        db.get.return_value = None  # 视图查无 → display 兜底，不影响形状校验
        return tool_service.describe_call(db, tool_call)

    def test_query_view_defaults_offset_zero(self):
        preview = self._call("query_view", {"view_id": 1})
        assert preview.args["offset"] == 0
        assert preview.args_public["offset"] == 0

    def test_query_view_passes_offset(self):
        preview = self._call("query_view", {"view_id": 1, "offset": 80, "limit": 20})
        assert preview.args["offset"] == 80

    def test_query_view_bad_offset_40001(self):
        preview = self._call("query_view", {"view_id": 1, "offset": -5})
        assert preview.pre_error is not None
        assert preview.pre_error["code"] == BizCode.PARAM_INVALID

    def test_query_table_passes_offset(self):
        preview = self._call("query_table", {"datasource_id": 2, "table": "dbo.t", "offset": 40})
        assert preview.args["offset"] == 40

    def test_query_table_bad_offset_40001(self):
        preview = self._call("query_table", {"datasource_id": 2, "table": "dbo.t", "offset": "x"})
        assert preview.pre_error is not None

    def test_list_tables_has_no_offset_key(self):
        preview = self._call("list_tables", {"datasource_id": 2})
        assert "offset" not in preview.args


# ---------------------------------------------------------------------------
# 集成层：公共核心 offset 翻页（真实 ERP smoke 视图）
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module", autouse=True)
def ensure_smoke():
    ensure_erp_smoke_view()


@pytest.fixture(scope="module")
def sds(client, admin_token) -> dict:
    """测试数据源 + 注册 smoke 视图（同 test_views_preview.pds 口径，模块末删除）。"""
    headers = {"Authorization": f"Bearer {admin_token}"}
    resp = client.post(
        "/api/v1/datasources",
        json={
            "name": "自愈翻页测试数据源",
            "code": "test-selfhealds",
            "type": "mssql",
            "host": settings.erp_server.split(",")[0].strip() or "localhost",
            "port": 1433,
            "database": settings.erp_database,
            "auth_type": "sql",
            "username": settings.erp_user,
            "password": settings.erp_password,
            "remark": "pytest 自愈用例专用，模块末删除",
        },
        headers=headers,
    )
    assert resp.status_code == 200, f"创建自愈测试数据源失败：{resp.text}"
    ds_id = resp.json()["data"]["id"]
    resp = client.post(
        f"/api/v1/datasources/{ds_id}/views",
        json={"view_name": SMOKE_VIEW, "display_name": "烟测视图"},
        headers=headers,
    )
    assert resp.status_code == 200, f"注册 {SMOKE_VIEW} 失败：{resp.text}"
    yield {"ds_id": ds_id, "vid": resp.json()["data"]["id"]}
    client.delete(f"/api/v1/datasources/{ds_id}", headers=headers)


def _view(db, sds: dict, limit: int, offset: int, for_tool: bool = True):
    return asyncio.run(
        execute_view_query(db, sds["ds_id"], sds["vid"], limit, for_tool=for_tool, offset=offset)
    )


class TestViewPaging:
    def test_first_page_matches_plain_query(self, sds):
        db = SessionLocal()
        try:
            plain = _view(db, sds, 10, 0)
            assert plain["row_count"] == 10
            assert plain["truncated"] is True  # for_tool 数据驱动：取到第 11 行 → true
        finally:
            db.close()

    def test_offset_page_returns_rows(self, sds):
        db = SessionLocal()
        try:
            page = _view(db, sds, 10, 90)
            assert page["row_count"] == 10
            assert len(page["rows"]) == 10
        finally:
            db.close()

    def test_tail_page_shorter(self, sds):
        db = SessionLocal()
        try:
            page = _view(db, sds, 20, 95)
            assert page["row_count"] == 5
            assert page["truncated"] is False  # 尾页取不满且无溢出行
        finally:
            db.close()

    def test_overflow_detection_alive_when_paging(self, sds):
        db = SessionLocal()
        try:
            # 中间页：视图共 100 行，offset=50 取满 10 行且第 61 行存在 → 溢出
            page = _view(db, sds, 10, 50)
            assert page["truncated"] is True
        finally:
            db.close()

    def test_offset_beyond_end_zero_rows(self, sds):
        db = SessionLocal()
        try:
            page = _view(db, sds, 20, 500)
            assert page["row_count"] == 0
            assert page["truncated"] is False
        finally:
            db.close()


class TestTablePaging:
    def test_table_offset_page(self, sds):
        db = SessionLocal()
        try:
            # 中间页：offset=50 取满 15 行且第 66 行存在 → 溢出
            page = asyncio.run(
                execute_table_query(
                    db, sds["ds_id"], SMOKE_VIEW, 15, for_tool=True, offset=50
                )
            )
            assert page["row_count"] == 15
            assert page["truncated"] is True
        finally:
            db.close()

    def test_table_tail_page(self, sds):
        db = SessionLocal()
        try:
            page = asyncio.run(
                execute_table_query(
                    db, sds["ds_id"], SMOKE_VIEW, 20, for_tool=True, offset=95
                )
            )
            assert page["row_count"] == 5
            assert page["truncated"] is False
        finally:
            db.close()


# ---------------------------------------------------------------------------
# 提示层：工具 schema 与系统提示段
# ---------------------------------------------------------------------------


class TestToolSchemaAndSegment:
    def test_query_view_schema_has_offset(self, monkeypatch):
        # build_tools 的 DB 依赖（模板/数据源清单/授权）隔离，只验证 schema 形状
        monkeypatch.setattr(tool_service, "_template_brief_lines", lambda *a, **k: [])
        monkeypatch.setattr(tool_service, "_datasource_brief_lines", lambda *a, **k: [])
        monkeypatch.setattr(tool_service.datasource_service, "granted_ds_ids", lambda *a, **k: None)
        user = MagicMock()
        user.permissions = {"datasource:read"}
        user.id = 1
        tools = tool_service.build_tools(MagicMock(), user)
        schema = next(t for t in tools if t["function"]["name"] == "query_view")
        assert "offset" in schema["function"]["parameters"]["properties"]
        assert "next_offset" in schema["function"]["description"]
        schema = next(t for t in tools if t["function"]["name"] == "query_table")
        assert "offset" in schema["function"]["parameters"]["properties"]

    def test_ds_tools_segment_carries_selfheal_rule(self):
        from app.services.agent_service import DS_TOOLS_SEGMENT

        assert "【数据自愈守则】" in DS_TOOLS_SEGMENT
        assert "next_offset" in DS_TOOLS_SEGMENT
        assert "严禁编造" in DS_TOOLS_SEGMENT
        assert DS_TOOLS_SEGMENT.startswith("<!--DS_TOOLS:BEGIN-->")
        # GLM 大屏批次：失败必须讲清原因与对象，禁止「查询未完成」式空话
        assert "【失败说明守则】" in DS_TOOLS_SEGMENT
        for key in ("error.message", "error.target", "error.statement"):
            assert key in DS_TOOLS_SEGMENT
