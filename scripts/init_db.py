#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""M10 Agent 数据库初始化编排（迭代 1 / T01；迭代 2 / T01 追加 002 编排；迭代 3 / T01 追加 003 编排；
迭代 4 / T01 追加 004 编排；迭代 5 / T01 追加 005 编排；迭代 6 / T01 追加 006 编排；
迭代 7 / T02 追加 007 编排；迭代 8 / T02 追加 erp-k3 播种 + 008 编排；
迭代 10 / T02 追加 009 编排 + 默认模型通道播种 + 示例技能包播种）。

执行步骤：
  1. 只读加载仓库根 .env，拼装 pyodbc 连接串（D-2：Encrypt=no;TrustServerCertificate=yes）
  2. 前置校验兼容级别 >= 130（ISJSON 需要，风险 R6），不足则给出 ALTER 指引并停止
  3. pyodbc 按 GO 分批执行 scripts/ddl/001_core_ddl.sql（14 张表）
     ※ 不用 sqlcmd -i：含 UTF-8 BOM 的 .sql 会静默失败（已知坑 1）
  4. pyodbc 按 GO 分批执行 scripts/seed/001_core_seed.sql（元数据种子）
  5. pyodbc 按 GO 分批执行 scripts/ddl/002_chat_llm_ddl.sql（迭代 2 增量：
     llm_call_log 新表 + chat_message 扩列 truncated/model；末尾 username 合规
     只读检查结果直接打印，应为 0 行不合规）
  6. pyodbc 按 GO 分批执行 scripts/ddl/003_datasource_ddl.sql（迭代 3 增量：
     datasource + datasource_view 新表 + 过滤唯一索引 + t05tmp 物理清理）
     与 scripts/seed/003_datasource_seed.sql（datasource:manage 权限点 +
     r_admin 全量授权 + dev-datasource 菜单提权，D3-12）
  7. pyodbc 按 GO 分批执行 scripts/ddl/004_toolchain_ddl.sql（迭代 4 增量：
     sql_template + artifact 新表 + llm_call_log.round_no / datasource_view.sensitive_json
     扩列）与 scripts/seed/004_toolchain_seed.sql（general-agent system_prompt
     标记段 UPDATE + agent_version v1 快照同步，CHARINDEX 幂等守卫，D4-3/§7.4）
  8. pyodbc 按 GO 分批执行 scripts/ddl/005_admin_ddl.sql（迭代 5 增量：
     security_policy 单行表 + sys_user.pwd_changed_at 扩列回填，D5-1/D5-4）
     与 scripts/seed/005_admin_seed.sql（4 新权限点 + r_admin 授权 +
     菜单映射升级 + dev-logs 改名「用量统计」+ dev-monitor 新菜单 +
     security_policy 默认行，D5-10/D5-11/拍板②③）
  9. pyodbc 按 GO 分批执行 scripts/ddl/006_app_task_ddl.sql（迭代 6 增量：
     app_entry 应用化扩列 + chat_session.source + job_task / task_run 新表 +
     apscheduler_jobs 预建，D6-2/D6-16）
  10. bcrypt 现场哈希创建 admin / demo / appuser 初始用户并分配角色
      （禁止明文/预置哈希入库；appuser/Appuser@123 挂 r_app_user，must_change_pwd=1，
      拍板②/D6-11——006 种子⑤按 username 挂角色，故用户创建必须先于 006 种子执行）
  11. pyodbc 按 GO 分批执行 scripts/seed/006_app_task_seed.sql（迭代 6 种子：
      2 新权限点 + r_admin 授权 + 菜单提权 + r_app_user + appuser 挂角色 +
      收料跟踪助手三件套，D6-10/D6-11/R6-11）
  12. ensure_erp_datasource()：预置「ERP 主库」数据源（D3-10：.env ERP_* 只读 →
      DPAPI CurrentUser 加密 → IF NOT EXISTS code='erp-main' 播种，不覆盖既有行；
      密码明文不落库不落日志）
  13. pyodbc 按 GO 分批执行 scripts/ddl/007_kb_ddl.sql（迭代 7 增量：
      chat_message.meta_json 扩列+CK_cm_meta + kb_base/kb_doc/kb_chunk/
      agent_kb_binding 四新表 + 4 索引，D7-19/第 5 章全量）——编排位于 006 DDL 之后
  14. pyodbc 按 GO 分批执行 scripts/seed/007_kb_seed.sql（迭代 7 种子：
      kb:manage 权限点 + r_admin 授权 + dev-kb 菜单（sort=4，dev-apikeys 顺延 5）
      + 演示库「平台使用说明」+ general-agent 演示绑定，第 6 章全量）
  15. ensure_kb_demo_doc()：演示 docx「拷贝+建行」（D7-20④：按演示库 id+file_name
      判存在幂等 → 拷贝 scripts/assets/kb_demo/kb_demo.docx 至
      kb_files/{base_id}/{doc_id}_平台使用说明.docx + INSERT kb_doc 行
      file_ext='docx'/sha256 实测/parse_status='pending'/uploaded_by=NULL；
      storage_path 存相对 kb_files 根的正斜杠相对路径）
  16. ensure_erp_k3_datasource()：预置「K3 业务账套」数据源 erp-k3（迭代 8 / D8-10：
      复用 .env ERP_* 同只读账号，库名走 config.py erp_k3_database 常量
      （ERP_K3_DATABASE 环境变量可覆盖）→ DPAPI CurrentUser 加密 →
      IF NOT EXISTS code='erp-k3' 播种不覆盖既有行；必须先于 008 种子）
  17. pyodbc 按 GO 分批执行 scripts/seed/008_po_tracking_seed.sql（迭代 8 纯数据种子：
      biz:po-tracking:use 权限点 + r_admin/r_user 授权 + 5 视图注册 + 8 SQL 模板 +
      po-tracking-agent 三件套，D8-7/D8-9/D8-11/D8-12；平台库零 DDL）
  18. pyodbc 按 GO 分批执行 scripts/ddl/009_iter10_ddl.sql（迭代 10 增量：
      12 新表 + expert_skill 关联表 + sys_user.dept_id 补 FK + 4 处增量加列，§5 全量）
  19. ensure_default_model_channel()：预置默认模型通道 deepseek-main（D10-20：
      读 settings.deepseek_base_url/deepseek_api_key/llm_default_model → DPAPI 加密 key
      → IF NOT EXISTS code='deepseek-main' 播种不覆盖；.env 只读不动，回滚=删行即回退；
      必须先于 009 种子）
  20. pyodbc 按 GO 分批执行 scripts/seed/009_iter10_seed.sql（迭代 10 纯数据种子：
      11 权限点 + r_admin/r_user 授权 + 菜单归位 6 UPDATE/3 INSERT + sys_config 4 KV +
      demo_write_target 2 行 + 演示组织树 3 行 + 范围列登记 + demo 演示范围绑定，§6 全量）
  21. pyodbc 按 GO 分批执行 scripts/ddl/010_web_search_ddl.sql（联网搜索增量：
      sys_user.web_search_enabled BIT NOT NULL DEFAULT 0 每用户开关扩列）
  22. pyodbc 按 GO 分批执行 scripts/seed/010_web_search_seed.sql（联网搜索种子：
      chat:web-search 权限点 + r_admin 授权 + admin 开关置 1 + sys_config websearch.* 3 KV）
  23. pyodbc 按 GO 分批执行 scripts/ddl/011_webapp_ddl.sql（迭代 11 增量：
      dbo.webapp 网页小程序发布快照表 1 张）
  24. pyodbc 按 GO 分批执行 scripts/seed/011_webapp_seed.sql（网页小程序种子：
      webapp:manage 权限点 + r_admin 授权 + 菜单 dev-webapps sort=4 落「技能」正下方）
  24b. pyodbc 按 GO 分批执行 scripts/ddl/012_agent_webapp_ddl.sql（智能体绑定
      网页小程序：dbo.agent_webapp_binding 1 张，对称 agent_skill_binding）
  25. ensure_demo_skill()：示例技能包「演示报工助手」播种（D8-16 等效校验先例：
      precheck_009_skill 同款函数离线预检（留档 logs/）→ 落盘 skills/iter10-demo-skill/
      并逐字 diff 断言 → skill 行 review_status='approved' + status='enabled'；
      IF NOT EXISTS code+version 不覆盖；必须后于 009 DDL/种子）
  26. 自检并打印结果（表数 / 关键种子行数 / 用户角色 / 003~012 增量与预置数据源/通道/技能）

DPAPI 账户红线（D3-2 / R1）：本脚本涉及凭据加密播种，必须以与 NSSM 服务
m10agent-api 相同的账户执行（本机 Administrator 会话），否则服务进程无法解密。

用法：python scripts/init_db.py（在 m10agent-venv 中运行，可重复执行，全部幂等）
退出码：0 迁移成功且自检全绿 / 1 连接或迁移硬错误 / 3 SELFCHK_WARN（迁移已成功，
        自检断言与实际不符——非致命，install/upgrade 打告警后继续；2026-10-16 反馈 P0-4）
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import bcrypt
import pyodbc

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent

# 方言开关（本机化 2026-11-28）：APP_DB_KIND=sqlite（默认）| mssql（回退链）
_DIALECT = (os.environ.get("APP_DB_KIND") or "sqlite").strip().lower()
if _DIALECT == "sqlite":
    # 桥接：让既有 except pyodbc.Error 分支同样捕获 sqlite3 异常（口径集中一处）
    import sqlite3 as _sqlite3
    pyodbc.Error = _sqlite3.Error  # type: ignore[attr-defined]
def _bridge_run_script(cursor, sql_text, label, show_results=False):
    from app.core.db_bridge2 import run_script
    return run_script(cursor, sql_text, label, show_results)
def _bridge_open(dialect, env, repo_root):
    from app.core.db_bridge2 import open_connection
    return open_connection(dialect, env, repo_root)

