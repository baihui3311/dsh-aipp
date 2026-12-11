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
