"""数据快照支柱测试：publish/update 的 data 参数 → webapp_file[data] + /latest 水位。

前置：APP_DB_PATH=data/test_m10agent.db 且已跑 init_db（075 schema）。
约定：页面 fetch /webapp/{id}/latest 轮询水位，注入 /webapp/{id}/files/data
读 M10_DATA_FILES['data']；DSH 会话 app_update(entry_id, data=JSON) 只刷数据。
"""
from __future__ import annotations

import json
import time

import pytest
from sqlalchemy import text

from app.core.database import SessionLocal
from app.core.errors import BizError
from app.services import publish_service, webapp_service

_UQ = str(int(time.time()))[-6:]


@pytest.fixture
def db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _pub(db, **kw):
    kw.setdefault("kind", "webapp")
    kw.setdefault("title", "数据快照-" + str(abs(hash(kw.get("html", kw.get("title", "x")))) % 10000))
    kw.setdefault("html", "<h1>t</h1>")
    kw.setdefault("confirm", True)  # 测试模拟已确认写（P1-6 守闸前移后 prompt 档默认拦截）
    return publish_service.publish(db, **kw)


def test_publish_with_data_writes_snapshot(db):
    out = _pub(db, title="数据快照-发布" + _UQ, html="<h1>w</h1>",
               data={"kpi": {"库存总额": 2587}, "rows": [1, 2, 3]})
    files = out["data_files"]
    assert len(files) == 1 and files[0]["name"] == "data" and files[0]["updated_at"]
    content = webapp_service.get_webapp_file(db, out["webapp_id"], "data")
    assert content["name"] == "data"
    assert "M10_DATA_FILES" in content["content"] and "adhoc" in content["content"]
    # '</' 转义与 ASCII 保证可安全内联 <script>
    assert "</" not in content["content"].replace("<\\/", "")


def test_update_data_bumps_watermark_html_untouched(db):
    out = _pub(db, title="数据快照-更新" + _UQ, html="<h1>v1</h1>", data={"v": 1})
    wid = out["webapp_id"]
    before = webapp_service.latest(db, wid)
    html_before = db.execute(text("SELECT html FROM webapp WHERE id=:i"), {"i": wid}).scalar()
    time.sleep(0.02)  # updated_at 为 DATETIME2(3)，确保水位可比较
    publish_service.update_entry(db, out["id"], data={"v": 2, "extra": "新数据"}, actor="dsh", confirm=True)
    after = webapp_service.latest(db, wid)
    assert after["updated_at"] > before["updated_at"]
    assert after["files"].get("data") and after["files"]["data"] >= before["files"].get("data", "")
    content = webapp_service.get_webapp_file(db, wid, "data")["content"]
    assert '"v": 2' in content or '"v":2' in content
    html_after = db.execute(text("SELECT html FROM webapp WHERE id=:i"), {"i": wid}).scalar()
    assert html_after == html_before  # 只刷数据不动 HTML


def test_publish_then_update_data_roundtrip(db):
    payload = {"columns": ["物料", "金额"], "rows": [["A", 1.5]], "ts": "2026-12-04"}
    out = _pub(db, title="数据快照-往返" + _UQ, html="<h1>r</h1>", data=payload)
    raw = webapp_service.get_webapp_file(db, out["webapp_id"], "data")["content"]
    assert raw.startswith("window.M10_DATA_FILES")
    rhs = raw.split('window.M10_DATA_FILES["data"] = ', 1)[1].rstrip().rstrip(";")
    snap = json.loads(rhs)  # ensure_ascii JSON 与 JS 字面量同形，可安全解析
    assert snap["data"] == payload and snap["meta"]["view"] == "adhoc"


def test_data_on_agent_rejected(db):
    out = _pub(db, kind="agent", title="数据快照-智能体" + _UQ.replace("0", "1"),
               prompt_preset=["p"])
    with pytest.raises(BizError):
        publish_service.update_entry(db, out["id"], data={"x": 1}, confirm=True)


def test_data_oversize_rejected(db):
    big = {"blob": "x" * (publish_service.DATA_MAX_BYTES + 100)}
    with pytest.raises(BizError):
        _pub(db, title="数据快照-超限" + _UQ, html="<h1>b</h1>", data=big)


def test_data_unserializable_rejected(db):
    with pytest.raises(BizError):
        _pub(db, title="数据快照-不可序列化" + _UQ, html="<h1>s</h1>", data={1, 2})


def test_provenance_sample_by_default(db):
    """P1-7：会话/界面手传 data 默认 sample 血缘（files_brief 出参 + 文件 meta 双面）。"""
    out = _pub(db, title="血缘-默认" + _UQ, html="<h1>p</h1>", data={"v": 1})
    f = out["data_files"][0]
    assert f["provenance"] == "sample"
    raw = webapp_service.get_webapp_file(db, out["webapp_id"], "data")["content"]
    assert '"provenance": "sample"' in raw


def test_provenance_api_snapshot(db):
    """P1-7：API 落库快照 make_snapshot = api 血缘（真实数据源）。"""
    from app.services import api_sync_service as svc
    ds = svc.create_connection(db, name="血缘源", code="prov-" + _UQ,
                               base_url="http://prov.local", auth_type="none")
    job = svc.create_job(db, datasource_id=ds["id"], code="provjob" + _UQ, name="血缘作业",
                         path="/r", target_table="api_prov_" + _UQ, interval_minutes=0)
    # 落库表须已存在（make_snapshot 读 warehouse）：直接造两行真实形态数据
    from app.services import landing_schema as land
    tbl = "api_prov_" + _UQ
    with land.warehouse().connect() as conn:
        conn.exec_driver_sql(f"CREATE TABLE {land.q(tbl)} (FName NVARCHAR(50), FQty FLOAT)")
        conn.exec_driver_sql(f"INSERT INTO {land.q(tbl)} VALUES ('物料A', 1.5), ('物料B', 2.0)")
        conn.commit()
    # make_snapshot 需要容器 webapp：先发布一个
    entry = _pub(db, title="血缘-api容器" + _UQ, html="<h1>a</h1>")
    snap = svc.make_snapshot(db, job["id"], webapp_id=entry["webapp_id"], row_limit=10)
    assert snap["rows"] == 2
    f = publish_service.get_entry(db, entry["id"])["data_files"][0]
    assert f["provenance"] == "api"
