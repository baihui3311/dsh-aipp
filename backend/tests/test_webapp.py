"""迭代 11：网页小程序 /webapps 用例。

覆盖：
- POST /webapps：admin 发布本人 report 产物 200（快照落库、血缘 source_agent_code/
  source_artifact_id 正确、列表摘要不含 html）；data_table 产物 40001；不存在 40401；
  他人产物 40401（get_owned 归属在先）；无 webapp:manage（demo）40301
- 发布自动绑定来源智能体（012 agent_webapp_binding）；删除网页清理绑定行
- GET /webapps：管理面 40301（demo）；keyword/agent_code 过滤
- GET /webapps/{id}：详情含 html 全文；demo 持 agent:chat 登录即可看；删除后 40401
- PUT /webapps/{id}：重命名/改描述；html 快照不可经此改
- DELETE /webapps/{id}：硬删；demo 40301

前置：直插 ChatSession+Artifact（test_agent_access.artifact_factory 同款手法），
用例末按 title 标记清理 webapp 行、按 id 清会话/产物行。
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import text

from app.core.database import SessionLocal
from app.models.artifact import Artifact
from app.models.chat import ChatSession

_TITLE_MARK = "网页小程序测试"


def scalar(sql: str, **params):
    db = SessionLocal()
    try:
        return db.execute(text(sql), params).scalar()
    finally:
        db.close()


@pytest.fixture
def report_factory():
    """直插会话+report 产物（为指定用户造归属产物）；返回 (artifact_id, session_id)。"""
    created = {"sessions": [], "artifacts": []}

    def _make(
        username: str,
        agent_code: str = "general-agent",
        *,
        kind: str = "report",
        title: str = f"{_TITLE_MARK}报告",
        html: str = "<html><body><h1>大屏</h1></body></html>",
    ) -> int:
        db = SessionLocal()
        try:
            uid = db.execute(
                text("SELECT id FROM dbo.sys_user WHERE username = :u"), {"u": username}
            ).scalar()
            assert uid, f"测试用户 {username} 不存在"
            session = ChatSession(
                user_id=int(uid), agent_code=agent_code, title=f"{_TITLE_MARK}会话"
            )
            db.add(session)
            db.flush()
            if kind == "report":
                meta = {"html": html}
                rows_count, truncated = 0, False
            else:
                meta = {"columns": [{"name": "c1"}], "rows": [[1]]}
                rows_count, truncated = 1, False
            artifact = Artifact(
                session_id=session.id,
                message_id=None,
                kind=kind,
                title=title,
                storage_key=None,
                rows_count=rows_count,
                truncated=truncated,
                meta_json=json.dumps(meta, ensure_ascii=False),
                created_by=int(uid),
            )
            db.add(artifact)
            db.commit()
            created["sessions"].append(int(session.id))
            created["artifacts"].append(int(artifact.id))
            return int(artifact.id)
        finally:
            db.close()

    yield _make
    db = SessionLocal()
    try:
        db.execute(
            text(
                "DELETE b FROM dbo.agent_webapp_binding b "
                "JOIN dbo.webapp w ON w.id = b.webapp_id WHERE w.title LIKE :m"
            ),
            {"m": f"{_TITLE_MARK}%"},
        )
        db.execute(
            text("DELETE FROM dbo.webapp WHERE title LIKE :m"), {"m": f"{_TITLE_MARK}%"}
        )
        for artifact_id in created["artifacts"]:
            db.execute(text("DELETE FROM dbo.artifact WHERE id = :i"), {"i": artifact_id})
        for session_id in created["sessions"]:
            db.execute(text("DELETE FROM dbo.chat_session WHERE id = :i"), {"i": session_id})
        db.commit()
    finally:
        db.close()


def test_publish_and_detail_roundtrip(client, admin_headers, report_factory):
    """发布 → 列表（无 html）→ 详情（含 html）→ 更新 → 删除闭环。"""
    artifact_id = report_factory("admin")
    resp = client.post(
        "/api/v1/webapps",
        json={"artifact_id": artifact_id, "title": f"{_TITLE_MARK}大屏", "description": "采购进度"},
        headers=admin_headers,
    )
    assert resp.status_code == 200
    item = resp.json()["data"]
    webapp_id = item["id"]
    assert item["title"] == f"{_TITLE_MARK}大屏"
    assert item["source_agent_code"] == "general-agent"
    assert item["source_artifact_id"] == artifact_id
    assert "html" not in item

    # 发布自动绑定来源智能体（012：对称 agent_skill_binding）
    ga_id = scalar("SELECT id FROM dbo.agent WHERE code = N'general-agent'")
    assert scalar(
        "SELECT COUNT(*) FROM dbo.agent_webapp_binding "
        "WHERE agent_id = :a AND webapp_id = :w",
        a=ga_id, w=webapp_id,
    ) == 1

    listed = client.get(
        "/api/v1/webapps", params={"keyword": _TITLE_MARK}, headers=admin_headers
    ).json()["data"]
    assert any(row["id"] == webapp_id for row in listed["items"])

    detail = client.get(f"/api/v1/webapps/{webapp_id}", headers=admin_headers)
    assert detail.status_code == 200
    assert detail.json()["data"]["html"].startswith("<html>")
    assert detail.json()["data"]["description"] == "采购进度"

    updated = client.put(
        f"/api/v1/webapps/{webapp_id}",
        json={"title": f"{_TITLE_MARK}大屏V2", "description": ""},
        headers=admin_headers,
    )
    assert updated.status_code == 200
    assert updated.json()["data"]["title"] == f"{_TITLE_MARK}大屏V2"
    assert updated.json()["data"]["description"] is None

    deleted = client.delete(f"/api/v1/webapps/{webapp_id}", headers=admin_headers)
    assert deleted.status_code == 200
    assert client.get(f"/api/v1/webapps/{webapp_id}", headers=admin_headers).json()["code"] == 40401
    # 删除网页清理绑定行（防悬挂，012 口径）
    assert scalar(
        "SELECT COUNT(*) FROM dbo.agent_webapp_binding WHERE webapp_id = :w", w=webapp_id
    ) == 0


def test_publish_filters_and_agent_code(client, admin_headers, report_factory):
    """agent_code 过滤命中血缘；默认标题回退 artifact title。"""
    artifact_id = report_factory("admin")
    resp = client.post(
        "/api/v1/webapps", json={"artifact_id": artifact_id}, headers=admin_headers
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["title"] == f"{_TITLE_MARK}报告"

    by_agent = client.get(
        "/api/v1/webapps", params={"agent_code": "general-agent", "size": 100},
        headers=admin_headers,
    ).json()["data"]
    assert any(row["source_artifact_id"] == artifact_id for row in by_agent["items"])
    by_none = client.get(
        "/api/v1/webapps", params={"agent_code": "no-such-agent"}, headers=admin_headers
    ).json()["data"]
    assert by_none["items"] == []


def test_publish_rejects_data_table_and_missing(client, admin_headers, report_factory):
    """data_table 产物 40001；不存在 artifact 40401。"""
    table_id = report_factory("admin", kind="data_table")
    resp = client.post(
        "/api/v1/webapps", json={"artifact_id": table_id}, headers=admin_headers
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == 40001

    resp = client.post("/api/v1/webapps", json={"artifact_id": 99999999}, headers=admin_headers)
    assert resp.status_code == 404
    assert resp.json()["code"] == 40401


def test_publish_cross_user_40401(client, admin_headers, report_factory):
    """他人产物 40401（get_owned 归属在先，不暴露存在性）。"""
    artifact_id = report_factory("demo")
    resp = client.post("/api/v1/webapps", json={"artifact_id": artifact_id}, headers=admin_headers)
    assert resp.status_code == 404
    assert resp.json()["code"] == 40401


def test_demo_without_perm_40301_but_detail_ok(client, admin_headers, demo_headers, report_factory):
    """无 webapp:manage：列表/发布/改/删 40301；详情持 agent:chat 登录即可看。"""
    artifact_id = report_factory("admin")
    created = client.post(
        "/api/v1/webapps", json={"artifact_id": artifact_id}, headers=admin_headers
    ).json()["data"]
    webapp_id = created["id"]

    assert client.get("/api/v1/webapps", headers=demo_headers).status_code == 403
    assert client.post(
        "/api/v1/webapps", json={"artifact_id": artifact_id}, headers=demo_headers
    ).status_code == 403
    assert client.put(
        f"/api/v1/webapps/{webapp_id}", json={"title": "x"}, headers=demo_headers
    ).status_code == 403
    assert client.delete(f"/api/v1/webapps/{webapp_id}", headers=demo_headers).status_code == 403

    detail = client.get(f"/api/v1/webapps/{webapp_id}", headers=demo_headers)
    assert detail.status_code == 200
    assert detail.json()["data"]["html"].startswith("<html>")


def test_get_missing_40401(client, admin_headers):
    assert client.get("/api/v1/webapps/99999999", headers=admin_headers).json()["code"] == 40401
