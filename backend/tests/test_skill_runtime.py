"""迭代 10 / T06：技能 @唤起与运行时注入用例（D10-21 全量，契约 §7.12）；
渐进披露改造（ADK 对照收口 #128）：SKILL_CONTEXT 段=清单（code/名称/一句话描述），
正文不注入 system prompt，改由 read_skill 工具按需拉取（TestReadSkillTool 直测）。

验收口径 ↔ 用例映射：
- @唤起 golden（注入后 system_prompt 含技能清单段、正文不注入、read_skill 下发）
    TestAtInvoke.test_golden_skill_context（装配产物同步落
    logs/t06_golden_skill_context.log 作 golden 证据）
- 未授权 40301
    TestAtInvoke.test_unauthorized_40301（noperm 持 agent:chat 但无技能使用点；
    闸前置不留孤儿会话）
- 未启用静默忽略
    TestAtInvoke.test_disabled_and_unknown_silently_ignored（停用/不存在 code
    均视同未 @：200 照常对话、无 SKILL_CONTEXT、无 40301——防试探存在性）
- 预绑定生效
    TestPrebind.test_prebound_skill_injected（无 @ 纯预绑定即注入清单）
- 多技能清单行
    TestPrebind.test_multi_skill_sections（@ + 预绑定两技能按 code 排序拼接，
    单 BEGIN/END 对，正文均不注入）
- 技能文件缺失降级不 crash
    TestDegrade.test_missing_file_degrades（200 done、无段、skill_hits 仍留痕
    观测降级轮，A3②）
- meta_json skill_hits 落库
    TestMeta.test_skill_hits_persisted / test_no_skill_no_hits（有激活才落，
    空轮零开销，D10-21⑤）
- read_skill 按需读取（#128）
    TestReadSkillTool：describe 形状校验 40001 / 清单闸 40301 / happy path
    回填指令全文 / 文件缺失结构化回填（execute 直测，test_web_search 同口径）
- read_skill 分页续读（codex 对照 C-1：超限分页替代一刀切拒回）
    TestReadSkillPaging：describe cursor 校验 / 首页-中间页-尾页窗口与游标链 /
    20000 整除边界 / 越界 40001 / 短文契约兼容（next_cursor=None 零漂移）

前置与清理（conftest 本期零改动铁律，自造数自清，test_skill.py 同传统）：
- 测试技能 code 统一 test-rt-* 前缀：模块末删 skill 行 + rmtree skills/test-rt-*
  （种子示例技能 iter10-demo-skill 零触碰）；
- 测试使用点 skill:test-rt-*:use 及 r_user 授予随模块末一并清除（只进数据不进码）；
- agent_skill_binding 水位线清理（仅删本模块新增行，存量行零触碰）；
- audit_log 水位线清理。
"""
from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import List, Optional

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.deps import CurrentUser
from app.core.errors import BizCode
from app.services import llm_gateway, skill_package, skill_runtime, tool_service
from app.services.llm_gateway import LlmUsage, StreamResult, ToolCall

CHAT_URL = "/api/v1/chat/completions"
REPO_ROOT = Path(__file__).resolve().parents[2]
GOLDEN_LOG = REPO_ROOT / "logs" / "t06_golden_skill_context.log"

DEMO_SKILL = "iter10-demo-skill"          # 种子示例技能「演示报工助手」（approved+enabled+demo 持点）
DEMO_SKILL_NAME = "演示报工助手"
DEMO_SKILL_BODY_MARK = "你是 M10 Agent 平台的演示报工助手"  # 指令原文命中标记

SKILL_OFF = "test-rt-off"      # 停用技能（静默忽略；不授权——顺带验证校验顺序）
SKILL_MISS = "test-rt-miss"    # 启用+审核但无落盘文件（降级；demo 持点）
SKILL_B = "test-rt-b"          # 多技能第二技能（预绑定；demo 持点）
SKILL_B_NAME = "测试技能乙"
SKILL_B_BODY_MARK = "测试技能乙专属指令原文：回答前必先声明本节技能已激活"
TEST_CODES = (SKILL_OFF, SKILL_MISS, SKILL_B)

_SKILL_MD = (
    "---\n"
    "name: {code}\n"
    "description: {code} 测试描述\n"
    "version: 1.0.0\n"
    "triggers:\n"
    "  - 测试触发\n"
    "---\n\n"
    "# {name}\n\n"
    "{body}\n"
)


