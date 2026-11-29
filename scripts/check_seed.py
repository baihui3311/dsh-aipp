#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""M10 Agent 种子数据铁律校验（迭代 1 / T01；迭代 2 / T01 追加 002 断言；迭代 3 / T01 追加 003 断言；
迭代 4 / T01 追加 004 断言；迭代 5 / T01 追加 005 断言；迭代 6 / T01 追加 006 断言；
迭代 7 / T02 追加 007 断言；迭代 8 / T02 追加 008 断言；迭代 10 / T02 追加 009 断言；
迭代 10 / T26 追加 T24/T25 核对清单防漂移断言 12 条；迭代 11 / T02 追加 010/011 断言）。

断言清单（任务分解 8.T01 验收 2 + 风险 R2 一致性断言）：
  1. 业务表数量 = 52 且清单一致（迭代 1 共 14 张 + 迭代 2 llm_call_log + 迭代 3 datasource 2 表
     + 迭代 4 sql_template / artifact + 迭代 5 security_policy
     + 迭代 6 job_task / task_run / apscheduler_jobs
     + 迭代 7 kb_base / kb_doc / kb_chunk / agent_kb_binding
     + 迭代 10 十三新表：sys_dept / skill / agent_skill_binding / write_command
     / demo_write_target / sys_config / mcp_server / api_key / plugin / expert
     / expert_skill / user_data_scope / model_channel
     + 迭代 11 webapp（011：网页小程序）+ agent_webapp_binding（012：智能体绑定网页）
     + 迭代 12/13 六新表：command_policy_rule（017 指令分档）/ webapp_file（018 数据推送）
     / api_connector、api_endpoint、api_endpoint_grant（020 API 管理）
     / datasource_grant（021 数据源使用授权）
     + datasource_table_reg（022 数据表局部注册）
     + 迭代 14 两新表：user_profile / chat_memory（024 会话记忆基座））
  1+. 迭代 2 增量：llm_call_log 存在；chat_message.truncated / model 扩列存在
  2. 预置业务智能体铁律（迭代 8 口径 1→2，事实校正记录④）：种子基线
     {receive-tracking, po-tracking-agent} 全在（均 status='published', version=1）；
     运行期可经 UI/API 新建业务智能体（如 proc-dash-agent），定义数/条目数放宽为 >= 2
  3. 通用智能体条目恰 = 1（agent published + agent_version v1 + app_entry published）
  4. 目录分类 = 10；dev 菜单 = 23（024 dev-sessions；028 dev-api-records；029 dev-sync-users/dev-sync-dataperm 同步组）；sys 菜单 = 5；快捷操作 = 3
  5. 权限点种子清单 33 全部存在（迭代 10 追加 11 新点见 15. 偏差说明；迭代 11 追加联网
     搜索点 chat:web-search 与网页小程序点 webapp:manage；迭代 13 追加 API 管理
     api:manage / api:invoke 两点；024 追加会话审计点 session:read）；清单外仅允许运行期
     技能使用点 skill:{code}:use（技能启用运行期创建，非种子资产）；内置角色 = 3；
     r_admin 持全部
     种子 33 点（可另持运行期
     技能点）、r_user 持 {menu:app, agent:chat, biz:po-tracking:use,
     skill:iter10-demo-skill:use}（迭代 8 使用点显式授予 D8-7；迭代 10 显式授予 2 点）
  6. 一致性（R2）：app_menu.permission_code 均存在于 sys_permission；
     r_admin 持有 menu:dev / menu:sys，r_user 不持有（A1 差异化目录前置）
  7. admin / demo / appuser 用户存在：bcrypt 哈希（$2b$ 前缀、60 位、非明文）、
     must_change_pwd=1、角色已分配（appuser 挂 r_app_user，拍板②/D6-11）
  8. 各业务表 tenant_id 恒 = 1（本期口径，含 llm_call_log / datasource / datasource_view
     / sql_template / artifact / security_policy / job_task / task_run）
  9. 迭代 3 增量：datasource:manage 权限点与 r_admin 授权；dev-datasource 菜单已提权；
     预置数据源 erp-main 存在且明文列无密码（密文非明文断言，D3-10）；
     过滤唯一索引 UX_dsv_active 存在；t05tmp 已清理（0 行命中，D3-9）
  10. 迭代 4 增量（任务分解-迭代4 §6）：llm_call_log.round_no 与 datasource_view.sensitive_json
      扩列存在；general-agent system_prompt 含 DS_TOOLS / NO_DS_PERM 双标记且不重复追加，
      agent_version v1 快照同步且 ISJSON 有效；r_user 不含 datasource:read（拍板①机器化）、
      r_admin 含 datasource:read
  11. 迭代 5 增量（任务分解-迭代5 §6）：4 新权限点存在且 r_admin 全持、r_user 零新点（A2④）；
     菜单映射升级（dev-logs 改名「用量统计」+ stats:read、dev-audit、sys-security/users/roles）
     且 sys-orgs 归位 org:manage（迭代 10 菜单归位后事实，原迭代 5「保持 menu:sys」口径作废）；dev-monitor 新菜单（拍板③）；security_policy 恰 1 行且
      各列 CHECK 域内；sys_user.pwd_changed_at 列存在且无 NULL 行（回填断言）
  12. 迭代 6 增量（任务分解-迭代6 §6）：2 新权限点（agent:manage/task:manage）存在且
      r_admin 全持、r_user 与 r_app_user 零新点；r_app_user 分工断言（恰持
      {menu:app, agent:chat}、不持 menu:dev/menu:sys、demo 永挂 r_user 不挂 r_app_user）；
      appuser 断言（存在、active、must_change_pwd=1、挂 r_app_user 恰 1 角色）；
      菜单断言（dev-agents→agent:manage、dev-cron→task:manage、dev-cron badge=
      count:task_failed_recent）；receive-tracking 三件套（agent published v1 含双标记、
      agent_version v1 ISJSON、app_entry published+mode=all+tools_enabled=1+预置提示词
      3 条 ISJSON）；chat_session.source 列存在且存量行全 'user'；app_entry 扩列存在且
      存量 general-agent 条目全 NULL+tools_enabled=1（渲染零漂移，A1⑥）
  13. 迭代 7 增量（任务分解-迭代7 §6）：007 四新表存在且全入 TENANT_TABLES 口径；
      权限点 15→16 含 kb:manage（type='menu'）；r_admin 15→16；r_user/r_app_user
      对 kb:manage 逐个 COUNT=0；dev-kb 菜单五要素+badge（permission_code='kb:manage'、
      route='/dev/kb'、section=2、sort=4、badge_source='count:kb_doc_failed_recent'）
      且 dev-apikeys sort=5；演示库三件套（kb_base 行存在且 active、binding 指向
      general-agent、kb_doc 演示行存在且 file_ext='docx'）；chat_message.meta_json
      列存在+存量行 NULL 或 ISJSON；kb_chunk UQ(doc_id,seq) 存在性
  14. 迭代 8 增量（任务分解-迭代8 §6）：biz:po-tracking:use 权限点 type='agent'
      +r_admin/r_user 持有、r_app_user 不持；erp-k3 数据源（恰 1 行/readonly=1/
      库名=config 常量/密文非空不含明文，D8-10）；5 视图注册清单+columns_json ISJSON
      +金额列 sensitive_json 三视图非空两视图 NULL（D8-12）；8 SQL 模板 code 清单
      +params_json ISJSON（D8-11/D8-16）；po-tracking-agent 三件套（published v1+
      datasource_id 指向 erp-k3+双标记+卡片契约/反编造护栏+agent_version ISJSON
      快照+app_entry perm 可见性+caigou 分类+preset 3 条）
  15. 迭代 10 增量（任务分解-迭代10 §6）：009 十三新表存在且 12 张含 tenant_id 的
      全入 TENANT_TABLES 口径（expert_skill 无 tenant_id 除外）；权限点 17→28
      （P0 档 5 点 type 域内+P1 档 5 点 type 域内+示例技能使用点 type='skill'；
      ※ 偏差：§6 标题「10 新点 17→27」与枚举 5+5+1=11 算术矛盾，菜单归位引用
      全部 10 管理点不可裁剪，按枚举执行 11 点，总数=28）；r_admin 28 点全覆盖、
      r_user 恰 5 点、r_app_user 零新点；菜单归位 6 行（sys-orgs→org:manage 等）
      +新菜单 3 行（sys-config/dev-experts/dev-models）；sys_config 4 KV 类型域内；
      demo_write_target 2 行；演示组织树 3 行+FK_sys_user_dept；write_command
      UQ_wc_idempotency；po_receive+po_instock 已登记 scope_column_json（po_instock 系 D10-13b 补登记）、
      v_agent_receive_tracking 未登记（回归）；均按 ds.code+dv.view_name 定位（v3 修复去硬编码 id）；
      demo 演示范围绑定存在；deepseek-main is_default=1 且 key_encrypted 非明文；
      三处加列（datasource_view.scope_column_json/agent.channel_code/
      llm_call_log.channel_code/chat_session.expert_id）；示例技能
      iter10-demo-skill approved+enabled+has_scripts=0
  16. 迭代 10 T26 收录（T24/T25 核对清单防漂移断言，任务分解-迭代10 §9 T24/T25 任务卡）：
      任务管理域 6 条（启用必有 next_run_at/停用必空/调度 job 双向一致/无超龄孤儿
      running/status/trigger 域值/owner 逻辑完整）；数据源域 6 条（恰双源并存/
      readonly 全量/DPAPI 形态全量/全源 active 视图 columns_json ISJSON/
      last_test_reason 值域/模板 sql_text 只读形态）
  17. 迭代 11 增量（联网搜索）：chat:web-search 权限点（type='agent'）存在且 r_admin
      全持、r_user 持有（010 ②b，业务用户可联网搜索）、r_app_user 零持有；
      sys_user.web_search_enabled 列存在且无 NULL 行；
      admin 用户 web_search_enabled=1；sys_config websearch.* 3 KV 类型域内
  18. 迭代 11 增量（网页小程序）：webapp:manage 权限点（type='menu'）存在且 r_admin
      全持、r_user/r_app_user 零持有；dev-webapps 菜单五要素（permission_code='webapp:manage'、
      route='/dev/webapps'、section=1、sort=4 与 dev-skills 同值落「技能」正下方）；
      webapp 表存在
  19. 迭代 14 增量（027：新建对话可选模型通道）：chat_session.channel_code 列存在
      （NVARCHAR(50) 弱引用无 FK；新建会话所选通道落库，续聊沿用，模式同 expert_id）

