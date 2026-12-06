"""「发现」网站连接配置回归：config 读写/upsert/校验 + probe 三态（httpx 打桩）。"""
from __future__ import annotations

import httpx
import pytest

from app.services import sys_config_service as scs


class _Resp:
    def __init__(self, status_code, headers):
        self.status_code = status_code
        self.headers = headers


@pytest.fixture()
def db():
    from app.core.database import SessionLocal

    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture(autouse=True)
def _clean(db):
    """清掉 discovery 配置键 + 缓存，测试互不影响。"""
    for row in db.query(scs.SysConfig).filter(scs.SysConfig.cfg_key.in_(["discovery.url", "discovery.note"])).all():
        db.delete(row)
    db.commit()
    scs.reset_cache()
    yield
    for row in db.query(scs.SysConfig).filter(scs.SysConfig.cfg_key.in_(["discovery.url", "discovery.note"])).all():
        db.delete(row)
    db.commit()
    scs.reset_cache()


def test_01_config_empty_then_upsert(client, db):
    r = client.get("/api/v1/discovery/config")
    assert r.status_code == 200 and r.json()["data"]["url"] is None

    r = client.put("/api/v1/discovery/config", json={"url": "erp.example.com/portal"})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["url"] == "https://erp.example.com/portal"   # 自动补协议

    r = client.get("/api/v1/discovery/config")
    assert r.json()["data"]["url"] == "https://erp.example.com/portal"

    # 二次保存走 update（不 40901），值覆盖
    r = client.put("/api/v1/discovery/config", json={"url": "http://192.168.0.111:8091", "note": "MES 报工看板"})
    assert r.json()["data"]["url"] == "http://192.168.0.111:8091"
    assert r.json()["data"]["note"] == "MES 报工看板"
    r = client.get("/api/v1/discovery/config")
    assert r.json()["data"]["note"] == "MES 报工看板"

    # note 省略 → 清空
    r = client.put("/api/v1/discovery/config", json={"url": "http://192.168.0.111:8091"})
    assert r.json()["data"]["note"] is None


def test_02_config_validation(client):
    bad = [
        "javascript:alert(1)",
        "ftp://x.example.com",
        "http://a b.com",                       # 空白
        "https://" + "a" * 500 + ".com",        # 超长
    ]
    for u in bad:
        r = client.put("/api/v1/discovery/config", json={"url": u})
        assert r.status_code == 400 and r.json()["code"] == 40001, (u, r.text)
    r = client.get("/api/v1/discovery/config")
    assert r.json()["data"]["url"] is None                      # 非法值不进库


def test_03_probe_headers(client, monkeypatch):
    calls = []

    def fake_get(url, **kw):
        calls.append(url)
        if url.endswith("/deny"):
            return _Resp(200, {"X-Frame-Options": "DENY"})
        if url.endswith("/sameorigin"):
            return _Resp(200, {"x-frame-options": "SAMEORIGIN"})
        if url.endswith("/csp"):
            return _Resp(200, {"Content-Security-Policy": "default-src 'self'; frame-ancestors 'self' https://ok.com"})
        if url.endswith("/csp-star"):
            return _Resp(200, {"Content-Security-Policy": "frame-ancestors *"})
        if url.endswith("/err500"):
            return _Resp(500, {})
        return _Resp(200, {})

    monkeypatch.setattr(httpx, "get", fake_get)
    cases = [
        ("http://x/deny", False, "x-frame-options: deny"),
        ("http://x/sameorigin", False, "x-frame-options: sameorigin"),
        ("http://x/csp", False, "csp frame-ancestors"),
        ("http://x/csp-star", True, "allowed"),
        ("http://x/err500", True, "allowed"),        # 错误页仍可嵌（由目标站自己呈现）
        ("http://x/ok", True, "allowed"),
    ]
    for url, emb, reason in cases:
        r = client.get("/api/v1/discovery/probe", params={"url": url})
        d = r.json()["data"]
        assert d["embeddable"] is emb and reason in d["reason"], (url, d)
    assert calls[0].startswith("http://x/deny")


def test_04_probe_network_error_still_embeddable(client, monkeypatch):
    def fake_get(url, **kw):
        raise httpx.ConnectError("boom")

    monkeypatch.setattr(httpx, "get", fake_get)
    r = client.get("/api/v1/discovery/probe", params={"url": "http://unreachable.invalid/"})
    d = r.json()["data"]
    assert d["embeddable"] is True and d["reason"] == "probe_failed" and d["http_status"] is None


def test_05_probe_rejects_bad_scheme(client):
    r = client.get("/api/v1/discovery/probe", params={"url": "javascript:alert(1)"})
    assert r.status_code == 400 and r.json()["code"] == 40001
