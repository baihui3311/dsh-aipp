"""迭代 11：artifact 产物导出四格式用例（GET /chat/artifacts/{id}/export）。

覆盖：
- html/xlsx/docx/pptx 四格式 200：Content-Type 对应、Content-Disposition 含
  filename*（RFC 5987 保中文标题）、内容回读可解析且含表头/数据行（xlsx/docx/pptx
  用各自官方库回读，html 断言标题/表头/截断注）
- 不支持的格式 → 40001；他人 artifact → 40401（归属校验与 get_artifact 同口径，
  复用 get_owned）；不存在 id → 40401

前置：与 test_artifact.py 同套夹具链（test-artds + v_agent_smoke + 网关脚本）。
"""
from __future__ import annotations

import io

import pytest

from app.services import llm_gateway
from tests.tool_helpers import (
    ToolGateway,
    ensure_erp_smoke_view,
    post_sse,
    register_tool_datasource,
)


@pytest.fixture(scope="module", autouse=True)
def _erp_view():
    ensure_erp_smoke_view()
    yield


@pytest.fixture(scope="module")
def ads(client, admin_token) -> dict:
    context = register_tool_datasource(client, admin_token, "test-expds", "导出测试数据源")
    yield context
    client.delete(f"/api/v1/datasources/{context['ds_id']}", headers=context["headers"])


@pytest.fixture
def tool_gateway(monkeypatch) -> ToolGateway:
    gateway = ToolGateway()
    monkeypatch.setattr(llm_gateway, "stream_chat_completion", gateway.call)
    return gateway


@pytest.fixture
def produced(client, admin_headers, tool_gateway, ads) -> dict:
    """跑一轮 query_view 工具对话，产出 7 行烟测 artifact。"""
    gateway = tool_gateway
    gateway.set([
        {"type": "tools", "tool_calls": [{"name": "query_view", "args": {"view_id": ads["smoke_vid"], "limit": 7}}],
         "preamble": "好的，我先查询。"},
        {"type": "text", "text": "已查到 7 行，请见表格。"},
    ])
    status, events, _ = post_sse(
        client, admin_headers, {"agent_code": "general-agent", "input": "查 7 行导出烟测数据"}
    )
    assert status == 200
    artifact = [e for e in events if e["event"] == "artifact"][0]["data"]
    return {"artifact_id": artifact["artifact_id"]}


def _export(client, headers: dict, artifact_id: int, fmt: str):
    return client.get(
        f"/api/v1/chat/artifacts/{artifact_id}/export",
        params={"format": fmt},
        headers=headers,
    )


class TestExportFormats:
    def test_html(self, client, admin_headers, produced):
        resp = _export(client, admin_headers, produced["artifact_id"], "html")
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/html")
        assert "filename*=" in resp.headers["content-disposition"]
        body = resp.content.decode("utf-8")
        assert "烟测视图" in body and "table_name" in body
        assert "注：查询结果超出内嵌上限已截断" in body  # 100 行视图 limit=7 → truncated=True

    def test_xlsx(self, client, admin_headers, produced):
        import openpyxl

        resp = _export(client, admin_headers, produced["artifact_id"], "xlsx")
        assert resp.status_code == 200
        assert resp.headers["content-type"].endswith("spreadsheetml.sheet")
        wb = openpyxl.load_workbook(io.BytesIO(resp.content))
        ws = wb.active
        assert ws.cell(1, 1).value == "table_name"
        # 表头 1 行 + 数据 7 行；截断注在数据后（隔 1 空行），存在于工作表内
        values = {str(c.value) for row in ws.iter_rows() for c in row if c.value is not None}
        assert "注：查询结果超出内嵌上限已截断，本文件仅含内嵌的 7 行。" in values

    def test_docx(self, client, admin_headers, produced):
        import docx as pydocx

        resp = _export(client, admin_headers, produced["artifact_id"], "docx")
        assert resp.status_code == 200
        assert resp.headers["content-type"].endswith("wordprocessingml.document")
        doc = pydocx.Document(io.BytesIO(resp.content))
        assert "烟测视图" in doc.paragraphs[0].text
        table = doc.tables[0]
        assert len(table.rows) == 8  # 表头 + 7 行数据
        assert table.rows[0].cells[0].text == "table_name"

    def test_pptx(self, client, admin_headers, produced):
        from pptx import Presentation

        resp = _export(client, admin_headers, produced["artifact_id"], "pptx")
        assert resp.status_code == 200
        assert resp.headers["content-type"].endswith("presentationml.presentation")
        prs = Presentation(io.BytesIO(resp.content))
        tables = [s.table for s in prs.slides[0].shapes if s.has_table]
        assert len(tables) == 1
        assert len(tables[0].rows) == 8  # 表头 + 7 行数据（≤15 行全量入页）
        assert tables[0].cell(0, 0).text == "table_name"


class TestExportGuards:
    def test_bad_format_40001(self, client, admin_headers, produced):
        resp = _export(client, admin_headers, produced["artifact_id"], "pdf")
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_missing_format_40001(self, client, admin_headers, produced):
        """缺 format 参数 → 全局校验处理器转 JSON 信封（HTTP 400 / code 40001）。"""
        resp = client.get(
            f"/api/v1/chat/artifacts/{produced['artifact_id']}/export", headers=admin_headers
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_cross_user_40401(self, client, dsread_headers, produced):
        """他人 artifact → 40401 不暴露存在性（与 get_artifact 同口径）。"""
        resp = _export(client, dsread_headers, produced["artifact_id"], "xlsx")
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401

    def test_not_exists_40401(self, client, admin_headers):
        resp = _export(client, admin_headers, 99999999, "xlsx")
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401