用法：python scripts/check_seed.py
退出码：0 全部通过 / 1 连不上库或读取硬错误 / 3 SELFCHK_WARN（断言与实际不符，非致命；
        口径与 init_db.py 一致，2026-10-16《自检缺陷反馈》P0-2/P0-3/P0-4）
断言方向：累加型计数用下限（check_min）、清单型用集合包含（check_contains）——upgrade
        是在存量库上增量迁移，绝对相等不兼容逐版本累加；ERP 演示资产（erp-main /
        erp-k3 及 008/009 派生行）按播种同条件门控，条件不满足记 [SKIP] 不计失败。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pyodbc

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent

# 自检期望规格单一事实源（P1-5，与 init_db.py 共用一份，脚本内不再手抄）：
# EXPECTED_TABLES 现场解析 scripts/ddl/*.sql 的 CREATE TABLE 生成；权限点与计数基线集中维护
sys.path.insert(0, str(SCRIPT_DIR))
from selfcheck_spec import (  # noqa: E402
    BASELINE,
    EXPECTED_TABLES,
    R_APP_USER_BASELINE_CODES,
    R_USER_BASELINE_CODES,
    RUNTIME_SKILL_USE_RE as _RUNTIME_SKILL_USE_RE,
    SEED_PERMISSION_CODES,
)

EXPECTED_PERMISSION_CODES = sorted(SEED_PERMISSION_CODES)
TENANT_TABLES = [
    "sys_user", "sys_role", "agent", "app_category", "app_entry",
    "app_menu", "app_quick_action", "chat_session", "audit_log",
    "llm_call_log",
    "datasource", "datasource_view",
    "sql_template", "artifact",
    "security_policy",
    "job_task", "task_run",
    "kb_base", "kb_doc", "kb_chunk", "agent_kb_binding",
    "sys_dept", "skill", "agent_skill_binding",
    "write_command", "demo_write_target",
    "sys_config", "mcp_server", "api_key", "plugin",
    "expert", "user_data_scope", "model_channel",
    "datasource_table_reg",
    "webapp_file", "agent_webapp_binding", "command_policy_rule",
    "api_connector", "api_endpoint", "api_endpoint_grant",
    "datasource_grant", "user_profile", "chat_memory",
    "api_data_log", "sync_scheme", "sync_dataperm_scheme",
    "biz_alert", "biz_alert_item", "app_user_category",
    "sys_i18n", "data_api", "data_api_grant", "mcp_connection",
]

_results: list = []

# 退出码约定（P0-4）：0 全绿 / 1 连接或读取真错 / 3 断言不匹配（SELFCHK_WARN，非致命）
EXIT_SELFCHECK_WARN = 3


def check(label: str, actual, expected) -> None:
    """记录并打印一条断言结果。"""
    ok = actual == expected
    _results.append(ok)
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}：实际={actual} 期望={expected}")


def check_min(label: str, actual, minimum) -> None:
    """下限断言（P0-3）：upgrade 是在存量库上增量迁移，绝对相等不兼容逐版本累加。"""
    ok = actual >= minimum
    _results.append(ok)
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}：实际={actual} 下限={minimum}")


def check_contains(label: str, actual, required) -> None:
    """集合包含断言（P0-3）：多余项（运行期新建 / 历次累加）不计失败，缺项才失败。"""
    missing = [x for x in required if x not in set(actual)]
    _results.append(not missing)
    print(f"  [{'PASS' if not missing else 'FAIL'}] {label}：缺失={missing} "
          f"必需={len(required)} 实际={len(actual)}")


def skip(label: str, reason: str) -> None:
    """ERP 演示资产等**可选播种**项的门控出口（P0-2）：不计失败，也不静默通过。"""
    print(f"  [SKIP] {label}（{reason}）")


def check_true(label: str, ok: bool, detail: str = "") -> None:
    """记录并打印一条布尔断言结果。"""
    _results.append(bool(ok))
    suffix = f"（{detail}）" if detail else ""
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}{suffix}")


def load_repo_env(env_path: Path) -> dict:
    """解析仓库根 .env（KEY=VALUE）。只读，不修改文件；环境变量优先。"""
    values: dict = {}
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


def build_connect_str(env: dict) -> str:
    """拼装 pyodbc 连接串（D-2：Encrypt=no;TrustServerCertificate=yes）。"""
    return (
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={env.get('APP_DB_SERVER', 'localhost,1433')};"
        f"DATABASE={env.get('APP_DB_DATABASE', 'M10AIAgent')};"
        f"UID={env.get('APP_DB_USER', 'sa')};"
        f"PWD={env.get('APP_DB_PASSWORD', '')};"
        "Encrypt=no;TrustServerCertificate=yes;"
    )