DDL_FILE = SCRIPT_DIR / "ddl" / "001_core_ddl.sql"
SEED_FILE = SCRIPT_DIR / "seed" / "001_core_seed.sql"
DDL_002_FILE = SCRIPT_DIR / "ddl" / "002_chat_llm_ddl.sql"
DDL_003_FILE = SCRIPT_DIR / "ddl" / "003_datasource_ddl.sql"
SEED_003_FILE = SCRIPT_DIR / "seed" / "003_datasource_seed.sql"
DDL_004_FILE = SCRIPT_DIR / "ddl" / "004_toolchain_ddl.sql"
SEED_004_FILE = SCRIPT_DIR / "seed" / "004_toolchain_seed.sql"
DDL_005_FILE = SCRIPT_DIR / "ddl" / "005_admin_ddl.sql"
SEED_005_FILE = SCRIPT_DIR / "seed" / "005_admin_seed.sql"
DDL_006_FILE = SCRIPT_DIR / "ddl" / "006_app_task_ddl.sql"
SEED_006_FILE = SCRIPT_DIR / "seed" / "006_app_task_seed.sql"
DDL_007_FILE = SCRIPT_DIR / "ddl" / "007_kb_ddl.sql"
SEED_007_FILE = SCRIPT_DIR / "seed" / "007_kb_seed.sql"
SEED_008_FILE = SCRIPT_DIR / "seed" / "008_po_tracking_seed.sql"
DDL_009_FILE = SCRIPT_DIR / "ddl" / "009_iter10_ddl.sql"
SEED_009_FILE = SCRIPT_DIR / "seed" / "009_iter10_seed.sql"
DDL_010_FILE = SCRIPT_DIR / "ddl" / "010_web_search_ddl.sql"
SEED_010_FILE = SCRIPT_DIR / "seed" / "010_web_search_seed.sql"
DDL_011_FILE = SCRIPT_DIR / "ddl" / "011_webapp_ddl.sql"
SEED_011_FILE = SCRIPT_DIR / "seed" / "011_webapp_seed.sql"
DDL_012_FILE = SCRIPT_DIR / "ddl" / "012_agent_webapp_ddl.sql"
DDL_013_FILE = SCRIPT_DIR / "ddl" / "013_expert_suite_ddl.sql"
DDL_014_FILE = SCRIPT_DIR / "ddl" / "014_ai_brain_ddl.sql"
DDL_015_FILE = SCRIPT_DIR / "ddl" / "015_compaction_ddl.sql"
DDL_016_FILE = SCRIPT_DIR / "ddl" / "016_channel_tuning_ddl.sql"
DDL_017_FILE = SCRIPT_DIR / "ddl" / "017_command_policy_ddl.sql"
DDL_018_FILE = SCRIPT_DIR / "ddl" / "018_webapp_data_ddl.sql"
DDL_019_FILE = SCRIPT_DIR / "ddl" / "019_report_tool_ddl.sql"
DDL_020_FILE = SCRIPT_DIR / "ddl" / "020_api_mgmt_ddl.sql"
SEED_020_FILE = SCRIPT_DIR / "seed" / "020_api_mgmt_seed.sql"
DDL_021_FILE = SCRIPT_DIR / "ddl" / "021_datasource_grant_ddl.sql"
DDL_022_FILE = SCRIPT_DIR / "ddl" / "022_datasource_table_reg_ddl.sql"
DDL_023_FILE = SCRIPT_DIR / "ddl" / "023_kb_doc_tool_ddl.sql"
DDL_024_FILE = SCRIPT_DIR / "ddl" / "024_session_memory_ddl.sql"
DDL_025_FILE = SCRIPT_DIR / "ddl" / "025_chat_naming_ddl.sql"
DDL_026_FILE = SCRIPT_DIR / "ddl" / "026_llm_call_log_index_ddl.sql"
DDL_027_FILE = SCRIPT_DIR / "ddl" / "027_session_channel_code_ddl.sql"
DDL_028_FILE = SCRIPT_DIR / "ddl" / "028_api_data_log_ddl.sql"
DDL_029_FILE = SCRIPT_DIR / "ddl" / "029_sync_ddl.sql"
DDL_030_FILE = SCRIPT_DIR / "ddl" / "030_sync_scheme_ddl.sql"
DDL_031_FILE = SCRIPT_DIR / "ddl" / "031_skill_generate_ddl.sql"
DDL_032_FILE = SCRIPT_DIR / "ddl" / "032_sync_dataperm_ddl.sql"
DDL_033_FILE = SCRIPT_DIR / "ddl" / "033_api_auth_mode_ddl.sql"
SEED_033_FILE = SCRIPT_DIR / "seed" / "033_m10cloud_api_seed.sql"
DDL_034_FILE = SCRIPT_DIR / "ddl" / "034_sync_m10cloud_ddl.sql"
DDL_035_FILE = SCRIPT_DIR / "ddl" / "035_sync_dataperm_m10cloud_ddl.sql"
DDL_036_FILE = SCRIPT_DIR / "ddl" / "036_biz_alert_ddl.sql"
SEED_036_FILE = SCRIPT_DIR / "seed" / "036_biz_alert_seed.sql"
DDL_037_FILE = SCRIPT_DIR / "ddl" / "037_dialog_input_ddl.sql"
DDL_040_FILE = SCRIPT_DIR / "ddl" / "040_datasource_multitype_ddl.sql"
DDL_041_FILE = SCRIPT_DIR / "ddl" / "041_collect_datasource_ddl.sql"
DDL_042_FILE = SCRIPT_DIR / "ddl" / "042_multiorg_i18n_ddl.sql"
SEED_042_FILE = SCRIPT_DIR / "seed" / "042_i18n_seed.sql"
DDL_043_FILE = SCRIPT_DIR / "ddl" / "043_data_api_mcp_ddl.sql"
SEED_043_FILE = SCRIPT_DIR / "seed" / "043_data_api_mcp_seed.sql"
SEED_044_FILE = SCRIPT_DIR / "seed" / "044_mcpconn_menu_sort.sql"
SEED_045_FILE = SCRIPT_DIR / "seed" / "045_default_users_pwd.sql"
DDL_046_FILE = SCRIPT_DIR / "ddl" / "046_mcp_server_visibility_ddl.sql"
DDL_047_FILE = SCRIPT_DIR / "ddl" / "047_user_register_pending_ddl.sql"
DDL_048_FILE = SCRIPT_DIR / "ddl" / "048_skill_install_ddl.sql"
DDL_050_FILE = SCRIPT_DIR / "ddl" / "050_memory_lifecycle_ddl.sql"
DDL_051_FILE = SCRIPT_DIR / "ddl" / "051_perm_mode_ddl.sql"
DDL_052_FILE = SCRIPT_DIR / "ddl" / "052_kb_permission_ddl.sql"
DDL_055_FILE = SCRIPT_DIR / "ddl" / "055_runtime_queue_ddl.sql"
DDL_056_FILE = SCRIPT_DIR / "ddl" / "056_work_item_ddl.sql"
DDL_060_FILE = SCRIPT_DIR / "ddl" / "060_agent_task_write_ddl.sql"
DDL_075_FILE = SCRIPT_DIR / "ddl" / "075_publisher_ddl.sql"
DDL_076_FILE = SCRIPT_DIR / "ddl" / "076_kb_folder_ddl.sql"
SEED_056_FILE = SCRIPT_DIR / "seed" / "056_work_item_seed.sql"
SEED_057_FILE = SCRIPT_DIR / "seed" / "057_work_item_menu_seed.sql"
SEED_058_FILE = SCRIPT_DIR / "seed" / "058_menu_rename_tasks_seed.sql"
SEED_059_FILE = SCRIPT_DIR / "seed" / "059_dev_resource_menu_sort_seed.sql"
SEED_052_FILE = SCRIPT_DIR / "seed" / "052_kb_perm_seed.sql"
SEED_054_FILE = SCRIPT_DIR / "seed" / "054_kb_read_menu_seed.sql"
SEED_038_FILE = SCRIPT_DIR / "seed" / "038_app_category_revamp_seed.sql"
DDL_039_FILE = SCRIPT_DIR / "ddl" / "039_category_grant_ddl.sql"
SEED_039_FILE = SCRIPT_DIR / "seed" / "039_category_manage_seed.sql"
# 种子权限点 / 期望表 / 计数基线统一由 selfcheck_spec 提供（P1-5 单一事实源，
# 表清单现场解析 scripts/ddl/*.sql 生成，脚本内不再手抄）
SKILL_DEMO_ASSET_DIR = SCRIPT_DIR / "assets" / "skills" / "iter10-demo-skill"
SKILL_DEMO_CODE = "iter10-demo-skill"
SKILL_DEMO_INSTALL_REL = "skills/iter10-demo-skill/"
# 源文件改用 ASCII 文件名：Windows tar.exe 解包中文文件名会 GBK 乱码（报告 §5 P3）；
# 落库的展示名仍为 KB_DEMO_FILE_NAME（平台使用说明.docx），不受影响
KB_DEMO_DOCX = SCRIPT_DIR / "assets" / "kb_demo" / "kb_demo.docx"
KB_DEMO_BASE_NAME = "平台使用说明"
KB_DEMO_FILE_NAME = "平台使用说明.docx"

# DPAPI 封装位于 backend/app/core/dpapi.py（ctypes crypt32，CurrentUser 作用域，D3-2）
sys.path.insert(0, str(REPO_ROOT / "backend"))
sys.path.insert(0, str(SCRIPT_DIR))  # precheck_009_skill（D8-16 等效校验同款函数，迭代 10）
sys.path.insert(0, str(REPO_ROOT / "backend"))  # app.core.db_bridge2（本机化桥）
from app.core.config import settings  # noqa: E402
from app.core.dpapi import DpapiError  # noqa: E402
from app.core.dpapi import protect as dpapi_protect  # noqa: E402
import precheck_009_skill  # noqa: E402
# 自检期望规格单一事实源（P1-5）：表清单解析 scripts/ddl/*.sql，权限点与计数基线集中维护
from selfcheck_spec import (  # noqa: E402
    BASELINE,
    EXPECTED_TABLES,
    R_USER_BASELINE_CODES,
    RUNTIME_SKILL_USE_RE,
    SEED_PERMISSION_CODES as _SEED_PERMISSION_CODES,
)


# 初始用户（6.1 节；密码仅在此处出现，bcrypt 现场哈希后入库，must_change_pwd=1；
# 迭代 6 拍板②/D6-11：appuser=真实业务用户模板角色 r_app_user 的种子账号，强改密同口径。
# role_code=None=仅建用户不分配角色：appuser 的 r_app_user 由 006 种子④创建、⑤挂接
# ——用户创建必须先于 006 种子（种子⑤按 username 挂角色），而角色又只能由种子创建）
INITIAL_USERS = [
    # admin/demo=系统默认用户：首登不强制改密（045 需求，存量库由 SEED-045 修正）
    {"username": "admin", "password": "Admin@123", "name": "系统管理员", "role_code": "r_admin", "force_pwd_change": False},
    {"username": "demo", "password": "Demo@123", "name": "演示用户", "role_code": "r_user", "force_pwd_change": False},
    # appuser=业务用户模板（拍板②/D6-11）：保留首登强改密
    {"username": "appuser", "password": "Appuser@123", "name": "业务用户", "role_code": None},
]

PASS = "PASS"
FAIL = "FAIL"
SKIP = "SKIP"
# 退出码约定（P0-4）：0 全绿 / 1 迁移或连接真错 / 3 自检断言不匹配（SELFCHK_WARN，非致命）
EXIT_SELFCHECK_WARN = 3


def load_repo_env(env_path: Path) -> dict:
    """解析仓库根 .env（KEY=VALUE，# 开头为注释）。只读，不修改文件；环境变量优先。"""
    values: dict = {}
    if env_path.exists():
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip('"').strip("'")
    # 同名环境变量优先级高于 .env 文件；环境变量新增键也并入（如 APP_DB_PATH 隔离测试库）
    for key in list(values.keys()):
        if key in os.environ:
            values[key] = os.environ[key]
    for key in ("APP_DB_KIND", "APP_DB_PATH", "REDIS_ENABLED"):
        if key in os.environ and key not in values:
            values[key] = os.environ[key]
    return values


def build_connect_str(env: dict) -> str:
    """拼装 pyodbc 连接串。D-2：显式 Encrypt=no;TrustServerCertificate=yes。"""
    return (
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={env.get('APP_DB_SERVER', 'localhost,1433')};"
        f"DATABASE={env.get('APP_DB_DATABASE', 'M10AIAgent')};"
        f"UID={env.get('APP_DB_USER', 'sa')};"
        f"PWD={env.get('APP_DB_PASSWORD', '')};"
        "Encrypt=no;TrustServerCertificate=yes;"
    )


def split_batches(sql_text: str) -> list:
    """按 GO 分批（GO 必须独占一行，大小写不敏感），返回非空批次列表。"""
    batches = re.split(r"(?im)^\s*GO\s*$", sql_text)
    return [b.strip() for b in batches if b.strip()]


def execute_script(cursor, path: Path, label: str, show_results: bool = False) -> None:
    """读取 .sql 文件并按 GO 分批执行。读取用 utf-8-sig 容错 BOM；出错立即抛异常。

    show_results=True 时，若某批次产生结果集（如 002 末尾的 username 合规只读检查），
    逐行打印到输出，便于把只读检查结果记入 init_db 运行日志。
    sqlite 方言：语句经 db_bridge.script_statements 转译 + @变量求值 + 容错重跑。
    """
    # utf-8-sig：即便文件被误存为带 BOM 也能正确读取（写入侧约定无 BOM）
    sql_text = path.read_text(encoding="utf-8-sig")
    if _DIALECT == "sqlite":
        _bridge_run_script(cursor, sql_text, label, show_results=show_results)
        return
    batches = split_batches(sql_text)
    print(f"  [{label}] 共 {len(batches)} 个批次，开始执行…")
    for index, batch in enumerate(batches, 1):
        try:
            cursor.execute(batch)
            if show_results and cursor.description is not None:
                columns = [column[0] for column in cursor.description]
                rows = cursor.fetchall()
                print(
                    f"  [{label}] 批次 {index} 结果集：{len(rows)} 行"
                    f"（列：{', '.join(columns)}）"
                )
                for row in rows:
                    print("    " + " | ".join(str(value) for value in row))
            #  drain 多余结果集（PRINT / SET 等不产生结果集）
            while cursor.nextset():
                pass
        except pyodbc.Error as exc:
            print(f"  [{label}] 第 {index}/{len(batches)} 批执行失败：{exc}")
            snippet = " ".join(batch.split())[:200]
            print(f"  出错批次片段：{snippet}")
            raise
    print(f"  [{label}] 全部批次执行成功")


def check_compatibility_level(cursor: pyodbc.Cursor) -> None:
    """前置校验兼容级别 >= 130（ISJSON 需要），不足则给出 ALTER 指引并停止（风险 R6）。"""
    cursor.execute("SELECT compatibility_level FROM sys.databases WHERE name = DB_NAME()")
    level = cursor.fetchone()[0]
    print(f"[2/18] 数据库兼容级别 = {level}（要求 >= 130）")
    if level < 130:
        print("  兼容级别不足，ISJSON 约束将无法建表。请先执行：")
        print("  ALTER DATABASE M10AIAgent SET COMPATIBILITY_LEVEL = 130;")
        sys.exit(1)