# ---------------------------------------------------------------------------
# mock 网关 / SSE 辅助（test_chat.py 同款轻量版）
# ---------------------------------------------------------------------------

class FakeGateway:
    """捕获上送 messages/tools 并逐字 delta 返回固定文本。"""

    def __init__(self) -> None:
        self.last_messages: list = []
        self.last_tools: Optional[list] = None

    async def call(self, *, model, messages, on_delta, tools=None, **kwargs) -> StreamResult:
        self.last_messages = messages
        self.last_tools = tools
        for piece in "好的":
            await on_delta(piece)
        return StreamResult(
            text="好的",
            usage=LlmUsage(prompt_tokens=10, completion_tokens=5),
            latency_ms=7,
        )


@pytest.fixture
def mock_gateway(monkeypatch) -> FakeGateway:
    fake = FakeGateway()
    monkeypatch.setattr(llm_gateway, "stream_chat_completion", fake.call)
    return fake


def parse_sse(raw: str) -> List[dict]:
    events: List[dict] = []
    current_event: Optional[str] = None
    for line in raw.splitlines():
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            current_event = line[len("event:"):].strip()
        elif line.startswith("data:") and current_event:
            events.append({"event": current_event, "data": json.loads(line[len("data:"):].strip())})
            current_event = None
    return events


def post_sse(client: TestClient, headers: dict, payload: dict) -> tuple:
    with client.stream("POST", CHAT_URL, json=payload, headers=headers) as resp:
        raw = "".join(resp.iter_text())
    return resp.status_code, parse_sse(raw), raw


def scalar(sql: str, **params):
    db = SessionLocal()
    try:
        return db.execute(text(sql), params).scalar()
    finally:
        db.close()


def _system_contents(gateway: FakeGateway) -> List[str]:
    return [m.get("content") or "" for m in gateway.last_messages if m["role"] == "system"]


# ---------------------------------------------------------------------------
# 测试数据构造（SQL 直插，自造自清；授权只进数据不进代码，规则 66）
# ---------------------------------------------------------------------------

def _create_skill(
    code: str, name: str, *, status: str, with_file: bool, body: str = ""
) -> int:
    """建行（enabled/disabled × approved）+ 可选落盘 SKILL.md，返回 skill id。"""
    db = SessionLocal()
    try:
        db.execute(
            text(
                "INSERT INTO dbo.skill (code, name, version, description, triggers_json, "
                "source, install_path, has_scripts, review_status, status) "
                "VALUES (:code, :name, N'1.0.0', :desc, N'[\"测试\"]', N'upload', "
                ":path, 0, N'approved', :status)"
            ),
            {
                "code": code,
                "name": name,
                "desc": f"{code} 测试描述",
                "path": f"skills/{code}",
                "status": status,
            },
        )
        db.commit()
        skill_id = db.execute(
            text("SELECT id FROM dbo.skill WHERE code = :code"), {"code": code}
        ).scalar()
    finally:
        db.close()
    if with_file:
        target = skill_package.skills_root() / code
        target.mkdir(parents=True, exist_ok=True)
        (target / "SKILL.md").write_text(
            _SKILL_MD.format(code=code, name=name, body=body or f"{name} 正文指令"),
            encoding="utf-8",
        )
    return int(skill_id)


def _grant_demo_use_point(code: str) -> None:
    """建使用点 skill:{code}:use 并授 r_user（demo 实时生效；模块末清除）。"""
    db = SessionLocal()
    try:
        db.execute(
            text(
                "INSERT INTO dbo.sys_permission (code, name, type, parent_id, description) "
                "SELECT :code, :name, N'skill', NULL, N'T06 运行时测试使用点' "
                "WHERE NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = :code)"
            ),
            {"code": f"skill:{code}:use", "name": f"{code}-使用"},
        )
        db.execute(
            text(
                "INSERT INTO dbo.sys_role_permission (role_id, permission_id) "
                "SELECT r.id, p.id FROM dbo.sys_role r, dbo.sys_permission p "
                "WHERE r.code = N'r_user' AND p.code = :code AND NOT EXISTS ("
                "  SELECT 1 FROM dbo.sys_role_permission rp "
                "  WHERE rp.role_id = r.id AND rp.permission_id = p.id)"
            ),
            {"code": f"skill:{code}:use"},
        )
        db.commit()
    finally:
        db.close()