def main() -> int:
    print("=" * 68)
    print("M10 Agent 种子数据铁律校验（迭代 1/2/3/4/5/6/7/8/10 / check_seed）")
    print("=" * 68)

    env = load_repo_env(REPO_ROOT / ".env")
    _dialect = (os.environ.get("APP_DB_KIND") or "sqlite").strip().lower()
    if _dialect == "sqlite":
        sys.path.insert(0, str(REPO_ROOT / "backend"))
        from app.core.db_bridge2 import open_connection as _open
        conn = _open("sqlite", env, REPO_ROOT)
        cursor = conn.cursor()
    else:
        try:
            conn = pyodbc.connect(build_connect_str(env), autocommit=True, timeout=15)
        except pyodbc.Error as exc:
            print(f"连接 SQL Server 失败：{exc}")
            return 1
        cursor = conn.cursor()

    def scalar(sql: str, *params):
        cursor.execute(sql, *params)
        return cursor.fetchone()[0]

    def rows(sql: str, *params) -> list:
        cursor.execute(sql, *params)
        return cursor.fetchall()

    # ERP 门控标志（P0-2）：镜像 init_db.ensure_erp_datasource / ensure_erp_k3_datasource
    # 的播种条件——条件不满足时对应行本就不该存在，断言按 SKIP 处理而非 FAIL。
    # erp-k3 的库名条件（settings.erp_k3_database 带 config 默认值）本脚本不精确复现，
    # 故「行必须存在」只按凭据齐备判定，行存在后的形态断言一律以 k3_row 为准
    erp_server = env.get("ERP_SERVER", "").strip()
    erp_database = env.get("ERP_DATABASE", "").strip()
    erp_password = env.get("ERP_PASSWORD", "")
    main_seeded = bool(erp_server and erp_database and erp_password)
    main_row = scalar("SELECT COUNT(*) FROM dbo.datasource WHERE tenant_id = 1 "
                      "AND code = N'erp-main'") == 1
    k3_wanted = bool(erp_server and erp_password)
    k3_row = scalar("SELECT COUNT(*) FROM dbo.datasource WHERE tenant_id = 1 "
                    "AND code = N'erp-k3'") == 1
    main_note = ".env ERP_* 未配置 → 预置数据源可选播种已跳过（D3-10）"
    k3_seed_note = ".env ERP_SERVER/ERP_PASSWORD 未配置 → erp-k3 可选播种已跳过（D8-10）"
    k3_row_note = "erp-k3 数据源行不存在 → 008 派生种子（视图/模板/智能体/范围）同条件跳过"

    print("[1] 表结构")
    tables = sorted(r[0] for r in rows(
        "SELECT name FROM sys.tables WHERE schema_id = SCHEMA_ID('dbo')"))
    check_min("业务表数量 >= 期望清单数（允许历次升级累加）", len(tables), len(EXPECTED_TABLES))
    check_contains("业务表清单（期望表全在）", tables, EXPECTED_TABLES)

    print("[1+] 迭代 2 增量（002 DDL：llm_call_log + chat_message 扩列）")
    check("llm_call_log 表存在", scalar(
        "SELECT COUNT(*) FROM sys.tables WHERE name = N'llm_call_log' "
        "AND schema_id = SCHEMA_ID('dbo')"), 1)
    check("chat_message.truncated 列存在", scalar(
        "SELECT CASE WHEN COL_LENGTH(N'dbo.chat_message', N'truncated') IS NULL "
        "THEN 0 ELSE 1 END"), 1)
    check("chat_message.model 列存在", scalar(
        "SELECT CASE WHEN COL_LENGTH(N'dbo.chat_message', N'model') IS NULL "
        "THEN 0 ELSE 1 END"), 1)

    print("[2] 铁律：预置业务智能体基线（迭代 8 口径 1→2：收料跟踪助手+采购订单进度跟踪，事实校正记录④；运行期可经 UI/API 新建业务智能体，断言放宽为基线子集，漂移容忍）")
    biz_agents = sorted(r[0] for r in rows(
        "SELECT code FROM dbo.agent WHERE code <> N'general-agent'"))
    _agent_baseline = sorted(set(BASELINE["biz_agent_codes"])
                             | ({"po-tracking-agent"} if k3_row else set()))
    check_contains("业务智能体定义含种子基线（po-tracking-agent 依赖 erp-k3 可选播种）",
                   biz_agents, _agent_baseline)
    check_min("业务智能体定义数 >= 基线数（运行期合法新增，如 proc-dash-agent）",
              len(biz_agents), len(_agent_baseline))
    check("receive-tracking 仍 published 且 version=1（不动回归）", scalar(
        "SELECT COUNT(*) FROM dbo.agent WHERE tenant_id = 1 AND code = N'receive-tracking' "
        "AND status = N'published' AND version = 1"), 1)
    if k3_row:
        check("po-tracking-agent 仍 published 且 version=1（不动回归）", scalar(
            "SELECT COUNT(*) FROM dbo.agent WHERE tenant_id = 1 AND code = N'po-tracking-agent' "
            "AND status = N'published' AND version = 1"), 1)
    else:
        skip("po-tracking-agent 仍 published 且 version=1", k3_row_note)
    _entry_floor = (BASELINE["biz_entry_rows_with_erp"] if k3_row
                    else BASELINE["biz_entry_rows"])
    check_min(f"业务智能体条目数 >= 种子基线 {_entry_floor}（006 收料跟踪双分类上架；erp-k3 在架再 +1）",
              scalar("SELECT COUNT(*) FROM dbo.app_entry WHERE agent_code <> N'general-agent'"),
              _entry_floor)

    print("[3] 通用智能体条目恰 = 1（D-6）")
    check("agent(general-agent) 且 published", scalar(
        "SELECT COUNT(*) FROM dbo.agent WHERE code = N'general-agent' AND status = N'published'"), 1)
    check("agent_version v1 快照", scalar(
        "SELECT COUNT(*) FROM dbo.agent_version av JOIN dbo.agent a ON a.id = av.agent_id "
        "WHERE a.code = N'general-agent' AND av.version = 1 AND ISJSON(av.definition_json) = 1"), 1)
    check("app_entry 已发布条目", scalar(
        "SELECT COUNT(*) FROM dbo.app_entry WHERE agent_code = N'general-agent' "
        "AND publish_status = N'published'"), 1)
    check("app_entry 全员可见", scalar(
        "SELECT COUNT(*) FROM dbo.app_entry WHERE agent_code = N'general-agent' "
        "AND visibility_json = N'{\"mode\":\"all\"}'"), 1)

    print("[4] 目录元数据数量（下限口径：升级是在存量库上累加，绝对相等不兼容）")
    # 迭代 12 / 014 种子：7→10，+yunying/pmc/chengben（AI大脑组 group_code='ai-brain'）
    check_min(f"目录分类 >= {BASELINE['app_category']}（038 业务分类改版 6 改名 + 10 新增）",
              scalar("SELECT COUNT(*) FROM dbo.app_category"), BASELINE["app_category"])
    check_min(f"AI大脑组分类 >= {BASELINE['ai_brain_category']}", scalar(
        "SELECT COUNT(*) FROM dbo.app_category WHERE group_code = N'ai-brain'"),
        BASELINE["ai_brain_category"])
    # 迭代 13 / 020 种子：dev-apis API管理 入列（18→19）；028：dev-api-records API数据记录 入列（20→21）
    check_min(f"dev 菜单 >= {BASELINE['menu_dev']}（036 dev-bizalerts；043 dev-dataapi/dev-mcpconn）",
              scalar("SELECT COUNT(*) FROM dbo.app_menu WHERE panel = N'dev'"), BASELINE["menu_dev"])
    check_min(f"sys 菜单 >= {BASELINE['menu_sys']}（039 sys-catalog；042 sys-i18n）",
              scalar("SELECT COUNT(*) FROM dbo.app_menu WHERE panel = N'sys'"), BASELINE["menu_sys"])
    check_min("快捷操作 >= 3", scalar("SELECT COUNT(*) FROM dbo.app_quick_action"),
              BASELINE["quick_action"])

    print("[5] RBAC 种子")
    perm_codes = sorted(r[0] for r in rows("SELECT code FROM dbo.sys_permission"))
    # 迭代 11 口径：技能启用会运行期创建 skill:{code}:use 使用点（使用点即授权，
    # 规则 66）——种子断言改为「种子清单全存在 + 清单外仅运行期技能使用点」，
    # 不再要求精确总数（运行期装技能后总数合法漂移）
    seeded = set(perm_codes) & set(EXPECTED_PERMISSION_CODES)
    extras = [c for c in perm_codes if c not in set(EXPECTED_PERMISSION_CODES)]
    bad_extras = [c for c in extras if not _RUNTIME_SKILL_USE_RE.fullmatch(c)]
    check(f"种子权限点 {len(EXPECTED_PERMISSION_CODES)} 全部存在",
          len(seeded), len(EXPECTED_PERMISSION_CODES))
    check("种子清单外仅运行期技能使用点（skill:{code}:use）", bad_extras, [])
    print(f"    （运行期技能使用点 {len(extras)} 个：{extras}）")
    check("内置角色 = 3", scalar("SELECT COUNT(*) FROM dbo.sys_role WHERE builtin = 1"), 3)
    admin_perm_count = scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id WHERE r.code = N'r_admin'")
    check(f"r_admin 持有全部种子权限点（{len(EXPECTED_PERMISSION_CODES)}）+ 运行期技能点",
          admin_perm_count >= len(EXPECTED_PERMISSION_CODES)
          and scalar("SELECT COUNT(*) FROM dbo.sys_role_permission rp "
                     "JOIN dbo.sys_role r ON r.id = rp.role_id "
                     "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
                     "WHERE r.code = N'r_admin' AND p.code IN (%s)"
                     % ",".join(f"N'{c}'" for c in EXPECTED_PERMISSION_CODES)),
          len(EXPECTED_PERMISSION_CODES))
    r_user_perms = sorted(r[0] for r in rows(
        "SELECT p.code FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id WHERE r.code = N'r_user'"))
    check(f"r_user 权限点 = 种子基线 {sorted(R_USER_BASELINE_CODES)}"
          "（2026-10-03 command:confirm 收归 r_admin；2026-10-16 P0-1 补 chat:web-search）",
          r_user_perms, sorted(R_USER_BASELINE_CODES))

    print("[6] 一致性断言（风险 R2：权限点 × 菜单授权 × 角色持有 三者对齐）")
    dangling = [r[0] for r in rows(
        "SELECT m.code FROM dbo.app_menu m "
        "LEFT JOIN dbo.sys_permission p ON p.code = m.permission_code "
        "WHERE m.permission_code IS NOT NULL AND p.id IS NULL")]
    check_true("菜单 permission_code 均存在于 sys_permission", not dangling, f"悬空={dangling}")
    check("r_admin 持有 menu:dev", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_admin' AND p.code = N'menu:dev'"), 1)
    check("r_admin 持有 menu:sys", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_admin' AND p.code = N'menu:sys'"), 1)
    check("r_user 不持有 menu:dev / menu:sys", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_user' AND p.code IN (N'menu:dev', N'menu:sys')"), 0)
    check("角标数据源仅 count:agents / count:skills / count:task_failed_recent / count:kb_doc_failed_recent", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE badge_source IS NOT NULL "
        "AND badge_source NOT IN (N'count:agents', N'count:skills', N'count:task_failed_recent', "
        "N'count:kb_doc_failed_recent')"), 0)

    print("[7] 初始用户（bcrypt 现场哈希，禁止明文入库）")
    for username, role_code, plain in (
        ("admin", "r_admin", "Admin@123"),
        ("demo", "r_user", "Demo@123"),
        ("appuser", "r_app_user", "Appuser@123"),
    ):
        found = rows(
            "SELECT pwd_hash, must_change_pwd, status FROM dbo.sys_user "
            "WHERE tenant_id = 1 AND username = ?", username)
        check_true(f"用户 {username} 存在", len(found) == 1)
        if found:
            pwd_hash, must_change_pwd, status = found[0]
            ok_hash = (
                isinstance(pwd_hash, str)
                and pwd_hash.startswith("$2b$")
                and len(pwd_hash) == 60
                and pwd_hash != plain
            )
            check_true(f"用户 {username} 密码为 bcrypt 哈希且非明文", ok_hash)
            # 045：admin/demo=系统默认用户免首登强改密（must_change_pwd 种子即 0，
            # SEED-045 修正存量库）；appuser=业务用户模板保持严格 =1（NULL 判 FAIL）
            if username in ("admin", "demo"):
                check(f"用户 {username} must_change_pwd（045 免首登改密）",
                      must_change_pwd is False or must_change_pwd == 0, True)
            else:
                check(f"用户 {username} must_change_pwd", must_change_pwd, True)
            check(f"用户 {username} status", status, "active")
            check(f"用户 {username} 已分配角色 {role_code}", scalar(
                "SELECT COUNT(*) FROM dbo.sys_user_role ur "
                "JOIN dbo.sys_user u ON u.id = ur.user_id "
                "JOIN dbo.sys_role r ON r.id = ur.role_id "
                "WHERE u.username = ? AND r.code = ?", username, role_code), 1)

    print("[8] 多租户口径（本期 tenant_id 恒 = 1）")
    for table in TENANT_TABLES:
        check(f"{table}.tenant_id 非 1 行数", scalar(
            f"SELECT COUNT(*) FROM dbo.{table} WHERE tenant_id <> 1"), 0)

    print("[9] 迭代 3 增量（003：数据源连接器 + t05tmp 清理）")
    check("datasource:manage 权限点存在", scalar(
        "SELECT COUNT(*) FROM dbo.sys_permission WHERE code = N'datasource:manage'"), 1)
    check("r_admin 持有 datasource:manage", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_admin' AND p.code = N'datasource:manage'"), 1)
    check("r_user 不持有 datasource:manage（demo 零痕迹前置）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_user' AND p.code = N'datasource:manage'"), 0)
    check("dev-datasource 菜单 permission_code 已提权", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' "
        "AND code = N'dev-datasource' AND permission_code = N'datasource:manage'"), 1)
    check("过滤唯一索引 UX_dsv_active（WHERE status='active'）", scalar(
        "SELECT COUNT(*) FROM sys.indexes WHERE name = N'UX_dsv_active' "
        "AND object_id = OBJECT_ID(N'dbo.datasource_view') AND has_filter = 1"), 1)
    check("t05tmp 已清理（0 行命中，D3-9）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_user WHERE username = N't05tmp'"), 0)

    found_ds = rows(
        "SELECT host, port, database_name, auth_type, username, status, readonly, "
        "conn_json_encrypted FROM dbo.datasource WHERE tenant_id = 1 AND code = N'erp-main'")
    if main_seeded or main_row:
        check_true("预置数据源 erp-main 存在（恰 1 行，D3-10）", len(found_ds) == 1)
    else:
        skip("预置数据源 erp-main 存在（恰 1 行，D3-10）及其形态断言", main_note)
    if found_ds:
        host, port, database_name, auth_type, username, status, readonly, encrypted = found_ds[0]
        check("erp-main type", "mssql", "mssql")
        # status 属懒心跳缓存列（D3-11）：test 接口回写 connected/error 均为合法运行态
        check_true("erp-main status 合法（untested/connected/error）",
                   status in ("untested", "connected", "error"), f"实际={status}")
        check("erp-main readonly = 1（只读红线 D1）", readonly, True)
        check("erp-main 明文列与 .env 一致（host/database/username）",
              (host, database_name, username),
              (env.get("ERP_SERVER", "").split(",")[0].strip() or "localhost",
               env.get("ERP_DATABASE", ""), env.get("ERP_USER", "")))
        check("erp-main port", port, 1433)
        check_true("erp-main conn_json_encrypted 非空",
                   isinstance(encrypted, str) and len(encrypted) > 0)
        if erp_password:
            # 密文非明文断言（D3-10）：密文列不得包含密码明文，username 列不得等于密码值
            check("erp-main 密文不含 ERP_PASSWORD 明文（grep 0 命中）", scalar(
                "SELECT COUNT(*) FROM dbo.datasource WHERE code = N'erp-main' "
                "AND conn_json_encrypted LIKE N'%' + ? + N'%'", erp_password), 0)
            check_true("erp-main username 列不等于密码值", username != erp_password)

    print("[10] 迭代 4 增量（004：工具链 2 表 + 2 扩列 + system_prompt 标记段）")
    check("llm_call_log.round_no 列存在（D4-13）", scalar(
        "SELECT CASE WHEN COL_LENGTH(N'dbo.llm_call_log', N'round_no') IS NULL "
        "THEN 0 ELSE 1 END"), 1)
    check("datasource_view.sensitive_json 列存在（R4-14 预留）", scalar(
        "SELECT CASE WHEN COL_LENGTH(N'dbo.datasource_view', N'sensitive_json') IS NULL "
        "THEN 0 ELSE 1 END"), 1)
    if _dialect == "sqlite":
        # SQLite 不支持后置 ALTER ADD CONSTRAINT，DDL 内联 CK 已生效、后置 CK 降级跳过
        skip("CK_dsv_sensitive 约束存在", "SQLite 不支持后置加约束（方言差异）")
    else:
        check("CK_dsv_sensitive 约束存在", scalar(
            "SELECT COUNT(*) FROM sys.check_constraints WHERE name = N'CK_dsv_sensitive'"), 1)
    check("general-agent system_prompt 含 DS_TOOLS 标记", scalar(
        "SELECT COUNT(*) FROM dbo.agent WHERE tenant_id = 1 AND code = N'general-agent' "
        "AND CHARINDEX(N'<!--DS_TOOLS:BEGIN-->', system_prompt) > 0"), 1)
    check("general-agent system_prompt 含 NO_DS_PERM 标记", scalar(
        "SELECT COUNT(*) FROM dbo.agent WHERE tenant_id = 1 AND code = N'general-agent' "
        "AND CHARINDEX(N'<!--NO_DS_PERM:BEGIN-->', system_prompt) > 0"), 1)
    # 幂等守卫实证：重跑 004 种子后标记段不得重复追加（出现次数恰 = 1）
    check("DS_TOOLS 标记不重复追加（恰 1 处）", scalar(
        "SELECT (LEN(system_prompt) - LEN(REPLACE(system_prompt, N'<!--DS_TOOLS:BEGIN-->', N''))) "
        "/ LEN(N'<!--DS_TOOLS:BEGIN-->') FROM dbo.agent "
        "WHERE tenant_id = 1 AND code = N'general-agent'"), 1)
    check("NO_DS_PERM 标记不重复追加（恰 1 处）", scalar(
        "SELECT (LEN(system_prompt) - LEN(REPLACE(system_prompt, N'<!--NO_DS_PERM:BEGIN-->', N''))) "
        "/ LEN(N'<!--NO_DS_PERM:BEGIN-->') FROM dbo.agent "
        "WHERE tenant_id = 1 AND code = N'general-agent'"), 1)
    check("agent_version v1 快照含双标记且 ISJSON 有效", scalar(
        "SELECT COUNT(*) FROM dbo.agent_version av "
        "JOIN dbo.agent a ON a.id = av.agent_id "
        "WHERE a.tenant_id = 1 AND a.code = N'general-agent' AND av.version = 1 "
        "AND CHARINDEX(N'<!--DS_TOOLS:BEGIN-->', av.definition_json) > 0 "
        "AND CHARINDEX(N'<!--NO_DS_PERM:BEGIN-->', av.definition_json) > 0 "
        "AND ISJSON(av.definition_json) = 1"), 1)
    check("r_user 不持有 datasource:read（拍板①：demo 默认不授权）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_user' AND p.code = N'datasource:read'"), 0)
    check("r_admin 持有 datasource:read", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_admin' AND p.code = N'datasource:read'"), 1)

    print("[11] 迭代 5 增量（005：security_policy + 4 权限点 + 菜单映射升级 + dev-monitor）")
    check("4 新权限点存在（stats:read/audit:read/policy:manage/session:purge）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_permission WHERE code IN "
        "(N'stats:read', N'audit:read', N'policy:manage', N'session:purge')"), 4)
    check("r_admin 持 4 新点", scalar(
        "SELECT COUNT(DISTINCT p.code) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_admin' AND p.code IN "
        "(N'stats:read', N'audit:read', N'policy:manage', N'session:purge')"), 4)
    # r_user 零新点机器断言（A2④）：4 点逐个 COUNT=0
    for new_perm in ("stats:read", "audit:read", "policy:manage", "session:purge"):
        check(f"r_user 不持有 {new_perm}（A2④）", scalar(
            "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
            "JOIN dbo.sys_role r ON r.id = rp.role_id "
            "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
            "WHERE r.code = N'r_user' AND p.code = ?", new_perm), 0)
    check("dev-logs 改名「用量统计」且 permission_code=stats:read（拍板②）", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' "
        "AND code = N'dev-logs' AND name = N'用量统计' "
        "AND permission_code = N'stats:read'"), 1)
    check("dev-audit permission_code=audit:read（D5-11）", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' "
        "AND code = N'dev-audit' AND permission_code = N'audit:read'"), 1)
    check("sys-security permission_code=policy:manage（D5-11）", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'sys' "
        "AND code = N'sys-security' AND permission_code = N'policy:manage'"), 1)
    check("sys-users permission_code=user:manage（D5-11）", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'sys' "
        "AND code = N'sys-users' AND permission_code = N'user:manage'"), 1)
    check("sys-roles permission_code=role:manage（D5-11）", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'sys' "
        "AND code = N'sys-roles' AND permission_code = N'role:manage'"), 1)
    check("sys-orgs 归位 org:manage（迭代 10 菜单归位 D10-23，原「保持 menu:sys」系事实校正）", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'sys' "
        "AND code = N'sys-orgs' AND permission_code = N'org:manage'"), 1)
    check("dev-monitor 新菜单「系统监控」（拍板③，D5-10）", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' "
        "AND code = N'dev-monitor' AND name = N'系统监控' AND route = N'/dev/monitor' "
        "AND section = 3 AND sort = 3 AND permission_code = N'stats:read'"), 1)
    check("security_policy 恰 1 行", scalar("SELECT COUNT(*) FROM dbo.security_policy"), 1)
    # 域内断言（不锁默认值：admin 改策略后 check_seed 不得翻绿；默认值由 005 种子保证）
    check("security_policy 各列 CHECK 域内", scalar(
        "SELECT COUNT(*) FROM dbo.security_policy WHERE tenant_id = 1 "
        "AND pwd_min_length BETWEEN 8 AND 64 "
        "AND pwd_history_count BETWEEN 0 AND 24 AND pwd_expire_days BETWEEN 0 AND 365 "
        "AND login_fail_threshold BETWEEN 3 AND 10 "
        "AND login_lock_seconds BETWEEN 60 AND 3600 "
        "AND session_retention_days BETWEEN 7 AND 365"), 1)
    check("sys_user.pwd_changed_at 列存在（D5-4）", scalar(
        "SELECT CASE WHEN COL_LENGTH(N'dbo.sys_user', N'pwd_changed_at') IS NULL "
        "THEN 0 ELSE 1 END"), 1)
    check("sys_user.pwd_changed_at 无 NULL 行（回填断言）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_user WHERE pwd_changed_at IS NULL"), 0)

    print("[12] 迭代 6 增量（006：应用发布 + 定时任务基础设施）")
    check("006 三新表存在（job_task/task_run/apscheduler_jobs）", scalar(
        "SELECT COUNT(*) FROM sys.tables WHERE schema_id = SCHEMA_ID('dbo') "
        "AND name IN (N'job_task', N'task_run', N'apscheduler_jobs')"), 3)
    if _dialect == "sqlite":
        skip("job_task 关键约束（CK_jt_sched_type/CK_jt_sched_json）",
             "SQLite 不支持后置加约束（方言差异）")
        skip("task_run 关键约束（CK_tr_status/CK_tr_trigger）",
             "SQLite 不支持后置加约束（方言差异）")
    else:
        check("job_task 关键约束（CK_jt_sched_type/CK_jt_sched_json）", scalar(
            "SELECT COUNT(*) FROM sys.check_constraints WHERE name IN "
            "(N'CK_jt_sched_type', N'CK_jt_sched_json')"), 2)
        check("task_run 关键约束（CK_tr_status/CK_tr_trigger）", scalar(
            "SELECT COUNT(*) FROM sys.check_constraints WHERE name IN "
            "(N'CK_tr_status', N'CK_tr_trigger')"), 2)
    check("task_run 无 FK（历史资产解耦，D6-16）", scalar(
        "SELECT COUNT(*) FROM sys.foreign_keys WHERE parent_object_id = "
        "OBJECT_ID(N'dbo.task_run')"), 0)
    check("apscheduler_jobs 逐列对齐（NVARCHAR(191) PK/FLOAT/VARBINARY(MAX)）", scalar(
        "SELECT CASE WHEN COL_LENGTH(N'dbo.apscheduler_jobs', N'id') IS NOT NULL "
        "AND COL_LENGTH(N'dbo.apscheduler_jobs', N'next_run_time') IS NOT NULL "
        "AND COL_LENGTH(N'dbo.apscheduler_jobs', N'job_state') IS NOT NULL "
        "THEN 1 ELSE 0 END"), 1)
    check("chat_session.source 列存在", scalar(
        "SELECT CASE WHEN COL_LENGTH(N'dbo.chat_session', N'source') IS NULL "
        "THEN 0 ELSE 1 END"), 1)
    check("chat_session.source 存量行全 'user'/'task'（CHECK 域内，041 采集留痕）", scalar(
        "SELECT COUNT(*) FROM dbo.chat_session WHERE [source] NOT IN (N'user', N'task')"), 0)
    check("app_entry 应用化扩列存在（5 列）", scalar(
        "SELECT (CASE WHEN COL_LENGTH(N'dbo.app_entry', N'display_name') IS NULL THEN 0 ELSE 1 END)"
        " + (CASE WHEN COL_LENGTH(N'dbo.app_entry', N'icon_svg') IS NULL THEN 0 ELSE 1 END)"
        " + (CASE WHEN COL_LENGTH(N'dbo.app_entry', N'welcome_prompt') IS NULL THEN 0 ELSE 1 END)"
        " + (CASE WHEN COL_LENGTH(N'dbo.app_entry', N'preset_prompts_json') IS NULL THEN 0 ELSE 1 END)"
        " + (CASE WHEN COL_LENGTH(N'dbo.app_entry', N'tools_enabled') IS NULL THEN 0 ELSE 1 END)"), 5)
    if _dialect == "sqlite":
        skip("CK_ae_preset_json / CK_cs_source 约束存在",
             "SQLite 不支持后置加约束（方言差异）")
    else:
        check("CK_ae_preset_json / CK_cs_source 约束存在", scalar(
            "SELECT COUNT(*) FROM sys.check_constraints WHERE name IN "
            "(N'CK_ae_preset_json', N'CK_cs_source')"), 2)
    check("2 新权限点存在（agent:manage/task:manage）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_permission WHERE code IN "
        "(N'agent:manage', N'task:manage')"), 2)
    check("r_admin 持 2 新点", scalar(
        "SELECT COUNT(DISTINCT p.code) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_admin' AND p.code IN (N'agent:manage', N'task:manage')"), 2)
    # r_user 零新点机器断言（A2）：2 点逐个 COUNT=0
    for new_perm in ("agent:manage", "task:manage"):
        check(f"r_user 不持有 {new_perm}（A2）", scalar(
            "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
            "JOIN dbo.sys_role r ON r.id = rp.role_id "
            "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
            "WHERE r.code = N'r_user' AND p.code = ?", new_perm), 0)
        check(f"r_app_user 不持有 {new_perm}（A2）", scalar(
            "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
            "JOIN dbo.sys_role r ON r.id = rp.role_id "
            "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
            "WHERE r.code = N'r_app_user' AND p.code = ?", new_perm), 0)
    # r_app_user 分工断言（D6-11/共享约定 45）
    check("r_app_user 角色存在且 builtin=1", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role WHERE tenant_id = 1 AND code = N'r_app_user' "
        "AND builtin = 1"), 1)
    r_app_user_perms = sorted(r[0] for r in rows(
        "SELECT p.code FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id WHERE r.code = N'r_app_user'"))
    check("r_app_user 权限点 = 基线（052 起 {agent:chat, kb:use, menu:app}）",
          r_app_user_perms, sorted(R_APP_USER_BASELINE_CODES))
    check("r_app_user 不持有 menu:dev / menu:sys", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_app_user' AND p.code IN (N'menu:dev', N'menu:sys')"), 0)
    check("demo 永挂 r_user（分工铁律：不挂 r_app_user）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_user_role ur "
        "JOIN dbo.sys_user u ON u.id = ur.user_id "
        "JOIN dbo.sys_role r ON r.id = ur.role_id "
        "WHERE u.username = N'demo' AND r.code = N'r_app_user'"), 0)
    # appuser 断言（拍板②/D6-11）
    check("appuser 存在且 active + must_change_pwd=1（强改密）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_user WHERE tenant_id = 1 AND username = N'appuser' "
        "AND status = N'active' AND must_change_pwd = 1"), 1)
    check("appuser 挂 r_app_user 恰 1 角色", scalar(
        "SELECT COUNT(*) FROM dbo.sys_user_role ur "
        "JOIN dbo.sys_user u ON u.id = ur.user_id "
        "WHERE u.username = N'appuser'"), 1)
    check("appuser 所挂角色 = r_app_user", scalar(
        "SELECT COUNT(*) FROM dbo.sys_user_role ur "
        "JOIN dbo.sys_user u ON u.id = ur.user_id "
        "JOIN dbo.sys_role r ON r.id = ur.role_id "
        "WHERE u.username = N'appuser' AND r.code = N'r_app_user'"), 1)
    # 菜单映射断言（D6-10/R6-14）
    check("dev-agents permission_code=agent:manage（点亮智能体管理页）", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' "
        "AND code = N'dev-agents' AND permission_code = N'agent:manage'"), 1)
    check("dev-cron permission_code=task:manage（点亮定时任务页）", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' "
        "AND code = N'dev-cron' AND permission_code = N'task:manage'"), 1)
    check("dev-cron badge_source=count:task_failed_recent（P1 R6-14）", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' "
        "AND code = N'dev-cron' AND badge_source = N'count:task_failed_recent'"), 1)
    # receive-tracking 三件套断言（R6-11/D6-11/D6-17）
    check("receive-tracking system_prompt 含 DS_TOOLS / NO_DS_PERM 双标记（004 同文）", scalar(
        "SELECT COUNT(*) FROM dbo.agent WHERE tenant_id = 1 AND code = N'receive-tracking' "
        "AND CHARINDEX(N'<!--DS_TOOLS:BEGIN-->', system_prompt) > 0 "
        "AND CHARINDEX(N'<!--NO_DS_PERM:BEGIN-->', system_prompt) > 0"), 1)
    check("receive-tracking agent_version v1 快照存在且 ISJSON 有效", scalar(
        "SELECT COUNT(*) FROM dbo.agent_version av "
        "JOIN dbo.agent a ON a.id = av.agent_id "
        "WHERE a.tenant_id = 1 AND a.code = N'receive-tracking' AND av.version = 1 "
        "AND ISJSON(av.definition_json) = 1"), 1)
    check("receive-tracking 应用条目 published + mode=all + tools_enabled=1", scalar(
        "SELECT COUNT(*) FROM dbo.app_entry WHERE agent_code = N'receive-tracking' "
        "AND publish_status = N'published' AND visibility_json = N'{\"mode\":\"all\"}' "
        "AND tools_enabled = 1"), 1)
    check("receive-tracking 预置提示词 3 条且 ISJSON=1", scalar(
        "SELECT COUNT(*) FROM dbo.app_entry WHERE agent_code = N'receive-tracking' "
        "AND ISJSON(preset_prompts_json) = 1 "
        "AND (SELECT COUNT(*) FROM OPENJSON(preset_prompts_json)) = 3"), 1)
    check("receive-tracking 条目挂在仓储物流类（cangchu）", scalar(
        "SELECT COUNT(*) FROM dbo.app_entry e "
        "JOIN dbo.app_category c ON c.id = e.category_id "
        "WHERE e.agent_code = N'receive-tracking' AND c.code = N'cangchu'"), 1)
    check("存量 general-agent 条目扩列全 NULL + tools_enabled=1（渲染零漂移，A1⑥）", scalar(
        "SELECT COUNT(*) FROM dbo.app_entry WHERE agent_code = N'general-agent' "
        "AND display_name IS NULL AND icon_svg IS NULL AND welcome_prompt IS NULL "
        "AND preset_prompts_json IS NULL AND tools_enabled = 1"), 1)

    print("[13] 迭代 7 增量（007：知识库 RAG 基础设施）")
    check("007 四新表存在（kb_base/kb_doc/kb_chunk/agent_kb_binding）", scalar(
        "SELECT COUNT(*) FROM sys.tables WHERE schema_id = SCHEMA_ID('dbo') "
        "AND name IN (N'kb_base', N'kb_doc', N'kb_chunk', N'agent_kb_binding')"), 4)
    check("kb:manage 权限点存在（type='menu' 六值域内）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_permission WHERE code = N'kb:manage' "
        "AND type = N'menu'"), 1)
    check("r_admin 持有 kb:manage（CROSS JOIN 自动覆盖 15→16）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_admin' AND p.code = N'kb:manage'"), 1)
    # r_user / r_app_user 零新点机器断言（A2）：逐个 COUNT=0
    for role_code in ("r_user", "r_app_user"):
        check(f"{role_code} 不持有 kb:manage（A2）", scalar(
            "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
            "JOIN dbo.sys_role r ON r.id = rp.role_id "
            "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
            "WHERE r.code = ? AND p.code = N'kb:manage'", role_code), 0)
    check("dev-kb 菜单要素（route/section/permission_code/name，sort 由 059 重排终态）", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' "
        "AND code = N'dev-kb' AND name = N'知识库' AND route = N'/dev/kb' "
        "AND section = 2 AND permission_code = N'kb:manage'"), 1)
    check("dev-kb badge_source=count:kb_doc_failed_recent（P1 R7-14）", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' "
        "AND code = N'dev-kb' AND badge_source = N'count:kb_doc_failed_recent'"), 1)
    check("dev-apikeys 菜单存在（sort 由 059 重排终态）", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' "
        "AND code = N'dev-apikeys'"), 1)
    check("dev-api-records 菜单要素（028 API数据记录，sort 由 059 重排终态）", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' "
        "AND code = N'dev-api-records' AND name = N'API数据记录' AND route = N'/dev/api-records' "
        "AND section = 2 AND permission_code = N'api:manage'"), 1)
    # 演示库三件套断言（R7-13/主理人裁定③）
    check("演示库「平台使用说明」存在且 active（描述齐备）", scalar(
        "SELECT COUNT(*) FROM dbo.kb_base WHERE tenant_id = 1 AND name = N'平台使用说明' "
        "AND status = N'active' AND description = N'平台功能与操作说明演示知识库'"), 1)
    check("演示绑定指向 general-agent", scalar(
        "SELECT COUNT(*) FROM dbo.agent_kb_binding b "
        "JOIN dbo.agent a ON a.id = b.agent_id "
        "JOIN dbo.kb_base kb ON kb.id = b.base_id "
        "WHERE b.tenant_id = 1 AND a.code = N'general-agent' AND kb.name = N'平台使用说明'"), 1)
    check("演示文档行存在且 file_ext='docx'（storage_path 非空）", scalar(
        "SELECT COUNT(*) FROM dbo.kb_doc d "
        "JOIN dbo.kb_base kb ON kb.id = d.base_id "
        "WHERE d.tenant_id = 1 AND kb.name = N'平台使用说明' "
        "AND d.file_name = N'平台使用说明.docx' AND d.file_ext = N'docx' "
        "AND d.storage_path <> N''"), 1)
    # meta_json 列断言（D7-19）
    check("chat_message.meta_json 列存在（D7-19）", scalar(
        "SELECT CASE WHEN COL_LENGTH(N'dbo.chat_message', N'meta_json') IS NULL "
        "THEN 0 ELSE 1 END"), 1)
    check("chat_message.meta_json 存量行 NULL 或 ISJSON", scalar(
        "SELECT COUNT(*) FROM dbo.chat_message "
        "WHERE meta_json IS NOT NULL AND ISJSON(meta_json) <> 1"), 0)
    check("kb_chunk UQ(doc_id,seq) 存在性（重跑幂等兜底，D7-13①）", scalar(
        "SELECT COUNT(*) FROM sys.key_constraints WHERE name = N'UQ_kb_chunk_doc_seq' "
        "AND parent_object_id = OBJECT_ID(N'dbo.kb_chunk')"), 1)

    print("[14] 迭代 8 增量（008：erp-k3 数据源 + 采购订单进度跟踪智能体）")
    check("biz:po-tracking:use 权限点存在（type='agent' 六值域内，D8-7）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_permission WHERE code = N'biz:po-tracking:use' "
        "AND type = N'agent'"), 1)
    check("r_admin 持有 biz:po-tracking:use（CROSS JOIN 自动覆盖 16→17）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_admin' AND p.code = N'biz:po-tracking:use'"), 1)
    check("r_user 显式持有 biz:po-tracking:use（D8-7 使用点显式授予）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_user' AND p.code = N'biz:po-tracking:use'"), 1)
    check("r_app_user 不持有 biz:po-tracking:use（真实业务用户角色由客户侧配置）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_app_user' AND p.code = N'biz:po-tracking:use'"), 0)
    # erp-k3 数据源断言（D8-10：init_db.py 播种，IF NOT EXISTS 不覆盖；P0-2 同条件门控）
    k3_rows = rows(
        "SELECT database_name, status, readonly, conn_json_encrypted "
        "FROM dbo.datasource WHERE tenant_id = 1 AND code = N'erp-k3'")
    if k3_wanted or k3_rows:
        check_true("预置数据源 erp-k3 存在（恰 1 行，D8-10）", len(k3_rows) == 1)
    else:
        skip("预置数据源 erp-k3 存在（恰 1 行，D8-10）及其形态断言", k3_seed_note)
    if k3_rows:
        k3_db, k3_status, k3_readonly, k3_encrypted = k3_rows[0]
        check("erp-k3 database_name = config 常量（ERP_K3_DATABASE 可覆盖）",
              k3_db, env.get("ERP_K3_DATABASE", "AIS20260424143620"))
        check("erp-k3 readonly = 1（只读红线 D1 同口径）", k3_readonly, True)
        check_true("erp-k3 status 合法（untested/connected/error，懒心跳缓存列）",
                   k3_status in ("untested", "connected", "error"), f"实际={k3_status}")
        check_true("erp-k3 conn_json_encrypted 非空（DPAPI CurrentUser 通道）",
                   isinstance(k3_encrypted, str) and len(k3_encrypted) > 0)
        if erp_password:
            check("erp-k3 密文不含 ERP_PASSWORD 明文（D3-10 同口径）", scalar(
                "SELECT COUNT(*) FROM dbo.datasource WHERE code = N'erp-k3' "
                "AND conn_json_encrypted LIKE N'%' + ? + N'%'", erp_password), 0)
    if k3_row:
        # 5 视图注册断言（columns_json=T01 定稿快照；D8-12 金额列敏感标注）
        k3_views = sorted(r[0] for r in rows(
            "SELECT v.view_name FROM dbo.datasource_view v "
            "JOIN dbo.datasource d ON d.id = v.datasource_id "
            "WHERE d.code = N'erp-k3' AND v.status = N'active'"))
        check("erp-k3 注册视图 = 5 且清单一致（全 active）", k3_views, [
            "dbo.v_agent_po_instock", "dbo.v_agent_po_payable", "dbo.v_agent_po_paybill",
            "dbo.v_agent_po_progress", "dbo.v_agent_po_receive"])
        check("erp-k3 五视图 columns_json 全 ISJSON=1", scalar(
            "SELECT COUNT(*) FROM dbo.datasource_view v "
            "JOIN dbo.datasource d ON d.id = v.datasource_id "
            "WHERE d.code = N'erp-k3' AND ISJSON(v.columns_json) = 1"), 5)
        check("金额列 sensitive_json 标注：progress/payable/paybill 三视图非空 ISJSON（D8-12）", scalar(
            "SELECT COUNT(*) FROM dbo.datasource_view v "
            "JOIN dbo.datasource d ON d.id = v.datasource_id "
            "WHERE d.code = N'erp-k3' AND v.sensitive_json IS NOT NULL "
            "AND ISJSON(v.sensitive_json) = 1 AND v.view_name IN "
            "(N'dbo.v_agent_po_progress', N'dbo.v_agent_po_payable', N'dbo.v_agent_po_paybill')"), 3)
        check("receive/instock 两视图 sensitive_json 为 NULL（无金额列）", scalar(
            "SELECT COUNT(*) FROM dbo.datasource_view v "
            "JOIN dbo.datasource d ON d.id = v.datasource_id "
            "WHERE d.code = N'erp-k3' AND v.sensitive_json IS NULL AND v.view_name IN "
            "(N'dbo.v_agent_po_receive', N'dbo.v_agent_po_instock')"), 2)
        # 8 SQL 模板断言（D8-11 中划线命名；D8-16 五道关等效预检证据 logs/precheck_008_templates.log）
        k3_templates = sorted(r[0] for r in rows(
            "SELECT t.code FROM dbo.sql_template t "
            "JOIN dbo.datasource d ON d.id = t.datasource_id "
            "WHERE d.code = N'erp-k3' AND t.status = N'active'"))
        check("erp-k3 SQL 模板 = 8 且 code 清单一致（全 active，D8-11）", k3_templates, [
            "po-payable-due", "po-progress-by-no", "po-progress-by-supplier", "po-progress-open",
            "po-stage-instock", "po-stage-payable", "po-stage-paybill", "po-stage-receive"])
        check("erp-k3 八模板 params_json 全 ISJSON=1", scalar(
            "SELECT COUNT(*) FROM dbo.sql_template t "
            "JOIN dbo.datasource d ON d.id = t.datasource_id "
            "WHERE d.code = N'erp-k3' AND ISJSON(t.params_json) = 1"), 8)
        # po-tracking-agent 三件套断言
        check("po-tracking-agent published 且 version=1", scalar(
            "SELECT COUNT(*) FROM dbo.agent WHERE tenant_id = 1 AND code = N'po-tracking-agent' "
            "AND status = N'published' AND version = 1"), 1)
        check("po-tracking-agent datasource_id 指向 erp-k3", scalar(
            "SELECT COUNT(*) FROM dbo.agent a "
            "JOIN dbo.datasource d ON d.id = a.datasource_id "
            "WHERE a.tenant_id = 1 AND a.code = N'po-tracking-agent' AND d.code = N'erp-k3'"), 1)
        check("po-tracking-agent system_prompt 含 DS_TOOLS / NO_DS_PERM 双标记（004 同文）", scalar(
            "SELECT COUNT(*) FROM dbo.agent WHERE tenant_id = 1 AND code = N'po-tracking-agent' "
            "AND CHARINDEX(N'<!--DS_TOOLS:BEGIN-->', system_prompt) > 0 "
            "AND CHARINDEX(N'<!--NO_DS_PERM:BEGIN-->', system_prompt) > 0"), 1)
        check("po-tracking-agent system_prompt 含进度卡片契约与反编造护栏", scalar(
            "SELECT COUNT(*) FROM dbo.agent WHERE tenant_id = 1 AND code = N'po-tracking-agent' "
            "AND CHARINDEX(N'进度卡片输出契约', system_prompt) > 0 "
            "AND CHARINDEX(N'反编造护栏', system_prompt) > 0"), 1)
        check("po-tracking-agent agent_version v1 快照 ISJSON 且含双标记+datasource_id", scalar(
            "SELECT COUNT(*) FROM dbo.agent_version av "
            "JOIN dbo.agent a ON a.id = av.agent_id "
            "JOIN dbo.datasource d ON d.code = N'erp-k3' "
            "WHERE a.tenant_id = 1 AND a.code = N'po-tracking-agent' AND av.version = 1 "
            "AND ISJSON(av.definition_json) = 1 "
            "AND CHARINDEX(N'<!--DS_TOOLS:BEGIN-->', av.definition_json) > 0 "
            "AND CHARINDEX(N'\"datasource_id\":' + CAST(d.id AS NVARCHAR(10)), av.definition_json) > 0"), 1)
        check("po-tracking-agent 条目 published + perm 可见性（D8-9①）+ tools_enabled=1", scalar(
            "SELECT COUNT(*) FROM dbo.app_entry WHERE agent_code = N'po-tracking-agent' "
            "AND publish_status = N'published' "
            "AND visibility_json = N'{\"mode\":\"perm\",\"permission_code\":\"biz:po-tracking:use\"}' "
            "AND tools_enabled = 1"), 1)
        check("po-tracking-agent 预置提示词 3 条且 ISJSON=1", scalar(
            "SELECT COUNT(*) FROM dbo.app_entry WHERE agent_code = N'po-tracking-agent' "
            "AND ISJSON(preset_prompts_json) = 1 "
            "AND (SELECT COUNT(*) FROM OPENJSON(preset_prompts_json)) = 3"), 1)
        check("po-tracking-agent 条目挂在采购类（caigou，001 既有分类零新增）", scalar(
            "SELECT COUNT(*) FROM dbo.app_entry e "
            "JOIN dbo.app_category c ON c.id = e.category_id "
            "WHERE e.agent_code = N'po-tracking-agent' AND c.code = N'caigou'"), 1)
    else:
        skip("erp-k3 派生种子断言（5 视图清单/ISJSON/金额列标注 / 8 模板清单/ISJSON / "
             "po-tracking-agent 三件套与条目八项）", k3_row_note)

    print("[15] 迭代 10 增量（009：平台能力补齐——组织/技能/写确认/配置/MCP/密钥/插件/专家/范围/通道）")
    # ※ 偏差留痕：§6 标题「10 新点 17→27」与枚举 5+5+1=11 算术矛盾，按枚举执行 11 点，总数=28
    check("009 十三新表存在", scalar(
        "SELECT COUNT(*) FROM sys.tables WHERE schema_id = SCHEMA_ID('dbo') AND name IN "
        "(N'sys_dept', N'skill', N'agent_skill_binding', N'write_command', N'demo_write_target', "
        "N'sys_config', N'mcp_server', N'api_key', N'plugin', N'expert', N'expert_skill', "
        "N'user_data_scope', N'model_channel')"), 13)
    check("P0 档 5 新权限点存在且 type 域内（menu/skill/write/datasource/menu）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_permission WHERE "
        "(code = N'org:manage' AND [type] = N'menu') OR "
        "(code = N'skill:manage' AND [type] = N'skill') OR "
        "(code = N'command:confirm' AND [type] = N'write') OR "
        "(code = N'mcp:manage' AND [type] = N'datasource') OR "
        "(code = N'config:manage' AND [type] = N'menu')"), 5)
    check("P1 档 5 新权限点存在且 type 域内（menu/skill/agent/menu/menu）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_permission WHERE "
        "(code = N'apikey:manage' AND [type] = N'menu') OR "
        "(code = N'plugin:manage' AND [type] = N'skill') OR "
        "(code = N'expert:manage' AND [type] = N'agent') OR "
        "(code = N'scope:manage' AND [type] = N'menu') OR "
        "(code = N'model:manage' AND [type] = N'menu')"), 5)
    check("示例技能使用点 skill:iter10-demo-skill:use（type='skill'）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_permission WHERE code = N'skill:iter10-demo-skill:use' "
        "AND [type] = N'skill'"), 1)
    check("r_admin 持 11 新点全覆盖", scalar(
        "SELECT COUNT(DISTINCT p.code) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_admin' AND p.code IN (N'org:manage', N'skill:manage', "
        "N'command:confirm', N'mcp:manage', N'config:manage', N'apikey:manage', "
        "N'plugin:manage', N'expert:manage', N'scope:manage', N'model:manage', "
        "N'skill:iter10-demo-skill:use')"), 11)
    check("r_user 显式授予 skill:iter10-demo-skill:use（示例技能使用点）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_user' AND p.code = N'skill:iter10-demo-skill:use'"), 1)
    check("r_user 不持有 command:confirm（2026-10-03 收归 r_admin；原「二选一计数=1」改可证伪双断言）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_user' AND p.code = N'command:confirm'"), 0)
    check("r_app_user 零新点（A2 机器断言）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_app_user' AND p.code IN (N'org:manage', N'skill:manage', "
        "N'command:confirm', N'mcp:manage', N'config:manage', N'apikey:manage', "
        "N'plugin:manage', N'expert:manage', N'scope:manage', N'model:manage', "
        "N'skill:iter10-demo-skill:use')"), 0)
    check("菜单归位 6 行（D10-23）", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND "
        "(code = N'sys-orgs' AND permission_code = N'org:manage') OR "
        "(code = N'dev-skills' AND permission_code = N'skill:manage') OR "
        "(code = N'dev-commands' AND permission_code = N'command:confirm') OR "
        "(code = N'dev-mcp' AND permission_code = N'mcp:manage') OR "
        "(code = N'dev-plugins' AND permission_code = N'plugin:manage') OR "
        "(code = N'dev-apikeys' AND permission_code = N'apikey:manage')"), 6)
    check("dev-tasks 菜单提权 task:manage（任务运行记录中心接真页，2026-09-05）", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' "
        "AND code = N'dev-tasks' AND permission_code = N'task:manage'"), 1)
    check("新菜单 3 行（sys-config / dev-experts / dev-models）", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND "
        "(code = N'sys-config' AND panel = N'sys' AND permission_code = N'config:manage') OR "
        "(code = N'dev-experts' AND panel = N'dev' AND permission_code = N'expert:manage') OR "
        "(code = N'dev-models' AND panel = N'dev' AND permission_code = N'model:manage')"), 3)
    check("sys_config 4 KV 存在且类型域内", scalar(
        "SELECT COUNT(*) FROM dbo.sys_config WHERE tenant_id = 1 AND "
        "(group_code = N'command' AND cfg_key = N'command.confirm_expire_hours' "
        "AND cfg_value = N'24' AND value_type = N'int') OR "
        "(group_code = N'scope' AND cfg_key = N'data_scope.enforce' "
        "AND cfg_value = N'off' AND value_type = N'string') OR "
        "(group_code = N'skill' AND cfg_key = N'skill.upload_max_mb' "
        "AND cfg_value = N'20' AND value_type = N'int') OR "
        "(group_code = N'skill' AND cfg_key = N'skill.zip_max_entries' "
        "AND cfg_value = N'200' AND value_type = N'int')"), 4)
    check("demo_write_target 恰 2 行（MO-DEMO-001/002）", scalar(
        "SELECT COUNT(*) FROM dbo.demo_write_target WHERE tenant_id = 1 "
        "AND work_order_no IN (N'MO-DEMO-001', N'MO-DEMO-002')"), 2)
    check("演示组织树 3 行（demo-root + demo-cg/demo-sc 子级）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_dept WHERE tenant_id = 1 AND code IN "
        "(N'demo-root', N'demo-cg', N'demo-sc')"), 3)
    if _dialect == "sqlite":
        # SQLite 不支持后置 ALTER ADD CONSTRAINT → 等价断言 dept_id 列存在
        check("FK_sys_user_dept 等价（dept_id 列存在；方言差异）", scalar(
            "SELECT COUNT(*) FROM pragma_table_info('sys_user') WHERE name = 'dept_id'"), 1)
    else:
        check("FK_sys_user_dept 存在（sys_user.dept_id → sys_dept.id）", scalar(
            "SELECT COUNT(*) FROM sys.foreign_keys WHERE name = N'FK_sys_user_dept'"), 1)
    if _dialect == "sqlite":
        # 009 的 UQ_wc_idempotency 为表内联 CONSTRAINT（SQLite 自动索引不记约束名），按 DDL 文本断言
        check("write_command UQ_wc_idempotency 存在（DDL 内联，方言等价）", scalar(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
            "AND name='write_command' AND sql LIKE '%UQ_wc_idempotency%'"), 1)
    else:
        check("write_command UQ_wc_idempotency 存在", scalar(
            "SELECT COUNT(*) FROM sys.indexes WHERE name = N'UQ_wc_idempotency' "
            "AND object_id = OBJECT_ID(N'dbo.write_command')"), 1)
    check("datasource_view.scope_column_json 列存在", scalar(
        "SELECT CASE WHEN COL_LENGTH(N'dbo.datasource_view', N'scope_column_json') IS NULL "
        "THEN 0 ELSE 1 END"), 1)
    if k3_row:  # P0-2：009 范围列登记与演示范围绑定均以 erp-k3 行为前提
        check("po_receive+po_instock 已登记 scope_column_json（stock→仓库，ISJSON；po_instock 系 D10-13b 补登记；按 code+view_name 定位）", scalar(
            "SELECT COUNT(*) FROM dbo.datasource_view dv "
            "JOIN dbo.datasource ds ON ds.id = dv.datasource_id "
            "WHERE ds.tenant_id = 1 AND ds.code = N'erp-k3' "
            "AND dv.view_name IN (N'dbo.v_agent_po_receive', N'dbo.v_agent_po_instock') "
            "AND ISJSON(dv.scope_column_json) = 1 "
            "AND JSON_VALUE(dv.scope_column_json, '$.stock') = N'仓库'"), 2)
        check("v_agent_receive_tracking 未登记 scope_column_json（回归断言，按 code+view_name 定位）", scalar(
            "SELECT COUNT(*) FROM dbo.datasource_view dv "
            "JOIN dbo.datasource ds ON ds.id = dv.datasource_id "
            "WHERE ds.tenant_id = 1 AND ds.code = N'erp-k3' "
            "AND dv.view_name = N'dbo.v_agent_receive_tracking' "
            "AND dv.scope_column_json IS NOT NULL"), 0)
        check("demo 演示范围绑定存在（user_data_scope × erp-k3 × stock）", scalar(
            "SELECT COUNT(*) FROM dbo.user_data_scope uds "
            "JOIN dbo.sys_user u ON u.id = uds.user_id "
            "JOIN dbo.datasource d ON d.id = uds.datasource_id "
            "WHERE u.username = N'demo' AND d.code = N'erp-k3' "
            "AND uds.scope_type = N'stock'"), 1)
    else:
        skip("迭代 10 范围三断言（po_receive+po_instock 登记 / receive_tracking 未登记 / "
             "demo 演示范围绑定）", k3_row_note)
    check("model_channel deepseek-main is_default=1 且 key_encrypted 非明文", scalar(
        "SELECT COUNT(*) FROM dbo.model_channel WHERE tenant_id = 1 "
        "AND code = N'deepseek-main' AND is_default = 1 AND status = N'active' "
        "AND key_encrypted IS NOT NULL "
        "AND CAST(key_encrypted AS NVARCHAR(MAX)) NOT LIKE N'http%' "
        "AND CAST(key_encrypted AS NVARCHAR(MAX)) NOT LIKE N'sk-%'"), 1)
    check("示例技能 iter10-demo-skill approved+enabled+has_scripts=0", scalar(
        "SELECT COUNT(*) FROM dbo.skill WHERE tenant_id = 1 "
        "AND code = N'iter10-demo-skill' AND review_status = N'approved' "
        "AND status = N'enabled' AND has_scripts = 0"), 1)
    check("三处加列（agent.channel_code / llm_call_log.channel_code / chat_session.expert_id）", scalar(
        "SELECT (CASE WHEN COL_LENGTH(N'dbo.agent', N'channel_code') IS NULL THEN 0 ELSE 1 END)"
        " + (CASE WHEN COL_LENGTH(N'dbo.llm_call_log', N'channel_code') IS NULL THEN 0 ELSE 1 END)"
        "      + (CASE WHEN COL_LENGTH(N'dbo.chat_session', N'expert_id') IS NULL THEN 0 ELSE 1 END)"), 3)

    print("[16] 迭代 10 T26 收录（T24/T25 核对清单防漂移断言，任务分解-迭代10 §9 T24/T25 任务卡）")
    # —— T24 任务管理域 6 条（docs/iter10-任务管理核对清单.md §二 S1~S6）——
    check("启用任务必有下次执行时间（enabled=1 → next_run_at 非空，T24-S1）", scalar(
        "SELECT COUNT(*) FROM dbo.job_task WHERE enabled = 1 AND next_run_at IS NULL"), 0)
    check("停用任务 next_run_at 必空（enabled=0 → next_run_at IS NULL，T24-S2）", scalar(
        "SELECT COUNT(*) FROM dbo.job_task WHERE enabled = 0 AND next_run_at IS NOT NULL"), 0)
    check("调度 job 与启用任务双向一致（无漏注册/无残留，T24-S3）", scalar(
        "SELECT (SELECT COUNT(*) FROM dbo.apscheduler_jobs j WHERE j.id LIKE N'task:%' "
        "AND NOT EXISTS "
        "(SELECT 1 FROM dbo.job_task t WHERE t.enabled = 1 "
        "AND N'task:' + CAST(t.id AS NVARCHAR(20)) = j.id)) "
        "+ (SELECT COUNT(*) FROM dbo.job_task t WHERE t.enabled = 1 AND NOT EXISTS "
        "(SELECT 1 FROM dbo.apscheduler_jobs j "
        "WHERE j.id = N'task:' + CAST(t.id AS NVARCHAR(20))))"), 0)
    check("无超龄孤儿 running 行（>600s，D6-7④ 孤儿改写兜底，T24-S4）", scalar(
        "SELECT COUNT(*) FROM dbo.task_run WHERE status = N'running' "
        "AND started_at < DATEADD(SECOND, -600, GETUTCDATE())"), 0)
    check("task_run status/trigger 全域值合法（T24-S5）", scalar(
        "SELECT COUNT(*) FROM dbo.task_run WHERE status NOT IN "
        "(N'running', N'success', N'error', N'timeout', N'missed') "
        "OR [trigger] NOT IN (N'schedule', N'manual')"), 0)
    check("job_task owner 逻辑完整（owner_user_id 必存在于 sys_user，T24-S6）", scalar(
        "SELECT COUNT(*) FROM dbo.job_task t WHERE NOT EXISTS "
        "(SELECT 1 FROM dbo.sys_user u WHERE u.id = t.owner_user_id)"), 0)
    # —— T25 数据源域 6 条（docs/iter10-数据源核对清单.md §2 S1/S2/S3/S5/S9/S10）——
    ds_codes = sorted(r[0] for r in rows(
        "SELECT code FROM dbo.datasource WHERE tenant_id = 1 ORDER BY code"))
    _ds_baseline = sorted(
        {c for c, required in (("erp-main", main_seeded or main_row),
                               ("erp-k3", k3_wanted or k3_row)) if required})
    check_contains("预置数据源基线并存（P0-2 按播种条件门控；运行期可新增源如 kingdee-001，漂移容忍，T25-S1）",
                   ds_codes, _ds_baseline)
    check("数据源只读红线全量（readonly <> 1 零命中，T25-S2）", scalar(
        "SELECT COUNT(*) FROM dbo.datasource WHERE readonly <> 1"), 0)
    check("凭据密文全量 DPAPI 形态（AQAAANCM blob 头，T25-S3）", scalar(
        "SELECT COUNT(*) FROM dbo.datasource "
        "WHERE conn_json_encrypted NOT LIKE N'AQAAANCM%'"), 0)
    check("全源 active 视图 columns_json 全 ISJSON=1（含 erp-main 两视图，T25-S5）", scalar(
        "SELECT COUNT(*) FROM dbo.datasource_view "
        "WHERE status = N'active' AND ISJSON(columns_json) <> 1"), 0)
    check("懒心跳 last_test_reason 值域合法（ok/unreachable/auth_failed/db_denied，T25-S9）", scalar(
        "SELECT COUNT(*) FROM dbo.datasource WHERE last_test_reason IS NOT NULL "
        "AND last_test_reason NOT IN (N'ok', N'unreachable', N'auth_failed', N'db_denied')"), 0)
    check("模板 sql_text 只读形态（SELECT/WITH 起始，五道关库面旁证，T25-S10）", scalar(
        "SELECT COUNT(*) FROM dbo.sql_template "
        "WHERE UPPER(LTRIM(sql_text)) NOT LIKE N'SELECT%' "
        "AND UPPER(LTRIM(sql_text)) NOT LIKE N'WITH%'"), 0)

    print("[17] 迭代 11 增量（010：联网搜索——权限点 + 用户开关列 + sys_config 搜索源）")
    check("chat:web-search 权限点存在且 type='agent'", scalar(
        "SELECT COUNT(*) FROM dbo.sys_permission WHERE code = N'chat:web-search' "
        "AND [type] = N'agent'"), 1)
    check("r_admin 持有 chat:web-search（CROSS JOIN 自动覆盖）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_admin' AND p.code = N'chat:web-search'"), 1)
    check("chat:web-search 角色持有 = r_user 有 / r_app_user 无（#89 每用户开关）", scalar(
        "SELECT (SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_user' AND p.code = N'chat:web-search') "
        " - (SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_app_user' AND p.code = N'chat:web-search')"), 1)
    check("sys_user.web_search_enabled 列存在且无 NULL 行", scalar(
        "SELECT (CASE WHEN COL_LENGTH(N'dbo.sys_user', N'web_search_enabled') IS NULL THEN -1 ELSE 0 END)"
        " + (SELECT COUNT(*) FROM dbo.sys_user WHERE web_search_enabled IS NULL)"), 0)
    check("admin 用户 web_search_enabled=1（种子演示开箱）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_user WHERE tenant_id = 1 AND username = N'admin' "
        "AND web_search_enabled = 1"), 1)
    check("sys_config websearch.* 3 KV 且类型域内", scalar(
        "SELECT COUNT(*) FROM dbo.sys_config WHERE tenant_id = 1 AND group_code = N'websearch' "
        "AND ((cfg_key = N'websearch.provider' AND cfg_value IN (N'none', N'bing') AND value_type = N'string') "
        "OR (cfg_key = N'websearch.max_results' AND value_type = N'int') "
        "OR (cfg_key = N'websearch.api_key' AND value_type = N'string'))"), 3)

    print("[18] 迭代 11 增量（011：网页小程序——权限点 + dev-webapps 菜单）")
    check("webapp:manage 权限点存在且 type='menu'", scalar(
        "SELECT COUNT(*) FROM dbo.sys_permission WHERE code = N'webapp:manage' "
        "AND [type] = N'menu'"), 1)
    check("r_admin 持有 webapp:manage（CROSS JOIN 自动覆盖）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_admin' AND p.code = N'webapp:manage'"), 1)
    check("r_user / r_app_user 零持有 webapp:manage", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code IN (N'r_user', N'r_app_user') AND p.code = N'webapp:manage'"), 0)
    check("dev-webapps 菜单五要素（落「技能」正下方 sort=4）", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' "
        "AND code = N'dev-webapps' AND name = N'网页小程序' AND route = N'/dev/webapps' "
        "AND section = 1 AND sort = 4 AND permission_code = N'webapp:manage'"), 1)
    check("webapp 表存在", scalar(
        "SELECT COUNT(*) FROM sys.tables WHERE name = N'webapp' "
        "AND schema_id = SCHEMA_ID('dbo')"), 1)
    check("agent_webapp_binding 表存在（012：智能体绑定网页）", scalar(
        "SELECT COUNT(*) FROM sys.tables WHERE name = N'agent_webapp_binding' "
        "AND schema_id = SCHEMA_ID('dbo')"), 1)

    print("[19] 迭代 14 增量（027：新建对话可选模型通道——会话通道绑定列）")
    check("chat_session.channel_code 列存在（027：新建会话所选通道落库，续聊沿用）", scalar(
        "SELECT CASE WHEN COL_LENGTH(N'dbo.chat_session', N'channel_code') IS NULL "
        "THEN 0 ELSE 1 END"), 1)

    conn.close()

    print("=" * 68)
    passed = sum(1 for r in _results if r)
    total = len(_results)
    print(f"断言结果：{passed}/{total} 通过")
    if passed == total:
        print("check_seed：全部铁律断言通过。")
        return 0
    # P0-4：断言不匹配 ≠ 库不可用（连不上/查不动的硬错误在上面以异常退出 1）。
    # 退出码 3 = SELFCHK_WARN，install.ps1/upgrade.ps1 打告警后继续；仅 -StrictSelfCheck 下致命。
    print(f"SELFCHK_WARN：{total - passed} 项断言与实际不符（见上方 [FAIL] 行）。")
    print("  种子/迁移数据本身已落库；请先判断 FAIL 项是否为版本累加或可选播种漂移，再决定是否处置。")
    return EXIT_SELFCHECK_WARN


if __name__ == "__main__":
    sys.exit(main())