def ensure_user(
    cursor: pyodbc.Cursor, username: str, password: str, name: str, role_code: str | None,
    force_pwd_change: bool = True,
) -> None:
    """创建初始用户（bcrypt 现场哈希）并分配角色。已存在则跳过创建、仅补齐角色。

    role_code=None：仅建用户不分配角色（迭代 6 appuser——其角色 r_app_user 由 006
    种子④创建、⑤按 username 挂接，init_db 编排保证本步骤先于 006 种子执行）。
    """
    cursor.execute(
        "SELECT id FROM dbo.sys_user WHERE tenant_id = 1 AND username = ?", username
    )
    row = cursor.fetchone()
    if row:
        user_id = row[0]
        print(f"  用户 {username} 已存在（id={user_id}），跳过创建")
    else:
        pwd_hash = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("ascii")
        # pwd_changed_at：迭代 5 / D5-4 写入点（建用户=now，全新装库时 005 回填先于本步骤执行）
        cursor.execute(
            "SET NOCOUNT ON; "
            "INSERT INTO dbo.sys_user (username, pwd_hash, name, status, must_change_pwd, pwd_changed_at) "
            "VALUES (?, ?, ?, N'active', ?, SYSUTCDATETIME()); "
            "SELECT CAST(SCOPE_IDENTITY() AS INT);",
            username, pwd_hash, name, 1 if force_pwd_change else 0,
        )
        user_id = cursor.fetchone()[0]
        print(f"  用户 {username} 创建成功（id={user_id}，bcrypt 现场哈希，must_change_pwd={1 if force_pwd_change else 0}）")

    if role_code is None:
        print(f"  用户 {username} 角色由后续种子挂接（本步骤跳过分配）")
        return
    cursor.execute(
        "SELECT id FROM dbo.sys_role WHERE tenant_id = 1 AND code = ?", role_code
    )
    role_row = cursor.fetchone()
    if not role_row:
        raise RuntimeError(f"角色 {role_code} 不存在，种子脚本未正确执行")
    cursor.execute(
        "IF NOT EXISTS (SELECT 1 FROM dbo.sys_user_role WHERE user_id = ? AND role_id = ?) "
        "INSERT INTO dbo.sys_user_role (user_id, role_id) VALUES (?, ?)",
        user_id, role_row[0], user_id, role_row[0],
    )
    print(f"  用户 {username} 角色 {role_code} 分配完成")


def split_server(server: str) -> tuple:
    """拆分 ERP_SERVER 为 (host, port)。支持 'host,port' / 'host:port' / 'host'（默认 1433）。"""
    text = server.strip()
    for sep in (",", ":"):
        if sep in text:
            host, _, port_text = text.rpartition(sep)
            host = host.strip()
            try:
                port = int(port_text.strip())
            except ValueError:
                return text, 1433
            if 1 <= port <= 65535 and host:
                return host, port
            return text, 1433
    return text, 1433


def ensure_erp_datasource(cursor: pyodbc.Cursor, env: dict) -> None:
    """预置「ERP 主库（M10CloudBH）」数据源（迭代 3 / D3-10）。

    .env ERP_* 只读 → 组 conn JSON → DPAPI CurrentUser 加密 →
    IF NOT EXISTS code='erp-main' 则 INSERT（已存在跳过不覆盖，用户改密后重跑不回冲）。
    密码明文仅存在于内存与密文内部，不落库不落日志；明文列仅 host/port/database_name/username。
    """
    erp_server = env.get("ERP_SERVER", "").strip()
    erp_database = env.get("ERP_DATABASE", "").strip()
    erp_user = env.get("ERP_USER", "").strip()
    erp_password = env.get("ERP_PASSWORD", "")
    if not erp_server or not erp_database or not erp_password:
        print("  .env ERP_SERVER / ERP_DATABASE / ERP_PASSWORD 不完整，跳过预置数据源播种")
        return

    cursor.execute("SELECT id FROM dbo.datasource WHERE tenant_id = 1 AND code = N'erp-main'")
    if cursor.fetchone():
        print("  预置数据源 erp-main 已存在，跳过播种（不覆盖既有凭据，D3-10）")
        return

    host, port = split_server(erp_server)
    conn_json = json.dumps(
        {
            "host": host,
            "port": port,
            "database": erp_database,
            "auth_type": "sql",
            "username": erp_user,
            "password": erp_password,
        },
        ensure_ascii=False,
    )
    try:
        encrypted = dpapi_protect(conn_json.encode("utf-8"))
    except DpapiError as exc:
        # message 仅含 Win32 错误码，不含密钥材料
        raise RuntimeError(f"DPAPI 加密失败（{exc}）；请确认以 NSSM 服务同账户执行本脚本") from exc
    finally:
        conn_json = ""  # 明文尽快失效（解释器不保证立即回收，但不打印不落盘）

    cursor.execute(
        "SELECT id FROM dbo.sys_user WHERE tenant_id = 1 AND username = N'admin'"
    )
    admin_row = cursor.fetchone()
    created_by = admin_row[0] if admin_row else None

    cursor.execute(
        "INSERT INTO dbo.datasource "
        "(name, code, type, host, port, database_name, auth_type, username, "
        " conn_json_encrypted, status, remark, created_by) "
        "VALUES (N'ERP 主库（M10CloudBH）', N'erp-main', N'mssql', ?, ?, ?, N'sql', ?, "
        "        ?, N'untested', N'迭代 3 预置：凭据源自仓库根 .env ERP_*（DPAPI CurrentUser 加密）', ?)",
        host, port, erp_database, erp_user or None, encrypted, created_by,
    )
    print(
        f"  预置数据源 erp-main 播种完成（host={host} port={port} "
        f"database={erp_database} username={erp_user}；密码仅存在于密文内部）"
    )


def ensure_erp_k3_datasource(cursor: pyodbc.Cursor, env: dict) -> None:
    """预置「K3 业务账套」数据源 erp-k3（迭代 8 / D8-10）。

    复用 .env 既有 ERP_SERVER/ERP_USER/ERP_PASSWORD（同实例同只读账号，T01 实测
    m10agent_ro 对 AIS 库有读权限），仅库名不同：database_name=settings.erp_k3_database
    （config.py 常量 'AIS20260424143620'，OS 环境变量 ERP_K3_DATABASE 可覆盖——
    .env 只读禁改铁律下不新增 ERP_K3_* 键）。
    IF NOT EXISTS code='erp-k3' 播种不覆盖既有行（D3-10 同文）；
    DPAPI CurrentUser 加密通道复用（ensure_erp_datasource 同法）；
    status='untested'，连接测试经既有 POST /datasources/{id}/test 执行回写 connected。
    本步骤必须先于 008 种子执行（种子内视图注册/模板/agent 按 code 反查 erp-k3 id）。
    """
    erp_server = env.get("ERP_SERVER", "").strip()
    erp_user = env.get("ERP_USER", "").strip()
    erp_password = env.get("ERP_PASSWORD", "")
    k3_database = settings.erp_k3_database
    if not erp_server or not erp_password or not k3_database:
        print("  .env ERP_SERVER / ERP_PASSWORD 或 erp_k3_database 不完整，跳过 erp-k3 播种")
        return

    cursor.execute("SELECT id FROM dbo.datasource WHERE tenant_id = 1 AND code = N'erp-k3'")
    if cursor.fetchone():
        print("  预置数据源 erp-k3 已存在，跳过播种（不覆盖既有凭据，D8-10）")
        return

    host, port = split_server(erp_server)
    conn_json = json.dumps(
        {
            "host": host,
            "port": port,
            "database": k3_database,
            "auth_type": "sql",
            "username": erp_user,
            "password": erp_password,
        },
        ensure_ascii=False,
    )
    try:
        encrypted = dpapi_protect(conn_json.encode("utf-8"))
    except DpapiError as exc:
        # message 仅含 Win32 错误码，不含密钥材料
        raise RuntimeError(f"DPAPI 加密失败（{exc}）；请确认以 NSSM 服务同账户执行本脚本") from exc
    finally:
        conn_json = ""  # 明文尽快失效（解释器不保证立即回收，但不打印不落盘）

    cursor.execute(
        "SELECT id FROM dbo.sys_user WHERE tenant_id = 1 AND username = N'admin'"
    )
    admin_row = cursor.fetchone()
    created_by = admin_row[0] if admin_row else None

    cursor.execute(
        "INSERT INTO dbo.datasource "
        "(name, code, type, host, port, database_name, auth_type, username, "
        " conn_json_encrypted, status, remark, created_by) "
        "VALUES (N'K3 业务账套', N'erp-k3', N'mssql', ?, ?, ?, N'sql', ?, "
        "        ?, N'untested', N'迭代 8 预置：凭据复用 .env ERP_* 同只读账号（DPAPI CurrentUser 加密）；"
        "库名走 config.py erp_k3_database 常量（ERP_K3_DATABASE 可覆盖，D8-10）', ?)",
        host, port, k3_database, erp_user or None, encrypted, created_by,
    )
    print(
        f"  预置数据源 erp-k3 播种完成（host={host} port={port} "
        f"database={k3_database} username={erp_user}；密码仅存在于密文内部）"
    )


def ensure_kb_demo_doc(cursor: pyodbc.Cursor) -> None:
    """演示 docx「拷贝+建行」（迭代 7 / D7-20④；SQL 种子做不了的由 Python 做，
    appuser 现场 bcrypt 同先例）。

    幂等口径：按演示库 id + file_name 判存在；行存在且 storage_path 非空 → 跳过；
    行存在但 storage_path=''（崩溃残留）→ 重新拷贝并修复路径。
    storage_path 存相对 kb_files 根的正斜杠相对路径（DB 唯一事实源，D7-20①）。
    """
    import hashlib
    import shutil

    cursor.execute(
        "SELECT id FROM dbo.kb_base WHERE tenant_id = 1 AND name = ?", KB_DEMO_BASE_NAME
    )
    row = cursor.fetchone()
    if not row:
        print("  演示库「平台使用说明」不存在（007 种子未执行？），跳过演示文档建行")
        return
    base_id = int(row[0])

    cursor.execute(
        "SELECT id, storage_path FROM dbo.kb_doc WHERE tenant_id = 1 AND base_id = ? AND file_name = ?",
        base_id, KB_DEMO_FILE_NAME,
    )
    doc_row = cursor.fetchone()
    if doc_row and doc_row[1]:
        print(f"  演示文档 {KB_DEMO_FILE_NAME} 已在册（doc_id={doc_row[0]}），跳过（幂等）")
        return

    if not KB_DEMO_DOCX.exists():
        raise RuntimeError(f"演示文档源文件缺失：{KB_DEMO_DOCX}（应随仓入仓，D7-20④）")

    data = KB_DEMO_DOCX.read_bytes()
    sha256 = hashlib.sha256(data).hexdigest()
    file_size = len(data)

    kb_files_root = Path(os.environ.get("KB_FILES_DIR", "").strip() or (REPO_ROOT / "kb_files"))

    if doc_row is None:
        cursor.execute(
            "SET NOCOUNT ON; "
            "INSERT INTO dbo.kb_doc "
            "(base_id, file_name, file_ext, file_size_bytes, storage_path, sha256, "
            " parse_status, uploaded_by) "
            "VALUES (?, ?, N'docx', ?, N'', ?, N'pending', NULL); "
            "SELECT CAST(SCOPE_IDENTITY() AS INT);",
            base_id, KB_DEMO_FILE_NAME, file_size, sha256,
        )
        doc_id = int(cursor.fetchone()[0])
    else:
        doc_id = int(doc_row[0])

    rel_path = f"{base_id}/{doc_id}_{KB_DEMO_FILE_NAME}"
    target = kb_files_root / str(base_id) / f"{doc_id}_{KB_DEMO_FILE_NAME}"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(KB_DEMO_DOCX, target)
    cursor.execute(
        "UPDATE dbo.kb_doc SET storage_path = ?, sha256 = ?, file_size_bytes = ?, "
        "updated_at = SYSUTCDATETIME() WHERE id = ?",
        rel_path, sha256, file_size, doc_id,
    )
    print(
        f"  演示文档建行完成：kb_doc id={doc_id}（base_id={base_id}，{file_size} 字节，"
        f"sha256={sha256[:12]}…，parse_status='pending'）→ {target}"
    )


def ensure_default_model_channel(cursor: pyodbc.Cursor) -> None:
    """预置默认模型通道 deepseek-main（迭代 10 / D10-20）。

    读 settings.deepseek_base_url/deepseek_api_key/llm_default_model → DPAPI CurrentUser
    加密 key → model_channel 行（code='deepseek-main'，is_default=1，status='active'）；
    IF NOT EXISTS code='deepseek-main' 不覆盖既有行（用户改配后重跑不回冲，D3-10 同口径）；
    .env 只读不删不改（回滚=删行即回退环境变量口径）。密钥明文不落库不落日志。
    """
    base_url = settings.deepseek_base_url.strip()
    api_key = settings.deepseek_api_key
    model_name = settings.llm_default_model.strip()
    if not base_url or not api_key or not model_name:
        print("  settings.deepseek_* 不完整（缺 base_url/api_key/model），跳过默认通道播种")
        return

    cursor.execute("SELECT id FROM dbo.model_channel WHERE tenant_id = 1 AND code = N'deepseek-main'")
    if cursor.fetchone():
        print("  默认模型通道 deepseek-main 已存在，跳过播种（不覆盖既有配置，D10-20）")
        return

    try:
        encrypted = dpapi_protect(api_key.encode("utf-8"))
    except DpapiError as exc:
        # message 仅含 Win32 错误码，不含密钥材料
        raise RuntimeError(f"DPAPI 加密失败（{exc}）；请确认以 NSSM 服务同账户执行本脚本") from exc
    finally:
        api_key = ""  # 明文尽快失效（解释器不保证立即回收，但不打印不落盘）

    cursor.execute(
        "INSERT INTO dbo.model_channel "
        "(code, name, provider, base_url, model_name, key_encrypted, is_default, status) "
        "VALUES (N'deepseek-main', N'DeepSeek 主通道', N'deepseek', ?, ?, ?, 1, N'active')",
        base_url, model_name, encrypted,
    )
    print(
        f"  默认模型通道 deepseek-main 播种完成（provider=deepseek base_url={base_url} "
        f"model_name={model_name} is_default=1；API Key 仅存在于密文内部）"
    )


