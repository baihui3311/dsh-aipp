"""评估一期测试（#126 ADK 对照收口）。

覆盖：
- 轨迹三档比对纯函数（exact/in_order/any_order + ignore_args 拒绝语义）
- tool 行轨迹提取
- EvalCase 结构（conversation XOR scenario 互斥）与 load_cases 容错
- 历史会话批量生成（DB 集成：回合切分/tool 归属/幂等 case_id）
- eval_cases 目录全量可解析（CI 结构闸）+ 示例用例 mock 回放轨迹命中
  （eval case → stream_chat 回放 → 轨迹提取 → match_trajectory 断言）
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import List

import pytest
from sqlalchemy import text

from app.core.database import SessionLocal
from app.evaluation import (
    EvalCase,
    extract_round_trajectory,
    load_cases,
    match_trajectory,
)
from app.evaluation.generator import collect_cases
from app.services import chat_service, llm_gateway, tool_service
from app.services.llm_gateway import LlmUsage, StreamResult, ToolCall
from app.services.tool_service import CallPreview, ToolOutcome

from tests.test_chat import parse_sse

BACKEND_DIR = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# 1. 轨迹三档比对（纯函数）
# ---------------------------------------------------------------------------

class TestMatchTrajectory:
    def test_exact_pass_and_fail(self):
        assert match_trajectory(["a", "b"], ["a", "b"], order="exact").passed
        assert not match_trajectory(["a", "b", "c"], ["a", "b"], order="exact").passed

    def test_in_order_subsequence(self):
        # 实际含期望之外的额外调用仍通过；顺序颠倒不通过
        assert match_trajectory(["q", "a", "b"], ["a", "b"], order="in_order").passed
        assert not match_trajectory(["b", "a"], ["a", "b"], order="in_order").passed

    def test_any_order_set_containment(self):
        assert match_trajectory(["b", "c", "a"], ["a", "b"], order="any_order").passed
        result = match_trajectory(["a"], ["a", "b"], order="any_order")
        assert not result.passed
        assert "b" in result.detail

    def test_empty_expected_requires_no_calls(self):
        assert match_trajectory([], [], order="exact").passed
        assert not match_trajectory(["a"], [], order="exact").passed

    def test_unknown_order_rejected(self):
        with pytest.raises(ValueError, match="未知轨迹比对档位"):
            match_trajectory(["a"], ["a"], order="fuzzy")

    def test_ignore_args_false_rejected(self):
        with pytest.raises(ValueError, match="args 级轨迹比对暂未实现"):
            match_trajectory(["a"], ["a"], ignore_args=False)


class TestExtractTrajectory:
    def test_extracts_tool_names_in_order(self):
        rows = [
            {"tool": "query_view"},
            {"tool": "run_template"},
            {"tool": "save_report"},
        ]
        assert extract_round_trajectory(rows) == ["query_view", "run_template", "save_report"]

    def test_skips_blank_tool_names(self):
        assert extract_round_trajectory([{"tool": ""}, {}, {"tool": "query_view"}]) == ["query_view"]


# ---------------------------------------------------------------------------
# 2. EvalCase 结构（XOR 互斥）
# ---------------------------------------------------------------------------

class TestEvalCaseModel:
    def _base(self, **kw):
        payload = {
            "case_id": "c1",
            "name": "n1",
            "conversation": [{"role": "user", "content": "问"}],
            "expected_trajectory": {"tools": ["run_template"], "order": "any_order"},
        }
        payload.update(kw)
        return payload

    def test_valid_conversation_case(self):
        case = EvalCase.model_validate(self._base())
        assert case.expected_trajectory.tools == ["run_template"]

    def test_xor_both_none_rejected(self):
        payload = self._base()
        payload.pop("conversation")
        with pytest.raises(Exception, match="互斥"):
            EvalCase.model_validate(payload)

    def test_xor_both_present_rejected(self):
        with pytest.raises(Exception, match="互斥"):
            EvalCase.model_validate(self._base(scenario="场景描述"))

    def test_conversation_must_be_user_only(self):
        with pytest.raises(Exception, match="user"):
            EvalCase.model_validate(
                self._base(conversation=[{"role": "assistant", "content": "答"}])
            )

    def test_unknown_order_rejected(self):
        with pytest.raises(Exception, match="order"):
            EvalCase.model_validate(
                self._base(expected_trajectory={"tools": ["a"], "order": "fuzzy"})
            )

    def test_load_cases_bad_json_locates_file(self, tmp_path: Path):
        (tmp_path / "bad.json").write_text("{not json", encoding="utf-8")
        with pytest.raises(ValueError, match="bad.json"):
            load_cases(tmp_path)

    def test_load_cases_empty_dir(self, tmp_path: Path):
        assert load_cases(tmp_path) == []


# ---------------------------------------------------------------------------
# 3. 历史会话批量生成（DB 集成）
# ---------------------------------------------------------------------------

class TestCollectCases:
    def test_collect_from_history(self):
        db = SessionLocal()
        try:
            session_id = int(db.execute(text(
                "INSERT INTO dbo.chat_session (tenant_id, user_id, agent_code, title, "
                "status, source) OUTPUT INSERTED.id "
                "VALUES (1, 2, N'general-agent', N'评估生成测试', N'active', N'user')"
            )).scalar())
            seq = 1
            history = [
                ("user", "text", {"text": "查一下采购订单"}),
                ("tool", "tool_call", {"tool": "query_view"}),
                ("tool", "tool_call", {"tool": "run_template"}),
                ("assistant", "text", {"text": "查询结果如下"}),
                ("user", "text", {"text": "纯聊天，无工具"}),
                ("assistant", "text", {"text": "好的"}),
            ]
            for role, msg_type, content in history:
                db.execute(text(
                    "INSERT INTO dbo.chat_message (session_id, seq, role, msg_type, content_json) "
                    "VALUES (:sid, :seq, :role, :mtype, :cj)"
                ), {"sid": session_id, "seq": seq, "role": role, "mtype": msg_type,
                    "cj": json.dumps(content, ensure_ascii=False)})
                seq += 1
            db.commit()
        finally:
            db.close()

        db = SessionLocal()
        try:
            cases = collect_cases(db, session_id=session_id)
        finally:
            db.close()

        assert len(cases) == 1  # 纯聊天轮无工具不生成
        case = cases[0]
        assert case.case_id == f"session{session_id}-r1"
        assert case.conversation[0].content == "查一下采购订单"
        assert case.expected_trajectory.tools == ["query_view", "run_template"]
        assert case.source["assistant_message_id"] is not None


# ---------------------------------------------------------------------------
# 4. eval_cases 目录结构闸 + 示例用例 mock 回放
# ---------------------------------------------------------------------------

class TestCasesDirectory:
    def test_all_cases_parseable(self):
        cases = load_cases(BACKEND_DIR / "eval_cases")
        assert len(cases) >= 1

    def _scripted_gateway(self, monkeypatch):
        """脚本网关：首轮工具调用轮，次轮文本收尾。"""
        calls: List[dict] = []

        async def gateway(*, model, messages, on_delta, **kwargs):
            calls.append({"messages": messages})
            if len(calls) == 1:
                return StreamResult(
                    text="", usage=LlmUsage(prompt_tokens=10, completion_tokens=0),
                    latency_ms=1,
                    tool_calls=[ToolCall(id="call_eval_1", name="run_template",
                                         arguments_raw="{}")],
                )
            for piece in ("查询完成"):
                await on_delta(piece)
            return StreamResult(
                text="查询完成", usage=LlmUsage(prompt_tokens=10, completion_tokens=5),
                latency_ms=1,
            )

        monkeypatch.setattr(llm_gateway, "stream_chat_completion", gateway)
        return calls

    def test_example_case_replay_trajectory_hits(self, monkeypatch):
        self._scripted_gateway(monkeypatch)
        monkeypatch.setattr(
            tool_service, "describe_call",
            lambda db, tc, *a: CallPreview(
                name=tc.name, args={}, display="模板查询", args_public={},
            ),
        )

        async def fake_execute(db, user, session_id, preview, **kwargs):
            return ToolOutcome(
                tool=preview.name, status="ok", content_for_llm='{"rows": 1}',
                display=preview.display, row_count=1, latency_ms=5,
            )

        monkeypatch.setattr(tool_service, "execute", fake_execute)

        cases = [c for c in load_cases(BACKEND_DIR / "eval_cases")
                 if c.case_id == "example-template-query"]
        assert len(cases) == 1
        case = cases[0]

        prepared = chat_service.PreparedChat(
            user_id=2, tenant_id=1, session_id=999901, agent_code="general-agent",
            is_new_session=False, input_text=case.conversation[0].content,
            messages=[
                {"role": "system", "content": "s"},
                {"role": "user", "content": case.conversation[0].content},
            ],
            context_truncated=False, prompt_est_tokens=10,
            tools=[{"type": "function", "function": {"name": "run_template",
                                                     "parameters": {}}}],
            user=SimpleNamespace(id=2, tenant_id=1, permissions={"datasource:read"}),
        )

        tool_rows: List[dict] = []

        async def drive():
            async for frame in chat_service.stream_chat(prepared):
                for ev in parse_sse(frame.splitlines()):
                    if ev["event"] == "tool_end":
                        tool_rows.append({"tool": ev["data"]["tool"]})

        try:
            asyncio.run(drive())
        finally:
            chat_service.inflight_registry.release(prepared.session_id)

        actual = extract_round_trajectory(tool_rows)
        result = match_trajectory(
            actual, case.expected_trajectory.tools,
            order=case.expected_trajectory.order,
            ignore_args=case.expected_trajectory.ignore_args,
        )
        assert result.passed, result.detail
