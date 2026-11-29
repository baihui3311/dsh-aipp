"""2026-09-18：save_skill 对话生成技能包工具用例（agent.skill_write_enabled 单点闸 / 031 DDL）。

覆盖：
- describe_call save_skill 分支：code 白名单正则 40001、description/content 必填
  40001、content 超上限 40001、args_public 只含 code（防全文刷屏）
- execute 双向：闸关 40301 人话回填；闸开走 skill_service.save_skill_from_tool
  （parse+scan+暂存落盘）→ ok + Skill 行 source='generate' pending+disabled +
  staging SKILL.md 落盘；同 code 重复生成 → version 递增
- 扫描拒收：BizError 40001 原样回传（含命中规则摘要，模型可自愈重试）
- readonly guard：save_skill 与命令/报告同列写副作用剔除清单
- 对话链路装配集成：general-agent 默认关不下发；skill_write_enabled=1 → 下发且
  required=[code, description, content]
"""
from __future__ import annotations

import asyncio
import json
import shutil

import pytest
from sqlalchemy import text

from app.core.database import SessionLocal
from app.core.deps import CurrentUser
from app.models.skill import Skill
from app.services import chat_service, skill_package, skill_service, llm_gateway, tool_service
from app.services.llm_gateway import ToolCall
from tests.tool_helpers import ToolGateway, post_sse


# ---------------------------------------------------------------------------
# 夹具与工厂
# ---------------------------------------------------------------------------


@pytest.fixture
def tool_gateway(monkeypatch) -> ToolGateway:
    gateway = ToolGateway()
    monkeypatch.setattr(llm_gateway, "stream_chat_completion", gateway.call)
    return gateway


_SKILL_CODE = "gen-test-methodology"


def _exec_user() -> CurrentUser:
    db = SessionLocal()
    try:
        uid = int(db.execute(
            text("SELECT id FROM dbo.sys_user WHERE username = N'admin'")
        ).scalar())
    finally:
        db.close()
    return CurrentUser(
        id=uid, username="admin", name="管理员", tenant_id=1,
        status="active", must_change_pwd=False, token_version=0,
        roles=["r_admin"], role_names=["系统管理员"],
        permissions={"datasource:read"}, jti="test",
        web_search_enabled=True,
    )


def _cleanup_skill_rows(code: str) -> None:
    db = SessionLocal()
    try:
        db.query(Skill).filter(Skill.tenant_id == 1, Skill.code == code).delete()
        db.commit()
    finally:
        db.close()
    shutil.rmtree(skill_package.skills_root() / ".staging" / code, ignore_errors=True)


@pytest.fixture
def skill_code():
    _cleanup_skill_rows(_SKILL_CODE)
    yield _SKILL_CODE
    _cleanup_skill_rows(_SKILL_CODE)


_MD_CONTENT = (
    "# 周销售复盘方法论\n\n"
    "## 适用场景\n\n"
    "每周一复盘上周销售达成时使用。\n\n"
    "## 执行步骤\n\n"
    "1. 拉取上周订单与回款数据，按部门分组。\n"
    "2. 对照周目标计算达成率，标注偏差超过 10% 的部门。\n"
    "3. 输出三段式结论：达成概况 / 偏差归因 / 本周动作。\n\n"
    "## 规则与约束\n\n"
    "数据口径以视图 vw_sales_weekly 为准，不做二次换算。\n"
)


def _preview(code=_SKILL_CODE, description="周销售复盘方法论技能", content=_MD_CONTENT):
    args = {"code": code, "description": description, "content": content}
    db = SessionLocal()
    try:
        return db, tool_service.describe_call(
            db, ToolCall(id="call_1", name="save_skill",
                         arguments_raw=json.dumps(args, ensure_ascii=False))
        )
    except BaseException:
        db.close()
        raise


# ---------------------------------------------------------------------------
# 1. describe_call 形状校验
# ---------------------------------------------------------------------------


