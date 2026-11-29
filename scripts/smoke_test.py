"""端到端冒烟（迭代 1 / T05 产出；迭代 2 / T05 扩充对话闭环用例组；迭代 3 / T05 扩充数据源用例组；
迭代 4 / T05 扩充工具链用例组；迭代 5 / T05 扩充管理后台用例组；迭代 6 / T05 扩充应用发布+
定时任务用例组；迭代 7 / T06 扩充知识库 RAG 用例组；迭代 8 / T05 扩充采购订单进度跟踪
业务智能体用例组）。

链路：健康检查 → admin/demo 登录 → 目录差异断言 → demo 越权断言
     →【迭代 2】chat SSE 健康（delta/done 帧齐全+消息行计量）→ 会话隔离（40401）
     → 改密旧密码错误路径（40101，零副作用）→ 同形用户名拒绝（40101）
     →【迭代 3】erp-main 存在与凭据无明文（API+库级）→ 连接测试懒心跳
     → 视图注册→预览截断→sql 注入探针 40001→注销全链 → 40903 在飞互斥
     →【迭代 4】工具问答全链（tool_start/tool_end/artifact/done + artifact 落库
     + llm_call_log round_no）→ demo 零工具事件+引导语 → 模板五道关负向+注入载荷
     → artifact 接口归属（40301/40401）→ tool.invoke 审计无凭据无行内容
     →【迭代 5】用量统计四维+summary 附录 C 机器化对账 0 diff → 审计四维筛选+
     tool.invoke 六要素+CSV 导出（BOM/表头/行数）→ 安全策略默认行+临时改 10 位
     生效链（9 位密码 40001）+恢复 → 会话清理 dry-run=执行+四表快照+session.purge
     审计 → 系统状态 8 表行数一致 → 权限矩阵（demo/无点用户 40301 + r_user 授
     stats:read 即时可见后还原）→ R5-13 live 复核（PUT /roles 带 permission_ids 40001）
     →【迭代 6】demo 直调 agents/apps/tasks 全 40301 → 应用发布全链（v2 快照库核验+
     可见性三模式+demo 点开即聊+下线 40304）→ 收料助手 demo 可聊 → 撤点即时性
     （授 task:manage→建任务→撤点旧 token 即 40301）→ 任务全链（建/手动运行/历史/
     删除留史）+ 第 21 个 40001 → owner 撤点退化零 tool 行 → owner 停用联动自动停用
     → 限流窗隔离（执行零扣减+对话桶独立）→ 敏感串扫描
     →【迭代 7】demo 直调 /kb/* 全 40301+目录无 dev-kb → 知识库全链闭环（建库→三类型
     上传→done/embedding 4096/seq 连续→chunk 抽样比对→测试台→绑 general-agent demo
     对话 meta_json→解绑零注入→重绑恢复→同名重传全量新 chunk）→ 撤点即时性
     kb:manage → 错误码矩阵（40001×4/40901/40902/40903）→ 任务执行器 RAG 注入
     （A1⑦ 管线复用）→ 审计九动作落库 → kb 面敏感串扫描 → check_seed 149 复核
     → 前端硬编码扫描
     →【迭代 8】008 资产核验（erp-k3+五视图注册+8 模板+智能体双标记）→ 模板五道关
     负向（非 SELECT/多语句/基础表直引全 40001）→ 权限矩阵冒烟（临时无点用户
     直调 40301+面板不见，用后清理）→ golden 冒烟（单号问→delta 四环节词+
     meta_json tool_hits 库级核验+会话清理）→ 断连检测冒烟（PUT 端口 1499→
     连接测试失败分类→PUT 恢复+回 connected，finally 还原）→ 敏感串扫描
     （008 种子/DDL/DBA 文档+API 响应+audit_log 探针 0 命中）→ check_seed 174 复核
输出逐项 PASS/FAIL 报告；任一 FAIL 以非零码退出（CI 可挂接）。

用法：
    python scripts/smoke_test.py                # 默认：打真实 DeepSeek 配置（.env）
    python scripts/smoke_test.py --mock-llm     # mock 模式：后端已被指向
                                                # scripts/mock_llm_server.py（DEEPSEEK_BASE_URL
                                                # 环境变量覆盖，D2-12），断言离线可跑
    环境变量覆盖：SMOKE_BASE_URL（默认 http://localhost:8100）
                  SMOKE_REDIS_URL（默认 redis://localhost:6379/0）

注意：
- 需后端已启动（8100）且种子已灌入（init_db.py + check_seed.py 通过）
- 登录限流 5 次/分/IP：本脚本登录恰 3 次（admin/demo/迭代 8 临时无点用户各 1），且开头清理
  rl:login:* / rl:api:* / rl:chat:* / rl:ds:* 滑窗键，避免与 pytest/手工联调的计数叠加误伤断言
- 迭代 4 工具链用例依赖模型自主调工具：--mock-llm 模式（mock 默认 *:ok 纯文本回放）下
  模型相关断言按离线口径跳过（工具循环已由其 toolloop 回放模式与 pytest 覆盖）；
  demo 零工具事件为确定性断言两种模式都跑，引导语文本仅真实模式断言
- 硬编码扫描口径与 8.T04 验收 2 的 grep 命令一致（web/src 下 *.vue/*.ts）；
  扫描白名单补记（迭代 2）：SSE 错误文案（40304「该智能体已下线，本会话仅供回看」/
  50301「智能体暂时开小差了，请稍后重试」/42901「提问太频繁了，休息一下再试」/
  会话删除确认「删除后不可恢复」等）属 UI 框架层常量，与迭代 1 工具栏标签同口径豁免；
  扫描白名单补记（迭代 3）：40903「上一条回复生成中，请稍候」/50401「数据查询超时，
  已自动中止，请稍后重试」/42901「查询太频繁了，休息一下再试」/连接测试三分类文案
  （无法连接服务器/认证失败，请检查账号密码/库不存在或无访问权限）同属 UI 框架层常量豁免；
  扫描白名单补记（迭代 4）：工具进度文案（「正在查询/正在查看/正在执行…」display 模板
  与「已过滤」替换标记）、五道关内联报错文案同属 UI 框架层常量豁免（契约 §7.3 口径）；
  扫描白名单补记（迭代 7）：知识库全部 UI 文案集中于 components/kb/texts.json（JSON 不在
  *.vue/*.ts 扫描范围，与前迭代 texts.json 同口径）；知识库 9 条审计动作中文名归入
  components/admin/texts.json action_groups（JSON 豁免同口径）；*.vue/*.ts 内无新增目录/
  菜单业务字符串，HARDCODE_PATTERN 期望 0 命中
- 迭代 2/3 用例产生的会话/消息在断言后通过 DELETE 软删清理；迭代 3 注册的视图行
  注销后物理清理；迭代 4 模板在断言后经 API 物理删除（冒烟产物，库内不留）
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

# Windows 控制台默认 GBK，统一 UTF-8 输出（与 init_db.py / check_seed.py 同口径）
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

import httpx  # noqa: E402  requirements 已锁定 httpx==0.28.1
import pyodbc  # noqa: E402  迭代 3：库级密文非明文/审计无凭据断言
import reconcile_stats  # noqa: E402  迭代 5：附录 C 机器化对账复用（同目录脚本）

REPO_ROOT = Path(__file__).resolve().parents[1]
WEB_SRC = REPO_ROOT / "web" / "src"

BASE_URL = os.environ.get("SMOKE_BASE_URL", "http://localhost:8100").rstrip("/")
REDIS_URL = os.environ.get("SMOKE_REDIS_URL", "redis://localhost:6379/0")
TIMEOUT = httpx.Timeout(10.0)

# 种子账号（init_db.py 现场 bcrypt 哈希；must_change_pwd=1 不影响接口调用）
ADMIN = {"username": "admin", "password": "Admin@123"}
DEMO = {"username": "demo", "password": "Demo@123"}


def load_repo_env() -> Dict[str, str]:
    """只读加载仓库根 .env（迭代 3 库级断言用；不修改文件，环境变量优先）。"""
    values: Dict[str, str] = {}
    env_path = REPO_ROOT / ".env"
    if env_path.exists():
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip('"').strip("'")
    for key in list(values.keys()):
        if key in os.environ:
            values[key] = os.environ[key]
    return values


ENV = load_repo_env()
ERP_PASSWORD = ENV.get("ERP_PASSWORD", "")


def app_db_cursor() -> pyodbc.Cursor:
    """应用库连接（库级断言用；ERP_PASSWORD 只用于 NOT LIKE 比对计数，不输出）。"""
    connect_str = (
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={ENV.get('APP_DB_SERVER', 'localhost,1433')};"
        f"DATABASE={ENV.get('APP_DB_DATABASE', 'M10AIAgent')};"
        f"UID={ENV.get('APP_DB_USER', 'sa')};"
        f"PWD={ENV.get('APP_DB_PASSWORD', '')};"
        "Encrypt=no;TrustServerCertificate=yes;"
    )
    return pyodbc.connect(connect_str, autocommit=True, timeout=15).cursor()

# 目录种子口径（第 6 章 / check_seed.py 同源）
EXPECTED_CATEGORY_COUNT = 7
EXPECTED_DEV_MENU_COUNT = 15  # 迭代 7：dev-kb「知识库」新菜单（契约 §7.6 目录种子，14→15，随 T02 后端 007 种子生效）
EXPECTED_SYS_MENU_COUNT = 4
EXPECTED_QUICK_ACTION_COUNT = 3

# 硬编码扫描模式（8.T04 验收 2 的 grep 口径，逐字一致）
HARDCODE_PATTERN = re.compile(
    r"采购类|计划类|生产类|质量类|仓储物流类|设备类|通用类|新建对话|定时任务|"
    r"MCP 服务器|历史对话|任务管理|数据源|API 密钥|运行日志|安全审计|"
    r"用户列表|角色权限|组织架构|安全策略|查询SaaS|企业数据分析|生成生产报表"
)
SCAN_SUFFIXES = {".vue", ".ts"}
# 扫描豁免（8.T04 验收 2 注释）：工具栏通用标签（如「@技能/选择智能体」）属 UI 框架
# 文本、非目录元数据，不在扫描模式内；mock 适配层数据为 .json，不在 *.vue/*.ts 范围。

Results = List[Tuple[str, bool, str]]
results: Results = []


def check(name: str, fn: Callable[[], str]) -> None:
    """执行一个检查项：fn 返回说明文字视为 PASS，抛 AssertionError 视为 FAIL。"""
    try:
        detail = fn()
    except AssertionError as exc:
        results.append((name, False, str(exc)))
        print(f"[FAIL] {name}：{exc}")
    except Exception as exc:  # 环境类异常同样记 FAIL 并给出可读原因
        results.append((name, False, f"执行异常：{type(exc).__name__}: {exc}"))
        print(f"[FAIL] {name}：执行异常 {type(exc).__name__}: {exc}")
    else:
        results.append((name, True, detail))
        print(f"[PASS] {name}：{detail}")


def clear_rate_limit_keys() -> None:
    """开头清理限流滑窗键（redis 6379），防止历史计数干扰登录/接口断言。"""
    try:
        import redis

        client = redis.Redis.from_url(REDIS_URL, decode_responses=True, socket_timeout=3)
        removed = 0
        for pattern in ("rl:login:*", "rl:api:*", "rl:chat:*", "rl:ds:*"):
            for key in client.scan_iter(pattern):
                client.delete(key)
                removed += 1
        print(f"[INFO] 限流滑窗键已清理 {removed} 个（rl:login:* / rl:api:* / rl:chat:* / rl:ds:*）")
    except Exception as exc:
        # Redis 不可达不阻断冒烟（登录仅 2 次，本就在 5 次/分限额内）
        print(f"[WARN] 限流键清理跳过（{type(exc).__name__}: {exc}）；登录仅 2 次不影响")


def api(client: httpx.Client, method: str, path: str, token: Optional[str] = None,
        json_body: Optional[dict] = None) -> httpx.Response:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return client.request(method, f"/api/v1{path}", json=json_body, headers=headers)


def sse_chat(client: httpx.Client, token: str, payload: dict) -> Tuple[List[Tuple[str, Any]], str]:
    """打一发 SSE 对话并解析事件流。返回 ([(event, data)], 原始文本)。"""
    raw_lines: List[str] = []
    with client.stream(
        "POST",
        "/api/v1/chat/completions",
        json=payload,
        headers={"Authorization": f"Bearer {token}"},
        timeout=httpx.Timeout(10.0, read=180.0),
    ) as resp:
        assert resp.status_code == 200, f"SSE HTTP {resp.status_code} body={resp.read()[:200]}"
        for line in resp.iter_lines():
            raw_lines.append(line)
    events: List[Tuple[str, Any]] = []
    current: Optional[str] = None
    for line in raw_lines:
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            current = line[len("event:"):].strip()
        elif line.startswith("data:") and current:
            events.append((current, json.loads(line[len("data:"):].strip())))
            current = None
    return events, "\n".join(raw_lines)


# ---------------------------------------------------------------------------
# 迭代 7 知识库用例组辅助（内存造真实三类型文件；python-docx/openpyxl 已锁定入
# requirements，函数内惰性 import 保持迭代 1-6 环境兼容）
# ---------------------------------------------------------------------------

def kb_make_pdf(text: str) -> bytes:
    """最小可提取文本层的 PDF（与 scripts/smoke_kb_t03.py 同法）。"""
    lines = [text[i:i + 78] for i in range(0, len(text), 78)]
    stream_parts = ["BT /F1 11 Tf 72 740 Td 14 TL"]
    for ln in lines:
        safe = ln.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
        stream_parts.append(f"({safe}) Tj T*")
    stream_parts.append("ET")
    stream = "\n".join(stream_parts).encode("latin-1")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n".encode())
        out.write(body)
        out.write(b"\nendobj\n")
    xref_pos = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n".encode())
    out.write(b"0000000000 65535 f \n")
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode()
    )
    return out.getvalue()


def kb_make_docx(sections: List[Tuple[str, str]]) -> bytes:
    from docx import Document

    doc = Document()
    for title, body in sections:
        doc.add_heading(title, level=2)
        doc.add_paragraph(body)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def kb_make_xlsx(sheet: str, rows: List[Tuple[str, ...]]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = sheet
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def main() -> int:
    parser = argparse.ArgumentParser(description="M10 Agent 端到端冒烟（迭代 1 + 迭代 2 用例组）")
    parser.add_argument(
        "--mock-llm",
        action="store_true",
        help="mock 模式：后端已被指向 scripts/mock_llm_server.py（DEEPSEEK_BASE_URL 环境变量覆盖，"
             "D2-12），对话断言离线可跑；默认打真实 DeepSeek 配置",
    )
    args = parser.parse_args()

    print("=" * 68)
    print("M10 Agent 端到端冒烟（迭代 1/2/3/4/5/6/7/8 用例组）")
    print(f"目标后端：{BASE_URL}；前端源码：{WEB_SRC}")
    print(f"LLM 模式：{'mock_llm_server（离线故障注入口径）' if args.mock_llm else '真实 DeepSeek（.env 配置）'}")
    print("=" * 68)

    clear_rate_limit_keys()

    try:
        with httpx.Client(base_url=BASE_URL, timeout=TIMEOUT) as probe:
            probe.get("/health").raise_for_status()
    except Exception as exc:
        print(f"[FATAL] 后端不可达（{BASE_URL}）：{type(exc).__name__}: {exc}")
        print("请先启动后端：scripts/dev_run_backend.ps1 或 uvicorn app.main:app --port 8100")
        return 2

    tokens: Dict[str, str] = {}
    catalogs: Dict[str, Dict[str, Any]] = {}

    with httpx.Client(base_url=BASE_URL, timeout=TIMEOUT) as client:
        # ---- 1. 健康检查 ----
        def _health() -> str:
            resp = client.get("/health")
            assert resp.status_code == 200, f"HTTP {resp.status_code}"
            body = resp.json()
            assert body.get("status") == "ok", f"status={body.get('status')}"
            assert body.get("db") == "up" and body.get("redis") == "up", f"body={body}"
            return f"status=ok db=up redis=up version={body.get('version')}"

        check("健康检查 GET /health", _health)

        # ---- 2. admin / demo 登录（恰 2 次） ----
        def _login(account: Dict[str, str], expect_role: str) -> str:
            resp = api(client, "POST", "/auth/login", json_body=account)
            assert resp.status_code == 200, f"HTTP {resp.status_code} body={resp.text[:200]}"
            data = resp.json()["data"]
            assert data["access_token"] and data["refresh_token"], "缺少双 token"
            roles = [r["code"] for r in data["user"]["roles"]]
            assert expect_role in roles, f"角色不符：{roles}"
            tokens[account["username"]] = data["access_token"]
            return f"{account['username']} 登录成功，角色={roles}"

        check("admin 登录（双 token + 角色 r_admin）", lambda: _login(ADMIN, "r_admin"))
        check("demo 登录（双 token + 角色 r_user）", lambda: _login(DEMO, "r_user"))

        # ---- 3. 目录差异断言 ----
        def _catalog(username: str) -> Dict[str, Any]:
            resp = api(client, "GET", "/app-catalog", token=tokens[username])
            assert resp.status_code == 200, f"HTTP {resp.status_code}"
            assert resp.json()["code"] == 0, resp.text[:200]
            return resp.json()["data"]

        def _admin_catalog() -> str:
            data = _catalog("admin")
            catalogs["admin"] = data
            categories = data["app_panel"]["categories"]
            assert len(categories) == EXPECTED_CATEGORY_COUNT, f"分类数={len(categories)}"
            dev_menus = [m for s in data["dev_panel"]["sections"] for m in s["menus"]]
            assert len(dev_menus) == EXPECTED_DEV_MENU_COUNT, f"dev 菜单数={len(dev_menus)}"
            sys_menus = data["sys_panel"]["menus"]
            assert len(sys_menus) == EXPECTED_SYS_MENU_COUNT, f"sys 菜单数={len(sys_menus)}"
            quick = data["quick_actions"]
            assert len(quick) == EXPECTED_QUICK_ACTION_COUNT, f"快捷操作数={len(quick)}"
            stats = data["stats"]
            # 迭代 8：po-tracking-agent 上架（008 种子）→ 双表口径计数 2→3
            assert stats["agents"] == 3, f"stats.agents={stats['agents']}"
            assert stats["skills"] is None, f"stats.skills={stats['skills']}"
            badges = {m["code"]: m["badge"] for m in dev_menus}
            assert badges.get("dev-agents") == 3, f"dev-agents 角标={badges.get('dev-agents')}"
            assert badges.get("dev-skills") is None, f"dev-skills 角标={badges.get('dev-skills')}"
            # 迭代 6：dev-cron「定时任务」菜单挂 task:manage + 失败角标解析器（P1 R6-14）
            cron_menu = next((m for m in dev_menus if m["code"] == "dev-cron"), None)
            assert cron_menu is not None, "dev-cron 菜单缺失"
            assert cron_menu["badge"] is None or isinstance(cron_menu["badge"], int), \
                f"dev-cron 角标异常：{cron_menu['badge']}"
            return ("7 分类 / dev 15 菜单 / sys 4 菜单 / 3 快捷操作 / "
                    "stats.agents=3（含收料助手+采购订单跟踪）/ 角标正确 / dev-cron 在册")

        def _demo_catalog() -> str:
            data = _catalog("demo")
            catalogs["demo"] = data
            assert data["dev_panel"]["sections"] == [], "demo dev 面板应为空"
            assert data["sys_panel"]["menus"] == [], "demo sys 面板应为空"
            return "demo dev_panel.sections=[]、sys_panel.menus=[]"

        def _catalog_diff() -> str:
            admin, demo = catalogs["admin"], catalogs["demo"]
            assert demo["app_panel"] == admin["app_panel"], "app_panel 双角色应一致"
            assert demo["quick_actions"] == admin["quick_actions"], "quick_actions 应一致"
            assert demo["stats"] == admin["stats"], "stats 应一致"
            general = next(
                c for c in admin["app_panel"]["categories"] if c["code"] == "general"
            )
            assert len(general["entries"]) == 1, "通用智能体条目应为 1"
            assert general["entries"][0]["agent_code"] == "general-agent"
            return "app_panel/quick_actions/stats 双角色逐字节相等；general-agent 条目在架"

        check("admin 目录结构（契约 7.3 全量）", _admin_catalog)
        check("demo 目录（dev/sys 面板为空）", _demo_catalog)
        check("admin/demo 目录差异与共有面板一致（A1 数据面）", _catalog_diff)

        # ---- 4. demo 越权断言 ----
        def _demo_forbidden() -> str:
            resp = api(client, "GET", "/users", token=tokens["demo"])
            assert resp.status_code == 403, f"HTTP {resp.status_code}"
            assert resp.json()["code"] == 40301, f"code={resp.json().get('code')}"
            return "demo 调 GET /users → HTTP 403 + code=40301"

        check("demo 越权访问用户管理被拒（40301）", _demo_forbidden)

        # ==================== 迭代 2 用例组（对话闭环 / 会话管理 / 改密） ====================

        # ---- 6. chat SSE 健康（迭代 2 核心链路） ----
        def _chat_sse_health() -> str:
            events, _ = sse_chat(client, tokens["demo"], {
                "session_id": None, "agent_code": "general-agent", "input": "冒烟测试，请简短回答",
            })
            deltas = [d for k, d in events if k == "delta"]
            dones = [d for k, d in events if k == "done"]
            errors = [d for k, d in events if k == "error"]
            assert not errors, f"出现 error 事件：{errors}"
            assert deltas, "无 delta 帧"
            assert len(dones) == 1, f"done 帧数={len(dones)}"
            done = dones[0]
            for field in ("session_id", "message_id", "tokens_in", "tokens_out",
                          "latency_ms", "model", "context_truncated"):
                assert field in done, f"done 缺字段 {field}：{done}"
            assert done["tokens_in"] is not None and done["tokens_out"] is not None, \
                f"tokens 为 NULL：{done}"
            # 消息行核验：assistant 行计量/模型齐全（A1 口径），随后软删清理
            sid = done["session_id"]
            msgs = api(client, "GET", f"/chat/sessions/{sid}/messages", token=tokens["demo"])
            assert msgs.status_code == 200, f"消息回放 HTTP {msgs.status_code}"
            items = msgs.json()["data"]["items"]
            assistant = [m for m in items if m["role"] == "assistant"]
            assert assistant and assistant[0]["tokens_out"] is not None \
                and assistant[0]["model"], f"assistant 行计量缺失：{assistant}"
            deleted = api(client, "DELETE", f"/chat/sessions/{sid}", token=tokens["demo"])
            assert deleted.status_code == 200, f"会话清理失败：{deleted.text[:120]}"
            return (f"delta={len(deltas)} 帧 + done 五要素齐全（model={done['model']} "
                    f"tokens={done['tokens_in']}/{done['tokens_out']} truncated标记在场）"
                    f"；assistant 行计量齐全；会话已软删清理")

        check("chat SSE 健康（delta/done 帧齐全 + 消息行计量）", _chat_sse_health)

        # ---- 7. 会话隔离（A3①：非本人 40401 不暴露存在性） ----
        def _session_isolation() -> str:
            # admin 建一会话（真实/mock 一打）
            events, _ = sse_chat(client, tokens["admin"], {
                "session_id": None, "agent_code": "general-agent", "input": "冒烟隔离验证",
            })
            dones = [d for k, d in events if k == "done"]
            assert dones, f"admin 建会话失败：{events[-1] if events else None}"
            admin_sid = dones[0]["session_id"]
            # demo URL 直达 → 40401
            resp = api(client, "GET", f"/chat/sessions/{admin_sid}", token=tokens["demo"])
            assert resp.status_code == 404 and resp.json()["code"] == 40401, \
                f"HTTP {resp.status_code} code={resp.json().get('code')}"
            # demo 列表不含 admin 会话
            lst = api(client, "GET", "/chat/sessions", token=tokens["demo"])
            assert lst.status_code == 200
            ids = [i["id"] for i in lst.json()["data"]["items"]]
            assert admin_sid not in ids, "demo 列表出现 admin 会话"
            # 清理（admin 软删）
            api(client, "DELETE", f"/chat/sessions/{admin_sid}", token=tokens["admin"])
            return f"demo 直达 admin 会话→40401；demo 列表 0 条他人会话（total={lst.json()['data']['total']}）"

        check("会话隔离（demo 不可见/不可达 admin 会话）", _session_isolation)

        # ---- 8. 改密旧密码错误路径（零副作用） ----
        def _change_pwd_wrong_old() -> str:
            resp = api(client, "POST", "/auth/change-password", token=tokens["demo"],
                       json_body={"old_password": "Wrong@99999", "new_password": "Abcd@1234"})
            assert resp.status_code == 401 and resp.json()["code"] == 40101, \
                f"HTTP {resp.status_code} code={resp.json().get('code')}"
            assert resp.json()["message"] == "旧密码不正确", resp.json()["message"]
            return "40101「旧密码不正确」（demo 密码未被改动，零副作用路径）"

        check("change-password 旧密码错误（40101）", _change_pwd_wrong_old)

        # ---- 9. 同形用户名拒绝（R2-13①：登录侧 40101 不泄露存在性） ----
        def _homoglyph_login() -> str:
            resp = api(client, "POST", "/auth/login",
                       json_body={"username": "admin ", "password": "Admin@123"})
            assert resp.status_code == 401 and resp.json()["code"] == 40101, \
                f"HTTP {resp.status_code} code={resp.json().get('code')}"
            return '"admin "（尾空格同形）登录 → 401/40101（白名单不泄露存在性）'

        check("同形用户名登录被拒（40101）", _homoglyph_login)

        # ==================== 迭代 3 用例组（数据源连接器 / 预览护栏 / 在飞互斥） ====================

        ctx: Dict[str, Any] = {}

        # ---- 10. erp-main 存在 + 响应无凭据字段（A1①④ 数据面） ----
        def _ds_list_no_credential() -> str:
            resp = api(client, "GET", "/datasources", token=tokens["admin"])
            assert resp.status_code == 200, f"HTTP {resp.status_code}"
            items = resp.json()["data"]["items"]
            erp = next((i for i in items if i["code"] == "erp-main"), None)
            assert erp is not None, "预置数据源 erp-main 不存在"
            for item in items:
                assert "password" not in item, f"列表项含 password 键：{item.get('code')}"
                assert "conn_json_encrypted" not in item, f"列表项含密文键：{item.get('code')}"
            if ERP_PASSWORD:
                assert ERP_PASSWORD not in resp.text, "列表响应出现密码明文（红线）"
            ctx["ds_id"] = erp["id"]
            return f"erp-main 在列（id={erp['id']} status={erp['status']}），{len(items)} 项均无凭据字段"

        check("数据源列表：erp-main 存在且响应无凭据字段", _ds_list_no_credential)

        # ---- 11. 库级密文非明文扫描（A1④：datasource 密文列 + datasource.* 审计 detail） ----
        def _db_cipher_not_plain() -> str:
            assert ERP_PASSWORD, ".env 缺 ERP_PASSWORD，无法执行非明文断言"
            cur = app_db_cursor()
            cur.execute(
                "SELECT COUNT(*) FROM dbo.datasource "
                "WHERE conn_json_encrypted LIKE N'%' + ? + N'%'", ERP_PASSWORD)
            assert cur.fetchone()[0] == 0, "datasource 密文列出现密码明文（红线）"
            cur.execute(
                "SELECT COUNT(*) FROM dbo.audit_log WHERE action LIKE N'datasource.%' "
                "AND detail_json LIKE N'%' + ? + N'%'", ERP_PASSWORD)
            assert cur.fetchone()[0] == 0, "datasource.* 审计 detail 出现密码明文（红线）"
            return "库内密文列与 datasource.* 审计对 ERP_PASSWORD 明文 grep 均 0 命中"

        check("库级凭据无明文扫描（datasource + 审计）", _db_cipher_not_plain)

        # ---- 12. erp-main 连接测试 + 懒心跳回写（A1① ≤5s） ----
        def _ds_test_erp_main() -> str:
            ds_id = ctx["ds_id"]
            resp = api(client, "POST", f"/datasources/{ds_id}/test", token=tokens["admin"])
            assert resp.status_code == 200, f"HTTP {resp.status_code}"
            data = resp.json()["data"]
            assert data["success"] is True, f"测试失败：{data}"
            assert data["latency_ms"] <= 5000, f"latency={data['latency_ms']}ms 超 5s"
            detail = api(client, "GET", f"/datasources/{ds_id}", token=tokens["admin"]).json()["data"]
            assert detail["status"] == "connected" and detail["last_test_reason"] == "ok", \
                f"懒心跳未回写：{detail['status']}/{detail['last_test_reason']}"
            assert detail["last_test_at"] is not None
            return f"success=true latency={data['latency_ms']}ms ≤5s；懒心跳 connected/ok 已回写"

        check("erp-main 连接测试（≤5s + 懒心跳回写）", _ds_test_erp_main)

        # ---- 13. 视图全链：注册 → 预览截断 → sql 注入探针 40001 → 注销（A2①③） ----
        def _view_chain() -> str:
            ds_id = ctx["ds_id"]
            # ERP 侧烟测视图幂等兜底（验收专用 v_agent_*；用管理连接建，平台账号本身只读）
            admin_erp = (
                "DRIVER={ODBC Driver 18 for SQL Server};"
                f"SERVER={ENV.get('APP_DB_SERVER', 'localhost,1433')};"
                f"DATABASE={ENV.get('ERP_DATABASE', 'M10CloudBH')};"
                f"UID={ENV.get('APP_DB_USER', 'sa')};"
                f"PWD={ENV.get('APP_DB_PASSWORD', '')};"
                "Encrypt=no;TrustServerCertificate=yes;"
            )
            erp_conn = pyodbc.connect(admin_erp, autocommit=True, timeout=15)
            try:
                erp_conn.cursor().execute(
                    "IF OBJECT_ID(N'dbo.v_agent_smoke', N'V') IS NULL "
                    "EXEC(N'CREATE VIEW dbo.v_agent_smoke AS "
                    "SELECT TOP (100) t.name AS table_name, SCHEMA_NAME(t.schema_id) AS schema_name, "
                    "t.create_date AS created_at FROM sys.tables t')"
                )
            finally:
                erp_conn.close()
            # 注册（幂等：已注册则取既有 active 行）
            resp = api(client, "POST", f"/datasources/{ds_id}/views", token=tokens["admin"],
                       json_body={"view_name": "dbo.v_agent_smoke", "display_name": "冒烟烟测视图"})
            if resp.status_code == 400 and resp.json().get("message") == "该视图已注册":
                lst = api(client, "GET", f"/datasources/{ds_id}/views", token=tokens["admin"])
                vid = next(i["id"] for i in lst.json()["data"]["items"]
                           if i["view_name"] == "dbo.v_agent_smoke")
            else:
                assert resp.status_code == 200, f"注册失败：{resp.text[:200]}"
                vid = resp.json()["data"]["id"]
            ctx["vid"] = vid
            # 预览限 100 截断
            resp = api(client, "POST", f"/datasources/{ds_id}/views/{vid}/preview",
                       token=tokens["admin"], json_body={"limit": 99999})
            assert resp.status_code == 200, f"预览 HTTP {resp.status_code}"
            data = resp.json()["data"]
            assert data["row_count"] == 100 and data["truncated"] is True, \
                f"row_count={data['row_count']} truncated={data['truncated']}"
            assert len(data["rows"]) == 100 and data["columns"], "rows/columns 结构异常"
            # sql 注入探针（自由 SQL 永久红线，A2③）
            resp = api(client, "POST", f"/datasources/{ds_id}/views/{vid}/preview",
                       token=tokens["admin"], json_body={"limit": 20, "sql": "DROP TABLE x"})
            assert resp.status_code == 400 and resp.json()["code"] == 40001, \
                f"注入探针未拦截：HTTP {resp.status_code} {resp.text[:120]}"
            # preview 审计行核验（七要素+无凭据无行内容）
            first_row_value = data["rows"][0][0]
            cur2 = app_db_cursor()
            cur2.execute(
                "SELECT TOP 1 detail_json FROM dbo.audit_log "
                "WHERE action = N'datasource.preview' AND target = N'datasource:erp-main' "
                "ORDER BY id DESC")
            detail_json = cur2.fetchone()[0]
            detail = json.loads(detail_json)
            for key in ("ds_id", "view_name", "limit", "row_count", "truncated", "latency_ms", "result"):
                assert key in detail, f"preview 审计缺要素 {key}"
            if ERP_PASSWORD:
                assert ERP_PASSWORD not in detail_json, "preview 审计含凭据（红线）"
            assert first_row_value not in detail_json, "preview 审计含行内容（红线）"
            # 注销 + 冒烟产物物理清理
            resp = api(client, "DELETE", f"/datasources/{ds_id}/views/{vid}", token=tokens["admin"])
            assert resp.status_code == 200, f"注销失败：{resp.text[:120]}"
            cur3 = app_db_cursor()
            cur3.execute("DELETE FROM dbo.datasource_view WHERE id = ?", vid)
            return ("注册→预览 99999 裁 100+truncated→注入探针 40001→注销全链；"
                    "preview 审计七要素齐全无凭据无行内容；产物已清理")

        check("视图注册→预览截断→sql 注入 40001→注销全链", _view_chain)

        # ---- 14. P2-1 在飞互斥（40903 流前 JSON 信封；消息序无破缺） ----
        def _chat_inflight_40903() -> str:
            cur = app_db_cursor()
            cur.execute("SELECT ISNULL(MAX(id), 0) FROM dbo.chat_session WHERE user_id = 1")
            baseline = cur.fetchone()[0]
            box: Dict[str, Any] = {}

            def _first() -> None:
                box["events"] = sse_chat(client, tokens["admin"], {
                    "session_id": None, "agent_code": "general-agent",
                    "input": "在飞互斥冒烟，请回答",
                })

            thread = threading.Thread(target=_first)
            thread.start()
            sid = None
            for _ in range(200):  # 最快 25ms 轮询，首条会话落库即发第二条
                cur2 = app_db_cursor()
                cur2.execute(
                    "SELECT MAX(id) FROM dbo.chat_session WHERE user_id = 1 AND status = N'active'")
                candidate = cur2.fetchone()[0]
                if candidate and candidate > baseline:
                    sid = int(candidate)
                    break
                time.sleep(0.025)
            assert sid is not None, "首条流会话 5s 内未落库"
            resp = api(client, "POST", "/chat/completions", token=tokens["admin"],
                       json_body={"input": "第二条", "session_id": sid})
            assert resp.status_code == 409, f"HTTP {resp.status_code}（预期 409）"
            assert resp.json() == {"code": 40903, "message": "上一条回复生成中，请稍候", "data": None}, \
                f"信封不符：{resp.text[:200]}"
            thread.join(timeout=180)
            events, _ = box["events"]
            assert any(k in ("done", "error") for k, _ in events), f"首条流未正常收尾：{events[-1:]}"
            # 消息序：40903 在 user 落库前拦截 → 无 user,user 交替破缺（P2-1 缺陷现场对照）
            cur3 = app_db_cursor()
            cur3.execute("SELECT role FROM dbo.chat_message WHERE session_id = ? ORDER BY seq", sid)
            roles = [r[0] for r in cur3.fetchall()]
            assert roles == ["user", "assistant"], f"消息序破缺：{roles}"
            api(client, "DELETE", f"/chat/sessions/{sid}", token=tokens["admin"])
            return f"第二条 40903 流前信封精确命中；消息序 {roles} 无破缺；首条流正常收尾并已清理"

        check("P2-1 在飞互斥（同会话第二条 40903 + 消息序完整）", _chat_inflight_40903)

        # ==================== 迭代 4 用例组（工具链 / 模板 / artifact / 审计） ====================

        # ---- 15. 工具问答全链（admin 数据问答 → tool 事件序列 + artifact 落库 + round_no） ----
        def _tool_chain() -> str:
            if args.mock_llm:
                return "mock 模式跳过（离线口径：工具链路由真实模型行为，mock toolloop 回放与 pytest 已覆盖）"
            ds_id = ctx["ds_id"]
            # 注册冒烟视图（幂等）
            resp = api(client, "POST", f"/datasources/{ds_id}/views", token=tokens["admin"],
                       json_body={"view_name": "dbo.v_agent_smoke", "display_name": "冒烟工具链视图"})
            if resp.status_code == 400 and "已注册" in resp.json().get("message", ""):
                lst = api(client, "GET", f"/datasources/{ds_id}/views", token=tokens["admin"])
                vid = next(i["id"] for i in lst.json()["data"]["items"]
                           if i["view_name"] == "dbo.v_agent_smoke" and i["status"] == "active")
            else:
                assert resp.status_code == 200, f"注册失败：{resp.text[:200]}"
                vid = resp.json()["data"]["id"]
            ctx["iter4_vid"] = vid
            events, _ = sse_chat(client, tokens["admin"], {
                "session_id": None, "agent_code": "general-agent",
                "input": f"帮我查一下视图（view_id={vid}）里的数据，前 3 行即可",
            })
            kinds = [k for k, _ in events]
            assert "tool_start" in kinds, f"无 tool_start 事件：{kinds}"
            assert "tool_end" in kinds, f"无 tool_end 事件：{kinds}"
            assert "artifact" in kinds, f"无 artifact 事件：{kinds}"
            assert kinds[-1] == "done", f"未 done 收尾：{kinds[-1]}"
            # 时序：tool_start → tool_end → artifact（时序硬约束）
            i_start = kinds.index("tool_start")
            i_end = kinds.index("tool_end")
            i_art = kinds.index("artifact")
            assert i_start < i_end < i_art, f"时序违例：{kinds}"
            end = next(d for k, d in events if k == "tool_end")
            assert end["status"] == "ok" and end["row_count"] == 3, f"tool_end 异常：{end}"
            done = next(d for k, d in events if k == "done")
            sid, mid = done["session_id"], done["message_id"]
            # 库内核验：artifact 落库并回填、llm_call_log round_no 覆盖、done tokens=合计
            cur = app_db_cursor()
            cur.execute(
                "SELECT COUNT(*) FROM dbo.artifact WHERE session_id = ? AND message_id = ? "
                "AND rows_count = 3", sid, mid)
            assert cur.fetchone()[0] == 1, "artifact 未落库或未回填 message_id"
            cur.execute(
                "SELECT DISTINCT round_no FROM dbo.llm_call_log WHERE session_id = ? "
                "ORDER BY round_no", sid)
            rounds = [int(r[0]) for r in cur.fetchall()]
            assert rounds == list(range(1, len(rounds) + 1)), f"round_no 断裂：{rounds}"
            cur.execute(
                "SELECT ISNULL(SUM(tokens_in), 0), ISNULL(SUM(tokens_out), 0) "
                "FROM dbo.llm_call_log WHERE session_id = ? AND status = N'ok'", sid)
            sum_in, sum_out = cur.fetchone()
            assert int(sum_in) == done["tokens_in"] and int(sum_out) == done["tokens_out"], \
                f"done tokens≠合计：({sum_in},{sum_out}) vs ({done['tokens_in']},{done['tokens_out']})"
            ctx["iter4_session"] = sid
            # 会话软删清理（消息/artifact 随拍板①物理保留，同迭代 2 口径）
            api(client, "DELETE", f"/chat/sessions/{sid}", token=tokens["admin"])
            return (f"事件序列 tool_start→tool_end→artifact→done；artifact 3 行落库回填；"
                    f"round_no={rounds}；done tokens=各轮合计（{sum_in}/{sum_out}）；会话已清理")

        check("工具问答全链（事件序列 + artifact 落库 + round_no）", _tool_chain)

        # ---- 16. demo 零工具事件 + 引导语（拍板①/A3③） ----
        def _demo_no_tools() -> str:
            events, _ = sse_chat(client, tokens["demo"], {
                "session_id": None, "agent_code": "general-agent", "input": "查一下最近的采购订单",
            })
            kinds = {k for k, _ in events}
            assert "tool_start" not in kinds and "tool_end" not in kinds \
                and "artifact" not in kinds, f"demo 出现工具事件：{kinds}"
            dones = [d for k, d in events if k == "done"]
            assert dones, "demo 对话未正常收尾"
            sid = dones[0]["session_id"]
            api(client, "DELETE", f"/chat/sessions/{sid}", token=tokens["demo"])
            if args.mock_llm:
                return "零 tool/artifact 事件（mock 离线口径）；引导语文本由真实模式断言"
            text = "".join(d.get("content", "") for k, d in events if k == "delta")
            assert "未开通数据查询权限" in text, f"引导语缺失：{text[:120]}"
            return f"零 tool/artifact 事件；引导语命中「未开通数据查询权限」（{text[:40]}…）；会话已清理"

        check("demo 数据类问题零工具事件 + 引导语", _demo_no_tools)

        # ---- 17. 模板五道关负向 + 注入载荷（确定性，两种模式都跑） ----
        def _template_negative() -> str:
            ds_id = ctx["ds_id"]
            # 未注册视图 → 40001 内联明细
            resp = api(client, "POST", f"/datasources/{ds_id}/templates", token=tokens["admin"],
                       json_body={"code": "smoke-bad-tpl", "name": "坏模板",
                                  "sql_text": "SELECT * FROM dbo.M_TaskRecord", "params": []})
            assert resp.status_code == 400 and resp.json()["code"] == 40001, \
                f"未注册视图未拒：{resp.status_code} {resp.text[:120]}"
            assert "未注册的视图" in resp.json()["message"], resp.json()["message"]
            # 合法模板（v_agent_smoke 同构附录 C）→ 注册 200
            resp = api(client, "POST", f"/datasources/{ds_id}/templates", token=tokens["admin"],
                       json_body={
                           "code": "smoke-by-date", "name": "冒烟日期模板",
                           "description": "冒烟用，断言后删除",
                           "sql_text": "SELECT * FROM dbo.v_agent_smoke "
                                       "WHERE created_at >= @date_from AND created_at < @date_to",
                           "params": [
                               {"name": "date_from", "type": "date", "required": True},
                               {"name": "date_to", "type": "date", "required": True},
                           ]})
            assert resp.status_code == 200, f"合法模板注册失败：{resp.text[:200]}"
            tid = resp.json()["data"]["id"]
            # 日期参数注入载荷 → 40001 类型校验前置（ERP 零到达）
            resp = api(client, "POST", f"/datasources/{ds_id}/templates/{tid}/test",
                       token=tokens["admin"],
                       json_body={"params": {"date_from": "2026-01-01' OR 1=1--",
                                             "date_to": "2026-12-31"}})
            assert resp.status_code == 400 and resp.json()["code"] == 40001, \
                f"注入载荷未拒：{resp.status_code} {resp.text[:120]}"
            # 合法参数走通
            resp = api(client, "POST", f"/datasources/{ds_id}/templates/{tid}/test",
                       token=tokens["admin"],
                       json_body={"params": {"date_from": "2020-01-01", "date_to": "2026-12-31"}})
            assert resp.status_code == 200, f"合法参数执行失败：{resp.text[:120]}"
            # 冒烟产物物理删除
            resp = api(client, "DELETE", f"/datasources/{ds_id}/templates/{tid}", token=tokens["admin"])
            assert resp.status_code == 200, f"模板清理失败：{resp.text[:120]}"
            return ("未注册视图 40001（内联明细）；合法模板注册 200；"
                    "date_from 注入载荷 40001（类型校验前置）；合法参数走通；模板已删除")

        check("模板五道关负向 + 日期注入载荷（40001）", _template_negative)

        # ---- 18. artifact 接口归属（40301/40401 双防线） ----
        def _artifact_guard() -> str:
            # demo 无 datasource:read → 40301（权限点防线，先于存在性）
            resp = api(client, "GET", "/chat/artifacts/1", token=tokens["demo"])
            assert resp.status_code == 403 and resp.json()["code"] == 40301, \
                f"demo 未 40301：{resp.status_code} {resp.text[:120]}"
            # admin 不存在 id → 40401（不暴露存在性）
            resp = api(client, "GET", "/chat/artifacts/99999999", token=tokens["admin"])
            assert resp.status_code == 404 and resp.json()["code"] == 40401, \
                f"admin 不存在 id 未 40401：{resp.status_code} {resp.text[:120]}"
            if args.mock_llm or "iter4_session" not in ctx:
                return "demo→40301（权限点防线）；admin 不存在 id→40401（跨用户归属由 pytest 覆盖）"
            # 真实模式：demo 对冒烟 artifact 仍 40301（双防线与归属独立成立）
            cur = app_db_cursor()
            cur.execute("SELECT TOP 1 id FROM dbo.artifact WHERE session_id = ?",
                        ctx["iter4_session"])
            row = cur.fetchone()
            assert row, "冒烟 artifact 不存在"
            resp = api(client, "GET", f"/chat/artifacts/{row[0]}", token=tokens["demo"])
            assert resp.status_code == 403 and resp.json()["code"] == 40301, \
                f"demo 对真实 artifact 未 40301：{resp.status_code}"
            resp = api(client, "GET", f"/chat/artifacts/{row[0]}", token=tokens["admin"])
            assert resp.status_code == 200 and resp.json()["data"]["row_count"] == 3, \
                f"admin 拉取 artifact 失败：{resp.status_code} {resp.text[:120]}"
            return "demo→40301（含真实 artifact）；admin 不存在 id→40401；admin 本人 200 全量 3 行"

        check("artifact 接口归属（40301/40401 双防线）", _artifact_guard)

        # ---- 19. tool.invoke 审计无凭据无行内容（R4-10 红线） ----
        def _tool_audit_clean() -> str:
            if args.mock_llm or "iter4_session" not in ctx:
                return "mock 模式跳过（无真实工具调用；审计红线由 pytest 覆盖）"
            cur = app_db_cursor()
            cur.execute(
                "SELECT detail_json FROM dbo.audit_log WHERE action = N'tool.invoke' "
                "AND JSON_VALUE(detail_json, N'$.session_id') = CAST(? AS NVARCHAR(20))",
                ctx["iter4_session"])
            audit_rows = cur.fetchall()
            assert audit_rows, "tool.invoke 审计缺失"
            for (detail_json,) in audit_rows:
                detail = json.loads(detail_json)
                for key in ("session_id", "tool", "args", "row_count", "truncated",
                            "latency_ms", "result", "operator"):
                    assert key in detail, f"审计缺要素 {key}"
                if ERP_PASSWORD:
                    assert ERP_PASSWORD not in detail_json, "审计含凭据（红线）"
            # 行内容红线：冒烟 artifact 首行首列值不得出现在审计
            cur.execute("SELECT TOP 1 meta_json FROM dbo.artifact WHERE session_id = ?",
                        ctx["iter4_session"])
            meta = json.loads(cur.fetchone()[0])
            first_cell = str(meta["rows"][0][0])
            for (detail_json,) in audit_rows:
                assert first_cell not in detail_json, "审计含行内容（红线）"
            return f"tool.invoke {len(audit_rows)} 行六要素齐全；凭据/行内容 grep 0 命中"

        check("tool.invoke 审计无凭据无行内容", _tool_audit_clean)

        # ==================== 迭代 5 用例组（管理后台：统计/审计/策略/清理/监控/权限） ====================

        # 迭代 5 组为高频管理接口连打（无 LLM 间隔），先复位 rl:api 滑窗防 42901 误伤
        clear_rate_limit_keys()

        # ---- 20. 用量统计对账（四维+summary，附录 C 机器化对账非抽查，A1①） ----
        def _stats_reconcile() -> str:
            d_to = datetime.utcnow().date()  # UTC 日历日，与后端口径一致（D5-5⑤）
            d_from = d_to - timedelta(days=6)
            diffs, report = reconcile_stats.reconcile(
                tokens["admin"], d_from, d_to, base_url=BASE_URL
            )
            assert not diffs, "对账 diff：\n  " + "\n  ".join(diffs[:10])
            counts = {d: report["dims"][d]["row_count_api"] for d in ("day", "user", "model", "agent")}
            summary = report["dims"]["day"]["summary_api"]
            return (f"四维+summary 0 diff（{d_from}~{d_to} UTC，行数 {counts}，"
                    f"calls={summary['calls']} fail_rate={summary['fail_rate']}）")

        check("用量统计四维+summary 附录 C 对账 0 diff（A1①）", _stats_reconcile)

        # ---- 21. 审计四维筛选 + tool.invoke 六要素 + CSV 导出（A1②） ----
        def _audit_group() -> str:
            cur = app_db_cursor()
            cur.execute("SELECT id FROM dbo.sys_user WHERE username = N'admin'")
            admin_id = int(cur.fetchone()[0])

            def _count(where: str, *params: Any) -> int:
                cur.execute(
                    f"SELECT COUNT(*) FROM dbo.audit_log WHERE tenant_id = 1 AND {where}",
                    *params,
                )
                return int(cur.fetchone()[0])

            # action 精确筛选：total 与直查一致 + tool.invoke 六要素齐全
            resp = api(client, "GET", "/audit/logs?action=tool.invoke&size=50",
                       token=tokens["admin"])
            assert resp.status_code == 200, f"HTTP {resp.status_code}"
            data = resp.json()["data"]
            sql_total = _count("action = N'tool.invoke'")
            assert data["total"] == sql_total, f"total={data['total']} ≠ SQL {sql_total}"
            assert data["items"], "tool.invoke 筛选结果为空"
            six = ("session_id", "tool", "args", "row_count", "truncated",
                   "latency_ms", "result", "operator")
            for item in data["items"]:
                assert item["action"] == "tool.invoke", f"筛出非 tool.invoke：{item['action']}"
                detail = json.loads(item["detail_json"])
                for key in six:
                    assert key in detail, f"detail 缺要素 {key}（audit id={item['id']}）"
            # user_id 精确筛选
            resp = api(client, "GET", f"/audit/logs?user_id={admin_id}&size=50",
                       token=tokens["admin"])
            data_u = resp.json()["data"]
            sql_u = _count("user_id = ?", admin_id)
            assert data_u["total"] == sql_u, f"user_id 筛选 total={data_u['total']} ≠ {sql_u}"
            assert all(i["user_id"] == admin_id for i in data_u["items"]), "user_id 筛选串行"
            assert all(i["username"] == "admin" for i in data_u["items"]), "username 联查缺失"
            # keyword 模糊筛选（target LIKE）
            resp = api(client, "GET", "/audit/logs?keyword=erp-main&size=50", token=tokens["admin"])
            data_k = resp.json()["data"]
            sql_k = _count("target LIKE N'%erp-main%'")
            assert data_k["total"] == sql_k, f"keyword 筛选 total={data_k['total']} ≠ {sql_k}"
            assert all("erp-main" in (i["target"] or "") for i in data_k["items"]), "keyword 串行"
            # 时间范围筛选（闭区间到日，UTC）
            d_to = datetime.utcnow().date()
            d_from = d_to - timedelta(days=6)
            resp = api(client, "GET",
                       f"/audit/logs?from={d_from}&to={d_to}&size=50", token=tokens["admin"])
            data_t = resp.json()["data"]
            sql_t = _count("created_at >= ? AND created_at < DATEADD(day, 1, ?)", d_from, d_to)
            assert data_t["total"] == sql_t, f"时间筛选 total={data_t['total']} ≠ {sql_t}"
            # 组合筛选（操作者+action，A1②）
            resp = api(client, "GET",
                       f"/audit/logs?action=tool.invoke&user_id={admin_id}&size=50",
                       token=tokens["admin"])
            data_c = resp.json()["data"]
            sql_c = _count("action = N'tool.invoke' AND user_id = ?", admin_id)
            assert data_c["total"] == sql_c, f"组合筛选 total={data_c['total']} ≠ {sql_c}"
            # CSV 导出：BOM + 表头 + 行数与筛选 total 一致（D5-14）
            resp = client.get(
                "/api/v1/audit/logs/export?action=tool.invoke",
                headers={"Authorization": f"Bearer {tokens['admin']}"},
            )
            assert resp.status_code == 200, f"导出 HTTP {resp.status_code}"
            disposition = resp.headers.get("Content-Disposition", "")
            assert "audit_" in disposition and ".csv" in disposition, f"文件名异常：{disposition}"
            assert resp.content[:3] == b"\xef\xbb\xbf", \
                f"CSV 首 3 字节非 EF BB BF：{resp.content[:3].hex(' ')}（B-1 回归钉）"
            text = resp.content.decode("utf-8")
            assert text.startswith("\ufeff"), "CSV 缺 UTF-8 BOM"
            lines = text.lstrip("\ufeff").splitlines()
            assert lines[0] == "id,created_at,user_id,username,action,target,ip,detail_json", \
                f"表头不符：{lines[0]}"
            assert len(lines) - 1 == sql_total, f"CSV 行数={len(lines) - 1} ≠ total {sql_total}"
            return (f"四维筛选 total 全与直查一致（tool.invoke={sql_total} user={sql_u} "
                    f"keyword={sql_k} range={sql_t} 组合={sql_c}）；六要素齐全；"
                    f"CSV BOM+表头+{sql_total} 行对齐")

        check("审计四维筛选 + tool.invoke 六要素 + CSV 导出（A1②）", _audit_group)

        # ---- 22. 安全策略生效链（默认行 → PUT 10 位 → 9 位密码 40001 → 恢复，A1③） ----
        def _policy_drill() -> str:
            resp = api(client, "GET", "/security/policy", token=tokens["admin"])
            assert resp.status_code == 200, f"HTTP {resp.status_code}"
            original = resp.json()["data"]
            assert original["pwd_min_length"] == 8, f"默认最小长度={original['pwd_min_length']}"
            assert original["login_fail_threshold"] == 5, \
                f"默认锁定阈值={original['login_fail_threshold']}"
            assert original["login_lock_seconds"] == 600, \
                f"默认锁定时长={original['login_lock_seconds']}"
            assert original["session_retention_days"] == 30, \
                f"默认保留天数={original['session_retention_days']}"
            assert original["pwd_require_upper"] and original["pwd_require_lower"] \
                and original["pwd_require_digit"], "默认复杂度三选应全开"
            body = {k: original[k] for k in (
                "pwd_min_length", "pwd_require_upper", "pwd_require_lower", "pwd_require_digit",
                "pwd_history_count", "pwd_expire_days", "login_fail_threshold",
                "login_lock_seconds", "session_retention_days")}
            try:
                # 临时改最小长度 10（保存即生效，D5-1 同进程缓存即刻刷新）
                resp = api(client, "PUT", "/security/policy", token=tokens["admin"],
                           json_body={**body, "pwd_min_length": 10})
                assert resp.status_code == 200, f"PUT HTTP {resp.status_code}"
                assert resp.json()["data"]["pwd_min_length"] == 10
                # 建 9 位密码用户 → 40001，文案含新策略值（D5-2 动态拼句）
                resp = api(client, "POST", "/users", token=tokens["admin"],
                           json_body={"username": "smokepol9", "password": "Abcdef1@#",
                                      "name": "冒烟策略演练", "role_ids": []})
                assert resp.status_code == 400 and resp.json()["code"] == 40001, \
                    f"HTTP {resp.status_code} code={resp.json().get('code')}"
                assert "10" in resp.json()["message"], f"文案未含新策略值：{resp.json()['message']}"
                # 校验前置 → 用户行未落库（零产物）
                cur = app_db_cursor()
                cur.execute("SELECT COUNT(*) FROM dbo.sys_user WHERE username = N'smokepol9'")
                assert cur.fetchone()[0] == 0, "smokepol9 用户行残留（40001 应前置拦截）"
            finally:
                # 演练后必须恢复默认（种子铁律延伸）
                api(client, "PUT", "/security/policy", token=tokens["admin"], json_body=body)
            resp = api(client, "GET", "/security/policy", token=tokens["admin"])
            assert resp.json()["data"]["pwd_min_length"] == 8, "策略未恢复到 8"
            return ("默认行 8 位/5 次/600s/30 天；PUT 10 生效 → 9 位密码 40001「密码至少 10 位…」"
                    "→ 已恢复 8 且零用户产物")

        check("安全策略生效链（默认 → 10 → 40001 → 恢复，A1③）", _policy_drill)

        # ---- 23. 会话清理 dry-run=执行 + 四表快照 + session.purge 审计（A1④） ----
        def _purge_drill() -> str:
            cur = app_db_cursor()
            cur.execute("SELECT id FROM dbo.sys_user WHERE username = N'admin'")
            admin_id = int(cur.fetchone()[0])
            # 历史标记残留兜底清理（幂等）
            cur.execute("SELECT id FROM dbo.chat_session WHERE title LIKE N'smoke-purge-%'")
            stale = [int(r[0]) for r in cur.fetchall()]
            if stale:
                marks = ",".join(str(s) for s in stale)
                cur.execute(f"DELETE FROM dbo.artifact WHERE session_id IN ({marks})")
                cur.execute(f"DELETE FROM dbo.chat_message WHERE session_id IN ({marks})")
                cur.execute(f"DELETE FROM dbo.chat_session WHERE id IN ({marks})")
            # 预造：2 软删 31 天（各 1 消息，其一附 artifact）+ 1 软删 3 天对照
            now = datetime.utcnow()
            old_ids: List[int] = []
            for idx in (1, 2):
                cur.execute(
                    "INSERT INTO dbo.chat_session (tenant_id, user_id, agent_code, title, "
                    "is_pinned, status, created_at, updated_at) OUTPUT INSERTED.id "
                    "VALUES (1, ?, N'general-agent', ?, 0, N'deleted', ?, ?)",
                    admin_id, f"smoke-purge-old{idx}",
                    now - timedelta(days=31), now - timedelta(days=31))
                sid = int(cur.fetchone()[0])
                old_ids.append(sid)
                cur.execute(
                    "INSERT INTO dbo.chat_message (session_id, seq, role, msg_type, "
                    "content_json, truncated, created_at) "
                    "VALUES (?, 1, N'user', N'text', N'{}', 0, ?)",
                    sid, now - timedelta(days=31))
            cur.execute(
                "INSERT INTO dbo.artifact (tenant_id, session_id, message_id, kind, title, "
                "rows_count, truncated, meta_json, created_by, created_at) "
                "VALUES (1, ?, NULL, N'data_table', N'smoke-purge-artifact', 1, 0, "
                "N'{\"columns\":[],\"rows\":[]}', ?, ?)",
                old_ids[0], admin_id, now - timedelta(days=31))
            cur.execute(
                "INSERT INTO dbo.chat_session (tenant_id, user_id, agent_code, title, "
                "is_pinned, status, created_at, updated_at) OUTPUT INSERTED.id "
                "VALUES (1, ?, N'general-agent', N'smoke-purge-control', 0, N'deleted', ?, ?)",
                admin_id, now - timedelta(days=3), now - timedelta(days=3))
            control_sid = int(cur.fetchone()[0])
            cur.execute(
                "INSERT INTO dbo.chat_message (session_id, seq, role, msg_type, "
                "content_json, truncated, created_at) "
                "VALUES (?, 1, N'user', N'text', N'{}', 0, ?)",
                control_sid, now - timedelta(days=3))
            # 目标集期望（与 _target_sessions 同谓词；retention 读策略行）
            resp = api(client, "GET", "/security/policy", token=tokens["admin"])
            retention = int(resp.json()["data"]["session_retention_days"])
            cutoff = now - timedelta(days=retention)
            cur.execute(
                "SELECT id FROM dbo.chat_session WHERE tenant_id = 1 "
                "AND status = N'deleted' AND updated_at < ?", cutoff)
            target_ids = [int(r[0]) for r in cur.fetchall()]
            assert set(old_ids) <= set(target_ids), "预造超期会话未入目标集"
            cur.execute(
                "SELECT (SELECT COUNT(*) FROM dbo.chat_session),"
                "       (SELECT COUNT(*) FROM dbo.chat_message),"
                "       (SELECT COUNT(*) FROM dbo.artifact),"
                "       (SELECT COUNT(*) FROM dbo.llm_call_log),"
                "       (SELECT COUNT(*) FROM dbo.audit_log)")
            before = [int(v) for v in cur.fetchone()]
            marks = ",".join(str(s) for s in target_ids)
            cur.execute(f"SELECT COUNT(*) FROM dbo.chat_message WHERE session_id IN ({marks})")
            exp_messages = int(cur.fetchone()[0])
            cur.execute(f"SELECT COUNT(*) FROM dbo.artifact WHERE session_id IN ({marks})")
            exp_artifacts = int(cur.fetchone()[0])
            try:
                # dry-run：计数与同谓词直查一致
                resp = api(client, "POST", "/sessions/purge", token=tokens["admin"],
                           json_body={"dry_run": True})
                assert resp.status_code == 200, f"dry-run HTTP {resp.status_code}"
                dry = resp.json()["data"]
                assert dry["dry_run"] is True and dry["retention_days"] == retention
                assert dry["sessions"] == len(target_ids), \
                    f"dry sessions={dry['sessions']} ≠ {len(target_ids)}"
                assert dry["messages"] == exp_messages, \
                    f"dry messages={dry['messages']} ≠ {exp_messages}"
                assert dry["artifacts"] == exp_artifacts, \
                    f"dry artifacts={dry['artifacts']} ≠ {exp_artifacts}"
                # 执行：预告数=实际删除数（共用目标集代码结构保证，A1④）
                resp = api(client, "POST", "/sessions/purge", token=tokens["admin"],
                           json_body={"dry_run": False})
                assert resp.status_code == 200, f"执行 HTTP {resp.status_code}"
                done = resp.json()["data"]
                assert done["dry_run"] is False
                assert (done["sessions"], done["messages"], done["artifacts"]) == (
                    dry["sessions"], dry["messages"], dry["artifacts"]), \
                    f"预告 {dry} ≠ 实际 {done}"
                # 四表快照核验（附录 C.6）：前三表精确减量，llm_call_log 不变，
                # audit_log 恰 +2（dry-run 与执行各落 1 行 session.purge）
                cur.execute(
                    "SELECT (SELECT COUNT(*) FROM dbo.chat_session),"
                    "       (SELECT COUNT(*) FROM dbo.chat_message),"
                    "       (SELECT COUNT(*) FROM dbo.artifact),"
                    "       (SELECT COUNT(*) FROM dbo.llm_call_log),"
                    "       (SELECT COUNT(*) FROM dbo.audit_log)")
                after = [int(v) for v in cur.fetchone()]
                assert after[0] == before[0] - done["sessions"], \
                    f"chat_session {before[0]}→{after[0]}（应 -{done['sessions']}）"
                assert after[1] == before[1] - done["messages"], \
                    f"chat_message {before[1]}→{after[1]}（应 -{done['messages']}）"
                assert after[2] == before[2] - done["artifacts"], \
                    f"artifact {before[2]}→{after[2]}（应 -{done['artifacts']}）"
                assert after[3] == before[3], "llm_call_log 行数变动（红线）"
                assert after[4] == before[4] + 2, \
                    f"audit_log {before[4]}→{after[4]}（应恰 +2 行 session.purge）"
                # 对照会话（软删 3 天）完好
                cur.execute("SELECT COUNT(*) FROM dbo.chat_session WHERE id = ?", control_sid)
                assert cur.fetchone()[0] == 1, "对照会话被误删（active/未超期永不入目标集）"
                # session.purge 审计落库（dry-run 与执行各一行，trigger=manual）
                cur.execute(
                    "SELECT TOP 2 detail_json FROM dbo.audit_log "
                    "WHERE action = N'session.purge' ORDER BY id DESC")
                purge_audits = [json.loads(r[0]) for r in cur.fetchall()]
                assert len(purge_audits) == 2, "session.purge 审计行缺失"
                exec_audit = next(d for d in purge_audits if d["dry_run"] is False)
                assert exec_audit["trigger"] == "manual" \
                    and exec_audit["sessions"] == done["sessions"], \
                    f"执行审计要素异常：{exec_audit}"
            finally:
                # 产物清理：对照会话物理删除（超期会话已被执行清理）
                cur.execute("DELETE FROM dbo.artifact WHERE session_id = ?", control_sid)
                cur.execute("DELETE FROM dbo.chat_message WHERE session_id = ?", control_sid)
                cur.execute("DELETE FROM dbo.chat_session WHERE id = ?", control_sid)
            return (f"dry-run=执行（sessions={done['sessions']} messages={done['messages']} "
                    f"artifacts={done['artifacts']}）；四表快照精确减量、llm_call_log 不变、"
                    f"audit_log +2；对照完好并已清理")

        check("会话清理 dry-run=执行 + 四表快照 + purge 审计（A1④）", _purge_drill)

        # ---- 24. 系统状态快照（字段齐全 + 8 表行数与直查一致，D5-10） ----
        def _system_status() -> str:
            resp = api(client, "GET", "/system/status", token=tokens["admin"])
            assert resp.status_code == 200, f"HTTP {resp.status_code}"
            data = resp.json()["data"]
            for field in ("version", "uptime_seconds", "db", "redis", "tables", "generated_at"):
                assert field in data, f"缺字段 {field}"
            assert data["db"]["status"] == "up" and data["redis"]["status"] == "up", \
                f"db={data['db']} redis={data['redis']}"
            assert isinstance(data["uptime_seconds"], int) and data["uptime_seconds"] >= 0
            expected_tables = ("sys_user", "chat_session", "chat_message", "llm_call_log",
                               "audit_log", "artifact", "sql_template", "security_policy")
            assert set(data["tables"].keys()) == set(expected_tables), \
                f"表清单不符：{sorted(data['tables'].keys())}"
            cur = app_db_cursor()
            for name in expected_tables:
                cur.execute(f"SELECT COUNT(*) FROM dbo.{name}")
                assert data["tables"][name] == int(cur.fetchone()[0]), \
                    f"{name} 行数不一致：{data['tables'][name]}"
            return (f"version={data['version']} uptime={data['uptime_seconds']}s "
                    f"db/redis up；8 表行数与直查逐一相等")

        check("系统状态快照字段齐全 + 8 表行数一致（D5-10）", _system_status)

        # ---- 25. 权限矩阵（demo/无点用户 40301 + r_user 授 stats:read 即时可见后还原，A2） ----
        def _perm_matrix() -> str:
            admin_endpoints = (
                ("GET", "/stats/usage"),
                ("GET", "/audit/logs"),
                ("GET", "/security/policy"),
                ("POST", "/sessions/purge"),
                ("GET", "/system/status"),
            )

            def _assert_all_40301(token: str, who: str) -> None:
                for method, path in admin_endpoints:
                    body = {"dry_run": True} if path == "/sessions/purge" else None
                    resp = api(client, method, path, token=token, json_body=body)
                    assert resp.status_code == 403 and resp.json()["code"] == 40301, \
                        f"{who} 直调 {method} {path}：HTTP {resp.status_code} " \
                        f"code={resp.json().get('code')}（预期 403/40301）"

            _assert_all_40301(tokens["demo"], "demo")
            # 无任何权限点用户（零角色）矩阵行：临时剥离 demo 角色 → 既有 token 即时
            # 40301（权限逐请求库内解析）→ 还原 r_user。全程走既有 API、零产物残留
            # （audit_log FK 下物理删用户不可行，剥角色方案天然无遗留）
            cur0 = app_db_cursor()
            cur0.execute("SELECT id FROM dbo.sys_user WHERE username = N'demo'")
            demo_id = int(cur0.fetchone()[0])
            resp = api(client, "GET", f"/users/{demo_id}", token=tokens["admin"])
            demo_role_ids = sorted(resp.json()["data"]["role_ids"])
            assert demo_role_ids, "demo 应持有 r_user（种子铁律）"
            try:
                resp = api(client, "PUT", f"/users/{demo_id}/roles", token=tokens["admin"],
                           json_body={"role_ids": []})
                assert resp.status_code == 200, f"剥角色失败：{resp.text[:120]}"
                _assert_all_40301(tokens["demo"], "demo(零角色)")
            finally:
                api(client, "PUT", f"/users/{demo_id}/roles", token=tokens["admin"],
                    json_body={"role_ids": demo_role_ids})
            # 还原复核：demo 回到仅有 r_user 的 40301 基线
            resp = api(client, "GET", "/stats/usage", token=tokens["demo"])
            assert resp.status_code == 403 and resp.json()["code"] == 40301, \
                "demo 角色还原异常"
            # r_user 授 stats:read（可授权性实证，走既有角色权限 API；授权后还原）
            resp = api(client, "GET", "/roles", token=tokens["admin"])
            r_user = next(r for r in resp.json()["data"]["items"] if r["code"] == "r_user")
            original_perm_ids = sorted(r_user["permission_ids"])
            resp = api(client, "GET", "/permissions", token=tokens["admin"])
            stats_perm_id = next(
                p["id"] for p in resp.json()["data"]["items"] if p["code"] == "stats:read")
            assert stats_perm_id not in original_perm_ids, "r_user 不应预持 stats:read（种子铁律）"
            try:
                resp = api(client, "PUT", f"/roles/{r_user['id']}/permissions",
                           token=tokens["admin"],
                           json_body={"permission_ids": original_perm_ids + [stats_perm_id]})
                assert resp.status_code == 200, f"授权失败：{resp.text[:120]}"
                # demo 即时可见（无需重新登录，权限逐请求库内解析）
                resp = api(client, "GET", "/stats/usage", token=tokens["demo"])
                assert resp.status_code == 200 and resp.json()["code"] == 0, \
                    f"授权后 demo 仍不可见：HTTP {resp.status_code}"
                assert resp.json()["data"]["summary"]["calls"] >= 0
            finally:
                api(client, "PUT", f"/roles/{r_user['id']}/permissions",
                    token=tokens["admin"],
                    json_body={"permission_ids": original_perm_ids})
            # 还原复核：demo 回到 40301
            resp = api(client, "GET", "/stats/usage", token=tokens["demo"])
            assert resp.status_code == 403 and resp.json()["code"] == 40301, \
                "r_user 权限还原后 demo 仍可见 stats"
            return ("demo 5 接口全 40301；demo 剥零角色后 5 接口全 40301（还原复核过，零产物）；"
                    "r_user 授 stats:read demo 即时 200 → 还原后即时回 40301")

        check("权限矩阵（40301 直调 + r_user 可授权性实证后还原，A2）", _perm_matrix)

        # ---- 26. R5-13 live 复核（PUT /roles 带 permission_ids → 40001） ----
        def _r513_live() -> str:
            resp = api(client, "GET", "/roles", token=tokens["admin"])
            r_user = next(r for r in resp.json()["data"]["items"] if r["code"] == "r_user")
            resp = api(client, "PUT", f"/roles/{r_user['id']}", token=tokens["admin"],
                       json_body={"name": "业务用户", "permission_ids": [1, 2]})
            assert resp.status_code == 400 and resp.json()["code"] == 40001, \
                f"HTTP {resp.status_code} code={resp.json().get('code')}（预期 400/40001）"
            return "PUT /roles/{id} 携带 permission_ids → 400/40001（extra='forbid' live 形态）"

        check("R5-13 live 复核（PUT /roles 带 permission_ids 40001）", _r513_live)

        # ==================== 迭代 6 用例组（应用发布 / 定时任务 / 身份边界 / 对账复核） ====================

        # 迭代 6 组前复位限流滑窗（高频管理接口连打）；审计水位线用于本组产物精确清理
        clear_rate_limit_keys()
        cur_mark = app_db_cursor()
        cur_mark.execute("SELECT ISNULL(MAX(id), 0) FROM dbo.audit_log")
        audit_mark_iter6 = int(cur_mark.fetchone()[0])

        def _iter6_audit_cleanup() -> None:
            """本组产生的 agent.*/app.*/task.* 审计按水位线物理清理（冒烟产物零残留）。"""
            cur = app_db_cursor()
            cur.execute(
                "DELETE FROM dbo.audit_log WHERE id > ? AND (action LIKE N'agent.%' "
                "OR action LIKE N'app.%' OR action LIKE N'task.%')",
                audit_mark_iter6,
            )

        def _redis_get(key: str) -> Optional[str]:
            import redis as _redis

            client_r = _redis.Redis.from_url(REDIS_URL, decode_responses=True, socket_timeout=3)
            return client_r.get(key)

        def _redis_count(key: str) -> int:
            """滑窗桶计数（D6-9 场景专用）：限流器为 zset 滑窗（zadd/zcard，
            用 GET 读会 WRONGTYPE——run5 实测）；键不存在视为 0。"""
            import redis as _redis

            client_r = _redis.Redis.from_url(REDIS_URL, decode_responses=True, socket_timeout=3)
            if not client_r.exists(key):
                return 0
            return int(client_r.zcard(key))

        # ---- 27. demo 直调 agents/apps/tasks 管理接口全 40301（A2① 权限边界） ----
        def _demo_manage_matrix() -> str:
            cases = [
                ("GET", "/agents", None), ("POST", "/agents", {"code": "x", "name": "x",
                 "system_prompt": "x"}),
                ("PUT", "/agents/1", {"name": "x", "system_prompt": "x"}),
                ("POST", "/agents/1/publish", None), ("GET", "/agents/1/versions", None),
                ("GET", "/apps", None), ("POST", "/apps", {"agent_code": "x", "category_id": 1}),
                ("PUT", "/apps/1", {"category_id": 1}), ("POST", "/apps/1/publish", None),
                ("POST", "/apps/1/offline", None),
                ("GET", "/tasks", None), ("POST", "/tasks", {"name": "x", "app_entry_id": 1,
                 "input_text": "x", "schedule_type": "daily", "schedule_json": {"time": "08:00"}}),
                ("GET", "/tasks/1", None), ("PUT", "/tasks/1", {"name": "x", "app_entry_id": 1,
                 "input_text": "x", "schedule_type": "daily", "schedule_json": {"time": "08:00"}}),
                ("POST", "/tasks/1/toggle", {"enabled": True}), ("DELETE", "/tasks/1", None),
                ("POST", "/tasks/1/run", None), ("GET", "/tasks/1/runs", None),
            ]
            for method, path, body in cases:
                resp = api(client, method, path, token=tokens["demo"], json_body=body)
                assert resp.status_code == 403 and resp.json()["code"] == 40301, \
                    f"demo 直调 {method} {path}：HTTP {resp.status_code} code={resp.json().get('code')}"
            # 目录 snapshot 无 dev-agents/dev-cron（demo dev 面板空，既有断言延伸）
            data = _catalog("demo")
            menu_codes = {m["code"] for s in data["dev_panel"]["sections"] for m in s["menus"]}
            assert "dev-agents" not in menu_codes and "dev-cron" not in menu_codes
            return "agents×5 + apps×5 + tasks×8 直调全 403/40301；demo 目录无 dev-agents/dev-cron"

        check("demo 直调 agents/apps/tasks 全 40301 + 目录无管理菜单（A2①）", _demo_manage_matrix)

        # ---- 28. 应用发布全链（建→改→v2 快照→发布→demo 可见可聊→下线 40304）+ 可见性三模式 ----
        def _app_publish_chain() -> str:
            cur = app_db_cursor()
            # 建智能体（v1 快照）→ PUT 改提示词（v2 快照与库核验一致）
            resp = api(client, "POST", "/agents", token=tokens["admin"], json_body={
                "code": "smoke-agent", "name": "冒烟智能体", "system_prompt": "你是冒烟助手 v1",
            })
            assert resp.status_code == 200, f"建智能体失败：{resp.text[:200]}"
            agent_id = resp.json()["data"]["id"]
            try:
                resp = api(client, "PUT", f"/agents/{agent_id}", token=tokens["admin"],
                           json_body={"name": "冒烟智能体", "system_prompt": "你是冒烟助手 v2",
                                      "change_note": "冒烟改提示词"})
                assert resp.status_code == 200, f"改提示词失败：{resp.text[:200]}"
                assert resp.json()["data"]["version"] == 2
                cur.execute(
                    "SELECT definition_json FROM dbo.agent_version WHERE agent_id = ? AND version = 2",
                    agent_id)
                snap = json.loads(cur.fetchone()[0])
                assert "你是冒烟助手 v2" in snap["system_prompt"], "v2 快照与库核验不符"
                # 发布为应用（仓储物流类 + 3 预置提示词 + 指定 r_admin 可见→demo 不可见）
                cur.execute("SELECT id FROM dbo.app_category WHERE code = N'cangchu'")
                category_id = int(cur.fetchone()[0])
                cur.execute("SELECT id FROM dbo.sys_role WHERE code = N'r_admin'")
                r_admin_id = int(cur.fetchone()[0])
                api(client, "POST", f"/agents/{agent_id}/publish", token=tokens["admin"])
                resp = api(client, "POST", "/apps", token=tokens["admin"], json_body={
                    "agent_code": "smoke-agent", "category_id": category_id,
                    "display_name": "冒烟应用", "welcome_prompt": "欢迎语覆盖",
                    "preset_prompts": ["预置一", "预置二", "预置三"],
                    "visibility": {"mode": "roles", "role_ids": [r_admin_id]},
                })
                assert resp.status_code == 200, f"发布为应用失败：{resp.text[:200]}"
                entry_id = resp.json()["data"]["id"]
                api(client, "POST", f"/apps/{entry_id}/publish", token=tokens["admin"])
                # 可见性 roles[r_admin]：demo 目录无卡片；改 all 后出现（覆盖语义字段下发）
                demo_entries = [
                    e for c in _catalog("demo")["app_panel"]["categories"] for e in c["entries"]
                ]
                assert all(e["agent_code"] != "smoke-agent" for e in demo_entries), \
                    "roles[r_admin] 应用对 demo 泄露"
                resp = api(client, "PUT", f"/apps/{entry_id}", token=tokens["admin"], json_body={
                    "agent_code": "smoke-agent",
                    "category_id": category_id, "display_name": "冒烟应用",
                    "welcome_prompt": "欢迎语覆盖",
                    "preset_prompts": ["预置一", "预置二", "预置三"],
                    "visibility": {"mode": "all"},
                })
                assert resp.status_code == 200, f"改可见性失败：{resp.text[:200]}"
                demo_entry = next(
                    e for c in _catalog("demo")["app_panel"]["categories"] for e in c["entries"]
                    if e["agent_code"] == "smoke-agent")
                assert demo_entry["name"] == "冒烟应用"      # 目录下发字段名=name（覆盖语义）
                assert demo_entry["welcome_prompt"] == "欢迎语覆盖"
                assert len(demo_entry["preset_prompts"]) == 3
                # 点开即聊（entry_id 上下文；chips 点击直接发送由前端 T04 覆盖）
                events, _ = sse_chat(client, tokens["demo"], {
                    "session_id": None, "agent_code": "smoke-agent", "entry_id": entry_id,
                    "input": "预置一",
                })
                dones = [d for k, d in events if k == "done"]
                assert dones, f"demo 聊冒烟应用失败：{events[-1] if events else None}"
                api(client, "DELETE", f"/chat/sessions/{dones[0]['session_id']}",
                    token=tokens["demo"])
                # 下线：demo 目录卡片消失 + 新会话 40304
                api(client, "POST", f"/apps/{entry_id}/offline", token=tokens["admin"])
                demo_entries = [
                    e for c in _catalog("demo")["app_panel"]["categories"] for e in c["entries"]
                ]
                assert all(e["agent_code"] != "smoke-agent" for e in demo_entries), \
                    "下线后 demo 目录仍有卡片"
                resp = api(client, "POST", "/chat/completions", token=tokens["demo"],
                           json_body={"agent_code": "smoke-agent", "input": "在吗"})
                assert resp.status_code == 403 and resp.json()["code"] == 40304, \
                    f"下线后新会话未 40304：{resp.status_code} {resp.text[:120]}"
            finally:
                cur.execute("DELETE FROM dbo.app_entry WHERE agent_code = N'smoke-agent'")
                cur.execute(
                    "DELETE av FROM dbo.agent_version av "
                    "JOIN dbo.agent a ON a.id = av.agent_id WHERE a.code = N'smoke-agent'")
                cur.execute("DELETE FROM dbo.agent WHERE code = N'smoke-agent'")
            return ("v2 快照库核验一致；roles[r_admin] demo 不可见→改 all 可见（覆盖语义三字段下发）；"
                    "demo 点开即聊→下线卡片消失+新会话 40304；产物已清理")

        check("应用发布全链 + 可见性三模式（A1②④/A2③）", _app_publish_chain)

        # ---- 29. 种子收料跟踪助手 demo 可见可聊（A1⑤；拍板③双轨书面注明） ----
        def _seed_receive_tracking_chat() -> str:
            entry = next(
                (e for c in _catalog("demo")["app_panel"]["categories"] for e in c["entries"]
                 if e["agent_code"] == "receive-tracking"), None)
            assert entry is not None, "demo 目录无收料跟踪助手卡片"
            events, _ = sse_chat(client, tokens["demo"], {
                "session_id": None, "agent_code": "receive-tracking",
                "entry_id": entry["entry_id"], "input": "查一下 8 月的收料记录",
            })
            kinds = {k for k, _ in events}
            dones = [d for k, d in events if k == "done"]
            assert dones, "收料助手对话未收尾"
            # demo 无 datasource:read（拍板①顺延）：零工具事件；工具链出表格卡由 admin
            # 既有用例覆盖（拍板③：v_agent_receive_tracking 未就位以 v_agent_smoke 等价）
            assert "tool_start" not in kinds and "artifact" not in kinds
            api(client, "DELETE", f"/chat/sessions/{dones[0]['session_id']}",
                token=tokens["demo"])
            if args.mock_llm:
                return "demo 可见可聊 + 零工具事件（mock 离线口径；引导语由真实模式断言）"
            text = "".join(d.get("content", "") for k, d in events if k == "delta")
            assert "未开通数据查询权限" in text, f"引导语缺失：{text[:100]}"
            return ("demo 目录卡片在架可聊；零工具事件+引导语命中"
                    "（双轨：v_agent_smoke 等价，待 v_agent_receive_tracking 就位复验）")

        check("种子收料跟踪助手 demo 可见可聊（A1⑤/拍板③）", _seed_receive_tracking_chat)

        # ---- 30. 撤点即时性（r_user 授 task:manage → 建任务 → 撤点旧 token 即 40301，D6-15） ----
        def _task_perm_revoke_immediate() -> str:
            resp = api(client, "GET", "/roles", token=tokens["admin"])
            r_user = next(r for r in resp.json()["data"]["items"] if r["code"] == "r_user")
            original = sorted(r_user["permission_ids"])
            resp = api(client, "GET", "/permissions", token=tokens["admin"])
            task_perm_id = next(
                p["id"] for p in resp.json()["data"]["items"] if p["code"] == "task:manage")
            assert task_perm_id not in original, "r_user 不应预持 task:manage（种子铁律）"
            task_id = None
            try:
                resp = api(client, "PUT", f"/roles/{r_user['id']}/permissions",
                           token=tokens["admin"],
                           json_body={"permission_ids": original + [task_perm_id]})
                assert resp.status_code == 200, f"授权失败：{resp.text[:120]}"
                # 旧 token 即时生效（逐请求库内装配）：目录出现 dev-cron + 建任务成功
                menu_codes = {m["code"] for s in _catalog("demo")["dev_panel"]["sections"]
                              for m in s["menus"]}
                assert "dev-cron" in menu_codes, "授权后 demo 目录无 dev-cron"
                cur = app_db_cursor()
                cur.execute(
                    "SELECT TOP 1 id FROM dbo.app_entry WHERE agent_code = N'receive-tracking' "
                    "AND publish_status = 'published'")
                entry_id = int(cur.fetchone()[0])
                resp = api(client, "POST", "/tasks", token=tokens["demo"], json_body={
                    "name": "smoke-撤点任务", "app_entry_id": entry_id, "input_text": "x",
                    "schedule_type": "daily", "schedule_json": {"time": "08:00"},
                    "enabled": False,
                })
                assert resp.status_code == 200, f"授权后建任务失败：{resp.text[:200]}"
                task_id = resp.json()["data"]["id"]
            finally:
                api(client, "PUT", f"/roles/{r_user['id']}/permissions",
                    token=tokens["admin"], json_body={"permission_ids": original})
            # 撤点后旧 token 直调即 40301（无需重新登录，窗口外零残留权限）
            resp = api(client, "POST", "/tasks", token=tokens["demo"], json_body={
                "name": "x", "app_entry_id": 1, "input_text": "x",
                "schedule_type": "daily", "schedule_json": {"time": "08:00"}})
            assert resp.status_code == 403 and resp.json()["code"] == 40301, \
                f"撤点后旧 token 未 40301：{resp.status_code} {resp.text[:120]}"
            resp = api(client, "GET", "/tasks", token=tokens["demo"])
            assert resp.status_code == 403 and resp.json()["code"] == 40301
            if task_id is not None:
                cur = app_db_cursor()
                cur.execute("DELETE FROM dbo.job_task WHERE id = ?", task_id)
            return ("授权后旧 token 即时见 dev-cron+建任务成功；撤点后旧 token 直调即 40301"
                    "（认证仍过、权限即撤）；demo 任务已清理")

        check("撤点即时性（授→建→撤→旧 token 40301，A2②/D6-15）", _task_perm_revoke_immediate)

        # ---- 31. 任务全链（建→手动运行→历史→删除留史）+ 第 21 个 40001 ----
        def _task_full_chain() -> str:
            cur = app_db_cursor()
            cur.execute(
                "SELECT TOP 1 id FROM dbo.app_entry WHERE agent_code = N'receive-tracking' "
                "AND publish_status = 'published'")
            entry_id = int(cur.fetchone()[0])
            resp = api(client, "POST", "/tasks", token=tokens["admin"], json_body={
                "name": "smoke-全链任务", "app_entry_id": entry_id,
                "input_text": "用一句话回答：今天星期几", "schedule_type": "interval_hours",
                "schedule_json": {"hours": 4}, "enabled": True,
            })
            assert resp.status_code == 200, f"建任务失败：{resp.text[:200]}"
            task_id = resp.json()["data"]["id"]
            assert resp.json()["data"]["next_run_at"] is not None
            try:
                resp = api(client, "POST", f"/tasks/{task_id}/run", token=tokens["admin"])
                assert resp.status_code == 200, f"手动运行失败：{resp.text[:200]}"
                run_id = resp.json()["data"]["run_id"]
                deadline = time.monotonic() + 180
                while time.monotonic() < deadline:
                    cur.execute("SELECT status FROM dbo.task_run WHERE id = ?", run_id)
                    status = cur.fetchone()[0]
                    if status != "running":
                        break
                    time.sleep(3)
                assert status == "success", f"手动运行终态={status}"
                cur.execute("SELECT [trigger], session_id FROM dbo.task_run WHERE id = ?", run_id)
                trig, sid = cur.fetchone()
                assert trig == "manual"
                cur.execute("SELECT source FROM dbo.chat_session WHERE id = ?", sid)
                assert cur.fetchone()[0] == "task", "系统会话 source 非 task"
                # 历史分页首行即本次运行
                resp = api(client, "GET", f"/tasks/{task_id}/runs", token=tokens["admin"])
                data = resp.json()["data"]
                assert data["total"] == 1 and data["items"][0]["id"] == run_id
                assert data["items"][0]["tokens_in"] is not None
                # 删除留史：定义硬删、task_run 保留（D6-16）
                resp = api(client, "DELETE", f"/tasks/{task_id}", token=tokens["admin"])
                assert resp.status_code == 200
                cur.execute("SELECT COUNT(*) FROM dbo.job_task WHERE id = ?", task_id)
                assert cur.fetchone()[0] == 0
                cur.execute("SELECT COUNT(*) FROM dbo.task_run WHERE job_task_id = ?", task_id)
                assert cur.fetchone()[0] == 1, "删除后运行历史未保留"
            finally:
                cur.execute("SELECT session_id FROM dbo.task_run WHERE job_task_id = ?", task_id)
                sids = [int(r[0]) for r in cur.fetchall() if r[0] is not None]
                for sid in sids:
                    cur.execute("DELETE FROM dbo.artifact WHERE session_id = ?", sid)
                    cur.execute("DELETE FROM dbo.llm_call_log WHERE session_id = ?", sid)
                    cur.execute("DELETE FROM dbo.chat_message WHERE session_id = ?", sid)
                    cur.execute("DELETE FROM dbo.chat_session WHERE id = ?", sid)
                cur.execute("DELETE FROM dbo.task_run WHERE job_task_id = ?", task_id)
                cur.execute("DELETE FROM dbo.job_task WHERE id = ?", task_id)
            return ("建（next_run 回写）→手动运行 success（trigger=manual+会话 source='task'）"
                    "→历史首行对齐→删除留史（task_run 保留）；产物已清理")

        check("任务全链（建/手动运行/历史/删除留史，A3）", _task_full_chain)

        def _task_limit_21st() -> str:
            cur = app_db_cursor()
            cur.execute("SELECT id FROM dbo.sys_user WHERE username = N'admin'")
            admin_id = int(cur.fetchone()[0])
            cur.execute(
                "SELECT TOP 1 id FROM dbo.app_entry WHERE agent_code = N'receive-tracking' "
                "AND publish_status = 'published'")
            entry_id = int(cur.fetchone()[0])
            for idx in range(20):
                cur.execute(
                    "INSERT INTO dbo.job_task (tenant_id, name, agent_code, app_entry_id, "
                    "input_text, schedule_type, schedule_json, enabled, owner_user_id, "
                    "created_at, updated_at) "
                    "VALUES (1, ?, N'receive-tracking', ?, N'x', N'daily', "
                    "N'{\"time\":\"08:00\"}', 1, ?, SYSUTCDATETIME(), SYSUTCDATETIME())",
                    f"smoke-limit-{idx:02d}", entry_id, admin_id)
            try:
                resp = api(client, "POST", "/tasks", token=tokens["admin"], json_body={
                    "name": "smoke-limit-21", "app_entry_id": entry_id, "input_text": "x",
                    "schedule_type": "daily", "schedule_json": {"time": "08:00"},
                    "enabled": True})
                assert resp.status_code == 400 and resp.json()["code"] == 40001, \
                    f"第 21 个未 40001：{resp.status_code}"
                assert resp.json()["message"] == "启用中的任务已达上限 20 个，请先停用部分任务"
            finally:
                cur.execute("DELETE FROM dbo.job_task WHERE name LIKE N'smoke-limit-%'")
            return "SQL 造 20 启用 → 第 21 个 400/40001 文案精确命中；20 行已清理"

        check("启用上限第 21 个 40001（约定 43）", _task_limit_21st)

        # ---- 32. owner 撤点退化（撤 datasource:read → 运行 success 且会话零 tool 行，A2④） ----
        def _owner_revoke_degrades() -> str:
            # 主体改用 demo/r_user（r_admin 权限矩阵受 40303 保护不可改，run5 实测撤点被拒）：
            # r_user 先授 datasource:read+task:manage（demo 建任务且工具可用），
            # 再单撤 datasource:read（保留 task:manage 以便手动运行）→ owner 实时权限退化。
            clear_rate_limit_keys()  # run7：前序场景挤满滑窗桶致本场景 42901 假败
            resp = api(client, "GET", "/roles", token=tokens["admin"])
            r_user = next(r for r in resp.json()["data"]["items"] if r["code"] == "r_user")
            original = sorted(r_user["permission_ids"])
            resp = api(client, "GET", "/permissions", token=tokens["admin"])
            perms = {p["code"]: p["id"] for p in resp.json()["data"]["items"]}
            ds_perm_id = perms["datasource:read"]
            tm_perm_id = perms["task:manage"]
            cur = app_db_cursor()
            cur.execute(
                "SELECT TOP 1 id FROM dbo.app_entry WHERE agent_code = N'receive-tracking' "
                "AND publish_status = 'published'")
            entry_id = int(cur.fetchone()[0])
            task_id = None
            run_id = None
            try:
                resp = api(client, "PUT", f"/roles/{r_user['id']}/permissions",
                           token=tokens["admin"],
                           json_body={"permission_ids": original + [ds_perm_id, tm_perm_id]})
                assert resp.status_code == 200, f"授点失败：{resp.text[:160]}"
                resp = api(client, "POST", "/tasks", token=tokens["demo"], json_body={
                    "name": "smoke-退化任务", "app_entry_id": entry_id,
                    "input_text": "查一下收料记录", "schedule_type": "daily",
                    "schedule_json": {"time": "08:00"}, "enabled": False,
                })
                assert resp.status_code == 200, f"建任务失败：{resp.text[:200]}"
                task_id = resp.json()["data"]["id"]
                resp = api(client, "PUT", f"/roles/{r_user['id']}/permissions",
                           token=tokens["admin"],
                           json_body={"permission_ids": original + [tm_perm_id]})
                assert resp.status_code == 200, "撤点失败"
                resp = api(client, "POST", f"/tasks/{task_id}/run", token=tokens["demo"])
                assert resp.status_code == 200, f"手动运行失败：{resp.text[:200]}"
                run_id = resp.json()["data"]["run_id"]
                deadline = time.monotonic() + 180
                while time.monotonic() < deadline:
                    cur.execute("SELECT status, session_id FROM dbo.task_run WHERE id = ?", run_id)
                    status, sid = cur.fetchone()
                    if status != "running":
                        break
                    time.sleep(3)
                assert status == "success", f"撤点后运行终态={status}（应 success 退化纯对话）"
                cur.execute(
                    "SELECT COUNT(*) FROM dbo.chat_message WHERE session_id = ? "
                    "AND role = 'tool'", sid)
                assert cur.fetchone()[0] == 0, "撤点后会话出现 tool 行（C.2.3 红线）"
            finally:
                api(client, "PUT", f"/roles/{r_user['id']}/permissions",
                    token=tokens["admin"], json_body={"permission_ids": original})
                if run_id is not None:
                    cur.execute("SELECT session_id FROM dbo.task_run WHERE id = ?", run_id)
                    row = cur.fetchone()
                    if row and row[0] is not None:
                        sid = int(row[0])
                        cur.execute("DELETE FROM dbo.artifact WHERE session_id = ?", sid)
                        cur.execute("DELETE FROM dbo.llm_call_log WHERE session_id = ?", sid)
                        cur.execute("DELETE FROM dbo.chat_message WHERE session_id = ?", sid)
                        cur.execute("DELETE FROM dbo.chat_session WHERE id = ?", sid)
                if task_id is not None:
                    cur.execute("DELETE FROM dbo.task_run WHERE job_task_id = ?", task_id)
                    cur.execute("DELETE FROM dbo.job_task WHERE id = ?", task_id)
            # 还原复核：r_user 回种子基线（menu:app/agent:chat 两点）
            resp = api(client, "GET", "/roles", token=tokens["admin"])
            r_user2 = next(r for r in resp.json()["data"]["items"] if r["code"] == "r_user")
            assert sorted(r_user2["permission_ids"]) == original, "r_user 权限还原失败"
            return ("r_user 授点后撤 datasource:read → demo 任务运行 success + 会话零 tool 行"
                    "（不报错不造假数）；还原复核过；产物已清理")

        check("owner 撤点退化（零 tool 行 + success，A2④/C.2.3）", _owner_revoke_degrades)

        # ---- 33. owner 停用联动（到点触发自动 enabled=0+owner_disabled 且无 run，A2④/D6-8） ----
        def _owner_disabled_auto_disable() -> str:
            clear_rate_limit_keys()  # run7：前序场景挤满滑窗桶致 demo 建任务 42901 假败
            resp = api(client, "GET", "/roles", token=tokens["admin"])
            r_user = next(r for r in resp.json()["data"]["items"] if r["code"] == "r_user")
            original = sorted(r_user["permission_ids"])
            resp = api(client, "GET", "/permissions", token=tokens["admin"])
            task_perm_id = next(
                p["id"] for p in resp.json()["data"]["items"] if p["code"] == "task:manage")
            cur = app_db_cursor()
            cur.execute("SELECT id FROM dbo.sys_user WHERE username = N'demo'")
            demo_id = int(cur.fetchone()[0])
            task_id = None
            try:
                api(client, "PUT", f"/roles/{r_user['id']}/permissions",
                    token=tokens["admin"],
                    json_body={"permission_ids": original + [task_perm_id]})
                cur.execute(
                    "SELECT TOP 1 id FROM dbo.app_entry WHERE agent_code = N'receive-tracking' "
                    "AND publish_status = 'published'")
                entry_id = int(cur.fetchone()[0])
                target = datetime.now() + timedelta(minutes=2)
                resp = api(client, "POST", "/tasks", token=tokens["demo"], json_body={
                    "name": "smoke-owner停用", "app_entry_id": entry_id, "input_text": "x",
                    "schedule_type": "daily",
                    "schedule_json": {"time": target.strftime("%H:%M")}, "enabled": True,
                })
                assert resp.status_code == 200, f"demo 建任务失败：{resp.text[:200]}"
                task_id = resp.json()["data"]["id"]
                # 停用 demo（owner）；到点触发时惰性判定 → 自动停用不产生 run
                resp = api(client, "PUT", f"/users/{demo_id}", token=tokens["admin"],
                           json_body={"status": "disabled"})
                assert resp.status_code == 200, f"停用 demo 失败：{resp.text[:200]}"
                deadline = time.monotonic() + (target - datetime.now()).total_seconds() + 120
                disabled_reason = None
                while time.monotonic() < deadline:
                    cur.execute(
                        "SELECT enabled, disabled_reason FROM dbo.job_task WHERE id = ?", task_id)
                    enabled, disabled_reason = cur.fetchone()
                    if not enabled:
                        break
                    time.sleep(5)
                assert not enabled, "owner 停用后任务未在到点触发时自动停用"
                assert disabled_reason == "owner_disabled", f"disabled_reason={disabled_reason}"
                cur.execute("SELECT COUNT(*) FROM dbo.task_run WHERE job_task_id = ?", task_id)
                assert cur.fetchone()[0] == 0, "owner 停用后仍产生运行记录（红线）"
                # 审计 task.toggle operator='system' 留痕
                cur.execute(
                    "SELECT COUNT(*) FROM dbo.audit_log WHERE action = N'task.toggle' "
                    "AND target = ? AND detail_json LIKE N'%owner_disabled%'",
                    f"task:{task_id}")
                assert cur.fetchone()[0] == 1, "联动停用审计缺失"
            finally:
                api(client, "PUT", f"/users/{demo_id}", token=tokens["admin"],
                    json_body={"status": "active"})
                api(client, "PUT", f"/roles/{r_user['id']}/permissions",
                    token=tokens["admin"], json_body={"permission_ids": original})
                if task_id is not None:
                    cur.execute("DELETE FROM dbo.task_run WHERE job_task_id = ?", task_id)
                    cur.execute("DELETE FROM dbo.job_task WHERE id = ?", task_id)
            return ("demo 建 daily+2min 任务后停用 demo → 到点触发惰性判定自动 enabled=0+"
                    "disabled_reason='owner_disabled'+零 run+审计 operator='system'；"
                    "demo 已恢复 active、角色已还原、任务已清理")

        check("owner 停用联动自动停用（无 run + 审计，A2④/D6-8）", _owner_disabled_auto_disable)

        # ---- 34. 限流窗隔离（任务执行期间通用桶零扣减 + demo 对话桶只计对话，A2⑥/D6-9） ----
        def _rate_limit_isolation() -> str:
            clear_rate_limit_keys()
            cur = app_db_cursor()
            cur.execute("SELECT id FROM dbo.sys_user WHERE username = N'admin'")
            admin_id = int(cur.fetchone()[0])
            cur.execute("SELECT id FROM dbo.sys_user WHERE username = N'demo'")
            demo_id = int(cur.fetchone()[0])
            cur.execute(
                "SELECT TOP 1 id FROM dbo.app_entry WHERE agent_code = N'receive-tracking' "
                "AND publish_status = 'published'")
            entry_id = int(cur.fetchone()[0])
            resp = api(client, "POST", "/tasks", token=tokens["admin"], json_body={
                "name": "smoke-限流任务", "app_entry_id": entry_id,
                "input_text": "用三句话介绍智能制造", "schedule_type": "daily",
                "schedule_json": {"time": "08:00"}, "enabled": False,
            })
            assert resp.status_code == 200
            task_id = resp.json()["data"]["id"]
            try:
                resp = api(client, "POST", f"/tasks/{task_id}/run", token=tokens["admin"])
                assert resp.status_code == 200
                run_id = resp.json()["data"]["run_id"]
                # run 请求本身计 1 次通用桶；此后任务执行（进程内管线）期间零扣减
                v0 = _redis_count(f"rl:api:{admin_id}")
                deadline = time.monotonic() + 180
                while time.monotonic() < deadline:
                    cur.execute("SELECT status FROM dbo.task_run WHERE id = ?", run_id)
                    if cur.fetchone()[0] != "running":
                        break
                    time.sleep(3)
                v1 = _redis_count(f"rl:api:{admin_id}")
                # 滑窗 60s 老化只减不增：执行零扣减 ⇒ v1 ≤ v0（等值断言会被长任务老化误伤）
                assert v1 <= v0, f"任务执行期间通用桶被扣减：{v0}→{v1}（D6-9 红线）"
                # demo 对话独立桶只计对话（3 发 3 计，无 429）
                for idx in range(3):
                    events, _ = sse_chat(client, tokens["demo"], {
                        "session_id": None, "agent_code": "general-agent",
                        "input": f"限流隔离验证 {idx}，简短回答",
                    })
                    dones = [d for k, d in events if k == "done"]
                    assert dones, f"demo 第 {idx} 发未收尾"
                    api(client, "DELETE", f"/chat/sessions/{dones[0]['session_id']}",
                        token=tokens["demo"])
                chat_count = _redis_count(f"rl:chat:{demo_id}")
                assert chat_count == 3, f"demo 对话桶计数={chat_count}（应恰 3）"
            finally:
                cur.execute("SELECT session_id FROM dbo.task_run WHERE job_task_id = ?", task_id)
                for (sid,) in [r for r in cur.fetchall() if r[0] is not None]:
                    cur.execute("DELETE FROM dbo.artifact WHERE session_id = ?", sid)
                    cur.execute("DELETE FROM dbo.llm_call_log WHERE session_id = ?", sid)
                    cur.execute("DELETE FROM dbo.chat_message WHERE session_id = ?", sid)
                    cur.execute("DELETE FROM dbo.chat_session WHERE id = ?", sid)
                cur.execute("DELETE FROM dbo.task_run WHERE job_task_id = ?", task_id)
                cur.execute("DELETE FROM dbo.job_task WHERE id = ?", task_id)
            return ("任务执行全程通用桶 v0==v1 零扣减（任务不过 HTTP 中间件）；"
                    "demo 3 发对话桶恰计 3 无 429；产物已清理")

        check("限流窗隔离（执行零扣减 + 对话桶独立，A2⑥/D6-9）", _rate_limit_isolation)

        # ---- 35. 敏感串扫描（tasks 响应/审计/task_run.error_summary 凭据 0 命中，T05 验收 3） ----
        def _sensitive_scan_iter6() -> str:
            probes = ["PWD=", "Encrypt=", "ODBC Driver", "TrustServerCertificate",
                      "Traceback (most recent call last)"]
            if ERP_PASSWORD:
                probes.append(ERP_PASSWORD)
            resp = api(client, "GET", "/tasks", token=tokens["admin"])
            assert resp.status_code == 200
            for probe in probes:
                assert probe not in resp.text, f"tasks 列表响应命中敏感串：{probe[:12]}"
            cur = app_db_cursor()
            for probe in probes:
                cur.execute(
                    "SELECT COUNT(*) FROM dbo.task_run WHERE error_summary LIKE N'%' + ? + N'%'",
                    probe)
                assert cur.fetchone()[0] == 0, f"task_run.error_summary 命中：{probe[:12]}"
                cur.execute(
                    "SELECT COUNT(*) FROM dbo.audit_log WHERE action LIKE N'task.%' "
                    "AND detail_json LIKE N'%' + ? + N'%'", probe)
                assert cur.fetchone()[0] == 0, f"task.* 审计命中：{probe[:12]}"
            return ("tasks 响应 + task_run.error_summary + task.* 审计对凭据/连接串/堆栈 "
                    f"{len(probes)} 探针全 0 命中")

        check("敏感串扫描（tasks/审计/error_summary，T05 验收 3）", _sensitive_scan_iter6)

        # ================================================================
        # 迭代 7 知识库 RAG 用例组（T06；A1 闭环 / A2 权限矩阵主证据）
        # ================================================================
        iter7_start = datetime.utcnow()

        def _kb_upload(base_id: int, fname: str, data: bytes) -> httpx.Response:
            return client.post(
                f"/api/v1/kb/bases/{base_id}/docs",
                files={"file": (fname, data, "application/octet-stream")},
                headers={"Authorization": f"Bearer {tokens['admin']}"},
                timeout=httpx.Timeout(120.0))

        def _kb_wait_terminal(cur: pyodbc.Cursor, base_id: int, timeout_s: int = 420) -> Dict[str, int]:
            """轮询库内文档全部进入终态（done/failed/blocked_model），返回 {status: count}。"""
            states: Dict[str, int] = {}
            deadline = time.monotonic() + timeout_s
            while time.monotonic() < deadline:
                cur.execute(
                    "SELECT parse_status, COUNT(*) FROM dbo.kb_doc WHERE base_id = ? "
                    "GROUP BY parse_status", base_id)
                states = {r[0]: int(r[1]) for r in cur.fetchall()}
                if states and all(k in ("done", "failed", "blocked_model") for k in states):
                    return states
                time.sleep(3)
            raise AssertionError(f"管道处理超时（{timeout_s}s）：{states}")

        def _kb_last_assistant_meta(cur: pyodbc.Cursor, session_id: int) -> Optional[dict]:
            cur.execute(
                "SELECT TOP 1 meta_json FROM dbo.chat_message WHERE session_id = ? "
                "AND role = N'assistant' ORDER BY id DESC", session_id)
            row = cur.fetchone()
            return json.loads(row[0]) if row and row[0] else None

        # ---- 36. demo 直调 /api/v1/kb/* 全 40301 + 目录 snapshot 无 dev-kb（A2①） ----
        def _demo_kb_matrix() -> str:
            endpoints = (
                ("GET", "/kb/bases"),
                ("POST", "/kb/bases"),
                ("GET", "/kb/bases/1/docs"),
                ("POST", "/kb/search"),
                ("GET", "/kb/agent-options"),
                ("POST", "/kb/bases/1/bindings"),
                ("GET", "/agents/general-agent/knowledge-bases"),
            )
            for method, path in endpoints:
                body = {}
                if path == "/kb/bases" and method == "POST":
                    body = {"name": "x", "description": "x"}
                elif path == "/kb/search":
                    body = {"base_ids": [1], "query": "x"}
                elif path.endswith("/bindings"):
                    body = {"agent_code": "general-agent"}
                resp = api(client, method, path, token=tokens["demo"], json_body=body or None)
                assert resp.status_code == 403 and resp.json()["code"] == 40301, \
                    f"demo 直调 {method} {path}：HTTP {resp.status_code} " \
                    f"code={resp.json().get('code')}（预期 403/40301）"
            # 目录 snapshot 无 dev-kb（demo dev 面板空，既有断言延伸至 dev-kb 逐项点名）
            resp = api(client, "GET", "/app-catalog", token=tokens["demo"])
            assert resp.status_code == 200
            snapshot = resp.text
            assert "dev-kb" not in snapshot and "kb:manage" not in snapshot, \
                "demo 目录 snapshot 出现 dev-kb/kb:manage（越权可见）"
            return f"demo 直调 {len(endpoints)} 个 kb 端点全 40301；目录 snapshot 无 dev-kb/kb:manage"

        check("demo 直调 /kb/* 全 40301 + 目录无 dev-kb（A2①）", _demo_kb_matrix)

        # ---- 37. 知识库全链闭环（A1①②④⑤⑥：建库→三类型上传→done 核验→chunk 比对→
        #      测试台→绑 general-agent demo 对话 meta_json→解绑零注入→重绑恢复→同名重传） ----
        def _kb_full_loop() -> str:
            clear_rate_limit_keys()
            cur = app_db_cursor()
            resp = api(client, "POST", "/kb/bases", token=tokens["admin"], json_body={
                "name": "smoke-kb-闭环库", "description": "迭代 7 冒烟全链闭环，用完级联删除"})
            assert resp.status_code == 200, f"建库失败：{resp.text[:200]}"
            base_id = int(resp.json()["data"]["id"])
            try:
                # ① 三类型上传（pdf/docx/xlsx 各 1 份，特征 marker 备检索断言）
                attendance_v1 = kb_make_pdf(
                    "Leave policy V1. Leave approval follows tiered authorization: "
                    "SMOKE_V1_MARKER within three days approved by department head, over "
                    "three days by vice president. Annual leave applied one week ahead. "
                    + "Filler for text layer. " * 10)
                finance = kb_make_docx([
                    ("报销管理", "报销流程要求发票抬头与税号准确完整，差旅费用按职级标准执行。"
                     "SMOKE_FIN_MARKER"),
                ])
                equip = kb_make_xlsx("设备", [
                    ("条款", "内容"),
                    ("设备点检", "设备点检每班一次并记录台账，关键设备每日巡检；点检异常"
                     "须立即停机报修并挂牌标识，严禁带病运行。SMOKE_EQ_MARKER"),
                    ("维护保养", "设备维护保养计划按月度排定，关键设备备件安全库存不得"
                     "低于最低保有量，月度盘点核对台账。"),
                ])
                uploads = [("smoke-attendance.pdf", attendance_v1),
                           ("smoke-finance.docx", finance),
                           ("smoke-equip.xlsx", equip)]
                doc_ids: Dict[str, int] = {}
                for fname, data in uploads:
                    resp = _kb_upload(base_id, fname, data)
                    assert resp.status_code == 200, f"上传 {fname} 失败：{resp.text[:200]}"
                    body = resp.json()["data"]
                    assert body["parse_status"] == "pending"
                    doc_ids[fname] = int(body["id"])
                states = _kb_wait_terminal(cur, base_id)
                assert states == {"done": 3}, f"三类型未全 done：{states}"
                # DB 核验：embedding 恒 4096 字节、seq 1 起连续（C.2.1）
                cur.execute(
                    "SELECT COUNT(*) FROM dbo.kb_chunk c JOIN dbo.kb_doc d ON d.id = c.doc_id "
                    "WHERE d.base_id = ? AND DATALENGTH(c.embedding) <> 4096", base_id)
                assert cur.fetchone()[0] == 0, "存在 embedding 非 4096 字节 chunk"
                cur.execute("SELECT id, chunk_count FROM dbo.kb_doc WHERE base_id = ?", base_id)
                for doc_id, cc in cur.fetchall():
                    assert cc > 0, f"doc {doc_id} chunk_count=0"
                    cur.execute(
                        "SELECT seq FROM dbo.kb_chunk WHERE doc_id = ? ORDER BY seq", doc_id)
                    seqs = [int(r[0]) for r in cur.fetchall()]
                    assert seqs == list(range(1, len(seqs) + 1)), \
                        f"doc {doc_id} seq 非 1 起连续：{seqs[:5]}"
                # ② chunk 预览与源文件抽样比对（接口读 chunk 内容含源文件原文）
                resp = api(client, "GET", f"/kb/docs/{doc_ids['smoke-finance.docx']}/chunks",
                           token=tokens["admin"])
                assert resp.status_code == 200
                items = resp.json()["data"]["items"]
                assert items and "发票抬头" in items[0]["content"] \
                    and "SMOKE_FIN_MARKER" in items[0]["content"], \
                    f"chunk 内容与源 docx 不一致：{items[0]['content'][:80]}"
                assert items[0]["seq"] == 1 and items[0]["token_count"] > 0
                # ③ 测试台检索（近义表述命中 + 三路得分 + 非降级）
                resp = api(client, "POST", "/kb/search", token=tokens["admin"], json_body={
                    "base_ids": [base_id], "query": "请假需要谁来批准", "top_k": 6})
                assert resp.status_code == 200
                data = resp.json()["data"]
                assert data["degraded"] is False, "测试台意外降级"
                hit = next((i for i in data["items"] if "SMOKE_V1_MARKER" in i["content"]), None)
                assert hit is not None, f"测试台未命中考勤 chunk：{data['items'][:1]}"
                assert 0.0 <= hit["vector_score"] <= 1.0 and 0.0 <= hit["keyword_score"] <= 1.0 \
                    and 0.0 <= hit["fused_score"] <= 1.0, "得分越界 [0,1]"
                attendance_doc_id = doc_ids["smoke-attendance.pdf"]
                # ④ 绑定 general-agent → demo 提问 golden 问题 → meta_json 留痕
                resp = api(client, "POST", f"/kb/bases/{base_id}/bindings",
                           token=tokens["admin"], json_body={"agent_code": "general-agent"})
                assert resp.status_code == 200, f"绑定失败：{resp.text[:200]}"
                session_ids: List[int] = []

                def _demo_ask() -> Tuple[int, Optional[dict], str]:
                    events, _ = sse_chat(client, tokens["demo"], {
                        "session_id": None, "agent_code": "general-agent",
                        "input": "请假需要谁来批准"})
                    dones = [d for k, d in events if k == "done"]
                    assert dones, "demo 对话未收尾"
                    sid = int(dones[0]["session_id"])
                    session_ids.append(sid)
                    meta = _kb_last_assistant_meta(cur, sid)
                    cur.execute(
                        "SELECT TOP 1 LEFT(content_json, 160) FROM dbo.chat_message "
                        "WHERE session_id = ? AND role = N'assistant' ORDER BY id DESC", sid)
                    answer = cur.fetchone()[0] or ""
                    return sid, meta, answer

                _, meta, answer = _demo_ask()
                assert meta is not None, "绑定后助手消息 meta_json 为 NULL"
                assert int(meta.get("kb_hit_count", 0)) >= 1, f"kb_hit_count={meta}"
                assert attendance_doc_id in [int(x) for x in meta.get("kb_doc_ids", [])], \
                    f"kb_doc_ids 不含考勤文档：{meta}"
                assert "kb_latency_ms" in meta and "kb_degraded" in meta, f"meta 字段不齐：{meta}"
                # ⑤ 解绑 → 新会话临时库零注入（精确口径：kb_doc_ids 不含临时库文档）
                resp = api(client, "DELETE",
                           f"/kb/bases/{base_id}/bindings/general-agent",
                           token=tokens["admin"])
                assert resp.status_code == 200
                _, meta2, _ = _demo_ask()
                ids2 = [int(x) for x in (meta2 or {}).get("kb_doc_ids", [])]
                assert attendance_doc_id not in ids2, f"解绑后仍注入临时库：{meta2}"
                # 重绑 → 恢复注入
                resp = api(client, "POST", f"/kb/bases/{base_id}/bindings",
                           token=tokens["admin"], json_body={"agent_code": "general-agent"})
                assert resp.status_code == 200
                _, meta3, _ = _demo_ask()
                assert meta3 is not None and \
                    attendance_doc_id in [int(x) for x in meta3.get("kb_doc_ids", [])], \
                    f"重绑后未恢复注入：{meta3}"
                # ⑥ 同名重传（P1）：chunk 全量来自新文件
                attendance_v2 = kb_make_pdf(
                    "Leave policy V2 REVISED. Leave approval follows tiered authorization: "
                    "SMOKE_V2_MARKER within three days approved by department head. "
                    + "Filler for text layer. " * 10)
                resp = _kb_upload(base_id, "smoke-attendance.pdf", attendance_v2)
                assert resp.status_code == 200
                body = resp.json()["data"]
                assert body["replaced"] is True, f"同名重传未 replaced：{body}"
                assert int(body["id"]) == attendance_doc_id, "同名重传未保留 kb_doc 行"
                _kb_wait_terminal(cur, base_id)
                cur.execute(
                    "SELECT COUNT(*) FROM dbo.kb_chunk WHERE doc_id = ? "
                    "AND content LIKE N'%SMOKE_V1_MARKER%'", attendance_doc_id)
                assert cur.fetchone()[0] == 0, "重传后旧 chunk 残留"
                # 注：kb_make_pdf 按 78 字符折行，marker 可能跨行（V1 恰齐行界、V2 跨行），
                # pypdf 提取后行间含换行/空白，故比对前去空白归一化
                cur.execute(
                    "SELECT COUNT(*) FROM dbo.kb_chunk WHERE doc_id = ? "
                    "AND REPLACE(REPLACE(REPLACE(content, CHAR(13), N''), CHAR(10), N''), "
                    "N' ', N'') LIKE N'%SMOKE_V2_MARKER%'", attendance_doc_id)
                assert cur.fetchone()[0] >= 1, "重传后新 chunk 缺失"
                cur.execute(
                    "SELECT COUNT(*) FROM dbo.kb_doc WHERE base_id = ? "
                    "AND file_name = N'smoke-attendance.pdf'", base_id)
                assert cur.fetchone()[0] == 1, "同名重传产生重复文档行"
                # 收尾：demo 会话软删 + 解绑
                for sid in session_ids:
                    api(client, "DELETE", f"/chat/sessions/{sid}", token=tokens["demo"])
                api(client, "DELETE", f"/kb/bases/{base_id}/bindings/general-agent",
                    token=tokens["admin"])
                ans_hint = re.sub(r"\s+", " ", answer)[:60]
                return ("三类型上传全 done（embedding 恒 4096/seq 1 起连续）→chunk 抽样一致→"
                        "测试台近义命中三路分→绑 general-agent demo 对话 meta_json 四字段+"
                        f"命中考勤文档（回答摘：{ans_hint}…）→解绑零注入→重绑恢复→"
                        "同名重传 replaced:true 且 chunk 全量 V2")
            finally:
                # 防御性收尾：⑥ 重传断言失败时绑定仍在（40902 会导致删库失败残留），
                # 先解绑（幂等，未绑返回 40401 忽略）再删库
                api(client, "DELETE", f"/kb/bases/{base_id}/bindings/general-agent",
                    token=tokens["admin"])
                api(client, "DELETE", f"/kb/bases/{base_id}", token=tokens["admin"])

        check("知识库全链闭环（A1①②③④⑤⑥）", _kb_full_loop)

        # ---- 38. 撤点即时性 kb:manage（A2②/D6-15 同构顺延）+ 横幅依赖面（T05 交接②） ----
        def _kb_perm_revoke_immediate() -> str:
            resp = api(client, "GET", "/roles", token=tokens["admin"])
            r_user = next(r for r in resp.json()["data"]["items"] if r["code"] == "r_user")
            original = sorted(r_user["permission_ids"])
            resp = api(client, "GET", "/permissions", token=tokens["admin"])
            kb_perm_id = next(
                p["id"] for p in resp.json()["data"]["items"] if p["code"] == "kb:manage")
            assert kb_perm_id not in original, "r_user 不应预持 kb:manage（种子铁律）"
            base_id = None
            try:
                resp = api(client, "PUT", f"/roles/{r_user['id']}/permissions",
                           token=tokens["admin"],
                           json_body={"permission_ids": original + [kb_perm_id]})
                assert resp.status_code == 200, f"授权失败：{resp.text[:120]}"
                # demo 旧 token 即时可见 dev-kb 菜单（权限逐请求库内解析，无需重新登录）
                resp = api(client, "GET", "/app-catalog", token=tokens["demo"])
                assert resp.status_code == 200 and "dev-kb" in resp.text, \
                    "授权后 demo 目录未见 dev-kb"
                # 仅 kb:manage 无 stats:read：kb 接口 200、stats 40301（横幅数据不可得，
                # 前端静默隐藏——T05 交接备注②验收矩阵覆盖）
                resp = api(client, "GET", "/kb/bases", token=tokens["demo"])
                assert resp.status_code == 200, f"授权后 demo 调 kb/bases 失败：{resp.status_code}"
                resp = api(client, "GET", "/system/status", token=tokens["demo"])
                assert resp.status_code == 403 and resp.json()["code"] == 40301, \
                    f"仅 kb:manage 账号 system/status 应 40301：{resp.status_code}"
                # 建库成功（kb:manage 单点管住全部 kb 接口，D7-7）
                resp = api(client, "POST", "/kb/bases", token=tokens["demo"], json_body={
                    "name": "smoke-kb-撤点库", "description": "撤点即时性用，用完即删"})
                assert resp.status_code == 200, f"demo 建库失败：{resp.text[:200]}"
                base_id = int(resp.json()["data"]["id"])
            finally:
                api(client, "PUT", f"/roles/{r_user['id']}/permissions",
                    token=tokens["admin"], json_body={"permission_ids": original})
            # 撤点后旧 token 窗口外即 40301（无需重新登录）
            resp = api(client, "GET", "/kb/bases", token=tokens["demo"])
            assert resp.status_code == 403 and resp.json()["code"] == 40301, \
                f"撤点后旧 token 未 40301：{resp.status_code} {resp.text[:120]}"
            if base_id is not None:
                resp = api(client, "DELETE", f"/kb/bases/{base_id}", token=tokens["admin"])
                assert resp.status_code == 200, "撤点库清理失败"
            # 还原复核：r_user 回种子基线
            resp = api(client, "GET", "/roles", token=tokens["admin"])
            r_user2 = next(r for r in resp.json()["data"]["items"] if r["code"] == "r_user")
            assert sorted(r_user2["permission_ids"]) == original, "r_user 权限还原失败"
            return ("授 kb:manage→demo 旧 token 即时见 dev-kb+建库成功+仅 kb:manage 时 "
                    "system/status 40301（横幅静默隐藏面）；撤点后旧 token 即 40301；"
                    "还原复核过，产物已清理")

        check("撤点即时性 kb:manage（授→见菜单建库→撤→旧 token 40301，A2②）",
              _kb_perm_revoke_immediate)

        # ---- 39. 错误码矩阵（A2③：40001×4/40901/40902/40903）+ 审计动作补齐 ----
        def _kb_error_matrix() -> str:
            clear_rate_limit_keys()
            cur = app_db_cursor()
            resp = api(client, "POST", "/kb/bases", token=tokens["admin"], json_body={
                "name": "smoke-kb-矩阵库", "description": "错误码矩阵用"})
            assert resp.status_code == 200
            base_id = int(resp.json()["data"]["id"])
            try:
                # 40901 重名
                resp = api(client, "POST", "/kb/bases", token=tokens["admin"], json_body={
                    "name": "smoke-kb-矩阵库", "description": "重名"})
                assert resp.status_code == 409 and resp.json()["code"] == 40901, \
                    f"重名未 40901：{resp.status_code} {resp.text[:120]}"
                # kb.update（审计动作补齐：编辑描述）
                resp = api(client, "PUT", f"/kb/bases/{base_id}", token=tokens["admin"],
                           json_body={"name": "smoke-kb-矩阵库", "description": "错误码矩阵用 v2"})
                assert resp.status_code == 200, f"编辑失败：{resp.text[:120]}"
                # 40001 白名单外扩展名
                resp = _kb_upload(base_id, "evil.txt", b"plain text")
                assert resp.status_code == 400 and resp.json()["code"] == 40001, \
                    f"白名单外扩展名未 40001：{resp.status_code} {resp.text[:120]}"
                # 40001 超 20MB（21MB）
                resp = _kb_upload(base_id, "big.pdf", b"%PDF-1.4\n" + b"0" * (21 * 1024 * 1024))
                assert resp.status_code == 400 and resp.json()["code"] == 40001, \
                    f"21MB 未 40001：{resp.status_code} {resp.text[:120]}"
                # 40001 第 201 文档（SQL 造 200 行 failed 占位，管道不拾取）
                cur.execute("SELECT id FROM dbo.sys_user WHERE username = N'admin'")
                admin_id = int(cur.fetchone()[0])
                for idx in range(200):
                    cur.execute(
                        "INSERT INTO dbo.kb_doc (tenant_id, base_id, file_name, file_ext, "
                        "file_size_bytes, storage_path, parse_status, chunk_count, uploaded_by, "
                        "created_at, updated_at) VALUES (1, ?, ?, N'docx', 1, ?, N'failed', 0, ?, "
                        "SYSUTCDATETIME(), SYSUTCDATETIME())",
                        base_id, f"smoke-fill-{idx:03d}.docx",
                        f"{base_id}/fill-{idx:03d}.docx", admin_id)
                try:
                    resp = _kb_upload(base_id, "the-201st.docx", kb_make_docx([("t", "第 201 份")]))
                    assert resp.status_code == 400 and resp.json()["code"] == 40001, \
                        f"第 201 文档未 40001：{resp.status_code} {resp.text[:120]}"
                finally:
                    cur.execute(
                        "DELETE FROM dbo.kb_doc WHERE base_id = ? "
                        "AND file_name LIKE N'smoke-fill-%'", base_id)
                # 40001 停用库上传（kb.toggle 审计动作补齐）
                resp = api(client, "POST", f"/kb/bases/{base_id}/toggle",
                           token=tokens["admin"], json_body={"status": "disabled"})
                assert resp.status_code == 200
                resp = _kb_upload(base_id, "x.docx", kb_make_docx([("t", "停用库上传")]))
                assert resp.status_code == 400 and resp.json()["code"] == 40001, \
                    f"停用库上传未 40001：{resp.status_code} {resp.text[:120]}"
                resp = api(client, "POST", f"/kb/bases/{base_id}/toggle",
                           token=tokens["admin"], json_body={"status": "active"})
                assert resp.status_code == 200
                # 40902 绑定中删库（文案含绑定数 N）
                resp = api(client, "POST", f"/kb/bases/{base_id}/bindings",
                           token=tokens["admin"], json_body={"agent_code": "general-agent"})
                assert resp.status_code == 200
                resp = api(client, "DELETE", f"/kb/bases/{base_id}", token=tokens["admin"])
                assert resp.status_code == 409 and resp.json()["code"] == 40902, \
                    f"绑定中删库未 40902：{resp.status_code} {resp.text[:120]}"
                assert "已绑定 1 个" in resp.json()["message"], \
                    f"40902 文案未含绑定数：{resp.json()['message']}"
                resp = api(client, "DELETE", f"/kb/bases/{base_id}/bindings/general-agent",
                           token=tokens["admin"])
                assert resp.status_code == 200
                # 40903 parsing 中重解析（大文件拉长 parsing 窗口，轮询命中即调）
                big_doc = kb_make_docx([
                    (f"章节{i}", "设备点检与维护保养规范。" * 60) for i in range(40)])
                got_40903 = False
                for _attempt in range(2):
                    resp = _kb_upload(base_id, f"reparse-probe-{_attempt}.docx", big_doc)
                    assert resp.status_code == 200, f"40903 探针上传失败：{resp.text[:120]}"
                    probe_doc_id = int(resp.json()["data"]["id"])
                    deadline = time.monotonic() + 120
                    while time.monotonic() < deadline:
                        cur.execute(
                            "SELECT parse_status FROM dbo.kb_doc WHERE id = ?", probe_doc_id)
                        status = cur.fetchone()[0]
                        if status == "parsing":
                            resp = api(client, "POST", f"/kb/docs/{probe_doc_id}/reparse",
                                       token=tokens["admin"])
                            assert resp.status_code == 409 and resp.json()["code"] == 40903, \
                                f"parsing 中 reparse 未 40903：{resp.status_code} {resp.text[:120]}"
                            got_40903 = True
                            break
                        if status in ("done", "failed"):
                            break
                        time.sleep(0.25)
                    if got_40903:
                        break
                assert got_40903, "两次探针均未捕获 parsing 窗口（40903 未实证）"
                _kb_wait_terminal(cur, base_id)
                # kb.reparse 成功路径（审计动作补齐）+ kb.doc_delete（审计动作补齐）
                cur.execute(
                    "SELECT TOP 1 id FROM dbo.kb_doc WHERE base_id = ? "
                    "AND parse_status = N'done'", base_id)
                done_doc_id = int(cur.fetchone()[0])
                resp = api(client, "POST", f"/kb/docs/{done_doc_id}/reparse",
                           token=tokens["admin"])
                assert resp.status_code == 200, f"reparse 失败：{resp.text[:120]}"
                _kb_wait_terminal(cur, base_id)
                resp = api(client, "DELETE", f"/kb/docs/{done_doc_id}", token=tokens["admin"])
                assert resp.status_code == 200, f"删文档失败：{resp.text[:120]}"
                cur.execute(
                    "SELECT COUNT(*) FROM dbo.kb_chunk WHERE doc_id = ?", done_doc_id)
                assert cur.fetchone()[0] == 0, "删文档后 chunk 残留"
                return ("40901 重名 / 40001×4（txt 扩展名、21MB、第 201 份、停用库上传）/ "
                        "40902 绑定中删库（文案含「已绑定 1 个」）/ 40903 parsing 中 reparse；"
                        "kb.update/kb.toggle/kb.reparse/kb.doc_delete 成功路径同步落证")
            finally:
                api(client, "DELETE", f"/kb/bases/{base_id}", token=tokens["admin"])

        check("错误码矩阵（40001×4/40901/40902/40903，A2③）", _kb_error_matrix)

        # ---- 40. 任务执行器 RAG 注入（A1⑦：迭代 6 执行器对绑定智能体跑一轮，task 会话同含注入） ----
        def _task_executor_rag() -> str:
            clear_rate_limit_keys()
            cur = app_db_cursor()
            resp = api(client, "POST", "/kb/bases", token=tokens["admin"], json_body={
                "name": "smoke-kb-任务库", "description": "A1⑦ 管线复用实证，用完级联删除"})
            assert resp.status_code == 200
            base_id = int(resp.json()["data"]["id"])
            task_id = None
            try:
                resp = _kb_upload(base_id, "smoke-task-leave.docx", kb_make_docx([
                    ("请假制度", "请假审批实行分级授权：三天以内由部门负责人审批，三天以上报分管"
                     "副总审批。SMOKE_TASK_MARKER"),
                ]))
                assert resp.status_code == 200
                doc_id = int(resp.json()["data"]["id"])
                states = _kb_wait_terminal(cur, base_id)
                assert states == {"done": 1}, f"任务库文档未 done：{states}"
                # 绑定收料助手（迭代 6 既有 published 入口智能体，跑完解绑复原）
                resp = api(client, "POST", f"/kb/bases/{base_id}/bindings",
                           token=tokens["admin"], json_body={"agent_code": "receive-tracking"})
                assert resp.status_code == 200, f"绑定失败：{resp.text[:200]}"
                cur.execute(
                    "SELECT TOP 1 id FROM dbo.app_entry WHERE agent_code = N'receive-tracking' "
                    "AND publish_status = 'published'")
                entry_id = int(cur.fetchone()[0])
                resp = api(client, "POST", "/tasks", token=tokens["admin"], json_body={
                    "name": "smoke-kb-注入任务", "app_entry_id": entry_id,
                    "input_text": "请假需要谁来批准", "schedule_type": "interval_hours",
                    "schedule_json": {"hours": 4}, "enabled": True})
                assert resp.status_code == 200, f"建任务失败：{resp.text[:200]}"
                task_id = int(resp.json()["data"]["id"])
                resp = api(client, "POST", f"/tasks/{task_id}/run", token=tokens["admin"])
                assert resp.status_code == 200, f"手动运行失败：{resp.text[:200]}"
                run_id = int(resp.json()["data"]["run_id"])
                deadline = time.monotonic() + 180
                status, sid = "running", None
                while time.monotonic() < deadline:
                    cur.execute("SELECT status, session_id FROM dbo.task_run WHERE id = ?", run_id)
                    status, sid = cur.fetchone()
                    if status != "running":
                        break
                    time.sleep(3)
                assert status == "success", f"任务运行终态={status}"
                assert sid is not None
                meta = _kb_last_assistant_meta(cur, int(sid))
                assert meta is not None, "task 会话助手消息 meta_json 为 NULL（注入未复用）"
                assert doc_id in [int(x) for x in meta.get("kb_doc_ids", [])], \
                    f"task 会话 kb_doc_ids 不含任务库文档：{meta}"
                assert int(meta.get("kb_hit_count", 0)) >= 1
                return (f"绑定 receive-tracking→建任务手动运行 success→task 会话（sid={sid}）"
                        f"助手消息 meta_json 含 kb_hit_count={meta['kb_hit_count']}+"
                        f"kb_doc_ids 命中任务库文档（管线复用实证 A1⑦）；产物已清理")
            finally:
                api(client, "DELETE", f"/kb/bases/{base_id}/bindings/receive-tracking",
                    token=tokens["admin"])
                if task_id is not None:
                    cur.execute(
                        "SELECT session_id FROM dbo.task_run WHERE job_task_id = ?", task_id)
                    for (sid,) in [r for r in cur.fetchall() if r[0] is not None]:
                        cur.execute("DELETE FROM dbo.artifact WHERE session_id = ?", sid)
                        cur.execute("DELETE FROM dbo.llm_call_log WHERE session_id = ?", sid)
                        cur.execute("DELETE FROM dbo.chat_message WHERE session_id = ?", sid)
                        cur.execute("DELETE FROM dbo.chat_session WHERE id = ?", sid)
                    cur.execute("DELETE FROM dbo.task_run WHERE job_task_id = ?", task_id)
                    cur.execute("DELETE FROM dbo.job_task WHERE id = ?", task_id)
                api(client, "DELETE", f"/kb/bases/{base_id}", token=tokens["admin"])

        check("任务执行器 RAG 注入（task 会话同含注入，A1⑦）", _task_executor_rag)

        # ---- 41. 审计九动作逐条落库（A2④/C.2.4）+ kb 面敏感串扫描（T06 验收 4） ----
        def _kb_audit_nine() -> str:
            cur = app_db_cursor()
            actions = ("kb.create", "kb.update", "kb.toggle", "kb.base_delete",
                       "kb.doc_upload", "kb.doc_delete", "kb.reparse", "kb.bind", "kb.unbind")
            missing = []
            for action in actions:
                cur.execute(
                    "SELECT COUNT(*) FROM dbo.audit_log WHERE action = ? AND created_at >= ?",
                    action, iter7_start)
                if int(cur.fetchone()[0]) < 1:
                    missing.append(action)
            assert not missing, f"审计动作缺行：{missing}"
            return f"九动作逐条落库核验过（窗口起点 {iter7_start:%H:%M:%S}Z）"

        check("审计九动作逐条落库（A2④/C.2.4）", _kb_audit_nine)

        def _kb_sensitive_scan() -> str:
            probes = ["PWD=", "Encrypt=", "ODBC Driver", "TrustServerCertificate",
                      "Traceback (most recent call last)"]
            if ERP_PASSWORD:
                probes.append(ERP_PASSWORD)
            resp = api(client, "GET", "/kb/bases", token=tokens["admin"])
            assert resp.status_code == 200
            for probe in probes:
                assert probe not in resp.text, f"kb/bases 响应命中敏感串：{probe[:12]}"
            cur = app_db_cursor()
            for probe in probes:
                cur.execute(
                    "SELECT COUNT(*) FROM dbo.kb_doc WHERE error_summary LIKE N'%' + ? + N'%'",
                    probe)
                assert cur.fetchone()[0] == 0, f"kb_doc.error_summary 命中：{probe[:12]}"
                cur.execute(
                    "SELECT COUNT(*) FROM dbo.audit_log WHERE action LIKE N'kb.%' "
                    "AND detail_json LIKE N'%' + ? + N'%'", probe)
                assert cur.fetchone()[0] == 0, f"kb.* 审计命中：{probe[:12]}"
            return (f"kb/bases 响应 + kb_doc.error_summary + kb.* 审计对凭据/连接串/堆栈 "
                    f"{len(probes)} 探针全 0 命中")

        check("敏感串扫描（kb 响应/审计/error_summary，T06 验收 4）", _kb_sensitive_scan)

        # ================================================================
        # 迭代 8 采购订单进度跟踪用例组（T05；权限矩阵/golden 冒烟/断连降级冒烟）
        # ================================================================

        # ---- 43. 008 资产核验 + 非 SELECT/多语句模板注册被拒（A2⑤） ----
        def _po_assets_and_template_negative() -> str:
            resp = api(client, "GET", "/datasources", token=tokens["admin"])
            assert resp.status_code == 200
            ds = next((d for d in resp.json()["data"]["items"] if d["code"] == "erp-k3"), None)
            assert ds is not None, "erp-k3 数据源缺失"
            assert ds["readonly"] is True, f"readonly={ds['readonly']}"
            assert ds["database"] == os.environ.get(
                "ERP_K3_DATABASE", "AIS20260424143620"), f"database={ds['database']}"
            ds_id = ds["id"]
            views = api(client, "GET", f"/datasources/{ds_id}/views", token=tokens["admin"])
            vrows = [v for v in views.json()["data"]["items"] if v["status"] == "active"]
            assert len(vrows) == 5, f"erp-k3 active 视图={len(vrows)}≠5"
            tpls = api(client, "GET", f"/datasources/{ds_id}/templates", token=tokens["admin"])
            trows = [t for t in tpls.json()["data"]["items"] if t["status"] == "active"]
            assert len(trows) == 8, f"erp-k3 active 模板={len(trows)}≠8"
            # 非 SELECT 模板注册被拒（A2⑤，五道关①）
            bad1 = api(client, "POST", f"/datasources/{ds_id}/templates",
                       token=tokens["admin"],
                       json_body={"code": "po-smoke-bad1", "name": "x", "description": "x",
                                  "sql_text": "DELETE FROM dbo.v_agent_po_progress", "params": []})
            assert bad1.status_code == 400 and bad1.json()["code"] == 40001, \
                f"非 SELECT 未拒：HTTP {bad1.status_code} {bad1.text[:120]}"
            # 多语句模板注册被拒（A2⑤）
            bad2 = api(client, "POST", f"/datasources/{ds_id}/templates",
                       token=tokens["admin"],
                       json_body={"code": "po-smoke-bad2", "name": "x", "description": "x",
                                  "sql_text": "SELECT 1; SELECT 2", "params": []})
            assert bad2.status_code == 400 and bad2.json()["code"] == 40001, \
                f"多语句未拒：HTTP {bad2.status_code} {bad2.text[:120]}"
            # 越白名单基础表直引被拒（五道关②）
            bad3 = api(client, "POST", f"/datasources/{ds_id}/templates",
                       token=tokens["admin"],
                       json_body={"code": "po-smoke-bad3", "name": "x", "description": "x",
                                  "sql_text": "SELECT TOP 1 * FROM dbo.T_PUR_POORDER",
                                  "params": []})
            assert bad3.status_code == 400 and bad3.json()["code"] == 40001, \
                f"基础表直引未拒：HTTP {bad3.status_code} {bad3.text[:120]}"
            return ("erp-k3 readonly+库名核验/5 视图/8 模板在册；"
                    "非 SELECT×多语句×基础表直引注册全 40001（五道关①②，A2⑤）")

        check("008 资产核验+非 SELECT/多语句/基础表模板注册被拒（A2⑤）",
              _po_assets_and_template_negative)

        # ---- 44. 权限矩阵冒烟（A2①：无点用户面板不见+直调 40301） ----
        def _po_perm_matrix() -> str:
            sys.path.insert(0, str(REPO_ROOT / "backend"))
            from app.core.security import hash_password
            cur = app_db_cursor()
            uname = f"test.smoke_i8_{int(time.time()) % 100000}"
            user_id = role_id = None
            try:
                cur.execute(
                    "IF NOT EXISTS (SELECT 1 FROM dbo.sys_role WHERE code=N'r_smoke_nobiz') "
                    "INSERT INTO dbo.sys_role (tenant_id, code, name, description) "
                    "VALUES (1, N'r_smoke_nobiz', N'冒烟无biz点临时角色', N'用后即清')")
                role_id = cur.execute(
                    "SELECT id FROM dbo.sys_role WHERE code=N'r_smoke_nobiz'").fetchval()
                for pcode in ("menu:app", "agent:chat"):
                    cur.execute(
                        "IF NOT EXISTS (SELECT 1 FROM dbo.sys_role_permission rp "
                        "JOIN dbo.sys_permission p ON p.id=rp.permission_id "
                        "WHERE rp.role_id=? AND p.code=?) "
                        "INSERT INTO dbo.sys_role_permission (role_id, permission_id) "
                        "SELECT ?, id FROM dbo.sys_permission WHERE code=?",
                        role_id, pcode, role_id, pcode)
                cur.execute(
                    "INSERT INTO dbo.sys_user (tenant_id, username, pwd_hash, name, status, "
                    "must_change_pwd) VALUES (1, ?, ?, N'冒烟无biz点临时用户', N'active', 0)",
                    uname, hash_password("SmokeTest@123"))
                user_id = cur.execute(
                    "SELECT id FROM dbo.sys_user WHERE username=?", uname).fetchval()
                cur.execute("INSERT INTO dbo.sys_user_role (user_id, role_id) VALUES (?, ?)",
                            user_id, role_id)
                tok = api(client, "POST", "/auth/login",
                          json_body={"username": uname, "password": "SmokeTest@123"})
                assert tok.status_code == 200, f"临时用户登录失败 {tok.status_code}"
                ttok = tok.json()["data"]["access_token"]
                cat = api(client, "GET", "/app-catalog", token=ttok)
                assert cat.status_code == 200
                assert "po-tracking-agent" not in cat.text, "无点用户面板可见 po-tracking-agent"
                resp = client.post(
                    f"{BASE_URL}/api/v1/chat/completions",
                    json={"agent_code": "po-tracking-agent", "input": "CGDD000005 到哪一步了"},
                    headers={"Authorization": f"Bearer {ttok}"}, timeout=TIMEOUT)
                assert resp.status_code == 403 and resp.json()["code"] == 40301, \
                    f"无点直调：HTTP {resp.status_code} code={resp.json().get('code')}"
                assert "未开通" in resp.json()["message"], f"文案异常：{resp.text[:120]}"
                # demo（持点）面板可见对照
                demo_cat = api(client, "GET", "/app-catalog", token=tokens["demo"])
                assert "po-tracking-agent" in demo_cat.text, "demo 面板不见 po-tracking-agent"
                return ("无点用户面板不见+直调 40301「未开通采购订单进度跟踪」；"
                        "demo 持点面板可见对照成立（A2①）")
            finally:
                if user_id is not None:
                    cur.execute("DELETE FROM dbo.audit_log WHERE user_id=?", user_id)
                    cur.execute("DELETE FROM dbo.sys_user_role WHERE user_id=?", user_id)
                    cur.execute("DELETE FROM dbo.sys_user WHERE id=?", user_id)
                if role_id is not None:
                    cur.execute("DELETE FROM dbo.sys_role_permission WHERE role_id=?", role_id)
                    cur.execute("DELETE FROM dbo.sys_role WHERE id=?", role_id)

        check("权限矩阵冒烟（无点 40301+面板不见，A2①）", _po_perm_matrix)

        # ---- 45. golden 冒烟（单号问→四环节卡片，真实 LLM 最多 2 发吸收单次波动） ----
        def _po_golden_smoke() -> str:
            if args.mock_llm:
                return "mock-llm 模式跳过（工具循环依赖真实 DeepSeek 自主调工具）"
            last_text = ""
            attempt_sids: list = []
            for attempt in (1, 2):  # 真实 LLM 措辞存在单次波动，门槛与 golden ① 一致（4 环节词全中）
                events, _raw = sse_chat(client, tokens["demo"], {
                    "agent_code": "po-tracking-agent",
                    "input": "采购订单 CGDD000005 到哪一步了",
                })
                text_out = "".join(d.get("content", "") for e, d in events if e == "delta")
                last_text = text_out
                missing = [kw for kw in ("收料", "入库", "开票", "付款", "CGDD000005")
                           if kw not in text_out]
                done = next((d for e, d in events if e == "done"), None)
                if done and done.get("session_id"):
                    attempt_sids.append(done["session_id"])
                if not missing and done and done.get("message_id"):
                    break
            try:
                assert not missing, f"卡片缺 {missing}（2 发均缺；末发回复 {len(last_text)} 字）"
                assert done and done.get("message_id"), "缺 done 帧/message_id"
                cur = app_db_cursor()
                meta_raw = cur.execute(
                    "SELECT meta_json FROM dbo.chat_message WHERE id=?",
                    done["message_id"]).fetchval()
                assert meta_raw, "meta_json 未落库"
                hits = json.loads(meta_raw).get("tool_hits", [])
                tpls = [h.get("tpl_code") for h in hits]
                assert "po-progress-by-no" in tpls, f"tool_hits 缺 po-progress-by-no：{tpls}"
                return (f"单号问→四环节卡片+单号呈现（{len(text_out)} 字，第 {attempt} 发命中）；"
                        f"meta_json tool_hits={tpls}（A1②⑤ 冒烟）")
            finally:
                for sid in attempt_sids:  # 会话清理（含波动重试发）
                    api(client, "DELETE", f"/chat/sessions/{sid}", token=tokens["demo"])

        check("golden 冒烟（单号问→四环节卡片+meta 留痕，A1②⑤）", _po_golden_smoke)

        # ---- 46. 断连检测冒烟（A3① 轻量版：PUT 改错端口→连接测试失败分类→恢复） ----
        def _po_disconnect_smoke() -> str:
            cur = app_db_cursor()
            row = cur.execute(
                "SELECT id, port FROM dbo.datasource WHERE code=N'erp-k3'").fetchone()
            assert row, "erp-k3 缺失"
            ds_id, port_orig = int(row[0]), int(row[1])

            def _put_port(port: int) -> None:
                # 经产品自带 PUT 接口改端口（password 缺省=保持；服务端 DPAPI 重组
                # 密文+engine 失效）。datasource.port 展示列不参与建连——连接测试
                # 与查询执行均读解密 conn_json，T05 实证直改列注入无效且断言易空转
                r = api(client, "PUT", f"/datasources/{ds_id}",
                        token=tokens["admin"], json_body={"port": port})
                assert r.status_code == 200, f"PUT port={port} 失败：{r.text[:120]}"

            try:
                _put_port(1499)
                resp = api(client, "POST", f"/datasources/{ds_id}/test",
                           token=tokens["admin"])
                assert resp.status_code == 200, f"test HTTP {resp.status_code}"
                data = resp.json()["data"]
                assert data.get("success") is False, f"断连未检出：{data}"
                assert data.get("reason_code"), f"缺失败分类 reason_code：{data}"
                # 恢复
                _put_port(port_orig)
                resp2 = api(client, "POST", f"/datasources/{ds_id}/test",
                            token=tokens["admin"])
                data2 = resp2.json()["data"]
                assert data2.get("success") is True, f"恢复后未 connected：{data2}"
                return (f"PUT 端口 1499→连接测试失败检出（reason_code={data.get('reason_code')}）；"
                        "恢复→connected（断连检测路径冒烟，对话级降级全链见 po_drill D1）")
            finally:
                _put_port(port_orig)
                api(client, "POST", f"/datasources/{ds_id}/test", token=tokens["admin"])

        check("断连检测冒烟（test 三分类+恢复 connected，A3① 轻量版）", _po_disconnect_smoke)

        # ---- 47. 敏感串扫描（迭代 8 面：008 种子/DBA 文档/API 响应/审计） ----
        def _po_sensitive_scan() -> str:
            probes = [p for p in (ERP_PASSWORD, ENV.get("APP_DB_PASSWORD", "")) if p]
            probes += ["Password=", "PWD=", "pwd="]
            # 008 种子与 DBA 交付文档零凭据明文（凭据走 init_db DPAPI 通道，D8-10）
            for rel in ("scripts/seed/008_po_tracking_seed.sql",
                        "scripts/ddl/dba/008_po_views_create.sql",
                        "scripts/ddl/dba/008_po_views_rollback.sql",
                        "docs/迭代8-DBA交付文档.md"):
                fp = REPO_ROOT / rel
                if not fp.exists():
                    continue
                text = fp.read_text(encoding="utf-8", errors="replace")
                for probe in (ENV.get("MSSQL_ADMIN_PASSWORD", ""), ERP_PASSWORD):
                    if probe:
                        assert probe not in text, f"{rel} 命中敏感串"
            # API 数据源列表不泄凭据
            resp = api(client, "GET", "/datasources", token=tokens["admin"])
            for probe in probes:
                if probe:
                    assert probe not in resp.text, f"/datasources 响应命中：{probe[:8]}"
            # 审计无凭据
            cur = app_db_cursor()
            for probe in probes:
                if not probe:
                    continue
                cur.execute(
                    "SELECT COUNT(*) FROM dbo.audit_log WHERE detail_json LIKE N'%' + ? + N'%'",
                    probe)
                assert cur.fetchone()[0] == 0, f"audit_log 命中：{probe[:8]}"
            return "008 种子/DDL/DBA 文档+API 响应+审计对凭据探针全 0 命中（A2⑦）"

        check("敏感串扫描（迭代 8 面：种子/文档/响应/审计，A2⑦）", _po_sensitive_scan)

        # ---- 42. check_seed 机器断言复核（174/174；迭代 8 种子面收官，008 扩充 149→174） ----
        def _check_seed_gate() -> str:
            proc = subprocess.run(
                [sys.executable, str(REPO_ROOT / "scripts" / "check_seed.py")],
                cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=300)
            assert proc.returncode == 0 and "断言结果：174/174 通过" in proc.stdout, \
                f"check_seed 未全绿：{proc.stdout[-300:]}"
            return "check_seed 174/174 通过（008 种子面机器复核）"

        check("check_seed 174/174 机器断言复核", _check_seed_gate)

        _iter6_audit_cleanup()

    # ---- 5. 前端硬编码扫描（8.T04 验收 2 口径） ----
    def _hardcode_scan() -> str:
        assert WEB_SRC.is_dir(), f"web/src 不存在：{WEB_SRC}"
        hits: List[str] = []
        scanned = 0
        for path in sorted(WEB_SRC.rglob("*")):
            if path.suffix not in SCAN_SUFFIXES or not path.is_file():
                continue
            scanned += 1
            text = path.read_text(encoding="utf-8")
            for lineno, line in enumerate(text.splitlines(), start=1):
                if HARDCODE_PATTERN.search(line):
                    hits.append(f"{path.relative_to(REPO_ROOT)}:{lineno}: {line.strip()[:80]}")
        assert not hits, "命中业务文案硬编码：\n  " + "\n  ".join(hits)
        return f"扫描 {scanned} 个 *.vue/*.ts 文件，业务文案命中=0（A2 静态面）"

    check("前端零硬编码扫描（web/src）", _hardcode_scan)

    # ---- 汇总 ----
    passed = sum(1 for _, ok, _ in results if ok)
    failed = len(results) - passed
    print("=" * 68)
    print(f"冒烟结果：{passed}/{len(results)} PASS，{failed} FAIL")
    if failed:
        print("失败项：")
        for name, ok, detail in results:
            if not ok:
                print(f"  - {name}：{detail}")
    print("=" * 68)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