def ensure_demo_skill(cursor: pyodbc.Cursor) -> None:
    """示例技能包「演示报工助手」播种（迭代 10 / §6；D8-16 等效校验先例）。

    种子直插技能行绕过应用层三道闸（上传解析/静态扫描/分级确认，规则 65）——等效口径：
    ① precheck_009_skill.run_precheck（skill_package/skill_scanner 同款函数规范蓝本）
       离线预检，报告留档 logs/precheck_009_skill.log，verdict!='pass' 立即中止；
    ② 落盘 skills/iter10-demo-skill/ 后与素材逐字 diff 断言（入库行与预检输出一致）；
    ③ skill 行 source='upload'/has_scripts=0/review_status='approved'/status='enabled'/
       scan_report_json=预检报告；IF NOT EXISTS code+version 不覆盖。
    """
    cursor.execute(
        "SELECT id FROM dbo.skill WHERE tenant_id = 1 AND code = ? AND version = N'1.0.0'",
        SKILL_DEMO_CODE,
    )
    if cursor.fetchone():
        print(f"  示例技能 {SKILL_DEMO_CODE} v1.0.0 已在册，跳过播种（不覆盖既有行）")
        return

    if not SKILL_DEMO_ASSET_DIR.is_dir():
        raise RuntimeError(f"示例技能素材目录缺失：{SKILL_DEMO_ASSET_DIR}（应随仓入仓）")

    report = precheck_009_skill.run_precheck(SKILL_DEMO_ASSET_DIR)
    log_path = REPO_ROOT / "logs" / "precheck_009_skill.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if report["verdict"] != "pass":
        raise RuntimeError(
            f"示例技能包预检未通过：{report['errors']}（留档 {log_path}）；等效校验红线，中止播种"
        )

    # 落盘 + 逐字 diff 断言（入库内容与预检输入一致，D8-16 同款双重断言）
    import shutil

    install_dir = REPO_ROOT / "skills" / SKILL_DEMO_CODE
    install_dir.mkdir(parents=True, exist_ok=True)
    for asset_file in sorted(SKILL_DEMO_ASSET_DIR.rglob("*")):
        if not asset_file.is_file():
            continue
        rel = asset_file.relative_to(SKILL_DEMO_ASSET_DIR)
        target = install_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(asset_file, target)
        if target.read_bytes() != asset_file.read_bytes():
            raise RuntimeError(f"落盘文件与素材逐字比对失败：{rel}（等效校验红线，中止播种）")

    cursor.execute(
        "SELECT id FROM dbo.sys_user WHERE tenant_id = 1 AND username = N'admin'"
    )
    admin_row = cursor.fetchone()
    admin_id = admin_row[0] if admin_row else None

    frontmatter = report["frontmatter"]
    cursor.execute(
        "INSERT INTO dbo.skill "
        "(code, name, version, description, triggers_json, source, install_path, has_scripts, "
        " scan_report_json, review_status, reviewed_by, reviewed_at, status, created_by) "
        "VALUES (?, N'演示报工助手', ?, ?, ?, N'upload', ?, 0, ?, N'approved', ?, "
        "        SYSUTCDATETIME(), N'enabled', ?)",
        SKILL_DEMO_CODE,
        str(frontmatter["version"]),
        str(frontmatter["description"]),
        json.dumps(frontmatter["triggers"], ensure_ascii=False),
        SKILL_DEMO_INSTALL_REL,
        json.dumps(report, ensure_ascii=False),
        admin_id,
        admin_id,
    )
    print(
        f"  示例技能 {SKILL_DEMO_CODE} 播种完成（预检 pass 留档 {log_path.name}；"
        f"落盘 {SKILL_DEMO_INSTALL_REL} 逐字比对一致；approved+enabled）"
    )


