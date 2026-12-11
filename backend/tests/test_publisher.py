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
    kw.setdefault("confirm", True)  # 测试模拟已确认写（P1-6 守闸前移后 prompt 档默认拦截）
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
    """未命中的分类 code 必须落「未分类」，不得退到任意首个分类（真实数据实测：code='buy' 曾被塞进采购中心）。"""
    from app.models.catalog import AppCategory
    out = _pub(db, kind="webapp", title="兜底-无主条目"+_UQ, category_code="no-such-cat", html="<p>x</p>")
    cat = db.get(AppCategory, out["category_id"])
    assert cat is not None and cat.code == "none" and "未" in cat.name
    g = publish_service.gallery(db)
    assert g["category_counts"].get("none", 0) >= 1


def test_category_exact_code_hits_real_category(db):
    from app.models.catalog import AppCategory
    row = db.query(AppCategory).filter(AppCategory.code == "caigou").first()
    if row is None:
        pytest.skip("该库无采购中心种子")
    out = _pub(db, kind="webapp", title="精确-采购"+_UQ, category_code="caigou", html="<p>c</p>")
    assert out["category_id"] == int(row.id)
    # 名称模糊匹配同样生效（MCP 侧常传中文名）
    out2 = _pub(db, kind="webapp", title="模糊-采购"+_UQ, category_code="采购", html="<p>c</p>")
    assert out2["category_id"] == int(row.id)


def test_gallery_filters(db):
    _pub(db, kind="board", title="闭环-大屏"+_UQ, category_code="jihua", html="<b>b</b>")
    g = publish_service.gallery(db, category="jihua", kind="board")
    assert all(i["kind"] == "board" for i in g["items"])
    assert any("大屏" in i["title"] for i in g["items"])


def test_update_and_unpublish_cycle(db):
    out = _pub(db, kind="webapp", title="闭环-启停"+_UQ, category_code="buy", html="<p>y</p>")
    u = publish_service.update_entry(db, out["id"], title="闭环-启停2", status="disabled", actor="ui", confirm=True)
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


def test_update_status_accepts_offline_alias(db):
    """写侧必须认 'offline'：读侧返回库内值 'offline'，前端回填时曾被静默忽略（真实 UI 回归实测）。"""
    out = _pub(db, kind="webapp", title="状态别名"+_UQ, html="<p>s</p>")
    u1 = publish_service.update_entry(db, out["id"], status="disabled", actor="ui", confirm=True)
    assert u1["status"] == "offline"
    r1 = publish_service.republish(db, out["id"], actor="ui")
    assert r1["status"] == "published"
    u2 = publish_service.update_entry(db, out["id"], status="offline", actor="ui", confirm=True)
    assert u2["status"] == "offline"
    publish_service.delete_entry(db, out["id"], actor="ui")


def test_sqlite_datasource_list_and_preview(db):
    """warehouse 注册为 sqlite 数据源后，表清单/直查必须走 sqlite_master 分支（曾按 mssql sys.tables 直接 500）。"""
    from app.models.datasource import Datasource
    from app.core.dpapi import protect
    from app.services import preview_executor as pe

    ds = Datasource(tenant_id=1, code="wh_test_sqlite", name="wh-test", type="sqlite",
                    host="data/test_m10agent.db", database_name="main", auth_type="none",
                    conn_json_encrypted=protect(b"{}"), status="connected")
    db.add(ds)
    db.commit()
    try:
        tables = pe._run_list_tables(ds)
        names = [t["name"] for t in tables]
        assert "app_entry" in names and all(t["row_count"] is not None for t in tables[:5])
        q = pe._run_table_query(ds, "app_entry", 5, False, 0)
        assert q["row_count"] >= 1 and q["columns"][0]["name"] == "id"
        p2 = pe._run_table_query(ds, "app_entry", 3, True, 3)
        assert p2["row_count"] >= 1
        with pytest.raises(Exception) as exc:
            pe._run_table_query(ds, "no_such_table_x", 5, False, 0)
        assert "不存在" in str(exc.value)
    finally:
        db.delete(ds)
        db.commit()


def test_audit_query_with_real_rows(db):
    """审计面必须有行才测得到：空表时 execute(select(Entity)) 的错误形态被掩盖（2026-12-05 真实数据炸出 500）。"""
    from app.services import audit_service, audit_query_service as aq

    tag = "audit-reg-" + _UQ
    for i in range(25):
        audit_service.write_audit(db, action="audit.test.write", user_id=1,
                                  target=f"{tag}:{i}", detail={"i": i}, ip="127.0.0.1")
    db.commit()

    f = aq.AuditFilters(keyword=tag)
    d = aq.query_logs(db, filters=f, page=1, size=20)
    assert d["total"] == 25 and len(d["items"]) == 20
    it = d["items"][0]
    assert set(("id", "user_id", "username", "name", "action", "target", "ip", "detail_json", "created_at")) <= set(it)
    assert int(it["id"]) > 0 and it["username"] == "admin" and it["created_at"].endswith("Z")

    p2 = aq.query_logs(db, filters=f, page=2, size=20)
    assert len(p2["items"]) == 5
    ids = {i["id"] for i in d["items"]} | {i["id"] for i in p2["items"]}
    assert len(ids) == 25                                        # 翻页不重不漏
    assert [i["id"] for i in d["items"]] == sorted((i["id"] for i in d["items"]), reverse=True)

    text, fname = aq.export_csv(db, filters=f, operator_id=1, operator="admin", ip="127.0.0.1")
    db.commit()
    assert text.startswith("﻿") and fname.endswith(".csv")
    assert len([l for l in text.splitlines() if tag in l]) == 25
