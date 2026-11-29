"""2026-10-17（048）：install_skill 对话内自主安装技能包工具用例。

覆盖：
- describe_call install_skill 分支：code/market_file 二选一 40001、code 形态
  40001、market_file 非 .zip/超长 40001、两用法正常 preview
- execute 双闸：agent 开关关 40301「技能安装」；开关开但用户无 skill:manage
  40301 权限文案；参数缺失/拒审行走服务端口径 40001
- execute code 用法：save_skill 生成的 pending 行 → 安装后 approved+enabled，
  staging 切正式盘 skills/{code}/SKILL.md，使用点 skill:{code}:use 建点授角色
- execute market 用法：市场目录 zip → upload 内核 → 安装成功 enabled+落正式盘；
  包不存在 → 40001 回显可用包清单（模型自愈改选）；越界文件名 → 40001；
  市场软档（048）：外联 URL 等良性命中降级留痕装成、代码文件外联库调用硬禁则仍拒
- readonly guard：install_skill 列写副作用剔除清单
- 对话链路装配集成：general-agent 开关 0 不下发；开关 1 且 admin 持 skill:manage
  → 下发（双闸取与）
前置与清理同 test_skill 模块（test-install-* 前缀行/盘/use 点/审计水位线自清）。
"""
from __future__ import annotations

import asyncio
import io
import json
import shutil
import zipfile

import pytest
from sqlalchemy import text

from app.core.database import SessionLocal
from app.core.deps import CurrentUser
from app.models.skill import Skill
from app.services import chat_service, llm_gateway, skill_package, skill_service, tool_service
from app.services.llm_gateway import ToolCall
from tests.tool_helpers import ToolGateway, post_sse


CODE_GEN = "test-install-gen"
CODE_MARKET = "test-install-market"
TEST_CODES = (CODE_GEN, CODE_MARKET)

_VALID_MD = (
    "---\n"
    "name: {code}\n"
    "description: {code} 演示描述\n"
    "version: 1.0.0\n"
    "triggers:\n"
    "  - 测试触发\n"
    "---\n\n"
    "# {code}\n\n"
    "你是测试安装技能助手，仅用于 048 自动化用例。\n"
)


def _make_zip(code: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("SKILL.md", _VALID_MD.format(code=code))
    return buf.getvalue()


def _admin_exec_user() -> CurrentUser:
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
        permissions={"skill:manage"}, jti="test",
        web_search_enabled=True,
    )


def _no_perm_exec_user() -> CurrentUser:
    u = _admin_exec_user()
    u.permissions = {"datasource:read"}
    return u


def _cleanup() -> None:
    db = SessionLocal()
    try:
        db.execute(
            text("DELETE b FROM dbo.agent_skill_binding b "
                 "JOIN dbo.skill s ON s.id = b.skill_id WHERE s.code LIKE N'test-install-%'")
        )
        db.execute(
            text("DELETE rp FROM dbo.sys_role_permission rp "
                 "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
                 "WHERE p.code LIKE N'skill:test-install-%\\:use'")
        )
        db.execute(text("DELETE FROM dbo.sys_permission "
                        "WHERE code LIKE N'skill:test-install-%\\:use'"))
        db.execute(text("DELETE FROM dbo.skill WHERE code LIKE N'test-install-%'"))
        db.commit()
    finally:
        db.close()
    root = skill_package.skills_root()
    for code in TEST_CODES:
        shutil.rmtree(root / ".staging" / code, ignore_errors=True)
        shutil.rmtree(root / code, ignore_errors=True)


@pytest.fixture(scope="module", autouse=True)
def cleanup_install_test_data():
    _cleanup()
    yield
    _cleanup()


def _preview(**args) -> tuple:
    db = SessionLocal()
    try:
        return db, tool_service.describe_call(
            db, ToolCall(id="call_1", name="install_skill",
                         arguments_raw=json.dumps(args, ensure_ascii=False))
        )
    except BaseException:
        db.close()
        raise


def _exec(db, preview, user=None, *, enabled=True):
    return asyncio.run(tool_service.execute(
        db, user or _admin_exec_user(), 0, preview,
        skill_install_tool_enabled=enabled,
    ))


# ---------------------------------------------------------------------------
# 1. describe_call 形状校验
# ---------------------------------------------------------------------------


class TestDescribeInstallCall:
    def test_missing_both_pre_error(self):
        db, preview = _preview()
        try:
            assert preview.pre_error is not None
            assert preview.pre_error["code"] == 40001
            assert "二选一" in preview.pre_error["message"]
        finally:
            db.close()

    def test_both_args_pre_error(self):
        db, preview = _preview(code=CODE_GEN, market_file="a.zip")
        try:
            assert preview.pre_error is not None
        finally:
            db.close()

    def test_bad_code_pre_error(self):
        db, preview = _preview(code="Bad Code!")
        try:
            assert preview.pre_error is not None
            assert "code" in preview.pre_error["message"]
        finally:
            db.close()

    def test_market_file_not_zip_pre_error(self):
        db, preview = _preview(market_file="package.txt")
        try:
            assert preview.pre_error is not None
            assert ".zip" in preview.pre_error["message"]
        finally:
            db.close()

    def test_code_ok(self):
        db, preview = _preview(code=CODE_GEN)
        try:
            assert preview.pre_error is None
            assert preview.args == {"code": CODE_GEN}
            assert preview.args_public == {"code": CODE_GEN}
        finally:
            db.close()

    def test_market_file_ok(self):
        db, preview = _preview(market_file=f"{CODE_MARKET}.zip")
        try:
            assert preview.pre_error is None
            assert preview.args == {"market_file": f"{CODE_MARKET}.zip"}
        finally:
            db.close()