def _bind_general_agent(skill_id: int) -> None:
    db = SessionLocal()
    try:
        db.execute(
            text(
                "INSERT INTO dbo.agent_skill_binding (agent_id, skill_id) "
                "SELECT a.id, :sid FROM dbo.agent a WHERE a.code = N'general-agent'"
            ),
            {"sid": skill_id},
        )
        db.commit()
    finally:
        db.close()


def _unbind_general_agent(skill_id: int) -> None:
    """用例自解绑（绑定类用例 finally 必调——模块内用例相互零污染）。"""
    db = SessionLocal()
    try:
        db.execute(
            text(
                "DELETE b FROM dbo.agent_skill_binding b "
                "JOIN dbo.agent a ON a.id = b.agent_id "
                "WHERE a.code = N'general-agent' AND b.skill_id = :sid"
            ),
            {"sid": skill_id},
        )
        db.commit()
    finally:
        db.close()


@pytest.fixture(scope="module", autouse=True)
def cleanup_skill_runtime_data():
    """模块级清理：水位线（绑定/审计）+ test-rt-* 技能行/使用点/落盘目录。"""
    db = SessionLocal()
    try:
        mark_audit = db.execute(text("SELECT ISNULL(MAX(id), 0) FROM dbo.audit_log")).scalar()
        mark_binding = db.execute(
            text("SELECT ISNULL(MAX(id), 0) FROM dbo.agent_skill_binding")
        ).scalar()
    finally:
        db.close()
    yield
    db = SessionLocal()
    try:
        db.execute(
            text("DELETE FROM dbo.agent_skill_binding WHERE id > :mark"),
            {"mark": mark_binding},
        )
        db.execute(
            text("DELETE rp FROM dbo.sys_role_permission rp "
                 "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
                 "WHERE p.code LIKE :pat"),
            {"pat": "skill:test-rt-%:use"},
        )
        db.execute(
            text("DELETE FROM dbo.sys_permission WHERE code LIKE :pat"),
            {"pat": "skill:test-rt-%:use"},
        )
        db.execute(
            text("DELETE e FROM dbo.expert_skill e "
                 "JOIN dbo.skill s ON s.id = e.skill_id WHERE s.code LIKE N'test-rt-%'")
        )
        db.execute(text("DELETE FROM dbo.skill WHERE code LIKE N'test-rt-%'"))
        db.execute(
            text("DELETE FROM dbo.audit_log WHERE id > :mark AND "
                 "(action LIKE N'skill.%' OR action = N'security.injection' "
                 "OR action = N'tool.invoke')"),
            {"mark": mark_audit},
        )
        db.commit()
    finally:
        db.close()
    root = skill_package.skills_root()
    if root.is_dir():
        for path in root.glob("test-rt-*"):
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)


# ---------------------------------------------------------------------------
# 1. @唤起（golden / 40301 / 静默忽略）
# ---------------------------------------------------------------------------

