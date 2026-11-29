"""测试夹具：TestClient、admin/demo token 工厂、Redis 用例隔离、测试数据清理。

设计要点：
- 测试直连开发库 M10AIAgent（种子级数据量）；测试创建的用户/角色统一前缀
  test.* / r_test*，会话结束自动清理，不污染种子铁律（check_seed.py 可随时复核）
- 认证接口 120 次/分限流在测试期放宽（环境变量覆盖）；登录 5 次/分保持默认供 429 用例
- 每个用例前后清理 Redis 登录限流/锁定/失败计数键，用例互不干扰
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# 须在 app 导入前设置：放宽「认证用户 120 次/分」限流（登录 5 次/分保持默认）
os.environ.setdefault("API_RATE_LIMIT_PER_MINUTE", "100000")
# 迭代 6 / T03：pytest 进程不挂载真实调度循环（共享约定 39 的测试面——调度器行为
# 由 test_scheduler.py 以替身/内存 JobStore 机器断言，定时任务不在测试进程真实触发）
os.environ.setdefault("M10_SCHEDULER_DISABLED", "1")
# 迭代 7 / T03：pytest 进程不挂载真实 kb 管道拾取循环（共享约定 47 的测试面——
# 管道行为由 test_kb_pipeline.py 直接驱动认领/处理函数机器断言，不载真模型）
os.environ.setdefault("M10_KB_PIPELINE_DISABLED", "1")
# 2.1.73 / dsh 对照 P0：pytest 进程不挂载效果队 Passes 循环（队列行为由
# test_effect_queue.py 直接驱动 enqueue/claim/run_once 机器断言）
os.environ.setdefault("M10_EFFECTS_DISABLED", "1")
# 2.1.74 / dsh 对照 P1：pytest 进程告警钩子不入队（否则告警被测试清理后，遗留
# 效果行会被 live 服务认领而 failed；钩子行为由 test_work_item 直驱 handler 覆盖）
os.environ.setdefault("M10_EVENT_SOURCES_DISABLED", "1")
# codex 对照批次 N：pytest 进程默认关闭新会话自动起名（约 20 个 mock 网关测试
# 文件的 FakeGateway 按脚本逐次弹出，起名任务会吃掉脚本条目并漂移 title 断言；
# test_chat_naming.py 经夹具显式置 0 打开）
os.environ.setdefault("M10_CHAT_NAMING_DISABLED", "1")
# P0-3（2026-09-04）：JWT_SECRET fail-fast（config.get_settings）——测试进程显式
# 允许 dev 缺省密钥，保证无 .env 的新克隆仓库开箱即可跑测试
os.environ.setdefault("M10_ALLOW_DEV_JWT_SECRET", "1")

# 保证 `app` 包可导入（backend/ 为包根）
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.database import SessionLocal
from app.core.redis_client import get_redis
from app.main import app
from app.core.config import settings
from app.services import model_channel_service, security_service


def clear_redis_keys(*patterns: str) -> None:
    """按模式清理 Redis 键（scan + delete）。"""
    client = get_redis()
    for pattern in patterns:
        for key in client.scan_iter(pattern):
            client.delete(key)


@pytest.fixture(autouse=True)
def redis_isolation():
    """用例级隔离：清理登录限流 / 锁定 / 失败计数 / 对话限流桶 / 数据源限流桶键。"""
    clear_redis_keys("fail:login:*", "lock:login:*", "rl:login:*", "rl:chat:*", "rl:ds:*", "rl:open:*")
    yield
    clear_redis_keys("fail:login:*", "lock:login:*", "rl:login:*", "rl:chat:*", "rl:ds:*", "rl:open:*")


@pytest.fixture(autouse=True)
def seed_guard(request):
    """种子守护（本机化测试口径）：r_admin 按「全持全部权限点」契约（7.5）每用例后
    自检补齐；被某用例删除时立即恢复并点名破坏者，避免授权缺失在后续用例连锁 403。"""
    yield
    db = SessionLocal()
    try:
        total = db.execute(text("SELECT COUNT(*) FROM sys_permission")).scalar()
        held = db.execute(text(
            "SELECT COUNT(*) FROM sys_role_permission rp "
            "JOIN sys_role r ON r.id = rp.role_id WHERE r.code = 'r_admin'")).scalar()
        if held < total:
            print(f"\n[SEED-GUARD] r_admin 授权缺失（持 {held}/全 {total}）——破坏者："
                  f"{request.node.nodeid}；按契约 7.5 补齐")
            db.execute(text(
                "INSERT INTO sys_role_permission (role_id, permission_id) "
                "SELECT r.id, p.id FROM sys_role r CROSS JOIN sys_permission p "
                "WHERE r.tenant_id = 1 AND r.code = 'r_admin' AND NOT EXISTS ("
                "SELECT 1 FROM sys_role_permission rp "
                "WHERE rp.role_id = r.id AND rp.permission_id = p.id)"))
            db.commit()
    except Exception:
        pass
    finally:
        db.close()


@pytest.fixture(scope="session")
def startup_purge_anchor_guard():
    """迭代 5 / D5-9：pytest 会话期将 purge_last_run_at 置为当前时间，使 lifespan
    startup 懒自动判定「未到期」不执行。

    TestClient 进入 lifespan 时会触发一次 startup_purge_check；种子锚为 NULL
    （=到期），不防护则测试启动即触发一次真实物理删除（库面存量超期软删会话被清），
    污染测试数据面且与用例抢占 cleanup_lock。会话结束恢复 NULL 种子终态。
    """
    db = SessionLocal()
    try:
        db.execute(
            text("UPDATE dbo.security_policy SET purge_last_run_at = SYSUTCDATETIME() "
                 "WHERE tenant_id = 1")
        )
        db.commit()
    finally:
        db.close()
    security_service.reset_cache()
    yield
    db = SessionLocal()
    try:
        db.execute(
            text("UPDATE dbo.security_policy SET purge_last_run_at = NULL WHERE tenant_id = 1")
        )
        db.commit()
    finally:
        db.close()
    security_service.reset_cache()


@pytest.fixture(scope="session")
def client(startup_purge_anchor_guard):
    """FastAPI TestClient（会话级；先于 lifespan 完成懒自动锚点防护）。"""
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="session", autouse=True)
def general_agent_tool_gate_pin():
    """会话期钉住 general-agent 的两个条件工具开关（kb_write_enabled=0、
    report_enabled=1），会话结束恢复原值。

    save_kb_doc（2026-09-10）与 save_report 同为共享库持久开关——E2E/人工
    联调把 kb_write_enabled 置 1 留在库里，会让工具清单漂移（7→8）打爆
    test_tool_loop 等按数量断言的用例；test_kb_doc_tool 自管自恢复不受影响
    （本夹具只锚会话起点原值）。
    """
    db = SessionLocal()
    try:
        orig = db.execute(text(
            "SELECT kb_write_enabled, report_enabled FROM dbo.agent "
            "WHERE code = N'general-agent'"
        )).fetchone()
        db.execute(text(
            "UPDATE dbo.agent SET kb_write_enabled = 0, report_enabled = 1 "
            "WHERE code = N'general-agent'"))
        db.commit()
    finally:
        db.close()
    yield
    if orig is not None:
        db = SessionLocal()
        try:
            db.execute(text(
                "UPDATE dbo.agent SET kb_write_enabled = :kb, report_enabled = :rp "
                "WHERE code = N'general-agent'"),
                {"kb": orig[0], "rp": orig[1]})
            db.commit()
        finally:
            db.close()


@pytest.fixture(scope="session", autouse=True)
def default_channel_model_name_isolation():
    """共享库默认通道 model_name 漂移隔离（2026-10-03）：管理面把默认通道
    deepseek-main 的 model_name 改为任意值（实测漂移为 DeepSeek-V4.1-Flash）
    时，prepared.primary_model 随通道变化，test_chat 等按
    settings.llm_default_model 预设脚本/断言模型名的用例全体失配。
    会话起始复位为 settings.llm_default_model（种子语义），**会话末还原现场值**
    ——产品配置零漂移（default_channel_tuning_reset 同款模式，扩展到 model_name）。"""
    db = SessionLocal()
    orig = None
    try:
        orig = db.execute(
            text("SELECT model_name FROM dbo.model_channel WHERE code = N'deepseek-main'")
        ).scalar()
        db.execute(
            text("UPDATE dbo.model_channel SET model_name = :m WHERE code = N'deepseek-main'"),
            {"m": settings.llm_default_model},
        )
        db.commit()
    finally:
        db.close()
    model_channel_service.reset_cache()
    yield
    db = SessionLocal()
    try:
        if orig is not None:
            db.execute(
                text("UPDATE dbo.model_channel SET model_name = :m WHERE code = N'deepseek-main'"),
                {"m": orig},
            )
            db.commit()
    finally:
        db.close()
    model_channel_service.reset_cache()


@pytest.fixture(scope="session", autouse=True)
def default_channel_tuning_reset():
    """会话起始复位默认通道 deepseek-main 的调参字段为种子态（NULL）。

    R-codex-fix B-2 后调参是持久列，E2E/人工联调经 UI 真改默认通道会把
    stream_idle_timeout_ms/request_max_retries 留在共享开发库里——会话起始
    复位保证 test_chat（回退链）/test_model_channel（超时接线）不受库面
    既有残留影响（会话末由 test_model_channel 的清理夹具兜底复位）。
    """
    db = SessionLocal()
    try:
        db.execute(
            text("UPDATE dbo.model_channel SET stream_idle_timeout_ms = NULL, "
                 "request_max_retries = NULL WHERE code = N'deepseek-main'")
        )
        db.commit()
    finally:
        db.close()
    model_channel_service.reset_cache()
    yield
    model_channel_service.reset_cache()


@pytest.fixture(scope="session", autouse=True)
def mcp_server_isolation():
    """共享库真实 MCP 服务器漂移隔离（2026-10-05）：形态 B 上线后库里有管理员
    注册并 connected 的真实服务器（实测 mcp-srv-k3-demo，visibility 定向名单
    恰含测试 demo 用户 id=2），build_mcp_tools 会向 test_chat/test_tool_loop 的
    demo 装配注入 mcp 工具，与「demo 无工具」预设断言全体失配。会话起始把
    status='connected' 的真实行临时置 unconfigured，**会话末按快照还原**——
    测试内自建的 connected 行不在快照里，不受影响。"""
    db = SessionLocal()
    snapshot: list[tuple[int, str]] = []
    try:
        rows = db.execute(
            text("SELECT id, status FROM dbo.mcp_server "
                 "WHERE tenant_id = 1 AND status = N'connected'")
        ).fetchall()
        snapshot = [(r[0], r[1]) for r in rows]
        if snapshot:
            db.execute(
                text("UPDATE dbo.mcp_server SET status = N'unconfigured' "
                     "WHERE tenant_id = 1 AND status = N'connected'")
            )
            db.commit()
    finally:
        db.close()
    yield
    db = SessionLocal()
    try:
        for sid, orig in snapshot:
            db.execute(
                text("UPDATE dbo.mcp_server SET status = :s WHERE id = :i"),
                {"s": orig, "i": sid},
            )
        db.commit()
    finally:
        db.close()


def _reset_policy_row() -> None:
    """策略行恢复种子默认（8 位/✓✓✓/0/0/5 次/600s/30 天）；purge_last_run_at 不动
    （懒自动时间锚由专门用例自管自恢复）。种子铁律延伸：改策略的用例不得泄漏。"""
    db = SessionLocal()
    try:
        db.execute(
            text(
                "UPDATE dbo.security_policy SET pwd_min_length = 8, pwd_require_upper = 1, "
                "pwd_require_lower = 1, pwd_require_digit = 1, pwd_history_count = 0, "
                "pwd_expire_days = 0, login_fail_threshold = 5, login_lock_seconds = 600, "
                "session_retention_days = 30, updated_by = NULL WHERE tenant_id = 1"
            )
        )
        db.commit()
    finally:
        db.close()


@pytest.fixture(autouse=True)
def security_policy_isolation():
    """用例级隔离：每用例前后恢复默认策略行并清空进程内策略缓存（D5-1 缓存口径下，
    SQL 直改/接口改策略均不得跨用例泄漏）。"""
    _reset_policy_row()
    security_service.reset_cache()
    yield
    _reset_policy_row()
    security_service.reset_cache()


def login(client: TestClient, username: str, password: str) -> dict:
    """登录并返回响应 data（含双 token 与 user）。"""
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, f"登录失败：{resp.text}"
    return resp.json()["data"]


@pytest.fixture(scope="session")
def admin_token(client: TestClient) -> str:
    return login(client, "admin", "Admin@123")["access_token"]


@pytest.fixture(scope="session")
def demo_token(client: TestClient) -> str:
    return login(client, "demo", "Demo@123")["access_token"]


@pytest.fixture
def admin_headers(admin_token: str) -> dict:
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture
def demo_headers(demo_token: str) -> dict:
    return {"Authorization": f"Bearer {demo_token}"}


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_data():
    """会话结束清理测试创建的用户/角色（test.* / r_test*），保持库内种子口径。

    顺序：先清引用方（audit_log.user_id / sys_user_role 对 sys_user 的 FK 均为
    NO ACTION 无级联），再删用户与角色，避免 FK 冲突导致清理失败留残留。
    """
    yield
    db = SessionLocal()
    try:
        db.execute(
            text(
                "DELETE FROM dbo.audit_log WHERE user_id IN "
                "(SELECT id FROM dbo.sys_user WHERE username LIKE N'test[.]%')"
            )
        )
        # 迭代 6：任务执行器产生的系统会话归属测试用户（FK_cs_user NO ACTION 无级联）；
        # 会话级夹具拆除顺序不保证先清会话，此处按用户归属兜底（水位线夹具已清则为零影响行）
        db.execute(
            text(
                "DELETE a FROM dbo.artifact a "
                "JOIN dbo.chat_session s ON s.id = a.session_id "
                "JOIN dbo.sys_user u ON u.id = s.user_id WHERE u.username LIKE N'test[.]%'"
            )
        )
        db.execute(
            text(
                "DELETE l FROM dbo.llm_call_log l "
                "JOIN dbo.sys_user u ON u.id = l.user_id WHERE u.username LIKE N'test[.]%'"
            )
        )
        db.execute(
            text(
                "DELETE m FROM dbo.chat_message m "
                "JOIN dbo.chat_session s ON s.id = m.session_id "
                "JOIN dbo.sys_user u ON u.id = s.user_id WHERE u.username LIKE N'test[.]%'"
            )
        )
        db.execute(
            text(
                "DELETE s FROM dbo.chat_session s "
                "JOIN dbo.sys_user u ON u.id = s.user_id WHERE u.username LIKE N'test[.]%'"
            )
        )
        # 迭代 6：任务归属引用（FK_jt_owner；task_run 无 FK 但按归属一并清）
        db.execute(
            text(
                "DELETE FROM dbo.task_run WHERE job_task_id IN "
                "(SELECT id FROM dbo.job_task WHERE owner_user_id IN "
                "(SELECT id FROM dbo.sys_user WHERE username LIKE N'test[.]%'))"
            )
        )
        db.execute(
            text(
                "DELETE FROM dbo.job_task WHERE owner_user_id IN "
                "(SELECT id FROM dbo.sys_user WHERE username LIKE N'test[.]%')"
            )
        )
        db.execute(
            text(
                "DELETE ur FROM dbo.sys_user_role ur "
                "JOIN dbo.sys_user u ON u.id = ur.user_id "
                "WHERE u.username LIKE N'test[.]%'"
            )
        )
        db.execute(text("DELETE FROM dbo.sys_user WHERE username LIKE N'test[.]%'"))
        db.execute(
            text(
                "DELETE rp FROM dbo.sys_role_permission rp "
                "JOIN dbo.sys_role r ON r.id = rp.role_id "
                "WHERE r.code LIKE N'r[_]test%'"
            )
        )
        db.execute(text("DELETE FROM dbo.sys_role WHERE code LIKE N'r[_]test%'"))
        db.commit()
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 迭代 2 / T02 对话夹具：无对话权限用户、mock 网关、测试会话数据清理
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session")
def nochat_token(client: TestClient) -> str:
    """无 agent:chat 权限的测试用户（r_testnochat 仅 menu:app；A2① 用，现场创建不污染种子）。"""
    import bcrypt as _bcrypt

    db = SessionLocal()
    try:
        role_id = db.execute(
            text("SELECT id FROM dbo.sys_role WHERE code = N'r_testnochat'")
        ).scalar()
        if role_id is None:
            db.execute(
                text(
                    "INSERT INTO dbo.sys_role (code, name, description, builtin) "
                    "SELECT N'r_testnochat', N'测试-无对话权限', N'A2① 用例现场创建', 0 "
                    "WHERE NOT EXISTS (SELECT 1 FROM dbo.sys_role WHERE code = N'r_testnochat')"
                )
            )
            role_id = db.execute(
                text("SELECT id FROM dbo.sys_role WHERE code = N'r_testnochat'")
            ).scalar()
        # 角色仅授 menu:app（不含 agent:chat）
        db.execute(
            text(
                "INSERT INTO dbo.sys_role_permission (role_id, permission_id) "
                "SELECT :rid, p.id FROM dbo.sys_permission p "
                "WHERE p.code = N'menu:app' AND NOT EXISTS ("
                "  SELECT 1 FROM dbo.sys_role_permission rp "
                "  WHERE rp.role_id = :rid AND rp.permission_id = p.id)"
            ),
            {"rid": role_id},
        )
        pwd_hash = _bcrypt.hashpw(b"Test@1234", _bcrypt.gensalt(rounds=12)).decode("ascii")
        db.execute(text("DELETE FROM dbo.sys_user WHERE username = N'test.nochat'"))
        # 迭代 5：raw SQL 建行须显式写 pwd_changed_at（绕过 ORM default；
        # 否则 check_seed「无 NULL 行」断言在测试残留窗口内翻绿）
        db.execute(
            text(
                "INSERT INTO dbo.sys_user (username, pwd_hash, name, status, must_change_pwd, "
                "pwd_changed_at) "
                "VALUES (N'test.nochat', :pwd, N'测试无对话', N'active', 0, SYSUTCDATETIME())"
            ),
            {"pwd": pwd_hash},
        )
        user_id = db.execute(
            text("SELECT id FROM dbo.sys_user WHERE username = N'test.nochat'")
        ).scalar()
        db.execute(
            text(
                "INSERT INTO dbo.sys_user_role (user_id, role_id) "
                "SELECT :uid, :rid WHERE NOT EXISTS ("
                "  SELECT 1 FROM dbo.sys_user_role WHERE user_id = :uid AND role_id = :rid)"
            ),
            {"uid": user_id, "rid": role_id},
        )
        db.commit()
    finally:
        db.close()
    return login(client, "test.nochat", "Test@1234")["access_token"]


@pytest.fixture
def nochat_headers(nochat_token: str) -> dict:
    return {"Authorization": f"Bearer {nochat_token}"}


# ---------------------------------------------------------------------------
# 迭代 4 / T02 工具链夹具：无 datasource:read 用户（r_testnodsread）、
# 持 datasource:read 第二用户（r_testdsread，跨用户 artifact 40401 用）
# ---------------------------------------------------------------------------


def _ensure_test_user_with_role(role_code: str, role_name: str, perm_codes: list,
                                username: str, display_name: str) -> None:
    """现场创建测试角色/用户（不污染种子，同 r_nods/r_nochat 先例；幂等）。"""
    import bcrypt as _bcrypt

    db = SessionLocal()
    try:
        role_id = db.execute(
            text("SELECT id FROM dbo.sys_role WHERE code = :code"), {"code": role_code}
        ).scalar()
        if role_id is None:
            db.execute(
                text(
                    "INSERT INTO dbo.sys_role (code, name, description, builtin) "
                    "VALUES (:code, :name, N'迭代 4 工具链用例现场创建', 0)"
                ),
                {"code": role_code, "name": role_name},
            )
            role_id = db.execute(
                text("SELECT id FROM dbo.sys_role WHERE code = :code"), {"code": role_code}
            ).scalar()
        for perm_code in perm_codes:
            db.execute(
                text(
                    "INSERT INTO dbo.sys_role_permission (role_id, permission_id) "
                    "SELECT :rid, p.id FROM dbo.sys_permission p "
                    "WHERE p.code = :pcode AND NOT EXISTS ("
                    "  SELECT 1 FROM dbo.sys_role_permission rp "
                    "  WHERE rp.role_id = :rid AND rp.permission_id = p.id)"
                ),
                {"rid": role_id, "pcode": perm_code},
            )
        pwd_hash = _bcrypt.hashpw(b"Test@1234", _bcrypt.gensalt(rounds=12)).decode("ascii")
        db.execute(text("DELETE FROM dbo.sys_user_role WHERE user_id IN "
                        "(SELECT id FROM dbo.sys_user WHERE username = :uname)"), {"uname": username})
        # 迭代 6：同名测试用户重建前清引用方行（audit_log.user_id FK_al_user /
        # job_task.owner_user_id FK_jt_owner 均 NO ACTION 无级联；中断运行的残留行
        # 不清理则用户删除撞 FK——同 cleanup_test_data 会话级清理口径）
        db.execute(text("DELETE FROM dbo.audit_log WHERE user_id IN "
                        "(SELECT id FROM dbo.sys_user WHERE username = :uname)"), {"uname": username})
        db.execute(text("DELETE FROM dbo.task_run WHERE job_task_id IN "
                        "(SELECT id FROM dbo.job_task WHERE owner_user_id IN "
                        "(SELECT id FROM dbo.sys_user WHERE username = :uname))"), {"uname": username})
        db.execute(text("DELETE FROM dbo.job_task WHERE owner_user_id IN "
                        "(SELECT id FROM dbo.sys_user WHERE username = :uname)"), {"uname": username})
        # 迭代 8：持点用户（test.bizuse/test.bizds）为首批经本helper的会话活跃用户，
        # 中断/联跑残留的对话行不先清则 DELETE sys_user 撞 FK_cs_user（顺序同
        # cleanup_test_data：artifact → llm_call_log → chat_message → chat_session）
        db.execute(text("DELETE a FROM dbo.artifact a "
                        "JOIN dbo.chat_session s ON s.id = a.session_id "
                        "JOIN dbo.sys_user u ON u.id = s.user_id WHERE u.username = :uname"),
                   {"uname": username})
        db.execute(text("DELETE l FROM dbo.llm_call_log l "
                        "JOIN dbo.sys_user u ON u.id = l.user_id WHERE u.username = :uname"),
                   {"uname": username})
        db.execute(text("DELETE m FROM dbo.chat_message m "
                        "JOIN dbo.chat_session s ON s.id = m.session_id "
                        "JOIN dbo.sys_user u ON u.id = s.user_id WHERE u.username = :uname"),
                   {"uname": username})
        db.execute(text("DELETE s FROM dbo.chat_session s "
                        "JOIN dbo.sys_user u ON u.id = s.user_id WHERE u.username = :uname"),
                   {"uname": username})
        db.execute(text("DELETE FROM dbo.sys_user WHERE username = :uname"), {"uname": username})
        db.execute(
            text(
                "INSERT INTO dbo.sys_user (username, pwd_hash, name, status, must_change_pwd, "
                "pwd_changed_at) "
                "VALUES (:uname, :pwd, :dname, N'active', 0, SYSUTCDATETIME())"
            ),
            {"uname": username, "pwd": pwd_hash, "dname": display_name},
        )
        user_id = db.execute(
            text("SELECT id FROM dbo.sys_user WHERE username = :uname"), {"uname": username}
        ).scalar()
        db.execute(
            text(
                "INSERT INTO dbo.sys_user_role (user_id, role_id) "
                "SELECT :uid, :rid WHERE NOT EXISTS ("
                "  SELECT 1 FROM dbo.sys_user_role WHERE user_id = :uid AND role_id = :rid)"
            ),
            {"uid": user_id, "rid": role_id},
        )
        db.commit()
    finally:
        db.close()


@pytest.fixture(scope="session")
def nodsread_token(client: TestClient) -> str:
    """无 datasource:read 用户（r_testnodsread 仅 menu:app+agent:chat；
    A2③ 直调 artifact 接口 40301 / 工具不下发用例，现场创建不污染种子）。"""
    _ensure_test_user_with_role(
        "r_testnodsread", "测试-无数据查询权限", ["menu:app", "agent:chat"],
        "test.nodsread", "测试无数据权限",
    )
    return login(client, "test.nodsread", "Test@1234")["access_token"]


@pytest.fixture
def nodsread_headers(nodsread_token: str) -> dict:
    return {"Authorization": f"Bearer {nodsread_token}"}


@pytest.fixture(scope="session")
def dsread_token(client: TestClient) -> str:
    """持 datasource:read 的第二用户（r_testdsread：menu:app+agent:chat+datasource:read；
    跨用户 artifact 归属 40401 用例——与 admin 互为「他人」）。"""
    _ensure_test_user_with_role(
        "r_testdsread", "测试-数据查询用户", ["menu:app", "agent:chat", "datasource:read"],
        "test.dsread", "测试数据查询",
    )
    return login(client, "test.dsread", "Test@1234")["access_token"]


@pytest.fixture
def dsread_headers(dsread_token: str) -> dict:
    return {"Authorization": f"Bearer {dsread_token}"}


# ---------------------------------------------------------------------------
# 迭代 5 / T02 管理后台夹具：无 4 新权限点用户（r_testnoperm，A2② 直调矩阵）
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session")
def noperm_token(client: TestClient) -> str:
    """无任何迭代 5 新权限点的测试用户（r_testnoperm：menu:app+agent:chat；
    A2② policy/purge/stats/audit 直调 40301 矩阵用，现场创建不污染种子）。"""
    _ensure_test_user_with_role(
        "r_testnoperm", "测试-无管理权限", ["menu:app", "agent:chat"],
        "test.noperm", "测试无管理权限",
    )
    return login(client, "test.noperm", "Test@1234")["access_token"]


@pytest.fixture
def noperm_headers(noperm_token: str) -> dict:
    return {"Authorization": f"Bearer {noperm_token}"}


@pytest.fixture(scope="session", autouse=True)
def cleanup_admin_test_data():
    """会话结束清理迭代 5 测试产生的新 action 审计行与审计探针行。

    policy.update / session.purge / audit.export 本期仅测试与人工演练产生；
    test.auditprobe:* target 为 T03 审计查询用例探针行（用例内 finally 已清，
    此处为崩溃残留双保险）。测试残留行随会话结束清除，保持审计面整洁
    （种子铁律延伸；check_seed 可随时复核）。
    """
    yield
    db = SessionLocal()
    try:
        db.execute(
            text(
                "DELETE FROM dbo.audit_log WHERE action IN "
                "(N'policy.update', N'session.purge', N'audit.export')"
            )
        )
        db.execute(
            text("DELETE FROM dbo.audit_log WHERE target LIKE N'test.auditprobe:%'")
        )
        db.commit()
    finally:
        db.close()


@pytest.fixture(scope="session", autouse=True)
def cleanup_chat_test_data():
    """会话结束清理测试期间产生的对话数据（水位线法：仅删 id > 开局水位的行）。

    覆盖 chat_session / chat_message / llm_call_log 与测试智能体（test.* code 的
    agent / agent_version / app_entry），保护既有种子与人工联调数据，
    同时保证 check_seed 铁律（预置业务智能体条目=0）不被测试残留打破。
    """
    db = SessionLocal()
    try:
        mark_session = db.execute(text("SELECT ISNULL(MAX(id), 0) FROM dbo.chat_session")).scalar()
        mark_message = db.execute(text("SELECT ISNULL(MAX(id), 0) FROM dbo.chat_message")).scalar()
        mark_log = db.execute(text("SELECT ISNULL(MAX(id), 0) FROM dbo.llm_call_log")).scalar()
        mark_artifact = db.execute(text("SELECT ISNULL(MAX(id), 0) FROM dbo.artifact")).scalar()
    finally:
        db.close()
    yield
    db = SessionLocal()
    try:
        # 迭代 4：artifact 先于 chat_message 清理（FK_art_message NO ACTION 引用）
        db.execute(
            text("DELETE FROM dbo.artifact WHERE id > :mark"), {"mark": mark_artifact}
        )
        db.execute(
            text("DELETE FROM dbo.llm_call_log WHERE id > :mark"), {"mark": mark_log}
        )
        db.execute(
            text("DELETE FROM dbo.chat_message WHERE id > :mark"), {"mark": mark_message}
        )
        db.execute(
            text("DELETE FROM dbo.chat_session WHERE id > :mark"), {"mark": mark_session}
        )
        # 会话管理审计行为本期仅测试产生（session.rename/delete/pin），随对话数据一并清理；
        # 迭代 4：tool.invoke / security.injection 同为测试产生（水位线由 datasource 夹具管理，
        # 此处按 action 全量清理避免交叉污染）
        db.execute(
            text(
                "DELETE FROM dbo.audit_log WHERE action IN "
                "(N'session.rename', N'session.delete', N'session.pin', "
                " N'tool.invoke', N'security.injection')"
            )
        )
        db.execute(
            text("DELETE FROM dbo.app_entry WHERE agent_code LIKE N'test[.]%'")
        )
        db.execute(
            text(
                "DELETE av FROM dbo.agent_version av "
                "JOIN dbo.agent a ON a.id = av.agent_id WHERE a.code LIKE N'test[.]%'"
            )
        )
        db.execute(text("DELETE FROM dbo.agent WHERE code LIKE N'test[.]%'"))
        db.commit()
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 迭代 3 / T02 数据源夹具：测试数据源/视图行/审计水印线清理 + engine 池收尾
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# 迭代 6 / T03 定时任务夹具：task:manage 用户（两个，跨用户 40401 用）、
# ds+task 双点用户（撤点退化用）、job_task/task_run 水位线清理、running 集合隔离
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session")
def taskmgr_token(client: TestClient) -> str:
    """持 task:manage 的测试用户（r_testtaskmgr：menu:app+agent:chat+task:manage，
    无 datasource:read——兼作「撤点退化零工具」基线；现场创建不污染种子）。"""
    _ensure_test_user_with_role(
        "r_testtaskmgr", "测试-任务管理", ["menu:app", "agent:chat", "task:manage", "kb:use"],
        "test.taskmgr", "测试任务管理",
    )
    return login(client, "test.taskmgr", "Test@1234")["access_token"]


@pytest.fixture
def taskmgr_headers(taskmgr_token: str) -> dict:
    return {"Authorization": f"Bearer {taskmgr_token}"}


@pytest.fixture(scope="session")
def taskmgr2_token(client: TestClient) -> str:
    """第二个 task:manage 用户（共用 r_testtaskmgr 角色；跨用户 40401 用例的「他人」）。"""
    _ensure_test_user_with_role(
        "r_testtaskmgr", "测试-任务管理", ["menu:app", "agent:chat", "task:manage", "kb:use"],
        "test.taskmgr2", "测试任务管理二",
    )
    return login(client, "test.taskmgr2", "Test@1234")["access_token"]


@pytest.fixture
def taskmgr2_headers(taskmgr2_token: str) -> dict:
    return {"Authorization": f"Bearer {taskmgr2_token}"}


@pytest.fixture(scope="session")
def taskds_token(client: TestClient) -> str:
    """持 task:manage + datasource:read 的测试用户（r_testtaskds；任务执行 owner
    实时身份/撤点退化用例——撤点=删角色权限行后实时装配即退化）。"""
    _ensure_test_user_with_role(
        "r_testtaskds", "测试-任务数据用户",
        ["menu:app", "agent:chat", "task:manage", "datasource:read"],
        "test.taskds", "测试任务数据",
    )
    return login(client, "test.taskds", "Test@1234")["access_token"]


@pytest.fixture
def taskds_headers(taskds_token: str) -> dict:
    return {"Authorization": f"Bearer {taskds_token}"}


@pytest.fixture(autouse=True)
def scheduler_running_isolation():
    """用例级隔离：进程内 running 集合（D6-7② 双闸之一）用例间清空，防残留致 40903 误判。"""
    from app.services.scheduler_service import scheduler_service

    scheduler_service.running_ids.clear()
    yield
    scheduler_service.running_ids.clear()


@pytest.fixture(scope="session", autouse=True)
def cleanup_task_test_data():
    """会话结束清理测试期间产生的定时任务数据（水位线法：仅删 id > 开局水位的行）。

    job_task/task_run 全为测试与演练产生（种子无任务行）；审计仅清 task.* action
    的水位后行（task.create/update/toggle/delete/run 本期仅测试与演练产生）。
    """
    db = SessionLocal()
    try:
        mark_task = db.execute(text("SELECT ISNULL(MAX(id), 0) FROM dbo.job_task")).scalar()
        mark_run = db.execute(text("SELECT ISNULL(MAX(id), 0) FROM dbo.task_run")).scalar()
        mark_audit = db.execute(text("SELECT ISNULL(MAX(id), 0) FROM dbo.audit_log")).scalar()
    finally:
        db.close()
    yield
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM dbo.task_run WHERE id > :mark"), {"mark": mark_run})
        db.execute(text("DELETE FROM dbo.job_task WHERE id > :mark"), {"mark": mark_task})
        db.execute(
            text("DELETE FROM dbo.audit_log WHERE id > :mark AND action LIKE N'task.%'"),
            {"mark": mark_audit},
        )
        db.commit()
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 迭代 7 / T02 知识库夹具：kb 四表水位线清理 + 测试库磁盘目录清理 + kb.* 审计清理
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session", autouse=True)
def cleanup_kb_test_data():
    """会话结束清理测试期间产生的知识库数据（水位线法：仅删 id > 开局水位的行）。

    保护种子演示库「平台使用说明」及其演示绑定（id ≤ 水位线，永不被清理）；
    删除顺序 chunk→binding→doc→base（FK 全 NO ACTION 无级联）；测试库磁盘目录
    kb_files/{base_id} 在删 DB 行前收集、删后 rmtree（D7-20② 同口径：失败不阻断）；
    kb.* 审计本期仅测试与演练产生（水位线后清理）。
    """
    db = SessionLocal()
    try:
        mark_base = db.execute(text("SELECT ISNULL(MAX(id), 0) FROM dbo.kb_base")).scalar()
        mark_doc = db.execute(text("SELECT ISNULL(MAX(id), 0) FROM dbo.kb_doc")).scalar()
        mark_chunk = db.execute(text("SELECT ISNULL(MAX(id), 0) FROM dbo.kb_chunk")).scalar()
        mark_binding = db.execute(text("SELECT ISNULL(MAX(id), 0) FROM dbo.agent_kb_binding")).scalar()
        mark_audit = db.execute(text("SELECT ISNULL(MAX(id), 0) FROM dbo.audit_log")).scalar()
    finally:
        db.close()
    yield
    import shutil as _shutil

    from app.services.kb_service import kb_files_root

    db = SessionLocal()
    base_ids: list = []
    try:
        base_ids = [
            int(row[0])
            for row in db.execute(
                text("SELECT id FROM dbo.kb_base WHERE id > :mark"), {"mark": mark_base}
            ).all()
        ]
        db.execute(text("DELETE FROM dbo.kb_chunk WHERE id > :mark"), {"mark": mark_chunk})
        db.execute(
            text("DELETE FROM dbo.agent_kb_binding WHERE id > :mark"), {"mark": mark_binding}
        )
        db.execute(text("DELETE FROM dbo.kb_doc WHERE id > :mark"), {"mark": mark_doc})
        db.execute(text("DELETE FROM dbo.kb_base WHERE id > :mark"), {"mark": mark_base})
        db.execute(
            text("DELETE FROM dbo.audit_log WHERE id > :mark AND action LIKE N'kb.%'"),
            {"mark": mark_audit},
        )
        db.commit()
    finally:
        db.close()
    for base_id in base_ids:
        _shutil.rmtree(kb_files_root() / str(base_id), ignore_errors=True)


@pytest.fixture(scope="session", autouse=True)
def cleanup_datasource_test_data():
    """会话结束清理测试期间产生的数据源数据（水位线法：仅删 id > 开局水位的行）。

    保护预置数据源 erp-main（id ≤ 水位线，永不被清理）；datasource_view 先删
    （FK 引用 datasource）；审计仅清 datasource.* action 的水位后行；
    engine 注册表整体 dispose，避免残留物理连接。
    """
    db = SessionLocal()
    try:
        mark_ds = db.execute(text("SELECT ISNULL(MAX(id), 0) FROM dbo.datasource")).scalar()
        mark_view = db.execute(text("SELECT ISNULL(MAX(id), 0) FROM dbo.datasource_view")).scalar()
        mark_template = db.execute(text("SELECT ISNULL(MAX(id), 0) FROM dbo.sql_template")).scalar()
        mark_audit = db.execute(text("SELECT ISNULL(MAX(id), 0) FROM dbo.audit_log")).scalar()
    finally:
        db.close()
    yield
    from app.services.datasource_engine import engine_registry

    engine_registry.dispose_all()
    db = SessionLocal()
    try:
        # 迭代 4：sql_template 先于 datasource 清理（FK_tpl_ds NO ACTION 引用）
        db.execute(
            text("DELETE FROM dbo.sql_template WHERE id > :mark"), {"mark": mark_template}
        )
        db.execute(
            text("DELETE FROM dbo.datasource_view WHERE id > :mark"), {"mark": mark_view}
        )
        db.execute(
            text("DELETE FROM dbo.datasource WHERE id > :mark"), {"mark": mark_ds}
        )
        db.execute(
            text(
                "DELETE FROM dbo.audit_log WHERE id > :mark AND action LIKE N'datasource.%'"
            ),
            {"mark": mark_audit},
        )
        # 迭代 4：template.* 审计同为测试产生（水位线后清理）
        db.execute(
            text("DELETE FROM dbo.audit_log WHERE id > :mark AND action LIKE N'template.%'"),
            {"mark": mark_audit},
        )
        db.commit()
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 迭代 8 / T03 使用点夹具：biz:po-tracking:use 权限点代建/回收 + 持点用户（r_testbizuse）
# ---------------------------------------------------------------------------

# T02 并行期 008 种子未落时由测试侧代建权限点；种子已落则零触碰（存在性探测为准）
_BIZ_POINT_CREATED_BY_TEST = False


def _ensure_biz_permission_point() -> None:
    """确保 biz:po-tracking:use 权限点存在（type='agent'，CHECK 域内不新增类型）。

    幂等：已存在（008 种子已落）→ 零触碰；不存在（T02 并行窗口）→ 代建并标记，
    会话结束由 cleanup_biz_permission_point 回收（仅当代建且无种子角色引用时）。
    """
    global _BIZ_POINT_CREATED_BY_TEST
    db = SessionLocal()
    try:
        exists = db.execute(
            text("SELECT COUNT(*) FROM dbo.sys_permission WHERE code = N'biz:po-tracking:use'")
        ).scalar()
        if exists:
            return
        db.execute(
            text(
                "INSERT INTO dbo.sys_permission (code, name, type, description) "
                "VALUES (N'biz:po-tracking:use', N'采购订单进度跟踪-使用', N'agent', "
                "N'迭代 8 测试侧代建（T02 种子并行窗口），会话结束回收')"
            )
        )
        db.commit()
        _BIZ_POINT_CREATED_BY_TEST = True
    finally:
        db.close()


@pytest.fixture(scope="session", autouse=True)
def cleanup_biz_permission_point():
    """会话结束回收测试代建的 biz 权限点（种子已落/已被种子角色引用则零触碰）。

    回收条件双闸：本进程代建标记 + 无 r_test 以外角色引用（若 T02 种子在测试
    会话期间落入 r_admin/r_user 授权，则权限点转为种子资产，保留不动）。
    """
    yield
    if not _BIZ_POINT_CREATED_BY_TEST:
        return
    db = SessionLocal()
    try:
        seeded_grants = db.execute(
            text(
                "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
                "JOIN dbo.sys_role r ON r.id = rp.role_id "
                "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
                "WHERE p.code = N'biz:po-tracking:use' AND r.code NOT LIKE N'r[_]test%'"
            )
        ).scalar()
        if seeded_grants:
            return
        db.execute(
            text(
                "DELETE rp FROM dbo.sys_role_permission rp "
                "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
                "WHERE p.code = N'biz:po-tracking:use'"
            )
        )
        db.execute(
            text("DELETE FROM dbo.sys_permission WHERE code = N'biz:po-tracking:use'")
        )
        db.commit()
    finally:
        db.close()


@pytest.fixture(scope="session")
def bizuse_token(client: TestClient) -> str:
    """持 biz:po-tracking:use 使用点的测试用户（r_testbizuse：menu:app+agent:chat+
    biz:po-tracking:use，无 datasource:read；D8-9 使用点链路用例，现场创建不污染种子）。"""
    _ensure_biz_permission_point()
    _ensure_test_user_with_role(
        "r_testbizuse", "测试-业务智能体使用点",
        ["menu:app", "agent:chat", "biz:po-tracking:use"],
        "test.bizuse", "测试使用点用户",
    )
    return login(client, "test.bizuse", "Test@1234")["access_token"]


@pytest.fixture
def bizuse_headers(bizuse_token: str) -> dict:
    return {"Authorization": f"Bearer {bizuse_token}"}


@pytest.fixture(scope="session")
def bizds_token(client: TestClient) -> str:
    """持 datasource:read + biz:po-tracking:use 双点的测试用户（r_testbizds；
    D8-9③「datasource:read 用户不收口零变化」对照用例，现场创建不污染种子）。"""
    _ensure_biz_permission_point()
    _ensure_test_user_with_role(
        "r_testbizds", "测试-数据查询加使用点",
        ["menu:app", "agent:chat", "datasource:read", "biz:po-tracking:use"],
        "test.bizds", "测试双点用户",
    )
    return login(client, "test.bizds", "Test@1234")["access_token"]


@pytest.fixture
def bizds_headers(bizds_token: str) -> dict:
    return {"Authorization": f"Bearer {bizds_token}"}


# ---------------------------------------------------------------------------
# 迭代 11 / T02 联网搜索夹具：测试会话期 websearch.provider 统一置 none，
# 既有用例工具装配断言（test_tool_loop 等 4 工具清单）零漂移；web_search 用例自管
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session", autouse=True)
def channel_key_decrypt_stub():
    """迭代 11：pytest 进程替身化模型通道密钥解密层。

    生产通道密文由 8100 服务（NSSM LocalSystem）经 UI 写入——DPAPI 用户作用域
    绑定 LocalSystem，pytest 进程（Administrator）CryptUnprotectData 必然失败
    （NTE_BAD_KEYSET，#23 密文还原为服务作用域后即如此）。对话类用例的 LLM 网关
    本就 monkeypatch 替身，密钥明文无人消费；此处仅放行解密层，通道解析/缓存/
    停用/双通道语义仍走真实代码。解密失败才替身——test_model_channel 进程内
    自行加密的密文仍走真实解密，断言 Bearer 明文不受影响。
    """
    from app.core.config import settings
    from app.core.dpapi import DpapiError
    from app.services import model_channel_service

    original = model_channel_service._decrypt_key

    def _decrypt_or_dummy(row):
        try:
            return original(row)
        except DpapiError:
            # 替身取 settings 口径（种子通道密钥=settings 口径，test_model_channel
            # 默认/双通道断言可对齐）；测试自加密密文仍走真实解密不受影响。
            return settings.deepseek_api_key

    model_channel_service._decrypt_key = _decrypt_or_dummy
    yield
    model_channel_service._decrypt_key = original


@pytest.fixture(scope="session", autouse=True)
def websearch_provider_isolation():
    """迭代 11：测试会话期将 websearch.provider 置 'none'（三闸第三闸关死）。

    种子 admin 持 chat:web-search 且 web_search_enabled=1——若 provider 保持
    'bing'，admin 对话会多装配 web_search 工具，test_tool_loop 等既有
    「len(tools)==4 / 工具名清单」断言全体漂移。会话结束恢复开局原值并清缓存
    （同 startup_purge_anchor_guard 的 SQL 直改 + reset_cache 先例）。
    """
    from app.services import sys_config_service

    db = SessionLocal()
    try:
        original = db.execute(
            text("SELECT cfg_value FROM dbo.sys_config "
                 "WHERE group_code = N'websearch' AND cfg_key = N'websearch.provider'")
        ).scalar()
        db.execute(
            text("UPDATE dbo.sys_config SET cfg_value = N'none' "
                 "WHERE group_code = N'websearch' AND cfg_key = N'websearch.provider'")
        )
        db.commit()
    finally:
        db.close()
    sys_config_service.reset_cache()
    yield
    db = SessionLocal()
    try:
        db.execute(
            text("UPDATE dbo.sys_config SET cfg_value = :v "
                 "WHERE group_code = N'websearch' AND cfg_key = N'websearch.provider'"),
            {"v": original if original is not None else "bing"},
        )
        db.commit()
    finally:
        db.close()
    sys_config_service.reset_cache()