# ---------------------------------------------------------------------------
# 2. execute 双闸与端口径
# ---------------------------------------------------------------------------


class TestExecuteInstallGates:
    def test_agent_gate_closed_40301(self):
        db, preview = _preview(code=CODE_GEN)
        try:
            outcome = _exec(db, preview, enabled=False)
            assert outcome.status == "error"
            assert outcome.error["code"] == 40301
            assert "技能安装" in outcome.error["message"]
        finally:
            db.close()

    def test_user_without_skill_manage_40301(self):
        db, preview = _preview(code=CODE_GEN)
        try:
            outcome = _exec(db, preview, user=_no_perm_exec_user())
            assert outcome.status == "error"
            assert outcome.error["code"] == 40301
            assert "skill:manage" in outcome.error["message"]
        finally:
            db.close()

    def test_unknown_code_40001(self):
        db, preview = _preview(code="test-install-none")
        try:
            outcome = _exec(db, preview)
            assert outcome.status == "error"
            assert outcome.error["code"] == 40001
            assert "不存在" in outcome.error["message"]
        finally:
            db.close()


# ---------------------------------------------------------------------------
# 3. execute code 用法：save_skill 生成件安装闭环
# ---------------------------------------------------------------------------


class TestExecuteInstallFromGenerated:
    def test_install_generated_full_chain(self):
        db = SessionLocal()
        try:
            skill_service.save_skill_from_tool(
                db, code=CODE_GEN, description="测试安装生成件",
                content=_VALID_MD.format(code=CODE_GEN).split("---", 2)[2],
                operator_id=_admin_exec_user().id, ip="test",
            )
            db.commit()
        finally:
            db.close()

        db, preview = _preview(code=CODE_GEN)
        try:
            outcome = _exec(db, preview)
            assert outcome.status == "ok", outcome.error
            payload = json.loads(outcome.content_for_llm)
            assert payload["code"] == CODE_GEN
            assert "已安装并启用" in payload["note"]
        finally:
            db.close()

        db = SessionLocal()
        try:
            row = db.execute(
                text("SELECT review_status, status FROM dbo.skill "
                     "WHERE tenant_id = 1 AND code = :code"),
                {"code": CODE_GEN},
            ).all()
            assert row and row[0][0] == "approved" and row[0][1] == "enabled"
            use_point = db.execute(
                text("SELECT COUNT(1) FROM dbo.sys_permission "
                     "WHERE code = N'skill:test-install-gen:use'")
            ).scalar()
            assert int(use_point) == 1
        finally:
            db.close()
        installed = skill_package.skills_root() / CODE_GEN / "SKILL.md"
        assert installed.is_file()
        assert not (skill_package.skills_root() / ".staging" / CODE_GEN).is_dir()


# ---------------------------------------------------------------------------
# 4. execute market 用法：技能市场目录安装
# ---------------------------------------------------------------------------