class TestAtInvoke:
    def test_golden_skill_context(self, client: TestClient, demo_headers: dict, mock_gateway):
        """golden：demo @iter10-demo-skill → 清单段（code+名称）、正文不注入、read_skill 下发。"""
        status, events, _ = post_sse(
            client, demo_headers,
            {"agent_code": "general-agent", "input": "@iter10-demo-skill 我要报工"},
        )
        assert status == 200
        assert events[-1]["event"] == "done"

        systems = _system_contents(mock_gateway)
        assert systems, "网关应收到 system 消息"
        main = systems[0]
        # 标记段完整且清单行在内（BEGIN → 清单行 → END）
        assert skill_runtime.SKILL_CONTEXT_BEGIN in main
        assert skill_runtime.SKILL_CONTEXT_END in main
        assert main.index(skill_runtime.SKILL_CONTEXT_BEGIN) < main.index(
            f"- `{DEMO_SKILL}` {DEMO_SKILL_NAME}"
        ) < main.index(skill_runtime.SKILL_CONTEXT_END)
        # 渐进披露（#128）：SKILL.md 正文不注入 system prompt
        assert DEMO_SKILL_BODY_MARK not in main
        # read_skill 工具随清单下发
        assert any(
            t.get("function", {}).get("name") == "read_skill"
            for t in (mock_gateway.last_tools or [])
        )
        # 段标记唯一（单技能单段）
        assert main.count(skill_runtime.SKILL_CONTEXT_BEGIN) == 1
        assert main.count(skill_runtime.SKILL_CONTEXT_END) == 1

        # golden 证据落盘（含 SKILL_CONTEXT 清单段的 system_prompt 装配产物 + meta 留痕）
        meta_json = scalar(
            "SELECT meta_json FROM dbo.chat_message WHERE id = :mid",
            mid=events[-1]["data"]["message_id"],
        )
        GOLDEN_LOG.write_text(
            "# T06 golden：@iter10-demo-skill 唤起装配产物（#128 渐进披露清单版）\n"
            f"# message_id={events[-1]['data']['message_id']} session_id={events[-1]['data']['session_id']}\n"
            "===== system_prompt（messages[0]，含 SKILL_CONTEXT 清单段）=====\n"
            f"{main}\n"
            "===== 附加 system 消息（KB_CONTEXT 等，如有）=====\n"
            + "\n---\n".join(systems[1:])
            + "\n===== assistant meta_json =====\n"
            f"{meta_json}\n",
            encoding="utf-8",
        )

    def test_unauthorized_40301(self, client: TestClient, noperm_headers: dict, mock_gateway):
        """持 agent:chat 但无技能使用点 → 40301（装配闸）；闸前置不留孤儿会话。"""
        sessions_before = scalar(
            "SELECT COUNT(*) FROM dbo.chat_session s "
            "JOIN dbo.sys_user u ON u.id = s.user_id WHERE u.username = N'test.noperm'"
        )
        resp = client.post(
            CHAT_URL,
            json={"agent_code": "general-agent", "input": "@iter10-demo-skill 我要报工"},
            headers=noperm_headers,
        )
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301
        assert "演示报工助手" in resp.json()["message"]
        sessions_after = scalar(
            "SELECT COUNT(*) FROM dbo.chat_session s "
            "JOIN dbo.sys_user u ON u.id = s.user_id WHERE u.username = N'test.noperm'"
        )
        assert sessions_after == sessions_before  # 闸在 3.6 建会话之前，无孤儿会话

    def test_disabled_and_unknown_silently_ignored(
        self, client: TestClient, demo_headers: dict, mock_gateway
    ):
        """停用/不存在 code 视同未 @：200 照常对话、无 SKILL_CONTEXT、无 40301。

        停用技能特意不授权 demo——静默忽略须先于授权校验（防试探存在性口径）。
        """
        _create_skill(SKILL_OFF, "停用技能", status="disabled", with_file=True)
        for mention in (f"@{SKILL_OFF} 你好", "@no-such-skill-zz 你好"):
            status, events, _ = post_sse(
                client, demo_headers, {"agent_code": "general-agent", "input": mention}
            )
            assert status == 200
            assert events[-1]["event"] == "done"
            for content in _system_contents(mock_gateway):
                assert skill_runtime.SKILL_CONTEXT_BEGIN not in content
            # 视同未 @：meta 不含 skill_hits
            meta_json = scalar(
                "SELECT meta_json FROM dbo.chat_message WHERE id = :mid",
                mid=events[-1]["data"]["message_id"],
            )
            assert "skill_hits" not in (json.loads(meta_json) if meta_json else {})


# ---------------------------------------------------------------------------
# 2. 预绑定 / 多技能段
# ---------------------------------------------------------------------------

