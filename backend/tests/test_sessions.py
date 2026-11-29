"""会话管理测试（迭代 2 / T03，契约 7.3）。

覆盖：仅本人列表 / 归属 40401（URL 直达他人会话）/ 重命名即时生效+审计 /
软删后 40401 且消息行物理保留 / 置顶排序 / 消息分页回放（正序+has_more）/
无 agent:chat 权限 40301。
"""
from __future__ import annotations

import json
import uuid
from datetime import timedelta
from typing import Optional

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.database import SessionLocal, utcnow

ADMIN_ID = 1
DEMO_ID = 2


# ---------------------------------------------------------------------------
# 辅助：直接落库造会话/消息（水位线清理由 conftest 兜底）
# ---------------------------------------------------------------------------

def make_session(
    user_id: int,
    title: str,
    *,
    is_pinned: bool = False,
    status: str = "active",
    minutes_ago: int = 0,
) -> int:
    db = SessionLocal()
    try:
        stamp = utcnow() - timedelta(minutes=minutes_ago)
        cursor = db.execute(
            text(
                "SET NOCOUNT ON; "
                "INSERT INTO dbo.chat_session (user_id, agent_code, title, is_pinned, status, "
                "created_at, updated_at) VALUES (:uid, N'general-agent', :title, :pin, :status, "
                ":ts, :ts); SELECT CAST(SCOPE_IDENTITY() AS INT);"
            ),
            {"uid": user_id, "title": title, "pin": is_pinned, "status": status, "ts": stamp},
        )
        session_id = cursor.scalar()
        db.commit()
        return int(session_id)
    finally:
        db.close()


def make_message(session_id: int, seq: int, role: str = "user", body: Optional[str] = None) -> None:
    db = SessionLocal()
    try:
        db.execute(
            text(
                "INSERT INTO dbo.chat_message (session_id, seq, role, msg_type, content_json) "
                "VALUES (:sid, :seq, :role, N'text', :cj)"
            ),
            {
                "sid": session_id,
                "seq": seq,
                "role": role,
                "cj": json.dumps({"text": body if body is not None else f"第{seq}条消息"}, ensure_ascii=False),
            },
        )
        db.commit()
    finally:
        db.close()


def scalar(sql: str, **params):
    db = SessionLocal()
    try:
        return db.execute(text(sql), params).scalar()
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 用例
# ---------------------------------------------------------------------------

class TestSessionList:
    def test_list_only_own(self, client: TestClient, demo_headers: dict):
        """demo 列表仅含本人会话（admin 的不可见，A3①）。库内可有既有 demo 会话（联调残留），
        断言：返回项全部归属 demo、admin 会话不出现、新建两项相对次序正确。"""
        s1 = make_session(DEMO_ID, "demo 会话甲", minutes_ago=3)
        s2 = make_session(DEMO_ID, "demo 会话乙", minutes_ago=1)
        make_session(ADMIN_ID, "admin 会话", minutes_ago=2)

        resp = client.get("/api/v1/chat/sessions?page=1&size=100", headers=demo_headers)
        assert resp.status_code == 200
        data = resp.json()["data"]
        ids = [item["id"] for item in data["items"]]
        assert s1 in ids and s2 in ids
        admin_sid = scalar("SELECT id FROM dbo.chat_session WHERE title = N'admin 会话'")
        assert admin_sid not in ids
        # 返回项全部归属 demo（无一是他人的）
        if ids:
            foreign = scalar(
                "SELECT COUNT(*) FROM dbo.chat_session WHERE user_id <> :uid AND id IN ("
                + ",".join(str(i) for i in ids) + ")",
                uid=DEMO_ID,
            )
            assert foreign == 0
        assert data["total"] == scalar(
            "SELECT COUNT(*) FROM dbo.chat_session WHERE user_id = :uid AND status = N'active'",
            uid=DEMO_ID,
        )
        # updated_at 倒序：乙（新）在甲（旧）前
        assert ids.index(s2) < ids.index(s1)

    def test_list_item_fields(self, client: TestClient, demo_headers: dict):
        """列表元素：agent_name 实时 join、preview 前 50 字、message_count。"""
        sid = make_session(DEMO_ID, "字段核验")
        make_message(sid, 1, "user", "问" * 60)
        make_message(sid, 2, "assistant", "答" * 60)
        resp = client.get("/api/v1/chat/sessions", headers=demo_headers)
        item = [i for i in resp.json()["data"]["items"] if i["id"] == sid][0]
        assert item["agent_code"] == "general-agent"
        assert item["agent_name"] == "通用智能体"
        assert item["message_count"] == 2
        assert item["last_message_preview"] == "答" * 50  # 前 50 字
        assert item["is_pinned"] is False

    def test_list_no_permission_40301(self, client: TestClient, nochat_headers: dict):
        resp = client.get("/api/v1/chat/sessions", headers=nochat_headers)
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301


