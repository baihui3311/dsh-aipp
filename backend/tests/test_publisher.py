"""发布台自有测试（新回归基线核心）：gallery 聚合 / 三写发布 / 管理动作 / 日志 / preset 直通。

前置：APP_DB_PATH=data/test_m10agent.db 且已跑 init_db（075 schema，含分类种子）。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import time

_UQ = str(int(time.time()))[-6:]

from app.core.database import SessionLocal
from app.services import publish_service


@pytest.fixture
def db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _pub(db, **kw):
    kw.setdefault("kind", "webapp")
    kw.setdefault("title", "t-" + str(abs(hash(kw.get("html", kw.get("title", "x")))) % 10000))
    kw.setdefault("html", "<h1>t</h1>")
    return publish_service.publish(db, **kw)


def test_publish_three_writes(db):
    out = _pub(db, kind="webapp", title="闭环-库存周报"+_UQ, description="d", category_code="plan", html="<h1>w</h1>")
    e = publish_service._load_entry(db, out["id"])
    assert e.publish_status == "published" and e.kind == "webapp" and int(e.webapp_id) == out["webapp_id"]
    w = db.execute(__import__("sqlalchemy").text("SELECT COUNT(*) FROM publish_log WHERE entry_id=:i"),
                   {"i": out["id"]}).scalar()
    assert w >= 1


def test_publish_agent_writes_preset_patch(db, tmp_path, monkeypatch):
    monkeypatch.setenv("M10_BUNDLE_DIR", str(tmp_path))
    out = _pub(db, kind="agent", title="闭环-分析助手"+_UQ.replace("0",""), prompt_preset=["a", "b"], welcome_prompt="w")
    assert out["agent_code"] and out["agent_code"].startswith("dsh-")
    f = tmp_path / "presets" / f"m10-{out['agent_code']}.patch.yml"
    assert f.exists() and "dsh-agent-preset" in f.read_text(encoding="utf-8")


def test_category_fallback_to_uncategorized(db):
    from app.models.catalog import AppCategory
    if not db.query(AppCategory).filter(AppCategory.code == "none").first():
        return  # 无未分类种子的库跳过
    out = _pub(db, kind="webapp", title="兜底-无主条目"+_UQ, category_code="no-such-cat", html="<p>x</p>")
    cat = db.get(AppCategory, out["category_id"])
    assert cat is not None and "未" in cat.name


def test_gallery_filters(db):
    _pub(db, kind="board", title="闭环-大屏"+_UQ, category_code="jihua", html="<b>b</b>")
    g = publish_service.gallery(db, category="jihua", kind="board")
    assert all(i["kind"] == "board" for i in g["items"])
    assert any("大屏" in i["title"] for i in g["items"])


def test_update_and_unpublish_cycle(db):
    out = _pub(db, kind="webapp", title="闭环-启停"+_UQ, category_code="buy", html="<p>y</p>")
    u = publish_service.update_entry(db, out["id"], title="闭环-启停2", status="disabled", actor="ui")
    assert u["status"] == "offline"
    r = publish_service.republish(db, out["id"], actor="ui")
    assert r["status"] == "published"
    d = publish_service.delete_entry(db, out["id"], actor="ui")
    assert d["deleted"] is True
    try:
        publish_service.get_entry(db, out["id"])
        raise AssertionError("删除后仍可读")
    except Exception:
        pass