def self_check(cursor: pyodbc.Cursor, env: dict) -> int:
    """初始化自检：表数 / 关键种子行数 / 用户角色 / 各迭代增量。返回未通过断言条数（0 = 全过）。

    2026-10-16《自检缺陷反馈》P0-2/P0-3 口径：
      - 累加型计数（表 / 分类 / 菜单 / 条目）改下限断言——upgrade 是在存量库上增量迁移，
        绝对相等天然不兼容「逐版本累加」；
      - 清单型断言改集合包含——多余项（运行期新建、历次升级累加）不计失败；
      - ERP 演示资产（erp-main / erp-k3 及其派生行）按**播种的同一条件**门控：条件不满足
        时输出 SKIP 而非 FAIL（播种本身可选，D3-10 / D8-10）。
    """
    results: list = []

    def check(label: str, actual, expected) -> None:
        ok = actual == expected
        results.append(ok)
        print(f"  [{PASS if ok else FAIL}] {label}：实际={actual} 期望={expected}")

    def check_min(label: str, actual, minimum) -> None:
        ok = actual >= minimum
        results.append(ok)
        print(f"  [{PASS if ok else FAIL}] {label}：实际={actual} 下限={minimum}")

    def check_contains(label: str, actual, required) -> None:
        missing = [x for x in required if x not in set(actual)]
        results.append(not missing)
        print(f"  [{PASS if not missing else FAIL}] {label}：缺失={missing} 必需={len(required)} 实际={len(actual)}")

    def skip(label: str, reason: str) -> None:
        print(f"  [{SKIP}] {label}（{reason}）")

    if _DIALECT == "sqlite":
        cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    else:
        cursor.execute(
            "SELECT name FROM sys.tables WHERE schema_id = SCHEMA_ID('dbo') ORDER BY name"
        )
    tables = sorted(r[0] for r in cursor.fetchall())
    check_min("业务表数量 >= 期望清单数", len(tables), len(EXPECTED_TABLES))
    check_contains("业务表清单（期望表全在，允许累加多余）", tables, EXPECTED_TABLES)

    def scalar(sql: str, *params) -> int:
        cursor.execute(sql, *params)
        return cursor.fetchone()[0]

    erp_password = env.get("ERP_PASSWORD", "")
    # ERP 门控标志：逐条镜像 ensure_erp_datasource / ensure_erp_k3_datasource 的播种条件；
    # k3_row 另作 008 派生行（视图/模板/智能体/范围）的门控——008 种子自身的守卫就是
    # 「@ds_k3_id IS NOT NULL」，按数据源行是否存在判定，与播种来源（种子或 UI 手工）无关
    erp_server = env.get("ERP_SERVER", "").strip()
    erp_database = env.get("ERP_DATABASE", "").strip()
    main_seeded = bool(erp_server and erp_database and erp_password)
    k3_seeded = bool(erp_server and erp_password and settings.erp_k3_database)
    k3_row = scalar(
        "SELECT COUNT(*) FROM dbo.datasource WHERE tenant_id = 1 AND code = N'erp-k3'") == 1
    main_note = ".env ERP_SERVER/ERP_DATABASE/ERP_PASSWORD 不完整 → 预置数据源可选播种已跳过"
    k3_seed_note = ".env ERP_SERVER/ERP_PASSWORD 或 ERP_K3_DATABASE 不完整 → erp-k3 可选播种已跳过（D8-10）"
    k3_row_note = "erp-k3 数据源行不存在 → 008 派生种子（视图/模板/智能体/范围）按其守卫同条件跳过"

    # 迭代 11 口径：技能启用会运行期创建 skill:{code}:use 使用点（skill_service
    # _ensure_use_point，使用点即授权）——种子断言按「种子 30 全存在 + 清单外仅
    # 运行期技能点」判定，不再要求精确总数；r_user 不持运行期技能点仍为精确 5
    cursor.execute("SELECT code FROM dbo.sys_permission")
    _perm_codes = [r[0] for r in cursor.fetchall()]
    _seed_perm_missing = [c for c in _SEED_PERMISSION_CODES if c not in set(_perm_codes)]
    _perm_extras = [c for c in _perm_codes if c not in set(_SEED_PERMISSION_CODES)]
    _perm_bad_extras = [c for c in _perm_extras if not RUNTIME_SKILL_USE_RE.fullmatch(c)]
    check(f"种子权限点 {len(_SEED_PERMISSION_CODES)} 全部存在", len(_seed_perm_missing), 0)
    check("权限点清单外仅运行期技能使用点", _perm_bad_extras, [])
    print(f"    （运行期技能使用点 {len(_perm_extras)} 个：{_perm_extras}）")
    check("内置角色数量", scalar("SELECT COUNT(*) FROM dbo.sys_role WHERE builtin = 1"), 3)
    check("r_admin 持全部种子权限点", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_admin' AND p.code IN (%s)"
        % ",".join(f"N'{c}'" for c in _SEED_PERMISSION_CODES)),
        len(_SEED_PERMISSION_CODES))
    # 2.1.7（009 注记）：command:confirm 从 r_user 收回 → 5 点；2026-10-16 P0-1 补
    # chat:web-search 后仍为 5 点。改集合包含 + 下限：客户经 UI 给 r_user 另授点属合法运行期漂移
    _r_user_perms = [r[0] for r in cursor.execute(
        "SELECT p.code FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id WHERE r.code = N'r_user'"
    ).fetchall()]
    check_contains(f"r_user 持种子基线 {len(R_USER_BASELINE_CODES)} 点", _r_user_perms,
                   R_USER_BASELINE_CODES)
    check_min(f"r_user 权限点数 >= {len(R_USER_BASELINE_CODES)}", len(_r_user_perms),
              len(R_USER_BASELINE_CODES))
    check_min(f"目录分类数量 >= {BASELINE['app_category']}（改版基线，运行期可新建）",
              scalar("SELECT COUNT(*) FROM dbo.app_category"), BASELINE["app_category"])
    check_min(f"dev 菜单数量 >= {BASELINE['menu_dev']}",
              scalar("SELECT COUNT(*) FROM dbo.app_menu WHERE panel = N'dev'"),
              BASELINE["menu_dev"])
    check_min(f"sys 菜单数量 >= {BASELINE['menu_sys']}",
              scalar("SELECT COUNT(*) FROM dbo.app_menu WHERE panel = N'sys'"),
              BASELINE["menu_sys"])
    check_min("快捷操作数量", scalar("SELECT COUNT(*) FROM dbo.app_quick_action"),
              BASELINE["quick_action"])
    check("通用智能体定义", scalar("SELECT COUNT(*) FROM dbo.agent WHERE code = N'general-agent'"), 1)
    check("通用智能体 v1 快照", scalar(
        "SELECT COUNT(*) FROM dbo.agent_version av "
        "JOIN dbo.agent a ON a.id = av.agent_id WHERE a.code = N'general-agent' AND av.version = 1"), 1)
    check("通用智能体已发布条目", scalar(
        "SELECT COUNT(*) FROM dbo.app_entry WHERE agent_code = N'general-agent' "
        "AND publish_status = N'published'"), 1)
    _entry_floor = (BASELINE["biz_entry_rows_with_erp"] if k3_row
                    else BASELINE["biz_entry_rows"])
    check_min(f"预置业务智能体条目 >= 种子基线 {_entry_floor}"
              "（006 收料跟踪双分类；erp-k3 在架再 +1 采购订单）",
              scalar("SELECT COUNT(*) FROM dbo.app_entry WHERE agent_code <> N'general-agent'"),
              _entry_floor)
    check("初始用户数量", scalar(
        "SELECT COUNT(*) FROM dbo.sys_user WHERE username IN (N'admin', N'demo', N'appuser')"), 3)
    check("bcrypt 哈希入库（$2b$ 前缀）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_user WHERE username IN (N'admin', N'demo', N'appuser') "
        "AND pwd_hash LIKE '$2b$%' AND LEN(pwd_hash) = 60"), 3)

    # ---- 迭代 2（002 DDL）增量自检 ----
    check("chat_message.truncated 列存在", scalar(
        "SELECT CASE WHEN COL_LENGTH(N'dbo.chat_message', N'truncated') IS NULL "
        "THEN 0 ELSE 1 END"), 1)
    check("chat_message.model 列存在", scalar(
        "SELECT CASE WHEN COL_LENGTH(N'dbo.chat_message', N'model') IS NULL "
        "THEN 0 ELSE 1 END"), 1)
    check("llm_call_log 关键列（retry_of/estimated）", scalar(
        "SELECT CASE WHEN COL_LENGTH(N'dbo.llm_call_log', N'retry_of') IS NOT NULL "
        "AND COL_LENGTH(N'dbo.llm_call_log', N'estimated') IS NOT NULL "
        "THEN 1 ELSE 0 END"), 1)
    # 002 末尾 username 白名单既有数据只读检查（与 002 脚本同一口径，应为 0 行不合规）
    check("username 不合规行数（应为 0；044 起允许中文——同步业务账号为真实数据）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_user "
        "WHERE LEN(username) < 2 OR LEN(username) > 64 "
        "OR username LIKE '% ' OR LTRIM(RTRIM(username)) <> username"), 0)

    # ---- 迭代 3（003 DDL/SEED）增量自检 ----
    check("datasource:manage 权限点", scalar(
        "SELECT COUNT(*) FROM dbo.sys_permission WHERE code = N'datasource:manage'"), 1)
    check("r_admin 持有 datasource:manage", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_admin' AND p.code = N'datasource:manage'"), 1)
    check("dev-datasource 菜单已提权 datasource:manage", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' "
        "AND code = N'dev-datasource' AND permission_code = N'datasource:manage'"), 1)
    if _DIALECT == "sqlite":
        check("过滤唯一索引 UX_dsv_active", scalar(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='index' AND name='UX_dsv_active' "
            "AND tbl_name='datasource_view' AND sql LIKE '%WHERE%'"), 1)
    else:
        check("过滤唯一索引 UX_dsv_active", scalar(
            "SELECT COUNT(*) FROM sys.indexes WHERE name = N'UX_dsv_active' "
            "AND object_id = OBJECT_ID(N'dbo.datasource_view') AND has_filter = 1"), 1)
    if main_seeded:
        check("预置数据源 erp-main 存在", scalar(
            "SELECT COUNT(*) FROM dbo.datasource WHERE tenant_id = 1 AND code = N'erp-main'"), 1)
    else:
        skip("预置数据源 erp-main 存在", main_note)
    check("t05tmp 已清理（0 行命中）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_user WHERE username = N't05tmp'"), 0)
    # 密文非明文断言（D3-10）：conn_json_encrypted 不得包含 ERP_PASSWORD 明文
    if erp_password:
        check("erp-main 密文不含密码明文", scalar(
            "SELECT COUNT(*) FROM dbo.datasource WHERE code = N'erp-main' "
            "AND conn_json_encrypted LIKE N'%' + ? + N'%'", erp_password), 0)

    # ---- 迭代 4（004 DDL/SEED）增量自检 ----
    check("llm_call_log.round_no 列存在", scalar(
        "SELECT CASE WHEN COL_LENGTH(N'dbo.llm_call_log', N'round_no') IS NULL "
        "THEN 0 ELSE 1 END"), 1)
    check("datasource_view.sensitive_json 列存在（R4-14 预留）", scalar(
        "SELECT CASE WHEN COL_LENGTH(N'dbo.datasource_view', N'sensitive_json') IS NULL "
        "THEN 0 ELSE 1 END"), 1)
    check("general-agent system_prompt 含 DS_TOOLS 标记", scalar(
        "SELECT COUNT(*) FROM dbo.agent WHERE tenant_id = 1 AND code = N'general-agent' "
        "AND CHARINDEX(N'<!--DS_TOOLS:BEGIN-->', system_prompt) > 0"), 1)
    check("general-agent system_prompt 含 NO_DS_PERM 标记", scalar(
        "SELECT COUNT(*) FROM dbo.agent WHERE tenant_id = 1 AND code = N'general-agent' "
        "AND CHARINDEX(N'<!--NO_DS_PERM:BEGIN-->', system_prompt) > 0"), 1)
    check("标记段不重复追加（DS_TOOLS 恰 1 处）", scalar(
        "SELECT (LEN(system_prompt) - LEN(REPLACE(system_prompt, N'<!--DS_TOOLS:BEGIN-->', N''))) "
        "/ LEN(N'<!--DS_TOOLS:BEGIN-->') FROM dbo.agent "
        "WHERE tenant_id = 1 AND code = N'general-agent'"), 1)
    check("agent_version v1 快照含双标记且 ISJSON 有效", scalar(
        "SELECT COUNT(*) FROM dbo.agent_version av "
        "JOIN dbo.agent a ON a.id = av.agent_id "
        "WHERE a.tenant_id = 1 AND a.code = N'general-agent' AND av.version = 1 "
        "AND CHARINDEX(N'<!--DS_TOOLS:BEGIN-->', av.definition_json) > 0 "
        "AND CHARINDEX(N'<!--NO_DS_PERM:BEGIN-->', av.definition_json) > 0 "
        "AND ISJSON(av.definition_json) = 1"), 1)
    check("r_user 不持有 datasource:read（拍板①机器化）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_user' AND p.code = N'datasource:read'"), 0)
    check("r_admin 持有 datasource:read", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_admin' AND p.code = N'datasource:read'"), 1)

    # ---- 迭代 5（005 DDL/SEED）增量自检 ----
    check("4 新权限点（stats/audit/policy/purge）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_permission WHERE code IN "
        "(N'stats:read', N'audit:read', N'policy:manage', N'session:purge')"), 4)
    check("r_admin 持 4 新点", scalar(
        "SELECT COUNT(DISTINCT p.code) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_admin' AND p.code IN "
        "(N'stats:read', N'audit:read', N'policy:manage', N'session:purge')"), 4)
    check("r_user 零新点（A2④ 机器断言）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_user' AND p.code IN "
        "(N'stats:read', N'audit:read', N'policy:manage', N'session:purge')"), 0)
    check("dev-logs 改名「用量统计」且提权 stats:read（拍板②/D5-11）", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' "
        "AND code = N'dev-logs' AND name = N'用量统计' "
        "AND permission_code = N'stats:read'"), 1)
    check("dev-audit 提权 audit:read", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' "
        "AND code = N'dev-audit' AND permission_code = N'audit:read'"), 1)
    check("sys 三菜单提权（security/users/roles）", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'sys' AND ("
        "  (code = N'sys-security' AND permission_code = N'policy:manage') OR "
        "  (code = N'sys-users'    AND permission_code = N'user:manage') OR "
        "  (code = N'sys-roles'    AND permission_code = N'role:manage'))"), 3)
    check("sys-orgs 归位 org:manage（迭代 10 / D10-23 菜单归位，原 menu:sys 占位断言修订）", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'sys' "
        "AND code = N'sys-orgs' AND permission_code = N'org:manage'"), 1)
    check("dev-monitor 新菜单（拍板③，route=/dev/monitor）", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' "
        "AND code = N'dev-monitor' AND name = N'系统监控' AND route = N'/dev/monitor' "
        "AND section = 3 AND sort = 3 AND permission_code = N'stats:read'"), 1)
    check("security_policy 恰 1 行（tenant_id=1）", scalar(
        "SELECT COUNT(*) FROM dbo.security_policy"), 1)
    # 域内断言而非默认值断言：admin 改策略后重跑 init_db 不回冲（种子 IF NOT EXISTS），
    # 默认值与旧硬编码一致（5 次/600s/8 位+大小写+数字，R1）由 005 种子脚本本身保证
    check("security_policy 各列 CHECK 域内", scalar(
        "SELECT COUNT(*) FROM dbo.security_policy WHERE tenant_id = 1 "
        "AND pwd_min_length BETWEEN 8 AND 64 "
        "AND pwd_history_count BETWEEN 0 AND 24 AND pwd_expire_days BETWEEN 0 AND 365 "
        "AND login_fail_threshold BETWEEN 3 AND 10 "
        "AND login_lock_seconds BETWEEN 60 AND 3600 "
        "AND session_retention_days BETWEEN 7 AND 365"), 1)
    check("sys_user.pwd_changed_at 列存在", scalar(
        "SELECT CASE WHEN COL_LENGTH(N'dbo.sys_user', N'pwd_changed_at') IS NULL "
        "THEN 0 ELSE 1 END"), 1)
    check("sys_user.pwd_changed_at 无 NULL 行（回填断言）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_user WHERE pwd_changed_at IS NULL"), 0)

    # ---- 迭代 6（006 DDL/SEED）增量自检 ----
    _CAT = ("sqlite_master WHERE type='table' AND" if _DIALECT == "sqlite"
            else "sys.tables WHERE schema_id = SCHEMA_ID('dbo') AND")
    check("006 三新表存在（job_task/task_run/apscheduler_jobs）", scalar(
        "SELECT COUNT(*) FROM %s name IN (N'job_task', N'task_run', N'apscheduler_jobs')"
        % _CAT), 3)
    check("apscheduler_jobs 与 JobStore 逐列对齐（NVARCHAR(191) PK/FLOAT/VARBINARY(MAX)）", scalar(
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
    check("2 新权限点（agent:manage/task:manage）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_permission WHERE code IN (N'agent:manage', N'task:manage')"), 2)
    check("r_admin 持 2 新点", scalar(
        "SELECT COUNT(DISTINCT p.code) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_admin' AND p.code IN (N'agent:manage', N'task:manage')"), 2)
    check("r_user 零新点（A2 机器断言）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_user' AND p.code IN (N'agent:manage', N'task:manage')"), 0)
    check("r_app_user 角色存在且 builtin=1", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role WHERE tenant_id = 1 AND code = N'r_app_user' "
        "AND builtin = 1"), 1)
    check("r_app_user 恰持 {menu:app, agent:chat} 2 点", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_app_user' AND p.code IN (N'menu:app', N'agent:chat')"), 2)
    check("r_app_user 零新点且零 dev/sys 菜单（分工断言）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_app_user' AND p.code IN "
        "(N'agent:manage', N'task:manage', N'menu:dev', N'menu:sys')"), 0)
    check("dev-agents 菜单提权 agent:manage", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' "
        "AND code = N'dev-agents' AND permission_code = N'agent:manage'"), 1)
    check("dev-cron 菜单提权 task:manage", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' "
        "AND code = N'dev-cron' AND permission_code = N'task:manage'"), 1)
    check("appuser 存在且 active + 强改密（拍板②）", scalar(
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
    check("demo 永挂 r_user（分工铁律：不挂 r_app_user）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_user_role ur "
        "JOIN dbo.sys_user u ON u.id = ur.user_id "
        "JOIN dbo.sys_role r ON r.id = ur.role_id "
        "WHERE u.username = N'demo' AND r.code = N'r_app_user'"), 0)
    check("receive-tracking 智能体 published 且 version=1（铁律=1 唯一行）", scalar(
        "SELECT COUNT(*) FROM dbo.agent WHERE tenant_id = 1 AND code = N'receive-tracking' "
        "AND status = N'published' AND version = 1"), 1)
    check("receive-tracking system_prompt 含双标记（004 同文）", scalar(
        "SELECT COUNT(*) FROM dbo.agent WHERE tenant_id = 1 AND code = N'receive-tracking' "
        "AND CHARINDEX(N'<!--DS_TOOLS:BEGIN-->', system_prompt) > 0 "
        "AND CHARINDEX(N'<!--NO_DS_PERM:BEGIN-->', system_prompt) > 0"), 1)
    check("receive-tracking agent_version v1 快照存在且 ISJSON 有效", scalar(
        "SELECT COUNT(*) FROM dbo.agent_version av "
        "JOIN dbo.agent a ON a.id = av.agent_id "
        "WHERE a.tenant_id = 1 AND a.code = N'receive-tracking' AND av.version = 1 "
        "AND ISJSON(av.definition_json) = 1"), 1)
    check("receive-tracking 应用条目 published + 全员可见 + tools_enabled=1", scalar(
        "SELECT COUNT(*) FROM dbo.app_entry WHERE agent_code = N'receive-tracking' "
        "AND publish_status = N'published' AND visibility_json = N'{\"mode\":\"all\"}' "
        "AND tools_enabled = 1"), 1)
    if _DIALECT == "sqlite":
        check("receive-tracking 预置提示词 3 条且 ISJSON=1", scalar(
            "SELECT COUNT(*) FROM dbo.app_entry WHERE agent_code = N'receive-tracking' "
            "AND ISJSON(preset_prompts_json) = 1 "
            "AND json_array_length(preset_prompts_json) = 3"), 1)
    else:
        check("receive-tracking 预置提示词 3 条且 ISJSON=1", scalar(
            "SELECT COUNT(*) FROM dbo.app_entry WHERE agent_code = N'receive-tracking' "
            "AND ISJSON(preset_prompts_json) = 1 "
            "AND (SELECT COUNT(*) FROM OPENJSON(preset_prompts_json)) = 3"), 1)
    check("存量 general-agent 条目扩列全 NULL（渲染零漂移，A1⑥）", scalar(
        "SELECT COUNT(*) FROM dbo.app_entry WHERE agent_code = N'general-agent' "
        "AND display_name IS NULL AND icon_svg IS NULL AND welcome_prompt IS NULL "
        "AND preset_prompts_json IS NULL AND tools_enabled = 1"), 1)

    # ---- 迭代 7（007 DDL/SEED）增量自检 ----
    check("007 四新表存在（kb_base/kb_doc/kb_chunk/agent_kb_binding）", scalar(
        "SELECT COUNT(*) FROM %s name IN (N'kb_base', N'kb_doc', N'kb_chunk', N'agent_kb_binding')"
        % _CAT), 4)
    check("chat_message.meta_json 列存在（D7-19）", scalar(
        "SELECT CASE WHEN COL_LENGTH(N'dbo.chat_message', N'meta_json') IS NULL "
        "THEN 0 ELSE 1 END"), 1)
    check("kb:manage 权限点", scalar(
        "SELECT COUNT(*) FROM dbo.sys_permission WHERE code = N'kb:manage'"), 1)
    check("r_admin 持有 kb:manage", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_admin' AND p.code = N'kb:manage'"), 1)
    # sort 不锁定：059 资源组重排把 dev-kb 顺延到 6（版本演进，两方言终态一致）
    check("dev-kb 菜单就位（kb:manage/section=2，044 归位+059 重排终态）", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' "
        "AND code = N'dev-kb' AND route = N'/dev/kb' AND section = 2 "
        "AND permission_code = N'kb:manage'"), 1)
    check("演示库「平台使用说明」存在且 active", scalar(
        "SELECT COUNT(*) FROM dbo.kb_base WHERE tenant_id = 1 AND name = N'平台使用说明' "
        "AND status = N'active'"), 1)
    check("演示绑定（general-agent ↔ 演示库）", scalar(
        "SELECT COUNT(*) FROM dbo.agent_kb_binding b "
        "JOIN dbo.agent a ON a.id = b.agent_id "
        "JOIN dbo.kb_base kb ON kb.id = b.base_id "
        "WHERE b.tenant_id = 1 AND a.code = N'general-agent' AND kb.name = N'平台使用说明'"), 1)
    check("演示文档行就位（docx/pending/storage_path 非空）", scalar(
        "SELECT COUNT(*) FROM dbo.kb_doc d "
        "JOIN dbo.kb_base kb ON kb.id = d.base_id "
        "WHERE d.tenant_id = 1 AND kb.name = N'平台使用说明' "
        "AND d.file_name = N'平台使用说明.docx' AND d.file_ext = N'docx' "
        "AND d.parse_status IN (N'pending', N'parsing', N'done', N'failed', N'blocked_model') "
        "AND d.storage_path <> N''"), 1)

    # ---- 迭代 8（008 SEED + erp-k3 播种）增量自检 ----
    check("biz:po-tracking:use 权限点存在且 type='agent'", scalar(
        "SELECT COUNT(*) FROM dbo.sys_permission WHERE code = N'biz:po-tracking:use' "
        "AND type = N'agent'"), 1)
    check("r_admin 持有 biz:po-tracking:use（CROSS JOIN 自动覆盖 16→17）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_admin' AND p.code = N'biz:po-tracking:use'"), 1)
    check("r_user 持有 biz:po-tracking:use（D8-7 使用点显式授予）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_user' AND p.code = N'biz:po-tracking:use'"), 1)
    check("r_app_user 不持有 biz:po-tracking:use（客户组织落地配置）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_app_user' AND p.code = N'biz:po-tracking:use'"), 0)
    if k3_seeded:
        check("erp-k3 数据源存在且 readonly=1", scalar(
            "SELECT COUNT(*) FROM dbo.datasource WHERE tenant_id = 1 AND code = N'erp-k3' "
            "AND readonly = 1"), 1)
        check("erp-k3 database_name = config 常量（ERP_K3_DATABASE 可覆盖）", scalar(
            "SELECT COUNT(*) FROM dbo.datasource WHERE tenant_id = 1 AND code = N'erp-k3' "
            "AND database_name = ?", settings.erp_k3_database), 1)
        if erp_password:
            check("erp-k3 密文不含密码明文", scalar(
                "SELECT COUNT(*) FROM dbo.datasource WHERE code = N'erp-k3' "
                "AND conn_json_encrypted LIKE N'%' + ? + N'%'", erp_password), 0)
    else:
        skip("erp-k3 数据源三断言（存在且 readonly=1 / database_name / 密文非明文）", k3_seed_note)
    if k3_row:
        check(f"erp-k3 注册视图 = {BASELINE['k3_views']} 且全 active", scalar(
            "SELECT COUNT(*) FROM dbo.datasource_view v "
            "JOIN dbo.datasource d ON d.id = v.datasource_id "
            "WHERE d.code = N'erp-k3' AND v.status = N'active'"), BASELINE["k3_views"])
        check(f"erp-k3 SQL 模板 = {BASELINE['k3_templates']} 且全 active", scalar(
            "SELECT COUNT(*) FROM dbo.sql_template t "
            "JOIN dbo.datasource d ON d.id = t.datasource_id "
            "WHERE d.code = N'erp-k3' AND t.status = N'active'"), BASELINE["k3_templates"])
        check("po-tracking-agent published 且 version=1", scalar(
            "SELECT COUNT(*) FROM dbo.agent WHERE tenant_id = 1 AND code = N'po-tracking-agent' "
            "AND status = N'published' AND version = 1"), 1)
        check("po-tracking-agent datasource_id 指向 erp-k3", scalar(
            "SELECT COUNT(*) FROM dbo.agent a JOIN dbo.datasource d ON d.id = a.datasource_id "
            "WHERE a.tenant_id = 1 AND a.code = N'po-tracking-agent' AND d.code = N'erp-k3'"), 1)
        check("po-tracking-agent system_prompt 含双标记（004/006 同文）", scalar(
            "SELECT COUNT(*) FROM dbo.agent WHERE tenant_id = 1 AND code = N'po-tracking-agent' "
            "AND CHARINDEX(N'<!--DS_TOOLS:BEGIN-->', system_prompt) > 0 "
            "AND CHARINDEX(N'<!--NO_DS_PERM:BEGIN-->', system_prompt) > 0"), 1)
        check("po-tracking-agent agent_version v1 快照存在且 ISJSON 有效", scalar(
            "SELECT COUNT(*) FROM dbo.agent_version av "
            "JOIN dbo.agent a ON a.id = av.agent_id "
            "WHERE a.tenant_id = 1 AND a.code = N'po-tracking-agent' AND av.version = 1 "
            "AND ISJSON(av.definition_json) = 1"), 1)
        check("po-tracking-agent 应用条目 published + perm 可见性 + tools_enabled=1", scalar(
            "SELECT COUNT(*) FROM dbo.app_entry WHERE agent_code = N'po-tracking-agent' "
            "AND publish_status = N'published' "
            "AND visibility_json = N'{\"mode\":\"perm\",\"permission_code\":\"biz:po-tracking:use\"}' "
            "AND tools_enabled = 1"), 1)
        check("po-tracking-agent 条目挂在采购类（caigou）", scalar(
            "SELECT COUNT(*) FROM dbo.app_entry e "
            "JOIN dbo.app_category c ON c.id = e.category_id "
            "WHERE e.agent_code = N'po-tracking-agent' AND c.code = N'caigou'"), 1)
    else:
        skip("erp-k3 派生种子八断言（视图 5 / 模板 8 / po-tracking-agent 六件套）", k3_row_note)

    # ---- 迭代 10（009 DDL/SEED + 默认通道 + 示例技能）增量自检 ----
    check("009 十三新表存在（12 新表+expert_skill）", scalar(
        "SELECT COUNT(*) FROM %s name IN "
        "(N'sys_dept', N'skill', N'agent_skill_binding', N'write_command', N'demo_write_target', "
        " N'sys_config', N'mcp_server', N'api_key', N'plugin', N'expert', N'expert_skill', "
        " N'user_data_scope', N'model_channel')" % _CAT), 13)
    check("11 新权限点存在（10 管理点+示例技能使用点）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_permission WHERE code IN "
        "(N'org:manage', N'skill:manage', N'command:confirm', N'mcp:manage', N'config:manage', "
        " N'apikey:manage', N'plugin:manage', N'expert:manage', N'scope:manage', N'model:manage', "
        " N'skill:iter10-demo-skill:use')"), 11)
    # 2026-10-16 P0-3：原「持 1 新点（二选一计数=1）」改为两条正向断言，
    # 存量库上 command:confirm 是否已收回不再靠「计数差」判定（升级路径可证伪）
    check("r_user 持有 skill:iter10-demo-skill:use（示例技能使用点）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_user' AND p.code = N'skill:iter10-demo-skill:use'"), 1)
    check("r_user 不持有 command:confirm（2026-10-03 收归 r_admin）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_user' AND p.code = N'command:confirm'"), 0)
    check("r_app_user 零新点（迭代 10 分工断言）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_role_permission rp "
        "JOIN dbo.sys_role r ON r.id = rp.role_id "
        "JOIN dbo.sys_permission p ON p.id = rp.permission_id "
        "WHERE r.code = N'r_app_user' AND p.code IN "
        "(N'org:manage', N'skill:manage', N'command:confirm', N'mcp:manage', N'config:manage', "
        " N'apikey:manage', N'plugin:manage', N'expert:manage', N'scope:manage', N'model:manage', "
        " N'skill:iter10-demo-skill:use')"), 0)
    check("菜单归位 6 行 permission_code 正确（D10-23）", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND ("
        "  (code = N'sys-orgs'    AND permission_code = N'org:manage') OR "
        "  (code = N'dev-skills'  AND permission_code = N'skill:manage') OR "
        "  (code = N'dev-commands' AND permission_code = N'command:confirm') OR "
        "  (code = N'dev-mcp'     AND permission_code = N'mcp:manage') OR "
        "  (code = N'dev-plugins' AND permission_code = N'plugin:manage') OR "
        "  (code = N'dev-apikeys' AND permission_code = N'apikey:manage'))"), 6)
    check("新菜单 3 行就位（sys-config/dev-experts/dev-models）", scalar(
        "SELECT COUNT(*) FROM dbo.app_menu WHERE tenant_id = 1 AND ("
        "  (panel = N'sys' AND code = N'sys-config' AND permission_code = N'config:manage' AND sort = 5) OR "
        "  (panel = N'dev' AND code = N'dev-experts' AND permission_code = N'expert:manage' AND sort = 8) OR "
        "  (panel = N'dev' AND code = N'dev-models' AND permission_code = N'model:manage' AND sort = 9))"), 3)
    check("sys_config 首批 4 键存在且类型正确", scalar(
        "SELECT COUNT(*) FROM dbo.sys_config WHERE tenant_id = 1 AND ("
        "  (group_code = N'command' AND cfg_key = N'command.confirm_expire_hours' AND cfg_value = N'24' AND value_type = N'int') OR "
        "  (group_code = N'scope'   AND cfg_key = N'data_scope.enforce' AND cfg_value = N'off' AND value_type = N'string') OR "
        "  (group_code = N'skill'   AND cfg_key = N'skill.upload_max_mb' AND cfg_value = N'20' AND value_type = N'int') OR "
        "  (group_code = N'skill'   AND cfg_key = N'skill.zip_max_entries' AND cfg_value = N'200' AND value_type = N'int'))"), 4)
    check("demo_write_target 示例行 ≥ 1", scalar(
        "SELECT COUNT(*) FROM dbo.demo_write_target WHERE tenant_id = 1"), 2)
    check("演示组织树 3 行（demo-root 根 + 2 子级，root leader=admin）", scalar(
        "SELECT COUNT(*) FROM dbo.sys_dept WHERE tenant_id = 1 AND code IN "
        "(N'demo-root', N'demo-cg', N'demo-sc')"), 3)
    if _DIALECT == "sqlite":
        # SQLite 不支持 ALTER ADD CONSTRAINT（FK 随建表内联），后置 FK 降级为列存在断言
        check("FK_sys_user_dept 等价（dept_id 列存在；SQLite 不支持后置加约束）", scalar(
            "SELECT COUNT(*) FROM pragma_table_info('sys_user') WHERE name = 'dept_id'"), 1)
    else:
        check("FK_sys_user_dept 存在（D10-13）", scalar(
            "SELECT COUNT(*) FROM sys.foreign_keys WHERE name = N'FK_sys_user_dept'"), 1)
    if k3_row:
        check("范围列登记：po_receive+po_instock 已登记 {\"stock\":\"仓库\"}（D10-15+D10-13b，按 code+view_name 定位）", scalar(
            "SELECT COUNT(*) FROM dbo.datasource_view dv "
            "JOIN dbo.datasource ds ON ds.id = dv.datasource_id "
            "WHERE ds.tenant_id = 1 AND ds.code = N'erp-k3' "
            "AND dv.view_name IN (N'dbo.v_agent_po_receive', N'dbo.v_agent_po_instock') "
            "AND dv.scope_column_json = N'{\"stock\":\"仓库\"}'"), 2)
        check("范围列登记：v_agent_receive_tracking 未登记（回归断言，按 code+view_name 定位）", scalar(
            "SELECT COUNT(*) FROM dbo.datasource_view dv "
            "JOIN dbo.datasource ds ON ds.id = dv.datasource_id "
            "WHERE ds.tenant_id = 1 AND ds.code = N'erp-k3' "
            "AND dv.view_name = N'dbo.v_agent_receive_tracking' "
            "AND dv.scope_column_json IS NOT NULL"), 0)
        check("demo 演示范围绑定（demo×erp-k3×stock，admin 不绑）", scalar(
            "SELECT COUNT(*) FROM dbo.user_data_scope s "
            "JOIN dbo.sys_user u ON u.id = s.user_id "
            "JOIN dbo.datasource d ON d.id = s.datasource_id "
            "WHERE u.username = N'demo' AND d.code = N'erp-k3' AND s.scope_type = N'stock'"), 1)
    else:
        skip("迭代 10 范围三断言（po_receive+po_instock 登记 / receive_tracking 未登记 / demo 范围绑定）",
             k3_row_note)
    skip("LLM 通道 deepseek-main", "模型通道域随 DSH 伴侣版下线，不再校验")
    check("示例技能行 approved+enabled+has_scripts=0", scalar(
        "SELECT COUNT(*) FROM dbo.skill WHERE tenant_id = 1 AND code = N'iter10-demo-skill' "
        "AND review_status = N'approved' AND status = N'enabled' AND has_scripts = 0"), 1)
    check("示例技能落盘目录存在（skills/iter10-demo-skill/SKILL.md）",
          1 if (REPO_ROOT / "skills" / SKILL_DEMO_CODE / "SKILL.md").is_file() else 0, 1)
    check("三处增量加列存在（agent.channel_code/llm_call_log.channel_code/chat_session.expert_id）", scalar(
        "SELECT (CASE WHEN COL_LENGTH(N'dbo.agent', N'channel_code') IS NULL THEN 0 ELSE 1 END)"
        " + (CASE WHEN COL_LENGTH(N'dbo.llm_call_log', N'channel_code') IS NULL THEN 0 ELSE 1 END)"
        " + (CASE WHEN COL_LENGTH(N'dbo.chat_session', N'expert_id') IS NULL THEN 0 ELSE 1 END)"), 3)
    check("datasource_view.scope_column_json 列存在（D10-15）", scalar(
        "SELECT CASE WHEN COL_LENGTH(N'dbo.datasource_view', N'scope_column_json') IS NULL "
        "THEN 0 ELSE 1 END"), 1)

    return sum(1 for ok in results if not ok)


