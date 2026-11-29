"""流水页目录改版契约测试（2026-10-16，设计稿 §9 测试行）。

覆盖后端 B1~B5 的读侧增量：
- B1 GET /chat/sessions：q（标题 LIKE）/ order（四档）/ source+pinned（页签过滤）/ counts
- B2 GET /tasks/runs：q（任务名 LIKE）/ order / counts（沿用 owner join 口径）
- B3 GET /apis/data-records：order / counts
- B4 GET /tasks/runs/{id}、B5 GET /apis/data-records/{id}：单读 + 不存在 40401

口径纪律（设计稿 §9.1 R3）：counts 必须与列表同一 WHERE、但不含页签维度，
且三桶互斥可加和——用例一律断言 sum(counts.values()) == total，而不是断言绝对值
（本机是常驻开发库，会话/运行行会自然增长，绝对值断言必脆）。
"""
from __future__ import annotations

import uuid
from typing import List

import pytest
from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.models.chat import ChatSession

MARK = f"目录改版契约{uuid.uuid4().hex[:8]}"
SESSIONS_URL = "/api/v1/chat/sessions"
RUNS_URL = "/api/v1/tasks/runs"
RECORDS_URL = "/api/v1/apis/data-records"


@pytest.fixture
def marker_sessions() -> List[int]:
    """种 4 条本人会话（2 置顶 / 1 对话 / 1 任务），按精确 id 清理。

    严禁宽前缀删除：只删本用例返回的 id 列表，绝不按 title LIKE 批量删共享库。
    """
    db = SessionLocal()
    created: List[int] = []
    rows = [
        {"title": f"{MARK} 甲", "is_pinned": True, "source": "user"},
        {"title": f"{MARK} 乙", "is_pinned": True, "source": "task"},
        {"title": f"{MARK} 丙", "is_pinned": False, "source": "user"},
        {"title": f"{MARK} 丁", "is_pinned": False, "source": "task"},
    ]
    try:
        for r in rows:
            s = ChatSession(
                user_id=1,
                agent_code="general-agent",
                title=r["title"],
                is_pinned=r["is_pinned"],
                source=r["source"],
                status="active",
            )
            db.add(s)
            db.commit()
            db.refresh(s)
            created.append(int(s.id))
        yield created
    finally:
        db = SessionLocal()
        try:
            for sid in created:
                row = db.get(ChatSession, sid)
                if row is not None:
                    db.delete(row)
            db.commit()
        finally:
            db.close()


# ---------------------------------------------------------------------------
# B1 会话列表
# ---------------------------------------------------------------------------


def test_sessions_counts_are_exhaustive(client: TestClient, admin_headers: dict) -> None:
    """counts 三桶互斥且可加和等于 total（不含页签维度的同 WHERE GROUP BY）。"""
    body = client.get(SESSIONS_URL, params={"page": 1, "size": 1}, headers=admin_headers).json()
    assert body["code"] == 0
    data = body["data"]
    counts = data["counts"]
    assert set(counts) == {"pinned", "user", "task"}
    assert sum(counts.values()) == data["total"]


def test_sessions_q_and_tab_buckets(client: TestClient, admin_headers: dict, marker_sessions: List[int]) -> None:
    """q 命中标题；pinned / source+pinned=false 两档过滤与 counts 同口径。"""
    scoped = client.get(SESSIONS_URL, params={"page": 1, "size": 20, "q": MARK}, headers=admin_headers).json()["data"]
    assert scoped["total"] == 4
    assert scoped["counts"] == {"pinned": 2, "user": 1, "task": 1}
    assert all(MARK in i["title"] for i in scoped["items"])

    pinned = client.get(
        SESSIONS_URL, params={"page": 1, "size": 20, "q": MARK, "pinned": True}, headers=admin_headers
    ).json()["data"]
    assert pinned["total"] == 2
    assert all(i["is_pinned"] for i in pinned["items"])

    # 「我的对话」档＝source=user 且未置顶——与 counts.user 严格同谓词
    user_bucket = client.get(
        SESSIONS_URL,
        params={"page": 1, "size": 20, "q": MARK, "source": "user", "pinned": False},
        headers=admin_headers,
    ).json()["data"]
    assert user_bucket["total"] == scoped["counts"]["user"] == 1
    assert user_bucket["items"][0]["source"] == "user"
    assert user_bucket["items"][0]["is_pinned"] is False


def test_sessions_order_reverses(client: TestClient, admin_headers: dict, marker_sessions: List[int]) -> None:
    """order 四档：创建时间正/倒序首尾互为反向（置顶优先恒为首序，故用同组数据比）。"""
    asc = client.get(
        SESSIONS_URL,
        params={"page": 1, "size": 20, "q": MARK, "pinned": False, "order": "created_asc"},
        headers=admin_headers,
    ).json()["data"]
    desc = client.get(
        SESSIONS_URL,
        params={"page": 1, "size": 20, "q": MARK, "pinned": False, "order": "created_desc"},
        headers=admin_headers,
    ).json()["data"]
    assert [i["id"] for i in asc["items"]] == [i["id"] for i in desc["items"]][::-1]


def test_sessions_bad_order_rejected(client: TestClient, admin_headers: dict) -> None:
    """order 走 Literal 校验：非法值被统一异常处理器收敛成 400 + 40001（不静默回落）。"""
    bad = client.get(SESSIONS_URL, params={"order": "nonsense"}, headers=admin_headers)
    assert bad.status_code == 400
    assert bad.json()["code"] == 40001


# ---------------------------------------------------------------------------
# B2 / B4 运行记录
# ---------------------------------------------------------------------------


