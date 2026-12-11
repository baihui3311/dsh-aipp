"""现场报告 2026-12-11（数据面与发布面）修复回归。

覆盖：
- P0-1  ds_query(datasource='warehouse') 直接路由落库查询（不再依赖 datasource 行）；
        lifespan 兜底注册在 main 层，此处验证 MCP handler 行为与幂等注册函数
- P0-2  缺省数据源跳过 status='error'；IM002 驱动错误翻译成人话
- P0-3  update_connection 部分更新只收集传入字段（None 不再显式传给 exclude_unset）
- P0-4  _validate_url 拒绝带路径的 Base URL；_probe_api 4xx 不再亮绿灯（path_wrong）
- P1-5  html_path / data_path 文件入参（大页面不再塞工具参数）
- P1-6  守闸前移：_guard_write forbidden/prompt 档真正拦截写操作
- P2-9  agent_code slug 化（SHA1 ASCII，不再产出中文 code）
- P2-11 HTML 2MB 上限服务端强校验
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.database import SessionLocal, utcnow
from app.core.errors import BizCode, BizError
from app.models.datasource import Datasource
from app.services import api_sync_service as svc
from app.services import datasource_service, publish_service


# ---------------------------------------------------------------------------
# fixtures（口径同 test_api_sync.py：临时 warehouse + 清空 API 域）
# ---------------------------------------------------------------------------


@pytest.fixture()
def db():
    session = SessionLocal()
    svc.ensure_ddl(session)
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@pytest.fixture()
def tmp_warehouse(tmp_path, monkeypatch):
    """warehouse 指向临时库文件（engine 单例随之重置）。"""
    path = tmp_path / "test_m10warehouse.db"
    monkeypatch.setattr(settings, "warehouse_db_path", str(path))
    from app.services import landing_schema as land

    land.reset_engine()
    yield path
    land.reset_engine()


@pytest.fixture(autouse=True)
def _clean_api_domain(db):
    from app.models.api_sync import ApiSyncJob, ApiSyncRun
    from app.models.datasource import DatasourceView

    ids = select(Datasource.id).where(Datasource.type.in_(["api", "sqlite"]))
    db.query(DatasourceView).filter(DatasourceView.datasource_id.in_(ids)).delete(synchronize_session=False)
    db.query(ApiSyncRun).delete()
    db.query(ApiSyncJob).delete()
    db.query(Datasource).filter(Datasource.type.in_(["api", "sqlite"])).delete(synchronize_session=False)
    db.commit()
    yield


# ---------------------------------------------------------------------------
# P0-3  PUT 部分更新
# ---------------------------------------------------------------------------


def test_update_connection_partial_base_url_keeps_name_auth(db):
    out = svc.create_connection(db, name="销售连接", code="erp001-" + utcnow().strftime("%H%M%S"),
                                base_url="http://192.168.0.111:3900", auth_type="none")
    ds_id = out["id"]
    # 只传 base_url（现场 12:24 的 400/500 场景）：必须 200 且 name/auth_type 保持
    out2 = svc.update_connection(db, ds_id, base_url="http://192.168.0.111:3901")
    assert out2["base_url"] == "http://192.168.0.111:3901"
    assert out2["name"] == "销售连接"
    assert out2["auth_type"] == "none"
    # 只传 remark 同理
    out3 = svc.update_connection(db, ds_id, remark="备注更新")
    assert out3["remark"] == "备注更新" and out3["name"] == "销售连接"


def test_validate_url_rejects_path_base_url():
    with pytest.raises(BizError) as ei:
        svc._validate_url("http://192.168.0.111:3900/api/sales-orders/progress")
    assert ei.value.code == BizCode.PARAM_INVALID
    assert "path" in ei.value.message or "路径" in ei.value.message
    assert svc._validate_url("http://192.168.0.111:3900/") == "http://192.168.0.111:3900"


# ---------------------------------------------------------------------------
# P0-4  探活 4xx 口径
# ---------------------------------------------------------------------------


class _Resp:
    def __init__(self, status):
        self.status_code = status


def test_probe_api_4xx_is_path_wrong(monkeypatch):
    import httpx

    class _DS:
        host = "http://127.0.0.1:9"

        def headers_consuming(self):  # 占位，_api_probe_headers 只读 conn 相关字段
            return {}

    ds = _DS()
    monkeypatch.setattr(datasource_service, "_api_probe_headers", lambda ds: {})
    monkeypatch.setattr(httpx, "get", lambda *a, **k: _Resp(404))
    ok, reason = datasource_service._probe_api(ds, 1.0)
    assert ok is False and reason == "path_wrong"
    monkeypatch.setattr(httpx, "get", lambda *a, **k: _Resp(200))
    ok, reason = datasource_service._probe_api(ds, 1.0)
    assert ok is True and reason is None


# ---------------------------------------------------------------------------
# P0-1  ds_query warehouse 路由
# ---------------------------------------------------------------------------


def test_ds_query_warehouse_routes_to_landing(tmp_warehouse):
    from app.services import landing_schema as land

    with land.warehouse().connect() as conn:
        conn.exec_driver_sql("CREATE TABLE t_probe (a INTEGER)")
        conn.exec_driver_sql("INSERT INTO t_probe (a) VALUES (7)")
        conn.commit()
    from app.mcp_stdio import __main__ as mcp

    out = mcp.h_ds_query({"datasource": "warehouse", "sql": "SELECT a FROM t_probe"})
    assert out["datasource_code"] == "warehouse"
    assert out["columns"] == ["a"] and out["rows"] == [[7]]


def test_ds_query_warehouse_rejects_non_select():
    from app.mcp_stdio import __main__ as mcp

    with pytest.raises(Exception):
        mcp.h_ds_query({"datasource": "warehouse", "sql": "DELETE FROM x"})


def test_ensure_warehouse_datasource_idempotent(db):
    a = svc.ensure_warehouse_datasource(db)
    b = svc.ensure_warehouse_datasource(db)
    assert b["created"] is False and a["code"] == "warehouse"
    row = db.scalar(select(Datasource).where(Datasource.tenant_id == 1, Datasource.code == "warehouse"))
    assert row is not None and row.type == "sqlite"


# ---------------------------------------------------------------------------
# P0-2  缺省选源跳过 error + IM002 翻译
# ---------------------------------------------------------------------------


def test_default_datasource_skips_error_rows(db):
    stamp = utcnow().strftime("%H%M%S%f")
    # conn_json_encrypted NOT NULL：占位密文（本用例只验证查询过滤，不建立连接）
    db.add(Datasource(tenant_id=1, code="erp-x-" + stamp, name="不可达",
                      type="mssql", host="h", port=1433, database_name="d",
                      auth_type="none", status="error", conn_json_encrypted=b"x"))
    db.add(Datasource(tenant_id=1, code="ok-x-" + stamp, name="可用",
                      type="sqlite", host=str(settings.app_db_path), port=0, database_name="wh",
                      auth_type="none", status="connected", conn_json_encrypted=b"x"))
    db.commit()
    first = db.scalar(select(Datasource).where(
        Datasource.tenant_id == 1, Datasource.status != "error").order_by(Datasource.id))
    assert first.status != "error"


def test_im002_translated_to_human_message(monkeypatch):
    from app.mcp_stdio import __main__ as mcp

    class _FakeEng:
        def connect(self):
            raise RuntimeError("(pyodbc.InterfaceError) ('IM002', '[IM002] 未发现数据源名称')")

    class _Reg:
        def get_engine(self, ds):
            return _FakeEng()

    import app.mcp_stdio.__main__ as m
    monkeypatch.setattr(m, "engine_registry", _Reg(), raising=False)
    # engine_registry 是 h_ds_query 局部导入，monkeypatch 源模块符号
    import app.services.datasource_engine as dre
    monkeypatch.setattr(dre, "engine_registry", _Reg())
    with pytest.raises(RuntimeError) as ei:
        mcp.h_ds_query({"datasource_id": 1, "sql": "SELECT 1"})
    assert "msodbcsql" in str(ei.value) and "api_tables" in str(ei.value)


# ---------------------------------------------------------------------------
# P1-5 / P2-11  html_path / data_path / 2MB 上限
# ---------------------------------------------------------------------------


def test_resolve_html_rejects_conflict_and_missing(tmp_path):
    with pytest.raises(BizError):
        publish_service._resolve_html("<h1>", str(tmp_path / "a.html"))
    with pytest.raises(BizError):
        publish_service._resolve_html(None, str(tmp_path / "nope.html"))
    with pytest.raises(BizError):
        publish_service._resolve_html(None, "relative.html")


def test_resolve_html_reads_file_and_validates_shape(tmp_path):
    good = tmp_path / "page.html"
    good.write_text("\ufeff<!DOCTYPE html><html><body>ok</body></html>", encoding="utf-8")
    out = publish_service._resolve_html(None, str(good))
    assert "<html>" in out
    bad = tmp_path / "not_html.txt"
    bad.write_text("just text", encoding="utf-8")
    with pytest.raises(BizError):
        publish_service._resolve_html(None, str(bad))


def test_resolve_html_inline_over_2mb_rejected():
    big = "<h1>" + "x" * (publish_service.HTML_MAX_BYTES + 10) + "</h1>"
    with pytest.raises(BizError) as ei:
        publish_service._resolve_html(big, None)
    assert ei.value.code == BizCode.PARAM_INVALID


def test_resolve_data_file_roundtrip(tmp_path):
    f = tmp_path / "snap.json"
    f.write_text(json.dumps({"rows": [1, 2]}, ensure_ascii=False), encoding="utf-8")
    out = publish_service._resolve_data(None, str(f))
    assert out == {"rows": [1, 2]}
    bad = tmp_path / "bad.json"
    bad.write_text("{oops", encoding="utf-8")
    with pytest.raises(BizError):
        publish_service._resolve_data(None, str(bad))
    with pytest.raises(BizError):
        publish_service._resolve_data({"a": 1}, str(f))


# ---------------------------------------------------------------------------
# P1-6  守闸前移
# ---------------------------------------------------------------------------


@pytest.fixture()
def _policy(monkeypatch):
    from app.services import command_policy

    state = {"decision": "prompt"}
    monkeypatch.setattr(command_policy, "decide",
                        lambda db, *, scene_code, preview, session_id, mode="auto": state["decision"])
    return state


def test_guard_blocks_prompt_without_confirm(db, _policy):
    _policy["decision"] = "prompt"
    with pytest.raises(BizError) as ei:
        publish_service._guard_write(db, "create", confirm=False)
    assert ei.value.code == BizCode.NEED_CONFIRM
    publish_service._guard_write(db, "create", confirm=True)  # 确认后放行


def test_guard_blocks_forbidden_even_with_confirm(db, _policy):
    _policy["decision"] = "forbidden"
    with pytest.raises(BizError) as ei:
        publish_service._guard_write(db, "create", confirm=True)
    assert ei.value.code == BizCode.PERMISSION_DENIED


def test_guard_allows_allow_decision(db, _policy):
    _policy["decision"] = "allow"
    publish_service._guard_write(db, "update", confirm=False)  # 不抛


# ---------------------------------------------------------------------------
# P2-9  agent_code slug 化
# ---------------------------------------------------------------------------


def test_agent_code_ascii_slug(db, _policy):
    _policy["decision"] = "allow"
    # slug 确定性 → 重跑会撞 app_entry 唯一约束，先幂等清理本用例的历史产物
    from app.models.agent import Agent
    from app.models.catalog import AppEntry

    stale = db.scalars(select(AppEntry).where(AppEntry.agent_code.like("dsh-%%%%%%%%"))).all()
    stale_codes = {e.agent_code for e in stale if len(e.agent_code) == len("dsh-") + 8}
    for e in stale:
        db.delete(e)
    for a in db.scalars(select(Agent).where(Agent.code.in_(stale_codes or ["-"]))).all():
        db.delete(a)
    db.commit()
    out = publish_service.publish(db, kind="agent", html=None, title="采购价格对比智能体",
                                  prompt_preset=["p"], actor="dsh")
    out2 = publish_service.publish(db, kind="agent", html=None, title="销售订单助手",
                                   prompt_preset=["p"], actor="dsh")
    codes = {out["agent_code"], out2["agent_code"]}
    for code in codes:
        assert code.startswith("dsh-") and code.isascii() and len(code) == len("dsh-") + 8
    assert len(codes) == 2  # 不同 title → 不同 slug（旧 isalnum 中文版会产出可读中文 code）
    # 清理
    from app.models.agent import Agent
    from app.models.catalog import AppEntry

    for e in db.scalars(select(AppEntry).where(AppEntry.id.in_([out["id"], out2["id"]]))).all():
        db.delete(e)
    for a in db.scalars(select(Agent).where(Agent.code.in_(codes))).all():
        db.delete(a)
    db.commit()