class TestSessionDetail:
    def test_foreign_session_40401(self, client: TestClient, demo_headers: dict):
        """URL 直达 admin 会话 id → 40401（不暴露存在性）。"""
        admin_sid = make_session(ADMIN_ID, "admin 私有会话")
        resp = client.get(f"/api/v1/chat/sessions/{admin_sid}", headers=demo_headers)
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401

    def test_detail_fields(self, client: TestClient, demo_headers: dict):
        sid = make_session(DEMO_ID, "详情核验")
        resp = client.get(f"/api/v1/chat/sessions/{sid}", headers=demo_headers)
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["id"] == sid
        assert data["agent_status"] == "published"
        assert data["agent_name"] == "通用智能体"
        assert data["title"] == "详情核验"


class TestRename:
    def test_rename_effective_and_audited(self, client: TestClient, demo_headers: dict):
        sid = make_session(DEMO_ID, "旧标题")
        resp = client.put(
            f"/api/v1/chat/sessions/{sid}", json={"title": "  新标题  "}, headers=demo_headers
        )
        assert resp.status_code == 200
        assert resp.json()["data"]["title"] == "新标题"  # trim 生效
        assert scalar("SELECT title FROM dbo.chat_session WHERE id = :sid", sid=sid) == "新标题"
        # 即时生效：详情接口同步可见
        resp2 = client.get(f"/api/v1/chat/sessions/{sid}", headers=demo_headers)
        assert resp2.json()["data"]["title"] == "新标题"
        # 审计 session.rename 落库
        action = scalar(
            "SELECT TOP 1 action FROM dbo.audit_log WHERE action = N'session.rename' "
            "AND target = :t ORDER BY id DESC",
            t=f"session:{sid}",
        )
        assert action == "session.rename"

    def test_rename_empty_title_40001(self, client: TestClient, demo_headers: dict):
        sid = make_session(DEMO_ID, "标题")
        resp = client.put(f"/api/v1/chat/sessions/{sid}", json={"title": "   "}, headers=demo_headers)
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_rename_foreign_40401(self, client: TestClient, demo_headers: dict):
        admin_sid = make_session(ADMIN_ID, "admin 的")
        resp = client.put(
            f"/api/v1/chat/sessions/{admin_sid}", json={"title": "越权改名"}, headers=demo_headers
        )
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401


class TestDelete:
    def test_soft_delete_and_physical_retention(self, client: TestClient, demo_headers: dict):
        """软删后 GET 40401、列表排除；消息行物理保留（用户拍板①）。"""
        sid = make_session(DEMO_ID, "待删除")
        make_message(sid, 1)
        make_message(sid, 2, "assistant")

        resp = client.delete(f"/api/v1/chat/sessions/{sid}", headers=demo_headers)
        assert resp.status_code == 200
        assert scalar(
            "SELECT status FROM dbo.chat_session WHERE id = :sid", sid=sid
        ) == "deleted"
        # 消息行物理保留
        assert scalar(
            "SELECT COUNT(*) FROM dbo.chat_message WHERE session_id = :sid", sid=sid
        ) == 2
        # 此后所有接口 40401
        for method, path in (
            ("GET", f"/api/v1/chat/sessions/{sid}"),
            ("GET", f"/api/v1/chat/sessions/{sid}/messages"),
            ("PUT", f"/api/v1/chat/sessions/{sid}"),
            ("PUT", f"/api/v1/chat/sessions/{sid}/pin"),
        ):
            r = client.request(method, path, headers=demo_headers, json={"title": "x", "is_pinned": True})
            assert r.status_code == 404 and r.json()["code"] == 40401, f"{method} {path}"
        # 列表排除
        resp = client.get("/api/v1/chat/sessions", headers=demo_headers)
        assert sid not in [i["id"] for i in resp.json()["data"]["items"]]
        # 审计 session.delete 落库
        assert scalar(
            "SELECT COUNT(*) FROM dbo.audit_log WHERE action = N'session.delete' AND target = :t",
            t=f"session:{sid}",
        ) == 1