class TestPrebind:
    def test_prebound_skill_injected(self, client: TestClient, demo_headers: dict, mock_gateway):
        """agent_skill_binding 预绑定：无 @ 纯绑定即注入技能清单段。"""
        demo_id = int(scalar("SELECT id FROM dbo.skill WHERE code = :c", c=DEMO_SKILL))
        _bind_general_agent(demo_id)
        try:
            status, events, _ = post_sse(
                client, demo_headers, {"agent_code": "general-agent", "input": "你好"}
            )
            assert status == 200
            assert events[-1]["event"] == "done"
            main = _system_contents(mock_gateway)[0]
            assert skill_runtime.SKILL_CONTEXT_BEGIN in main
            assert f"- `{DEMO_SKILL}` {DEMO_SKILL_NAME}" in main
            assert DEMO_SKILL_BODY_MARK not in main
        finally:
            _unbind_general_agent(demo_id)

    def test_multi_skill_sections(self, client: TestClient, demo_headers: dict, mock_gateway):
        """@ + 预绑定两技能：清单行按 code 排序拼接、单 BEGIN/END 对、正文均不注入。"""
        skill_b_id = _create_skill(
            SKILL_B, SKILL_B_NAME, status="enabled", with_file=True, body=SKILL_B_BODY_MARK
        )
        _grant_demo_use_point(SKILL_B)
        _bind_general_agent(skill_b_id)
        try:
            status, events, _ = post_sse(
                client, demo_headers,
                {"agent_code": "general-agent", "input": "@iter10-demo-skill 报工"},
            )
            assert status == 200
            assert events[-1]["event"] == "done"
            main = _system_contents(mock_gateway)[0]
            # 单标记段、两清单行（含一句话描述）、按 code 排序（iter10-demo-skill < test-rt-b）
            assert main.count(skill_runtime.SKILL_CONTEXT_BEGIN) == 1
            assert main.count(skill_runtime.SKILL_CONTEXT_END) == 1
            idx_demo = main.index(f"- `{DEMO_SKILL}` {DEMO_SKILL_NAME}")
            idx_b = main.index(f"- `{SKILL_B}` {SKILL_B_NAME}：{SKILL_B} 测试描述")
            assert main.index(skill_runtime.SKILL_CONTEXT_BEGIN) < idx_demo < idx_b
            assert idx_b < main.index(skill_runtime.SKILL_CONTEXT_END)
            assert DEMO_SKILL_BODY_MARK not in main
            assert SKILL_B_BODY_MARK not in main
            # meta 两技能留痕且按 code 排序
            meta_json = scalar(
                "SELECT meta_json FROM dbo.chat_message WHERE id = :mid",
                mid=events[-1]["data"]["message_id"],
            )
            hits = json.loads(meta_json)["skill_hits"]
            assert [h["code"] for h in hits] == [DEMO_SKILL, SKILL_B]
            assert [h["name"] for h in hits] == [DEMO_SKILL_NAME, SKILL_B_NAME]
        finally:
            _unbind_general_agent(skill_b_id)


# ---------------------------------------------------------------------------
# 2.5 清单总额预算（codex 对照 B-4：超限截断+提示行，readable 同步）
# ---------------------------------------------------------------------------

SKILL_P1, SKILL_P2, SKILL_P3 = "test-rt-p1", "test-rt-p2", "test-rt-p3"


class TestCatalogBudget:
    def _mk_three_bound(self):
        ids = []
        for i, code in enumerate((SKILL_P1, SKILL_P2, SKILL_P3), start=1):
            sid = _create_skill(code, f"预算技能{i}", status="enabled", with_file=True)
            _grant_demo_use_point(code)
            _bind_general_agent(sid)
            ids.append(sid)
        return ids

    def test_budget_truncates_with_notice(
        self, client: TestClient, demo_headers: dict, mock_gateway, monkeypatch
    ):
        """预算极小 → 首条恒收录、其余截断、段尾提示行；hits 仍全量（观测口径不变）。"""
        ids = self._mk_three_bound()
        monkeypatch.setattr(settings, "skill_catalog_max_chars", 10)
        try:
            status, events, _ = post_sse(
                client, demo_headers, {"agent_code": "general-agent", "input": "你好"}
            )
            assert status == 200
            assert events[-1]["event"] == "done"
            main = _system_contents(mock_gateway)[0]
            assert main.count(skill_runtime.SKILL_CONTEXT_BEGIN) == 1
            assert main.count(skill_runtime.SKILL_CONTEXT_END) == 1
            assert "技能清单已达上限" in main, "截断时须附提示行（不撒谎口径）"
            assert f"- `{SKILL_P1}`" in main, "首条恒收录"
            assert f"- `{SKILL_P2}`" not in main
            assert f"- `{SKILL_P3}`" not in main
            meta_json = scalar(
                "SELECT meta_json FROM dbo.chat_message WHERE id = :mid",
                mid=events[-1]["data"]["message_id"],
            )
            hits = json.loads(meta_json)["skill_hits"]
            assert [h["code"] for h in hits] == [SKILL_P1, SKILL_P2, SKILL_P3], \
                "hits 保持全量（「有 @或预绑定才落」观测口径不受预算影响）"
        finally:
            for sid in ids:
                _unbind_general_agent(sid)

    def test_readable_sync_with_budget(self, monkeypatch):
        """readable 与清单行同步截断（chat_service 派生 skill_codes 的同源单点）。"""
        from app.core.database import SessionLocal as _SL

        skills = [
            skill_runtime.ResolvedSkill(code=c, name=f"预算技能{i}", description=f"{c} 测试描述")
            for i, c in enumerate((SKILL_P1, SKILL_P2, SKILL_P3), start=1)
        ]
        for c in (SKILL_P1, SKILL_P2, SKILL_P3):
            target = skill_package.skills_root() / c
            target.mkdir(parents=True, exist_ok=True)
            (target / "SKILL.md").write_text(
                _SKILL_MD.format(code=c, name=c, body=f"{c} 正文"), encoding="utf-8"
            )
        monkeypatch.setattr(settings, "skill_catalog_max_chars", 10)
        db = _SL()
        try:
            segment, hits, readable = skill_runtime.build_skill_context(
                db, _exec_user(), 0, skills)
        finally:
            db.close()
        assert [r["code"] for r in readable] == [SKILL_P1], "readable 只含收录行"
        assert [h["code"] for h in hits] == [SKILL_P1, SKILL_P2, SKILL_P3]
        assert "技能清单已达上限" in segment
        # 预算充足 → 无提示行、readable 全量
        monkeypatch.setattr(settings, "skill_catalog_max_chars", 6000)
        db = _SL()
        try:
            segment, _, readable = skill_runtime.build_skill_context(
                db, _exec_user(), 0, skills)
        finally:
            db.close()
        assert "技能清单已达上限" not in segment
        assert [r["code"] for r in readable] == [SKILL_P1, SKILL_P2, SKILL_P3]