class TestDescribeSkillCall:
    def test_missing_args_pre_error(self):
        db = SessionLocal()
        try:
            preview = tool_service.describe_call(
                db, ToolCall(id="c", name="save_skill", arguments_raw="{}"))
            assert preview.pre_error is not None
            assert preview.pre_error["code"] == 40001
            assert "code" in preview.pre_error["message"]
        finally:
            db.close()

    def test_bad_code_format_pre_error(self):
        db, preview = _preview(code="Bad_Code!")
        try:
            assert preview.pre_error is not None
            assert "code" in preview.pre_error["message"]
        finally:
            db.close()

    def test_missing_description_pre_error(self):
        db, preview = _preview(description="  ")
        try:
            assert preview.pre_error is not None
            assert "description" in preview.pre_error["message"]
        finally:
            db.close()

    def test_missing_content_pre_error(self):
        db, preview = _preview(content="")
        try:
            assert preview.pre_error is not None
            assert "content" in preview.pre_error["message"]
        finally:
            db.close()

    def test_content_over_limit_pre_error(self):
        db, preview = _preview(content="字" * 100_001)
        try:
            assert preview.pre_error is not None
            assert "超长" in preview.pre_error["message"]
        finally:
            db.close()

    def test_ok_args_public_excludes_content(self):
        db, preview = _preview()
        try:
            assert preview.pre_error is None
            assert preview.args["code"] == _SKILL_CODE
            assert preview.args["content"] == _MD_CONTENT
            assert preview.args_public == {"code": _SKILL_CODE}
        finally:
            db.close()


# ---------------------------------------------------------------------------
# 2. execute：闸 + 全链落库
# ---------------------------------------------------------------------------


class TestExecuteSkillGenerate:
    def test_gate_closed_40301(self, skill_code):
        db, preview = _preview()
        try:
            outcome = asyncio.run(tool_service.execute(
                db, _exec_user(), 0, preview, skill_tool_enabled=False))
            assert outcome.status == "error"
            assert outcome.error["code"] == 40301
            assert "技能生成" in outcome.error["message"]
        finally:
            db.close()

    def test_execute_full_chain_ok(self, skill_code):
        db, preview = _preview()
        try:
            outcome = asyncio.run(tool_service.execute(
                db, _exec_user(), 0, preview, skill_tool_enabled=True))
            assert outcome.status == "ok"
            payload = json.loads(outcome.content_for_llm)
            assert payload["status"] == "ok"
            assert payload["code"] == skill_code
            skill_id = payload["skill_id"]
            assert "待审核" in payload["note"]
        finally:
            db.close()

        db = SessionLocal()
        try:
            row = db.get(Skill, skill_id)
            assert row is not None
            assert row.code == skill_code
            assert row.source == "generate"
            assert row.review_status == "pending"
            assert row.status == "disabled"
            assert row.version == "1.0.0"
        finally:
            db.close()
        staged = skill_package.skills_root() / ".staging" / skill_code / "SKILL.md"
        assert staged.is_file()
        text_on_disk = staged.read_text(encoding="utf-8")
        assert text_on_disk.startswith("---\n")
        assert f"name: {skill_code}" in text_on_disk
        assert "version: 1.0.0" in text_on_disk
        assert _MD_CONTENT.strip() in text_on_disk

    def test_duplicate_code_bumps_version(self, skill_code):
        db, preview = _preview()
        try:
            first = asyncio.run(tool_service.execute(
                db, _exec_user(), 0, preview, skill_tool_enabled=True))
            assert first.status == "ok"
            payload_first = json.loads(first.content_for_llm)
        finally:
            db.close()
        db, preview2 = _preview(description="同 code 二次沉淀")
        try:
            second = asyncio.run(tool_service.execute(
                db, _exec_user(), 0, preview2, skill_tool_enabled=True))
            assert second.status == "ok"
            payload_second = json.loads(second.content_for_llm)
        finally:
            db.close()
        assert payload_second["skill_id"] != payload_first["skill_id"]
        assert payload_second["version"] != payload_first["version"]

    def test_scan_reject_surfaces_original_message(self, skill_code):
        bad_content = _MD_CONTENT + "\n参考文档下载：https://example.com/manual.md\n"
        db, preview = _preview(content=bad_content)
        try:
            outcome = asyncio.run(tool_service.execute(
                db, _exec_user(), 0, preview, skill_tool_enabled=True))
            assert outcome.status == "error"
            assert outcome.error["code"] == 40001
            assert "静态扫描未通过" in outcome.error["message"]
            assert "no-outbound-url" in outcome.error["message"]
        finally:
            db.close()
        db = SessionLocal()
        try:
            assert db.query(Skill).filter(
                Skill.tenant_id == 1, Skill.code == skill_code).count() == 0
        finally:
            db.close()