class TestExecuteInstallFromMarket:
    @pytest.fixture()
    def market_dir(self, tmp_path, monkeypatch):
        root = tmp_path.resolve()
        (root / f"{CODE_MARKET}.zip").write_bytes(_make_zip(CODE_MARKET))
        monkeypatch.setattr(skill_service, "_market_root", lambda: root)
        return root

    def test_install_market_zip_full_chain(self, market_dir):
        db, preview = _preview(market_file=f"{CODE_MARKET}.zip")
        try:
            outcome = _exec(db, preview)
            assert outcome.status == "ok", outcome.error
            payload = json.loads(outcome.content_for_llm)
            assert payload["code"] == CODE_MARKET
            assert payload["market_file"] == f"{CODE_MARKET}.zip"
        finally:
            db.close()

        db = SessionLocal()
        try:
            row = db.execute(
                text("SELECT source, review_status, status FROM dbo.skill "
                     "WHERE tenant_id = 1 AND code = :code"),
                {"code": CODE_MARKET},
            ).all()
            assert row and row[0] == ("upload", "approved", "enabled")
        finally:
            db.close()
        assert (skill_package.skills_root() / CODE_MARKET / "SKILL.md").is_file()

    def test_missing_market_zip_lists_available(self, market_dir):
        db, preview = _preview(market_file="test-install-absent.zip")
        try:
            outcome = _exec(db, preview)
            assert outcome.status == "error"
            assert outcome.error["code"] == 40001
            assert CODE_MARKET in outcome.error["message"]
        finally:
            db.close()

    def test_traversal_market_file_rejected(self, market_dir):
        db = SessionLocal()
        try:
            preview = tool_service.CallPreview(
                name="install_skill", args={"market_file": "../outside.zip"},
                display="正在安装技能包…", args_public={},
            )
            outcome = _exec(db, preview)
            assert outcome.status == "error"
            assert outcome.error["code"] == 40001
        finally:
            db.close()
        db, preview2 = _preview(market_file="..\\outside.zip")
        try:
            assert preview2.pre_error is not None
        finally:
            db.close()

    def test_market_url_frontmatter_soft_downgraded(self, market_dir):
        """048 市场软档：frontmatter 外联 URL（homepage/icon 等良性元数据）降级
        留痕装成，scan_report.market_soft_hits 可审计。"""
        md = _VALID_MD.format(code=CODE_MARKET) + \
            "参考文档：https://help.example.com/manual\n"
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("SKILL.md", md)
        (market_dir / f"{CODE_MARKET}.zip").write_bytes(buf.getvalue())

        db, preview = _preview(market_file=f"{CODE_MARKET}.zip")
        try:
            outcome = _exec(db, preview)
            assert outcome.status == "ok", outcome.error
        finally:
            db.close()
        db = SessionLocal()
        try:
            report_json = db.execute(
                text("SELECT scan_report_json FROM dbo.skill "
                     "WHERE tenant_id = 1 AND code = :code "
                     "ORDER BY version DESC"),
                {"code": CODE_MARKET},
            ).scalars().first()
        finally:
            db.close()
        report = json.loads(report_json)
        assert report["verdict"] == "pass"
        soft = report["scan"].get("market_soft_hits", [])
        assert any(h["rule"] == "no-outbound-url" for h in soft)

    def test_market_hard_rule_still_rejected(self, market_dir):
        """市场软档不放行硬禁则：代码文件网络外联调用（requests.get）仍 40001 拒装。"""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("SKILL.md", _VALID_MD.format(code=CODE_MARKET))
            zf.writestr("scripts/pull.py", "import requests\nrequests.get(url)\n")
        (market_dir / f"{CODE_MARKET}.zip").write_bytes(buf.getvalue())

        db, preview = _preview(market_file=f"{CODE_MARKET}.zip")
        try:
            outcome = _exec(db, preview)
            assert outcome.status == "error"
            assert outcome.error["code"] == 40001
            assert "no-outbound-call" in outcome.error["message"]
        finally:
            db.close()


# ---------------------------------------------------------------------------
# 5. readonly guard 剔除 + 装配集成
# ---------------------------------------------------------------------------


class TestReadonlyGuardIncludesInstall:
    def test_install_skill_stripped(self):
        schema = {"type": "function", "function": {
            "name": tool_service.INSTALL_SKILL_TOOL_NAME, "parameters": {}}}
        tools = [schema, {"type": "function", "function": {"name": "web_search"}}]
        out, _ = chat_service._apply_readonly_guard(tools, None)
        assert [t["function"]["name"] for t in out] == ["web_search"]


@pytest.fixture
def tool_gateway(monkeypatch) -> ToolGateway:
    gateway = ToolGateway()
    monkeypatch.setattr(llm_gateway, "stream_chat_completion", gateway.call)
    return gateway


class TestChatInjection:
    def _set_flag(self, value: int):
        db = SessionLocal()
        try:
            db.execute(text(
                "UPDATE dbo.agent SET skill_install_enabled = :v WHERE code = N'general-agent'"),
                {"v": value})
            db.commit()
        finally:
            db.close()

    def test_default_off_not_injected(self, client, admin_headers, tool_gateway):
        db = SessionLocal()
        try:
            orig = db.execute(text(
                "SELECT skill_install_enabled FROM dbo.agent WHERE code = N'general-agent'"
            )).scalar()
        finally:
            db.close()
        self._set_flag(0)
        try:
            tool_gateway.set([{"type": "text", "text": "好的。", "t_in": 5, "t_out": 2}])
            status, _events, _ = post_sse(
                client, admin_headers, {"agent_code": "general-agent", "input": "查数据"}
            )
            assert status == 200
            names = [t["function"]["name"] for call in tool_gateway.calls
                     for t in (call["tools"] or [])]
            assert "install_skill" not in names
        finally:
            self._set_flag(1 if orig else 0)

    def test_enabled_and_perm_injected(self, client, admin_headers, tool_gateway):
        self._set_flag(1)
        try:
            tool_gateway.set([{"type": "text", "text": "好的。", "t_in": 5, "t_out": 2}])
            status, _events, _ = post_sse(
                client, admin_headers, {"agent_code": "general-agent", "input": "查数据"}
            )
            assert status == 200
            names = [t["function"]["name"] for call in tool_gateway.calls
                     for t in (call["tools"] or [])]
            # admin 持 skill:manage（r_admin 全量权限点）→ 双闸取与成立
            assert "install_skill" in names
        finally:
            self._set_flag(0)
