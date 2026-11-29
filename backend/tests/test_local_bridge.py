"""2.1.55/2.1.56（2026-10-20）：桌面客户端本地文件代理桥用例（方案A阶段1）。

覆盖：
- 连接注册/多端共存/摘除（local_bridge 基础态；2.1.56 起一用户多端互不踢）
- dispatch：离线 None / 在线回传 / 超时 None / 最近端优先与死端摘除
- resolve_via_bridge：离线回退信号 / batch 翻页缓存零重派发 / 超时回填
- tool_service 集成：bridge 在线 read_local_file 吃客户端结果；
  离线回退服务器读 + 「路径不存在」补桌面客户端引导 note
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.services import local_bridge, tool_service
from app.services.llm_gateway import ToolCall
from tests.test_local_file_tool import _exec_user


class _FakeWS:
    """假客户端连接：可编程应答（经 settle 回填）与静默（超时用）。"""

    def __init__(self, replies=None, silent: bool = False):
        self.sent: list[str] = []
        self.closed: int | None = None
        self.replies = replies
        self.silent = silent

    async def send_text(self, raw: str) -> None:
        self.sent.append(raw)
        if self.silent or not self.replies:
            return
        msg = json.loads(raw)
        local_bridge.settle(msg["id"], self.replies(msg))

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed = code


@pytest.fixture()
def _clean_bridge():
    yield
    local_bridge._connections.clear()
    local_bridge._BATCH_BRIDGE_CACHE.clear()
    local_bridge._pending.clear()


# ---------------------------------------------------------------------------
# 连接管理
# ---------------------------------------------------------------------------

class TestConnectionRegistry:
    def test_register_unregister(self, _clean_bridge):
        ws = _FakeWS()
        asyncio.run(local_bridge.register(9001, ws))
        assert local_bridge.is_connected(9001)
        local_bridge.unregister(9001, ws)
        assert not local_bridge.is_connected(9001)

    def test_multi_connection_coexists(self, _clean_bridge):
        # 2.1.56：一用户多端共存（不同电脑各挂各的客户端），不再互踢
        first, second = _FakeWS(), _FakeWS()
        asyncio.run(local_bridge.register(9002, first))
        asyncio.run(local_bridge.register(9002, second))
        assert first.closed is None and second.closed is None
        assert local_bridge.is_connected(9002)
        assert local_bridge.status()["connections"] == 2

    def test_stale_disconnect_keeps_new(self, _clean_bridge):
        old, new = _FakeWS(), _FakeWS()
        asyncio.run(local_bridge.register(9003, old))
        asyncio.run(local_bridge.register(9003, new))
        local_bridge.unregister(9003, old)  # 一端断开不得影响另一端
        assert local_bridge.is_connected(9003)
        local_bridge.unregister(9003, old)  # 幂等摘除
        assert local_bridge.is_connected(9003)

    def test_register_dedupes_same_ws(self, _clean_bridge):
        ws = _FakeWS()
        asyncio.run(local_bridge.register(9004, ws))
        asyncio.run(local_bridge.register(9004, ws))
        assert local_bridge.status()["connections"] == 1

    def test_short_lived_disconnect_warns(self, _clean_bridge, caplog):
        """2.1.64 现场定位位：注册后 <2s 即断开 ⇒ WARN（客户端拆桥循环的识别信号）。"""
        import logging
        import time

        ws = _FakeWS()
        ws.client = ("192.168.0.67", 51111)
        with caplog.at_level(logging.INFO, logger="app.services.local_bridge"):
            asyncio.run(local_bridge.register(9005, ws))
            assert time.monotonic() - ws._m10_registered_at < 2
            local_bridge.unregister(9005, ws)
        warns = [r for r in caplog.records
                 if r.levelno >= logging.WARNING and "短命连接" in r.getMessage()]
        assert len(warns) == 1, [r.getMessage() for r in caplog.records]
        assert "9005" in warns[0].getMessage() and "192.168.0.67" in warns[0].getMessage()

    def test_normal_lived_disconnect_no_warn(self, _clean_bridge, caplog):
        import logging
        import time

        ws = _FakeWS()
        asyncio.run(local_bridge.register(9006, ws))
        ws._m10_registered_at = time.monotonic() - 30  # 存活 30s 属正常
        with caplog.at_level(logging.INFO, logger="app.services.local_bridge"):
            local_bridge.unregister(9006, ws)
        assert not [r for r in caplog.records
                    if r.levelno >= logging.WARNING and "短命连接" in r.getMessage()]


# ---------------------------------------------------------------------------
# dispatch / resolve_via_bridge
# ---------------------------------------------------------------------------

def _read_reply(msg: dict) -> dict:
    return {"status": "ok", "path": msg["args"]["path"], "kind": "file",
            "parse": "text", "content": "客户机内容"}


class TestDispatch:
    def test_offline_returns_none(self, _clean_bridge):
        assert asyncio.run(local_bridge.dispatch(9101, "read_local_file", {"path": "D:\\a.txt"})) is None

    def test_online_roundtrip(self, _clean_bridge):
        ws = _FakeWS(replies=_read_reply)
        asyncio.run(local_bridge.register(9102, ws))
        result = asyncio.run(local_bridge.dispatch(9102, "read_local_file", {"path": "D:\\a.txt", "mode": "read"}))
        assert result == {"status": "ok", "path": "D:\\a.txt", "kind": "file",
                          "parse": "text", "content": "客户机内容"}
        sent = json.loads(ws.sent[0])
        assert sent["type"] == "tool_call"
        assert sent["tool"] == "read_local_file"
        assert sent["args"]["path"] == "D:\\a.txt"

    def test_timeout_returns_none(self, _clean_bridge, monkeypatch):
        monkeypatch.setattr(local_bridge, "DISPATCH_TIMEOUT_SECONDS", 0.05)
        ws = _FakeWS(silent=True)
        asyncio.run(local_bridge.register(9103, ws))
        assert asyncio.run(local_bridge.dispatch(9103, "read_local_file", {"path": "D:\\a.txt"})) is None

    def test_dispatch_prefers_latest_and_skips_dead(self, _clean_bridge):
        # 派发走最近注册端；最近端发送失败摘除后回落上一端
        dead, alive = _FakeWS(), _FakeWS(replies=_read_reply)

        async def _boom(raw: str) -> None:
            raise RuntimeError("connection closed")

        dead.send_text = _boom
        asyncio.run(local_bridge.register(9107, alive))
        asyncio.run(local_bridge.register(9107, dead))  # 最近端已死
        result = asyncio.run(local_bridge.dispatch(9107, "read_local_file", {"path": "D:\\a.txt"}))
        assert result is not None and result["content"] == "客户机内容"
        assert local_bridge.status()["connections"] == 1  # 死端已被摘除，回落上一端


class TestResolveViaBridge:
    def test_offline_signal(self, _clean_bridge):
        result, source = asyncio.run(local_bridge.resolve_via_bridge(
            9104, 0, {"path": "D:\\a.txt", "mode": "read"}))
        assert result is None and source == "offline"

    def test_batch_cache_no_redispatch(self, _clean_bridge):
        ws = _FakeWS(replies=lambda m: {
            "status": "ok", "path": m["args"]["path"], "mode": "batch",
            "root": "D:\\目录", "files": [{"path": "a.txt", "name": "a.txt",
                                           "parse": "text", "content": "甲"}],
            "total_chars": 1, "files_fingerprint": "fp1",
        })
        asyncio.run(local_bridge.register(9105, ws))
        args = {"path": "D:\\目录", "mode": "batch"}
        r1, s1 = asyncio.run(local_bridge.resolve_via_bridge(9105, 777, args))
        r2, s2 = asyncio.run(local_bridge.resolve_via_bridge(9105, 777, args))
        assert s1 == s2 == "bridge"
        assert r1["files_fingerprint"] == r2["files_fingerprint"]
        assert len(ws.sent) == 1  # 翻页吃缓存，零重派发
        # 其他会话不共享缓存（逐会话隔离）
        asyncio.run(local_bridge.resolve_via_bridge(9105, 778, args))
        assert len(ws.sent) == 2

    def test_timeout_error_payload(self, _clean_bridge, monkeypatch):
        monkeypatch.setattr(local_bridge, "DISPATCH_TIMEOUT_SECONDS", 0.05)
        ws = _FakeWS(silent=True)
        asyncio.run(local_bridge.register(9106, ws))
        result, source = asyncio.run(local_bridge.resolve_via_bridge(
            9106, 0, {"path": "D:\\a.txt", "mode": "read"}))
        assert source == "bridge_timeout"
        assert result["status"] == "error" and "超时" in result["message"]


# ---------------------------------------------------------------------------
# tool_service 集成
# ---------------------------------------------------------------------------

def _run_read(path: str, session_id: int = 0):
    db: Session = SessionLocal()
    try:
        raw = json.dumps({"path": path, "mode": "read"})
        preview = tool_service.describe_call(
            db, ToolCall(id="c-bridge", name="read_local_file", arguments_raw=raw))
        outcome = asyncio.run(tool_service.execute(db, _exec_user(), session_id, preview))
    finally:
        db.close()
    return outcome


class TestExecuteWithBridge:
    def test_bridge_result_backfills_outcome(self, _clean_bridge):
        ws = _FakeWS(replies=_read_reply)
        user = _exec_user()
        asyncio.run(local_bridge.register(user.id, ws))
        try:
            outcome = _run_read("D:\\客户机\\报告.txt")
        finally:
            local_bridge.unregister(user.id, ws)
        assert outcome.status == "ok"
        assert "客户机内容" in outcome.content_for_llm
        sent = json.loads(ws.sent[0])
        assert sent["args"]["path"] == "D:\\客户机\\报告.txt"

    def test_offline_fallback_appends_client_hint(self, _clean_bridge, tmp_path: Path):
        # 无 bridge → 回退服务器本机读（必然不存在）→ note 引导打开桌面客户端
        outcome = _run_read(str(tmp_path / "绝不存在" / "x.txt"))
        assert outcome.status == "error"
        assert "桌面客户端" in outcome.content_for_llm


# ---------------------------------------------------------------------------
# 阶段2（2.1.58）：write_local_file 经 bridge 派发 + 确认弹窗结果透传
# ---------------------------------------------------------------------------

def _bridge_write_reply(msg: dict) -> dict:
    """假客户端：真落盘到回传根目录，返回与 bridge.cjs writeTool 同形状结果。"""
    files = msg["args"]["files"]
    root = Path(msg["args"]["path"])
    for f in files:
        target = root / f["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f.get("content") or "", encoding="utf-8")
    return {"status": "ok", "mode": "write", "root": str(root),
            "files": [{"path": f["path"], "status": "written",
                       "chars": len(f.get("content") or "")} for f in files],
            "written": len(files), "exists_skipped": 0,
            "total_chars": sum(len(f.get("content") or "") for f in files)}


class TestWriteViaBridge:
    def test_offline_signal(self, _clean_bridge):
        result, source = asyncio.run(local_bridge.write_via_bridge(
            9201, {"path": "D:\\w", "files": [{"path": "a.md", "content": "x"}]}))
        assert result is None and source == "offline"

    def test_online_roundtrip(self, _clean_bridge):
        ws = _FakeWS(replies=_bridge_write_reply)
        asyncio.run(local_bridge.register(9202, ws))
        result, source = asyncio.run(local_bridge.write_via_bridge(
            9202, {"path": "D:\\w", "files": [{"path": "a.md", "content": "x"}]}))
        assert source == "bridge" and result["written"] == 1
        sent = json.loads(ws.sent[0])
        assert sent["tool"] == "write_local_file"
        assert sent["args"]["files"][0]["path"] == "a.md"

    def test_timeout_structured_not_none(self, _clean_bridge, monkeypatch):
        # 超时返回结构化错误（带 denied=False），绝不回退成 offline
        monkeypatch.setattr(local_bridge, "DISPATCH_TIMEOUT_SECONDS", 0.05)
        ws = _FakeWS(silent=True)
        asyncio.run(local_bridge.register(9203, ws))
        result, source = asyncio.run(local_bridge.write_via_bridge(
            9203, {"path": "D:\\w", "files": [{"path": "a.md", "content": "x"}]}))
        assert source == "bridge_timeout"
        assert result["status"] == "error" and result["denied"] is False
        assert "超时" in result["message"]


def _run_write(path: str, files, overwrite=None):
    db: Session = SessionLocal()
    try:
        args = {"path": path, "files": files}
        if overwrite is not None:
            args["overwrite"] = overwrite
        raw = json.dumps(args, ensure_ascii=False)
        preview = tool_service.describe_call(
            db, ToolCall(id="c-wbridge", name="write_local_file", arguments_raw=raw))
        outcome = asyncio.run(tool_service.execute(
            db, _exec_user(), 0, preview, permission_mode="full"))
    finally:
        db.close()
    return outcome


class TestExecuteWriteWithBridge:
    def test_bridge_write_lands_on_client_machine(self, _clean_bridge, tmp_path: Path):
        ws = _FakeWS(replies=_bridge_write_reply)
        user = _exec_user()
        asyncio.run(local_bridge.register(user.id, ws))
        try:
            root = tmp_path / "客户机" / "wiki"
            outcome = _run_write(str(root), [{"path": "索引.md", "content": "# 索引"}])
        finally:
            local_bridge.unregister(user.id, ws)
        assert outcome.status == "ok", outcome.error
        payload = json.loads(outcome.content_for_llm)
        assert payload["written"] == 1
        assert (root / "索引.md").read_text(encoding="utf-8") == "# 索引"
        sent = json.loads(ws.sent[0])
        assert sent["tool"] == "write_local_file"
        assert sent["args"]["path"] == str(root)

    def test_denial_passthrough(self, _clean_bridge):
        ws = _FakeWS(replies=lambda m: {
            "status": "error", "denied": True, "path": m["args"]["path"],
            "message": "用户在客户端确认弹窗中拒绝了本次写入，未写入任何文件；"
                       "请勿重试同一路径，先与用户确认写入意图或调整方案"})
        user = _exec_user()
        asyncio.run(local_bridge.register(user.id, ws))
        try:
            outcome = _run_write("D:\\客户机\\w", [{"path": "a.md", "content": "x"}])
        finally:
            local_bridge.unregister(user.id, ws)
        assert outcome.status == "error"
        assert "拒绝" in outcome.content_for_llm

    def test_timeout_no_server_fallback(self, _clean_bridge, monkeypatch, tmp_path: Path):
        # 已派发但超时：结构化超时错误，不回退服务器写（防双写）
        monkeypatch.setattr(local_bridge, "DISPATCH_TIMEOUT_SECONDS", 0.05)
        ws = _FakeWS(silent=True)
        user = _exec_user()
        asyncio.run(local_bridge.register(user.id, ws))
        try:
            outcome = _run_write(str(tmp_path / "w"), [{"path": "a.md", "content": "x"}])
        finally:
            local_bridge.unregister(user.id, ws)
        assert outcome.status == "error"
        assert "超时" in outcome.content_for_llm
        assert not (tmp_path / "w").exists()  # 服务器没写

    def test_offline_fallback_writes_server_disk(self, _clean_bridge, tmp_path: Path):
        # 无 bridge → 回退服务器本机写（存量口径零漂移）
        root = tmp_path / "服务器" / "wiki"
        outcome = _run_write(str(root), [{"path": "索引.md", "content": "# 索引"}])
        assert outcome.status == "ok"
        assert (root / "索引.md").read_text(encoding="utf-8") == "# 索引"