class TestPin:
    def test_pin_ordering(self, client: TestClient, demo_headers: dict):
        """置顶优先：被置顶会话排最前；取消置顶后回到 updated_at 倒序。"""
        # 本轮唯一标题前缀：demo 名下会话可超一页（size 上限 100），
        # 用 q= 精确捞回本轮新建的三条，避免样本掉出首页造成假失败
        tag = f"pin序{uuid.uuid4().hex[:8]}"
        s1 = make_session(DEMO_ID, f"{tag}最早", minutes_ago=30)
        s2 = make_session(DEMO_ID, f"{tag}中间", minutes_ago=20)
        s3 = make_session(DEMO_ID, f"{tag}最新", minutes_ago=10)

        resp = client.put(f"/api/v1/chat/sessions/{s1}/pin", json={"is_pinned": True}, headers=demo_headers)
        assert resp.status_code == 200
        assert resp.json()["data"]["is_pinned"] is True
        assert scalar(
            "SELECT is_pinned FROM dbo.chat_session WHERE id = :sid", sid=s1
        ) is True  # BIT 列比较口径（== True）

        resp = client.get("/api/v1/chat/sessions", params={"page": 1, "size": 100, "q": tag}, headers=demo_headers)
        ids = [i["id"] for i in resp.json()["data"]["items"]]
        # 置顶优先（全局第一）+ 其余 updated_at 倒序
        assert ids == [s1, s3, s2], ids

        # 审计 session.pin
        assert scalar(
            "SELECT COUNT(*) FROM dbo.audit_log WHERE action = N'session.pin' AND target = :t",
            t=f"session:{s1}",
        ) == 1

        # 取消置顶
        resp = client.put(f"/api/v1/chat/sessions/{s1}/pin", json={"is_pinned": False}, headers=demo_headers)
        assert resp.json()["data"]["is_pinned"] is False


class TestMessages:
    def test_default_latest_20_asc(self, client: TestClient, demo_headers: dict):
        """无 before_seq：seq 最大 20 条，响应正序，has_more=True。"""
        sid = make_session(DEMO_ID, "分页核验")
        for seq in range(1, 26):
            make_message(sid, seq, "user" if seq % 2 else "assistant")
        resp = client.get(f"/api/v1/chat/sessions/{sid}/messages", headers=demo_headers)
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert len(data["items"]) == 20
        assert [m["seq"] for m in data["items"]] == list(range(6, 26))  # 正序
        assert data["has_more"] is True
        # content 为解析后的对象
        assert data["items"][0]["content"] == {"text": "第6条消息"}

    def test_before_seq_pagination(self, client: TestClient, demo_headers: dict):
        """before_seq=6：返回 seq 1~5，has_more=False。"""
        sid = make_session(DEMO_ID, "分页核验2")
        for seq in range(1, 26):
            make_message(sid, seq)
        resp = client.get(
            f"/api/v1/chat/sessions/{sid}/messages?before_seq=6", headers=demo_headers
        )
        data = resp.json()["data"]
        assert [m["seq"] for m in data["items"]] == [1, 2, 3, 4, 5]
        assert data["has_more"] is False

    def test_messages_foreign_40401(self, client: TestClient, demo_headers: dict):
        admin_sid = make_session(ADMIN_ID, "admin 消息")
        resp = client.get(f"/api/v1/chat/sessions/{admin_sid}/messages", headers=demo_headers)
        assert resp.status_code == 404
        assert resp.json()["code"] == 40401

    def test_message_fields_for_debug_hover(self, client: TestClient, demo_headers: dict):
        """assistant 行携带 tokens/latency/model/truncated（R2-15 调试悬浮数据源）。"""
        sid = make_session(DEMO_ID, "调试悬浮")
        db = SessionLocal()
        try:
            db.execute(
                text(
                    "INSERT INTO dbo.chat_message (session_id, seq, role, msg_type, content_json, "
                    "tokens_in, tokens_out, latency_ms, truncated, model) "
                    "VALUES (:sid, 1, N'assistant', N'text', :cj, 100, 50, 800, 0, N'deepseek-v4-flash')"
                ),
                {"sid": sid, "cj": json.dumps({"text": "回答"}, ensure_ascii=False)},
            )
            db.commit()
        finally:
            db.close()
        resp = client.get(f"/api/v1/chat/sessions/{sid}/messages", headers=demo_headers)
        msg = resp.json()["data"]["items"][0]
        assert msg["tokens_in"] == 100 and msg["tokens_out"] == 50
        assert msg["latency_ms"] == 800
        assert msg["model"] == "deepseek-v4-flash"
        assert msg["truncated"] is False