# ---------------------------------------------------------------------------
# 3. 降级（技能文件缺失不 crash，A3②）
# ---------------------------------------------------------------------------

class TestDegrade:
    def test_missing_file_degrades(self, client: TestClient, demo_headers: dict, mock_gateway):
        """启用+审核+授权但落盘文件缺失：WARN 跳过该技能，对话照常 200 done 不 crash。"""
        _create_skill(SKILL_MISS, "缺文件技能", status="enabled", with_file=False)
        _grant_demo_use_point(SKILL_MISS)
        assert not (skill_package.skills_root() / SKILL_MISS / "SKILL.md").exists()
        status, events, _ = post_sse(
            client, demo_headers,
            {"agent_code": "general-agent", "input": f"@{SKILL_MISS} 你好"},
        )
        assert status == 200
        assert events[-1]["event"] == "done"
        for content in _system_contents(mock_gateway):
            assert skill_runtime.SKILL_CONTEXT_BEGIN not in content
        # 降级轮仍落 skill_hits（「有 @或预绑定才落」观测口径，可观测降级）
        meta_json = scalar(
            "SELECT meta_json FROM dbo.chat_message WHERE id = :mid",
            mid=events[-1]["data"]["message_id"],
        )
        hits = json.loads(meta_json)["skill_hits"]
        assert hits == [{"code": SKILL_MISS, "name": "缺文件技能"}]


# ---------------------------------------------------------------------------
# 4. meta_json skill_hits 落库（D10-21⑤）
# ---------------------------------------------------------------------------

class TestMeta:
    def test_skill_hits_persisted(self, client: TestClient, demo_headers: dict, mock_gateway):
        """@唤起轮：assistant meta_json 落 skill_hits=[{code,name}]（D8-9④ 同列合并）。"""
        _, events, _ = post_sse(
            client, demo_headers,
            {"agent_code": "general-agent", "input": "@iter10-demo-skill 报工"},
        )
        assert events[-1]["event"] == "done"
        meta_json = scalar(
            "SELECT meta_json FROM dbo.chat_message WHERE id = :mid",
            mid=events[-1]["data"]["message_id"],
        )
        assert meta_json is not None
        meta = json.loads(meta_json)
        assert meta["skill_hits"] == [{"code": DEMO_SKILL, "name": DEMO_SKILL_NAME}]

    def test_no_skill_no_hits(self, client: TestClient, demo_headers: dict, mock_gateway):
        """无 @ 无预绑定轮：meta 不含 skill_hits 键（空轮零开销）。

        绑定类用例均 finally 自解绑，此处前置断言 general-agent 零绑定
        （水位线+自解绑双保险失守时即时报出，防假绿）。
        """
        bound = scalar(
            "SELECT COUNT(*) FROM dbo.agent_skill_binding b "
            "JOIN dbo.agent a ON a.id = b.agent_id WHERE a.code = N'general-agent'"
        )
        assert bound == 0, f"general-agent 存在意外预绑定 {bound} 行（水位线清理失守）"
        _, events, _ = post_sse(
            client, demo_headers, {"agent_code": "general-agent", "input": "普通问候"}
        )
        assert events[-1]["event"] == "done"
        meta_json = scalar(
            "SELECT meta_json FROM dbo.chat_message WHERE id = :mid",
            mid=events[-1]["data"]["message_id"],
        )
        meta = json.loads(meta_json) if meta_json else {}
        assert "skill_hits" not in meta  # kb_* 留痕可并存，仅断言技能键不落