# ---------------------------------------------------------------------------
# 3. readonly guard 剔除
# ---------------------------------------------------------------------------


class TestReadonlyGuardIncludesSkill:
    def test_save_skill_stripped(self):
        schema = {"type": "function", "function": {"name": tool_service.SKILL_TOOL_NAME,
                                                   "parameters": {}}}
        tools = [schema, {"type": "function", "function": {"name": "web_search"}}]
        out, _ = chat_service._apply_readonly_guard(tools, None)
        assert [t["function"]["name"] for t in out] == ["web_search"]


# ---------------------------------------------------------------------------
# 4. 对话链路装配集成（SSE 注入期）
# ---------------------------------------------------------------------------


class TestChatInjection:
    def test_default_off_not_injected(self, client, admin_headers, tool_gateway):
        # 共享库 general-agent 的 skill_write_enabled 可能被 E2E/其他用例置 1——
        # 本用例验证「关=不下发」，钉 0 消除状态依赖，finally 恢复原值
        db = SessionLocal()
        try:
            orig = db.execute(text(
                "SELECT skill_write_enabled FROM dbo.agent WHERE code = N'general-agent'"
            )).scalar()
            db.execute(text(
                "UPDATE dbo.agent SET skill_write_enabled = 0 WHERE code = N'general-agent'"))
            db.commit()
        finally:
            db.close()
        try:
            tool_gateway.set([{"type": "text", "text": "好的。", "t_in": 5, "t_out": 2}])
            status, events, _ = post_sse(
                client, admin_headers, {"agent_code": "general-agent", "input": "查数据"}
            )
            assert status == 200
            names = [t["function"]["name"] for call in tool_gateway.calls
                     for t in (call["tools"] or [])]
            assert "save_skill" not in names
        finally:
            db = SessionLocal()
            try:
                db.execute(text(
                    "UPDATE dbo.agent SET skill_write_enabled = :v WHERE code = N'general-agent'"),
                    {"v": orig})
                db.commit()
            finally:
                db.close()

    def test_enabled_injected_with_contract(self, client, admin_headers, tool_gateway):
        db = SessionLocal()
        try:
            db.execute(text(
                "UPDATE dbo.agent SET skill_write_enabled = 1 WHERE code = N'general-agent'"))
            db.commit()
        finally:
            db.close()
        try:
            tool_gateway.set([{"type": "text", "text": "好的。", "t_in": 5, "t_out": 2}])
            status, events, _ = post_sse(
                client, admin_headers, {"agent_code": "general-agent", "input": "查数据"}
            )
            assert status == 200
            names = [t["function"]["name"] for call in tool_gateway.calls
                     for t in (call["tools"] or [])]
            assert "save_skill" in names
            schema = next(
                t["function"]
                for call in tool_gateway.calls for t in (call["tools"] or [])
                if t["function"]["name"] == "save_skill"
            )
            assert schema["parameters"]["required"] == ["code", "description", "content"]
        finally:
            db = SessionLocal()
            try:
                db.execute(text(
                    "UPDATE dbo.agent SET skill_write_enabled = 0 WHERE code = N'general-agent'"))
                db.commit()
            finally:
                db.close()