class TestMessagesUsage:
    """批次 N+1：会话级 token 用量汇总（GET messages 首屏 usage 字段，resume 恢复数据源）。"""

    @staticmethod
    def make_call_log(
        session_id: int,
        tokens_in: int,
        tokens_out: int,
        *,
        status: str = "ok",
        round_no: int = 1,
        estimated: bool = False,
    ) -> None:
        db = SessionLocal()
        try:
            db.execute(
                text(
                    "INSERT INTO dbo.llm_call_log (tenant_id, user_id, session_id, provider, model, "
                    "attempt, round_no, tokens_in, tokens_out, estimated, status) "
                    "VALUES (1, :uid, :sid, N'deepseek', N'deepseek-v4-flash', 1, :rn, "
                    ":tin, :tout, :est, :status)"
                ),
                {
                    "uid": DEMO_ID,
                    "sid": session_id,
                    "rn": round_no,
                    "tin": tokens_in,
                    "tout": tokens_out,
                    "est": 1 if estimated else 0,
                    "status": status,
                },
            )
            db.commit()
        finally:
            db.close()

    def test_usage_last_and_total(self, client: TestClient, demo_headers: dict):
        """两回合：last=最后一条 ok 记录（第 2 回合最后轮）；total=全部 ok 记录累计。"""
        sid = make_session(DEMO_ID, "usage 口径")
        make_message(sid, 1, "user")
        # 回合 1：单轮 1200/300；回合 2：两轮（工具轮 2000/10 + 终轮 2600/500）
        self.make_call_log(sid, 1200, 300, round_no=1)
        self.make_call_log(sid, 2000, 10, round_no=2)
        self.make_call_log(sid, 2600, 500, round_no=3)
        resp = client.get(f"/api/v1/chat/sessions/{sid}/messages", headers=demo_headers)
        assert resp.status_code == 200
        usage = resp.json()["data"]["usage"]
        assert usage["last_tokens_in"] == 2600
        assert usage["last_tokens_out"] == 500
        assert usage["total_tokens"] == (1200 + 300) + (2000 + 10) + (2600 + 500)
        assert usage["estimated"] is False

    def test_usage_excludes_error_and_respects_estimated(self, client: TestClient, demo_headers: dict):
        """error 记录不入累计/不取 last；estimated 标记透传。"""
        sid = make_session(DEMO_ID, "usage 过滤")
        self.make_call_log(sid, 5000, 500, status="error", round_no=1)
        self.make_call_log(sid, 1500, 200, round_no=2, estimated=True)
        resp = client.get(f"/api/v1/chat/sessions/{sid}/messages", headers=demo_headers)
        usage = resp.json()["data"]["usage"]
        assert usage["last_tokens_in"] == 1500
        assert usage["total_tokens"] == 1700
        assert usage["estimated"] is True

    def test_usage_null_without_call_log(self, client: TestClient, demo_headers: dict):
        """无 ok 记录（mock 会话/旧数据）：usage=null，不报错。"""
        sid = make_session(DEMO_ID, "usage 空会话")
        make_message(sid, 1, "user")
        resp = client.get(f"/api/v1/chat/sessions/{sid}/messages", headers=demo_headers)
        assert resp.status_code == 200
        assert resp.json()["data"]["usage"] is None

    def test_usage_skipped_on_older_page(self, client: TestClient, demo_headers: dict):
        """上拉加载更早（before_seq）：usage 不重复计算恒为 null。"""
        sid = make_session(DEMO_ID, "usage 翻页")
        make_message(sid, 1, "user")
        self.make_call_log(sid, 900, 100)
        resp = client.get(
            f"/api/v1/chat/sessions/{sid}/messages?before_seq=2", headers=demo_headers
        )
        assert resp.status_code == 200
        assert resp.json()["data"]["usage"] is None