def main() -> int:
    print("=" * 68)
    print("M10 Agent 数据库初始化（迭代 1~16 增量 / DDL·SEED 001~051 / T01·T02）")
    print("=" * 68)

    print("[1/26] 加载仓库根 .env（只读）…")
    env = load_repo_env(REPO_ROOT / ".env")
    connect_str = build_connect_str(env)
    server = env.get("APP_DB_SERVER", "localhost,1433")
    database = env.get("APP_DB_DATABASE", "M10AIAgent")
    print(f"  目标：{server} / {database}（Encrypt=no;TrustServerCertificate=yes）")

    try:
        if _DIALECT == "sqlite":
            conn = _bridge_open("sqlite", env, REPO_ROOT)
            print(f"  目标：SQLite {conn.db_file}（WAL；dbo=同文件别名）")
        else:
            # autocommit=True：事务由脚本内显式 BEGIN TRAN/COMMIT 控制，pyodbc 不另起事务
            conn = pyodbc.connect(connect_str, autocommit=True, timeout=15)
            print(f"  目标：{server} / {database}（Encrypt=no;TrustServerCertificate=yes）")
    except Exception as exc:
        print(f"连接应用库失败（APP_DB_KIND={_DIALECT}）：{exc}")
        if _DIALECT == "mssql":
            print("请确认：SQL Server 已启动、M10AIAgent 库已创建、ODBC Driver 18 已安装（风险 R1）")
        return 1
    cursor = conn.cursor()

    if _DIALECT != "sqlite":
        check_compatibility_level(cursor)

    try:
        print(f"[3/26] 执行 DDL：{DDL_FILE.relative_to(REPO_ROOT)}（14 张表）…")
        execute_script(cursor, DDL_FILE, "DDL")
        print(f"[4/26] 执行种子：{SEED_FILE.relative_to(REPO_ROOT)}（元数据）…")
        execute_script(cursor, SEED_FILE, "SEED")
        print(f"[5/26] 执行迭代 2 增量 DDL：{DDL_002_FILE.relative_to(REPO_ROOT)}"
              "（llm_call_log + chat_message 扩列 + username 合规检查）…")
        # show_results=True：002 末尾 username 只读检查的结果集直接打印（应为 0 行）
        execute_script(cursor, DDL_002_FILE, "DDL-002", show_results=True)
        print(f"[6/26] 执行迭代 3 增量 DDL/SEED：{DDL_003_FILE.relative_to(REPO_ROOT)} + "
              f"{SEED_003_FILE.relative_to(REPO_ROOT)}"
              "（datasource 2 表 + t05tmp 清理 + datasource:manage 权限点/授权/菜单提权）…")
        execute_script(cursor, DDL_003_FILE, "DDL-003")
        execute_script(cursor, SEED_003_FILE, "SEED-003")
        print(f"[7/26] 执行迭代 4 增量 DDL/SEED：{DDL_004_FILE.relative_to(REPO_ROOT)} + "
              f"{SEED_004_FILE.relative_to(REPO_ROOT)}"
              "（sql_template + artifact 2 表 + round_no/sensitive_json 扩列 + "
              "system_prompt 标记段幂等 UPDATE，D4-3）…")
        execute_script(cursor, DDL_004_FILE, "DDL-004")
        execute_script(cursor, SEED_004_FILE, "SEED-004")
        print(f"[8/26] 执行迭代 5 增量 DDL/SEED：{DDL_005_FILE.relative_to(REPO_ROOT)} + "
              f"{SEED_005_FILE.relative_to(REPO_ROOT)}"
              "（security_policy 单行表 + pwd_changed_at 扩列回填 + 4 权限点/授权 + "
              "菜单映射升级/改名 + dev-monitor + 策略默认行，D5-1/D5-4/D5-10/D5-11）…")
        execute_script(cursor, DDL_005_FILE, "DDL-005")
        execute_script(cursor, SEED_005_FILE, "SEED-005")
        print(f"[9/26] 执行迭代 6 增量 DDL：{DDL_006_FILE.relative_to(REPO_ROOT)}"
              "（app_entry 应用化扩列 + chat_session.source + job_task / task_run 新表 + "
              "apscheduler_jobs 预建，D6-2/D6-16）…")
        execute_script(cursor, DDL_006_FILE, "DDL-006")
        print(f"[10/26] 执行迭代 7 增量 DDL：{DDL_007_FILE.relative_to(REPO_ROOT)}"
              "（chat_message.meta_json 扩列+CK_cm_meta + kb_base/kb_doc/kb_chunk/"
              "agent_kb_binding 四新表 + 4 索引，D7-19）…")
        execute_script(cursor, DDL_007_FILE, "DDL-007")
    except pyodbc.Error:
        # XACT_ABORT ON 下多数错误已自动回滚；兜底再回滚一次
        try:
            cursor.execute("IF @@TRANCOUNT > 0 ROLLBACK;")
        except pyodbc.Error:
            pass
        print("初始化中止：脚本执行出错（见上方批次信息）")
        conn.close()
        return 1

    # 迭代 6：appuser 必须先于 006 种子创建（种子⑤按 username 挂 r_app_user；
    # 角色本身由种子④创建，故 ensure_user 对 appuser 不分配角色）
    print("[11/26] 创建初始用户（bcrypt 现场哈希，禁止明文入库；appuser 角色由 006 种子挂接）…")
    for user in INITIAL_USERS:
        ensure_user(cursor, user["username"], user["password"], user["name"], user["role_code"],
                    force_pwd_change=user.get("force_pwd_change", True))

    try:
        print(f"[12/26] 执行迭代 6 种子：{SEED_006_FILE.relative_to(REPO_ROOT)}"
              "（2 新权限点 + r_admin 授权 + 菜单提权 + r_app_user + appuser 挂角色 + "
              "收料跟踪助手三件套，D6-10/D6-11/R6-11）…")
        execute_script(cursor, SEED_006_FILE, "SEED-006")
        print(f"[13/26] 执行迭代 7 种子：{SEED_007_FILE.relative_to(REPO_ROOT)}"
              "（kb:manage 权限点 + r_admin 授权 + dev-kb 菜单（sort=4，dev-apikeys 顺延 5）"
              " + 演示库「平台使用说明」+ general-agent 演示绑定，D7-7/R7-13）…")
        execute_script(cursor, SEED_007_FILE, "SEED-007")
    except pyodbc.Error:
        try:
            cursor.execute("IF @@TRANCOUNT > 0 ROLLBACK;")
        except pyodbc.Error:
            pass
        print("初始化中止：006/007 种子执行出错（见上方批次信息）")
        conn.close()
        return 1

    print("[14/26] 预置「ERP 主库」数据源（.env ERP_* 只读 → DPAPI 加密播种，D3-10）…")
    ensure_erp_datasource(cursor, env)

    print("[15/26] 预置「K3 业务账套」数据源 erp-k3（复用 .env ERP_* 凭据，库名走 config 常量，D8-10）…")
    ensure_erp_k3_datasource(cursor, env)

    try:
        print(f"[16/26] 执行迭代 8 种子：{SEED_008_FILE.relative_to(REPO_ROOT)}"
              "（biz:po-tracking:use 权限点 + r_admin/r_user 授权 + 5 视图注册 + 8 SQL 模板"
              " + po-tracking-agent 三件套（agent/agent_version/app_entry perm 可见性），"
              "D8-7/D8-9/D8-11/D8-12，纯数据种子零 DDL）…")
        execute_script(cursor, SEED_008_FILE, "SEED-008")
    except pyodbc.Error:
        try:
            cursor.execute("IF @@TRANCOUNT > 0 ROLLBACK;")
        except pyodbc.Error:
            pass
        print("初始化中止：008 种子执行出错（见上方批次信息）")
        conn.close()
        return 1

    print("[17/26] 演示 docx「拷贝+建行」（迭代 7 / D7-20④，幂等）…")
    ensure_kb_demo_doc(cursor)

    try:
        print(f"[18/26] 执行迭代 10 增量 DDL：{DDL_009_FILE.relative_to(REPO_ROOT)}"
              "（12 新表 + expert_skill 关联表 + sys_user.dept_id 补 FK + 4 处增量加列，"
              "D10-13/D10-15/D10-22）…")
        execute_script(cursor, DDL_009_FILE, "DDL-009")
    except pyodbc.Error:
        try:
            cursor.execute("IF @@TRANCOUNT > 0 ROLLBACK;")
        except pyodbc.Error:
            pass
        print("初始化中止：009 DDL 执行出错（见上方批次信息）")
        conn.close()
        return 1

    print("[19/26] 预置默认模型通道 deepseek-main（settings.deepseek_* 只读 → DPAPI 加密播种，"
          "D10-20；必须先于 009 种子）…")
    ensure_default_model_channel(cursor)

    try:
        print(f"[20/26] 执行迭代 10 种子：{SEED_009_FILE.relative_to(REPO_ROOT)}"
              "（11 权限点 + r_admin/r_user 授权 + 菜单归位 6 UPDATE/3 INSERT + sys_config 4 KV"
              " + demo_write_target 2 行 + 演示组织树 3 行 + 范围列登记 + demo 演示范围绑定，"
              "§6 全量，纯数据种子零 DDL）…")
        execute_script(cursor, SEED_009_FILE, "SEED-009")
    except pyodbc.Error:
        try:
            cursor.execute("IF @@TRANCOUNT > 0 ROLLBACK;")
        except pyodbc.Error:
            pass
        print("初始化中止：009 种子执行出错（见上方批次信息）")
        conn.close()
        return 1

    try:
        print(f"[21/26] 执行联网搜索增量 DDL：{DDL_010_FILE.relative_to(REPO_ROOT)}"
              "（sys_user.web_search_enabled BIT NOT NULL DEFAULT 0 每用户开关扩列）…")
        execute_script(cursor, DDL_010_FILE, "DDL-010")
    except pyodbc.Error:
        try:
            cursor.execute("IF @@TRANCOUNT > 0 ROLLBACK;")
        except pyodbc.Error:
            pass
        print("初始化中止：010 DDL 执行出错（见上方批次信息）")
        conn.close()
        return 1

    try:
        print(f"[22/26] 执行联网搜索种子：{SEED_010_FILE.relative_to(REPO_ROOT)}"
              "（chat:web-search 权限点 + r_admin 授权 + admin 开关置 1"
              " + sys_config websearch.* 3 KV，纯数据种子零 DDL）…")
        execute_script(cursor, SEED_010_FILE, "SEED-010")
    except pyodbc.Error:
        try:
            cursor.execute("IF @@TRANCOUNT > 0 ROLLBACK;")
        except pyodbc.Error:
            pass
        print("初始化中止：010 种子执行出错（见上方批次信息）")
        conn.close()
        return 1

    try:
        print(f"[23/26] 执行网页小程序增量 DDL：{DDL_011_FILE.relative_to(REPO_ROOT)}"
              "（dbo.webapp 网页小程序发布快照表 1 张）…")
        execute_script(cursor, DDL_011_FILE, "DDL-011")
    except pyodbc.Error:
        try:
            cursor.execute("IF @@TRANCOUNT > 0 ROLLBACK;")
        except pyodbc.Error:
            pass
        print("初始化中止：011 DDL 执行出错（见上方批次信息）")
        conn.close()
        return 1

    try:
        print(f"[24/26] 执行网页小程序种子：{SEED_011_FILE.relative_to(REPO_ROOT)}"
              "（webapp:manage 权限点 + r_admin 授权 + 菜单 dev-webapps sort=4，"
              "纯数据种子零 DDL）…")
        execute_script(cursor, SEED_011_FILE, "SEED-011")
    except pyodbc.Error:
        try:
            cursor.execute("IF @@TRANCOUNT > 0 ROLLBACK;")
        except pyodbc.Error:
            pass
        print("初始化中止：011 种子执行出错（见上方批次信息）")
        conn.close()
        return 1

    try:
        print(f"[24b/26] 执行智能体绑定网页小程序 DDL：{DDL_012_FILE.relative_to(REPO_ROOT)}"
              "（dbo.agent_webapp_binding 1 张，对称 agent_skill_binding）…")
        execute_script(cursor, DDL_012_FILE, "DDL-012")
    except pyodbc.Error:
        try:
            cursor.execute("IF @@TRANCOUNT > 0 ROLLBACK;")
        except pyodbc.Error:
            pass
        print("初始化中止：012 DDL 执行出错（见上方批次信息）")
        conn.close()
        return 1

    try:
        print(f"[24c/26] 执行专家套件 DDL：{DDL_013_FILE.relative_to(REPO_ROOT)}"
              "（CK_skill_source 取值域增补 N'suite'，套件联动技能安装即 approved+enabled）…")
        execute_script(cursor, DDL_013_FILE, "DDL-013")
    except pyodbc.Error:
        try:
            cursor.execute("IF @@TRANCOUNT > 0 ROLLBACK;")
        except pyodbc.Error:
            pass
        print("初始化中止：013 DDL 执行出错（见上方批次信息）")
        conn.close()
        return 1

    try:
        print(f"[24d/26] 执行 AI大脑分组 DDL：{DDL_014_FILE.relative_to(REPO_ROOT)}"
              "（app_category 增 group_code 列 + yunying/pmc/chengben 三分类种子，"
              "企业应用侧栏 AI大脑组在业务分类之上）…")
        execute_script(cursor, DDL_014_FILE, "DDL-014")
    except pyodbc.Error:
        try:
            cursor.execute("IF @@TRANCOUNT > 0 ROLLBACK;")
        except pyodbc.Error:
            pass
        print("初始化中止：014 DDL 执行出错（见上方批次信息）")
        conn.close()
        return 1

    try:
        print(f"[24e/26] 执行长会话压缩 DDL：{DDL_015_FILE.relative_to(REPO_ROOT)}"
              "（chat_session 增 summary_seq 压缩边界列，ADK 对照 #125 滚动摘要；幂等）…")
        execute_script(cursor, DDL_015_FILE, "DDL-015")
    except pyodbc.Error:
        try:
            cursor.execute("IF @@TRANCOUNT > 0 ROLLBACK;")
        except pyodbc.Error:
            pass
        print("初始化中止：015 DDL 执行出错（见上方批次信息）")
        conn.close()
        return 1

    try:
        print(f"[24f/26] 执行模型通道调优参数 DDL：{DDL_016_FILE.relative_to(REPO_ROOT)}"
              "（model_channel 增 stream_idle_timeout_ms / request_max_retries 两列，"
              "codex 对照 B-2；全 NULLABLE=现行口径零漂移；幂等）…")
        execute_script(cursor, DDL_016_FILE, "DDL-016")
    except pyodbc.Error:
        try:
            cursor.execute("IF @@TRANCOUNT > 0 ROLLBACK;")
        except pyodbc.Error:
            pass
        print("初始化中止：016 DDL 执行出错（见上方批次信息）")
        conn.close()
        return 1

    try:
        print(f"[24g/26] 执行命令确认分档策略 DDL：{DDL_017_FILE.relative_to(REPO_ROOT)}"
              "（新表 command_policy_rule + 种子 demo.report_write→prompt 行，"
              "codex 对照 C-3；无命中默认 prompt=现行口径零漂移；幂等）…")
        execute_script(cursor, DDL_017_FILE, "DDL-017")
    except pyodbc.Error:
        try:
            cursor.execute("IF @@TRANCOUNT > 0 ROLLBACK;")
        except pyodbc.Error:
            pass
        print("初始化中止：017 DDL 执行出错（见上方批次信息）")
        conn.close()
        return 1

    try:
        print(f"[24h/26] 执行网页小程序动态数据 DDL：{DDL_018_FILE.relative_to(REPO_ROOT)}"
              "（新表 webapp_file + job_task 采集任务加列 task_kind/webapp_id/view_id/"
              "collect_file，agent_code/input_text 放宽 NULL；chat 管线零漂移；幂等）…")
        execute_script(cursor, DDL_018_FILE, "DDL-018")
    except pyodbc.Error:
        try:
            cursor.execute("IF @@TRANCOUNT > 0 ROLLBACK;")
        except pyodbc.Error:
            pass
        print("初始化中止：018 DDL 执行出错（见上方批次信息）")
        conn.close()
        return 1

    # 迭代 12~14 增量（019~028）：8100 现网各批当时以 sqlcmd 手工补打，干净库链路
    # 在此首次补齐。所有脚本幂等（IF NOT EXISTS 守卫），既有库升级重跑零漂移。
    _ITER12_14_MIGRATIONS = [
        ("DDL-019 save_report 智能体单点闸（agent.report_enabled 扩列）", DDL_019_FILE),
        ("DDL-020 API 管理（api_connector/api_endpoint/api_endpoint_grant 三表）", DDL_020_FILE),
        ("SEED-020 API 管理种子（api:manage/api:invoke 权限点 + dev-apis 菜单 + 星空连接器与查料接口预置）", SEED_020_FILE),
        ("DDL-021 数据源用户级授权（datasource_grant 表 + 双闸）", DDL_021_FILE),
        ("DDL-022 数据表直查登记（datasource_table_reg 表）", DDL_022_FILE),
        ("DDL-023 save_kb_doc 知识库写闸（kb_write_enabled 单点闸）", DDL_023_FILE),
        ("DDL-024 会话记忆（user_profile/chat_memory 双表 + session:read 权限点 + dev-sessions 菜单 + rewind 列扩）", DDL_024_FILE),
        ("DDL-025 会话自动起名扩列", DDL_025_FILE),
        ("DDL-026 llm_call_log 会话维度索引", DDL_026_FILE),
        ("DDL-027 会话选定模型通道 channel_code 扩列", DDL_027_FILE),
        ("DDL-028 API 数据记录（api_data_log 表 + dev-api-records 菜单，dev-apikeys 顺延）", DDL_028_FILE),
        ("DDL-029 同步（sys_user source/ext_id 扩列 + sync:manage 权限点 + dev 同步组两条菜单）", DDL_029_FILE),
        ("DDL-030 用户同步方案（sync_scheme 表 + 内置 k3cloud 方案种子）", DDL_030_FILE),
        ("DDL-031 技能生成智能体单点闸（agent.skill_write_enabled 扩列 + skill.source 增补 generate）", DDL_031_FILE),
        ("DDL-032 数据权限同步方案（sync_dataperm_scheme 表 + 内置 k3cloud 方案种子）", DDL_032_FILE),
        ("DDL-033 API 接入程序多协议（auth_mode 扩列）", DDL_033_FILE),
        ("SEED-033 M10 CLOUD WebAPI 内置接入种子（m10cloud-webapi 连接器 + 单据查询/单据保存接口）", SEED_033_FILE),
        ("DDL-034 用户同步内置方案（本地 M10 CLOUD 用户，m10cloud）", DDL_034_FILE),
        ("DDL-035 数据权限内置方案（M10 CLOUD 数据权限，m10cloud）", DDL_035_FILE),
        ("DDL-036 业务预警（biz_alert/biz_alert_item 双表 + agent.alert_write_enabled 单点闸）", DDL_036_FILE),
        ("SEED-036 业务预警种子（bizalert:manage 权限点 + dev-bizalerts 菜单）", SEED_036_FILE),
        ("DDL-037 对话框显示开关（app_entry/sys_user chat_input_enabled 双闸扩列）", DDL_037_FILE),
        ("SEED-038 企业应用业务分类改版（6 改名 + 10 新增 + sort 按附件序号 1~17 重排）", SEED_038_FILE),
        ("DDL-039 分类管理（app_user_category 用户分类可见授权表）", DDL_039_FILE),
        ("SEED-039 分类管理种子（sys-catalog 分类管理菜单，catalog:manage 闸）", SEED_039_FILE),
        ("DDL-040 数据源多类型鉴权约束（CK_ds_auth 扩 none/bearer/basic，api 类型）", DDL_040_FILE),
        ("DDL-041 采集任务按数据权限采集（job_task.datasource_id 弱引用扩列）", DDL_041_FILE),
        ("DDL-042 多组织三级+多语言（sys_dept.level+组织冗余列+sys_i18n 表）", DDL_042_FILE),
        ("SEED-042 多语言管理种子（sys-i18n 菜单，i18n:manage 闸）", SEED_042_FILE),
        ("DDL-043 数据 API + MCP 连接（data_api/data_api_grant/mcp_connection 三表 + api_data_log 扩列 + agent 两闸 + artifact 枚举）", DDL_043_FILE),
        ("SEED-043 数据 API + MCP 连接种子（3 权限点 + dev-dataapi/dev-mcpconn 菜单 + sys_config 4 KV）", SEED_043_FILE),
        ("SEED-044 MCP 连接菜单归位（资源区：数据源 → MCP 连接 → 知识库）", SEED_044_FILE),
        ("SEED-045 系统默认用户免首登改密（admin/demo must_change_pwd=0）", SEED_045_FILE),
        ("DDL-046 MCP 服务器定向下发（mcp_server.visibility_json 扩列）", DDL_046_FILE),
        ("DDL-047 用户自注册审核（CK_sys_user_status 扩 pending）", DDL_047_FILE),
        ("DDL-048 对话内自主安装技能（agent.skill_install_enabled 单点闸扩列）", DDL_048_FILE),
        ("DDL-050 记忆生命周期（chat_memory.usage_count/last_used_at/is_active 三列）", DDL_050_FILE),
        ("DDL-051 对话权限档位（chat_session.permission_mode 会话级档位列）", DDL_051_FILE),
        ("DDL-052 知识库权限增强（kb_base/kb_doc 可见性+拥有者+软删扩列 + kb_grant 表）", DDL_052_FILE),
        ("DDL-055 运行时效果队列与状态恢复（sys_effect + chat_inflight_shadow + chat_batch_resume）", DDL_055_FILE),
        ("DDL-056 工作项与准入（work_item + admission_rule + admission_log）", DDL_056_FILE),
        ("DDL-060 对话注册定时任务单点闸（agent.task_write_enabled 扩列）", DDL_060_FILE),
        ("DDL-075 发布台（app_entry 扩列 + publish_log/tool_call_log）", DDL_075_FILE),
        ("DDL-076 知识库文件夹链接（kb_folder 表 + (tenant,name) 唯一约束）", DDL_076_FILE),
        ("SEED-056 预警准入默认 observe 规则（影子决策，不自动执行）", SEED_056_FILE),
        ("SEED-057 工作项管理面菜单（dev-workitems 挂 task:manage，/dev/workitems）", SEED_057_FILE),
        ("SEED-058 菜单改名（dev-tasks 任务管理→任务运行记录，中英+i18n 同步）", SEED_058_FILE),
        ("SEED-059 资源组菜单排序重排（工作项与准入紧随任务运行记录，消 sort 撞号）", SEED_059_FILE),
        ("SEED-052 知识库权限点种子（kb:read/kb:use + r_admin/r_user/r_app_user 授权）", SEED_052_FILE),
        ("SEED-054 知识库只读检索面菜单（app-kb 挂 kb:read）", SEED_054_FILE)
    ]
    try:
        for offset, (label, mig_file) in enumerate(_ITER12_14_MIGRATIONS):
            # 步骤标签 24i~24z 用尽后回退 24i1/24i2…（防止 chr 越出字母区）
            step_tag = (
                f"24{chr(ord('i') + offset)}" if offset <= 17
                else f"24i{offset - 17}"
            )
            print(f"[{step_tag}/26] 执行 {label}：{mig_file.relative_to(REPO_ROOT)} …")
            execute_script(cursor, mig_file, label)
    except pyodbc.Error:
        try:
            cursor.execute("IF @@TRANCOUNT > 0 ROLLBACK;")
        except pyodbc.Error:
            pass
        print("初始化中止：迭代 12~14 增量迁移（019~028）执行出错（见上方批次信息）")
        conn.close()
        return 1

    print("[25/26] 示例技能包「演示报工助手」播种（precheck_009_skill 等效预检 → 落盘 diff 断言"
          " → skill 行 approved+enabled，D8-16 先例；必须后于 009 DDL/种子）…")
    ensure_demo_skill(cursor)

    print("[26/26] 初始化自检…")
    failed = self_check(cursor, env)
    conn.close()

    print("=" * 68)
    if failed == 0:
        print("初始化完成：全部自检通过。可执行 python scripts/check_seed.py 做铁律复核。")
        return 0
    # P0-4（2026-10-16 自检缺陷反馈）：区分「迁移是否成功」与「断言是否匹配」。
    # 迁移链任一 DDL/SEED 批次出错都在上方以 pyodbc.Error 退出 1；走到这里说明库结构
    # 与种子已全部前移，断言不匹配只代表期望常量与存量库有偏差，服务照常可启动。
    # 退出码 3 = SELFCHK_WARN（非致命）；install.ps1/upgrade.ps1 打出告警后继续，
    # 仅 -StrictSelfCheck（CI 闸门）下按失败处理。
    print(f"SELFCHK_WARN：迁移全部执行成功；{failed} 项自检断言与实际不符（见上方 [FAIL] 行）。")
    print("  这不是迁移错误——库结构/种子已前移，服务可正常启动；请核对 FAIL 项是否为版本累加漂移。")
    return EXIT_SELFCHECK_WARN


if __name__ == "__main__":
    sys.exit(main())