# ---------------------------------------------------------------------------
# 5. read_skill 按需读取工具（#128 渐进披露；execute 直测，test_web_search 同口径）
# ---------------------------------------------------------------------------

def _exec_user() -> CurrentUser:
    """执行侧身份工厂（admin 真实行——audit FK 可落；read_skill 闸=skill_codes）。"""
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
        permissions={"agent:chat"}, jti="test",
    )


def _run_read_skill(raw_arguments: str, skill_codes=None):
    """describe_call + execute 直通（read_skill 分支；返回 outcome）。"""
    db = SessionLocal()
    try:
        preview = tool_service.describe_call(
            db, ToolCall(id="c1", name="read_skill", arguments_raw=raw_arguments)
        )
        if preview.pre_error is not None:
            return preview, None
        outcome = asyncio.run(tool_service.execute(
            db, _exec_user(), 0, preview, skill_codes=skill_codes))
        return preview, outcome
    finally:
        db.close()


class TestReadSkillTool:
    def test_describe_code_required(self):
        """code 缺失/空/非字符串 → 40001 形状校验。"""
        for raw in ("{}", '{"code": "  "}', '{"code": 123}'):
            preview, _ = _run_read_skill(raw)
            assert preview.pre_error is not None, raw
            assert preview.pre_error["code"] == BizCode.PARAM_INVALID
            assert preview.pre_error["message"] == "工具参数格式错误：code 必填"

    def test_describe_ok(self):
        preview, _ = _run_read_skill('{"code": " iter10-demo-skill "}')
        assert preview.pre_error is None
        assert preview.args == {"code": "iter10-demo-skill"}
        assert preview.args_public == {"code": "iter10-demo-skill"}
        assert preview.display == "正在读取技能指令…"

    def test_execute_gate_not_in_manifest(self):
        """code 不在本轮清单（未激活/清单外试探）→ 40301 结构化回填，不读盘。"""
        _, outcome = _run_read_skill(
            '{"code": "iter10-demo-skill"}', skill_codes=None)
        assert outcome.status == "error"
        assert outcome.error["code"] == BizCode.PERMISSION_DENIED
        _, outcome = _run_read_skill(
            '{"code": "iter10-demo-skill"}', skill_codes={"test-rt-b": "测试技能乙"})
        assert outcome.status == "error"
        assert outcome.error["code"] == BizCode.PERMISSION_DENIED

    def test_execute_happy_path_returns_body(self):
        """清单内 code → 回填 SKILL.md 正文全文（demo 真实落盘技能）。"""
        _, outcome = _run_read_skill(
            '{"code": "iter10-demo-skill"}',
            skill_codes={"iter10-demo-skill": DEMO_SKILL_NAME},
        )
        assert outcome.status == "ok"
        payload = json.loads(outcome.content_for_llm)
        assert payload["status"] == "ok"
        assert payload["code"] == DEMO_SKILL
        assert payload["name"] == DEMO_SKILL_NAME
        # 指令全文回填（正文原文命中——与清单轮「正文不注入」互补）
        assert DEMO_SKILL_BODY_MARK in payload["instructions"]
        assert payload["note"]
        # C-1 契约兼容：不超限=全文一页，next_cursor=None（note 保持完整指令口径）
        assert payload["next_cursor"] is None
        assert "完整指令" in payload["note"]

    def test_execute_missing_file_structured_error(self):
        """清单内但落盘文件缺失 → 结构化回填（对话不中断，降级语义 A3②）。"""
        _, outcome = _run_read_skill(
            '{"code": "test-rt-nofile"}', skill_codes={"test-rt-nofile": "无文件技能"})
        assert outcome.status == "error"
        assert outcome.error["code"] == BizCode.INTERNAL_ERROR
        assert "缺失或损坏" in outcome.error["message"]

    def test_unknown_tool_still_rejected(self):
        """read_skill 未进清单闸前：describe 未知工具口径不变（对照防线）。"""
        db = SessionLocal()
        try:
            preview = tool_service.describe_call(
                db, ToolCall(id="c1", name="no_such_tool", arguments_raw="{}"))
            assert preview.pre_error is not None
            assert preview.pre_error["message"] == "工具不存在"
        finally:
            db.close()