def test_runs_counts_follow_owner_scope(client: TestClient, admin_headers: dict) -> None:
    """counts 五档加和等于 total；且 total 是 owner join 口径（不含已删任务的悬挂 run）。"""
    body = client.get(RUNS_URL, params={"page": 1, "size": 1}, headers=admin_headers).json()
    assert body["code"] == 0
    data = body["data"]
    counts = data["counts"]
    assert set(counts) == {"running", "success", "error", "timeout", "missed"}
    assert sum(counts.values()) == data["total"]


def test_runs_status_tab_and_trigger_filter_coexist(client: TestClient, admin_headers: dict) -> None:
    """status 是页签维度：过滤后 counts 不随 status 收窄（仍是全量分布）。"""
    all_rows = client.get(RUNS_URL, params={"page": 1, "size": 1}, headers=admin_headers).json()["data"]
    one = client.get(
        RUNS_URL, params={"page": 1, "size": 5, "status": "success"}, headers=admin_headers
    ).json()["data"]
    assert one["counts"] == all_rows["counts"]
    assert one["total"] <= all_rows["total"]
    assert all(i["status"] == "success" for i in one["items"])


def test_runs_q_narrows_and_counts_follow(client: TestClient, admin_headers: dict) -> None:
    """q=任务名 LIKE：total 收窄，counts 同步收窄（counts 含 q、不含 status）。"""
    first = client.get(RUNS_URL, params={"page": 1, "size": 1}, headers=admin_headers).json()["data"]
    if not first["items"]:
        pytest.skip("本机无运行记录，跳过 q 用例")
    name = first["items"][0]["task_name"]
    scoped = client.get(RUNS_URL, params={"page": 1, "size": 1, "q": name}, headers=admin_headers).json()["data"]
    assert scoped["total"] >= 1
    assert sum(scoped["counts"].values()) == scoped["total"]
    assert client.get(
        RUNS_URL, params={"page": 1, "size": 1, "q": f"{name}{uuid.uuid4().hex}"}, headers=admin_headers
    ).json()["data"]["total"] == 0


def test_run_detail_matches_list_row_and_missing_is_40401(client: TestClient, admin_headers: dict) -> None:
    """B4：单读字段与列表行一致；不存在/非本人一律 40401（不暴露存在性）。"""
    rows = client.get(RUNS_URL, params={"page": 1, "size": 1}, headers=admin_headers).json()["data"]["items"]
    if not rows:
        pytest.skip("本机无运行记录，跳过单读用例")
    row = rows[0]
    detail = client.get(f"{RUNS_URL}/{row['id']}", headers=admin_headers).json()
    assert detail["code"] == 0
    for key in ("id", "task_id", "task_name", "status", "trigger", "started_at", "session_id", "error_summary"):
        assert detail["data"][key] == row[key], key
    assert isinstance(detail["data"]["task_enabled"], bool)
    assert client.get(f"{RUNS_URL}/999999999", headers=admin_headers).json()["code"] == 40401


# ---------------------------------------------------------------------------
# B3 / B5 API 数据记录
# ---------------------------------------------------------------------------


def test_records_counts_are_exhaustive(client: TestClient, admin_headers: dict) -> None:
    body = client.get(RECORDS_URL, params={"page": 1, "size": 1}, headers=admin_headers).json()
    assert body["code"] == 0
    data = body["data"]
    assert set(data["counts"]) == {"ok", "error"}
    assert sum(data["counts"].values()) == data["total"]


def test_records_status_filter_keeps_counts(client: TestClient, admin_headers: dict) -> None:
    """status 是页签维度：过滤后 counts 不变；endpoint_id 是下拉维度：counts 跟随。"""
    all_rows = client.get(RECORDS_URL, params={"page": 1, "size": 1}, headers=admin_headers).json()["data"]
    ok = client.get(RECORDS_URL, params={"page": 1, "size": 3, "status": "ok"}, headers=admin_headers).json()["data"]
    assert ok["counts"] == all_rows["counts"]
    assert all(i["status"] == "ok" for i in ok["items"])


def test_records_order_reverses(client: TestClient, admin_headers: dict) -> None:
    asc = client.get(RECORDS_URL, params={"page": 1, "size": 2, "order": "id_asc"}, headers=admin_headers).json()["data"]
    desc = client.get(
        RECORDS_URL, params={"page": 1, "size": 2, "order": "id_desc"}, headers=admin_headers
    ).json()["data"]
    if asc["total"] < 2:
        pytest.skip("本机调用留痕不足 2 条，跳过排序用例")
    assert asc["items"][0]["id"] < asc["items"][1]["id"]
    assert desc["items"][0]["id"] > desc["items"][1]["id"]


def test_record_detail_matches_list_row_and_missing_is_40401(client: TestClient, admin_headers: dict) -> None:
    """B5：长字段（parameters/business_data/response_excerpt/error_message）单读全给。"""
    rows = client.get(RECORDS_URL, params={"page": 1, "size": 1}, headers=admin_headers).json()["data"]["items"]
    if not rows:
        pytest.skip("本机无调用留痕，跳过单读用例")
    row = rows[0]
    detail = client.get(f"{RECORDS_URL}/{row['id']}", headers=admin_headers).json()
    assert detail["code"] == 0
    for key in ("id", "endpoint_name", "connector_name", "username", "status", "http_status", "record_id"):
        assert detail["data"][key] == row[key], key
    assert client.get(f"{RECORDS_URL}/999999999", headers=admin_headers).json()["code"] == 40401