class TestReadSkillPaging:
    """codex 对照 C-1：超长指令分页续读（cursor=十进制字符偏移，窗口 20000）。"""

    BODY = "A" * 20_000 + "B" * 20_000 + "C" * 5_000  # 45_000 字符三页

    @pytest.fixture(autouse=True)
    def _mock_body(self, monkeypatch):
        monkeypatch.setattr(
            skill_runtime, "load_skill_body", lambda code: self.BODY)

    def test_describe_cursor_validation(self):
        """cursor 非法（非数字/负数/超 9 位/非字符串）→ 40001；合法 → args int 化。"""
        for raw in ('{"code": "x", "cursor": "abc"}', '{"code": "x", "cursor": "-1"}',
                    '{"code": "x", "cursor": 123}', '{"code": "x", "cursor": "1234567890"}'):
            preview, _ = _run_read_skill(raw)
            assert preview.pre_error is not None, raw
            assert preview.pre_error["code"] == BizCode.PARAM_INVALID
            assert "cursor" in preview.pre_error["message"]
        preview, _ = _run_read_skill('{"code": "x", "cursor": "20000"}')
        assert preview.pre_error is None
        assert preview.args == {"code": "x", "cursor": 20000}
        assert preview.args_public == {"code": "x", "cursor": 20000}

    def test_first_page_window_and_cursor(self):
        """超长首页：窗口 20000 + next_cursor='20000'，note 明示非全文+续读方式。"""
        _, outcome = _run_read_skill(
            '{"code": "test-rt-paged"}', skill_codes={"test-rt-paged": "分页技能"})
        assert outcome.status == "ok"
        payload = json.loads(outcome.content_for_llm)
        assert payload["instructions"] == self.BODY[:20_000]
        assert payload["next_cursor"] == "20000"
        assert "共 45000 字符" in payload["note"]
        assert "第 1-20000 字符" in payload["note"]
        assert "续读" in payload["note"] and "不得按本次部分内容执行" in payload["note"]

    def test_middle_page_window_and_cursor(self):
        """中间页：cursor=20000 → body[20000:40000] + next_cursor='40000'。"""
        _, outcome = _run_read_skill(
            '{"code": "test-rt-paged", "cursor": "20000"}',
            skill_codes={"test-rt-paged": "分页技能"})
        assert outcome.status == "ok"
        payload = json.loads(outcome.content_for_llm)
        assert payload["instructions"] == self.BODY[20_000:40_000]
        assert payload["next_cursor"] == "40000"

    def test_tail_page_no_cursor(self):
        """尾页：cursor=40000 → 剩余 5000 字符 + next_cursor=None + 「剩余全部」note。"""
        _, outcome = _run_read_skill(
            '{"code": "test-rt-paged", "cursor": "40000"}',
            skill_codes={"test-rt-paged": "分页技能"})
        assert outcome.status == "ok"
        payload = json.loads(outcome.content_for_llm)
        assert payload["instructions"] == self.BODY[40_000:]
        assert payload["next_cursor"] is None
        assert "剩余全部" in payload["note"]

    def test_exact_boundary_pages(self, monkeypatch):
        """边界：恰好 20000=全文一页无游标；20001=首页 + cursor，续读返 1 字符。"""
        monkeypatch.setattr(
            skill_runtime, "load_skill_body", lambda code: "X" * 20_000)
        _, outcome = _run_read_skill(
            '{"code": "test-rt-paged"}', skill_codes={"test-rt-paged": "分页技能"})
        payload = json.loads(outcome.content_for_llm)
        assert payload["instructions"] == "X" * 20_000
        assert payload["next_cursor"] is None
        assert "完整指令" in payload["note"]

        monkeypatch.setattr(
            skill_runtime, "load_skill_body", lambda code: "Y" * 20_001)
        _, outcome = _run_read_skill(
            '{"code": "test-rt-paged"}', skill_codes={"test-rt-paged": "分页技能"})
        payload = json.loads(outcome.content_for_llm)
        assert payload["instructions"] == "Y" * 20_000
        assert payload["next_cursor"] == "20000"

    def test_cursor_out_of_range(self):
        """cursor 越界（> 正文长度）→ 40001 结构化回填（不从首页重置，防语义混淆）。"""
        _, outcome = _run_read_skill(
            '{"code": "test-rt-paged", "cursor": "999999"}',
            skill_codes={"test-rt-paged": "分页技能"})
        assert outcome.status == "error"
        assert outcome.error["code"] == BizCode.PARAM_INVALID
        assert "越界" in outcome.error["message"]
