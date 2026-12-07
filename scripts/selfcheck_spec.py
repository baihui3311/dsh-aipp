#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""M10 Agent 自检期望规格（单一事实源，2026-10-16《自检缺陷反馈》P1-5）。

背景：init_db.py 与 check_seed.py 过去各自手抄一份期望清单，两份会漂——历史事故包括
dev 菜单 21 vs 23、业务表数量一处用 len(EXPECTED_TABLES) 一处硬编码 52/61。本模块把
期望规格收在一处，两个脚本只 import 不再手抄：

  1. EXPECTED_TABLES：现场解析 scripts/ddl/*.sql 的 CREATE TABLE 语句生成——迁移产物
     即事实源，新增建表 DDL 自动进清单，无需人工同步（实测与两份手抄清单逐字一致）；
  2. SEED_PERMISSION_CODES：种子权限点清单（种子侧新增权限点时必须同步本清单，
     两个脚本共用一份）；运行期技能使用点 skill:{code}:use 由技能启用创建，不在清单内，
     自检按「清单外仅技能使用点」放行；
  3. BASELINE：累加型计数的**下限**口径（表/分类/菜单/条目/角色点）。上限不设、
     相等不比——升级是在存量库上增量迁移，绝对相等天然不兼容逐版本累加（P0-3）。

用法：from selfcheck_spec import BASELINE, EXPECTED_TABLES, SEED_PERMISSION_CODES
（scripts/ 目录需在 sys.path 中，init_db.py / check_seed.py 均已在自检前插入）
"""
from __future__ import annotations

import re
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
DDL_DIR = SCRIPT_DIR / "ddl"

# CREATE TABLE dbo.<name>（允许 [dbo].[name] 与换行；与执行侧口径无关，仅用于清单生成）
_CREATE_TABLE_RE = re.compile(
    r"CREATE\s+TABLE\s+(?:\[?dbo\]?\s*\.\s*)?\[?([A-Za-z_][A-Za-z0-9_]*)\]?",
    re.IGNORECASE,
)

# 运行期技能使用点（技能启用时由 skill_service._ensure_use_point 创建，非种子资产）
RUNTIME_SKILL_USE_RE = re.compile(r"skill:.+:use")


def created_tables(ddl_dir: Path = DDL_DIR) -> list:
    """解析全部 DDL 迁移文件里的 CREATE TABLE 表名（去重升序）。"""
    names = set()
    for sql_file in sorted(ddl_dir.glob("*.sql")):
        names.update(_CREATE_TABLE_RE.findall(sql_file.read_text(encoding="utf-8")))
    return sorted(names)


EXPECTED_TABLES = created_tables()

# 种子权限点清单（迭代 1~16 全量，39 点）。新增权限点 = 同步在此追加 + 种子脚本 INSERT。
SEED_PERMISSION_CODES = [
    "menu:app", "menu:dev", "menu:sys", "user:manage",
    "role:manage", "catalog:manage", "i18n:manage", "agent:chat", "datasource:read",
    "datasource:manage",
    "stats:read", "audit:read", "policy:manage", "session:purge",
    "agent:manage", "task:manage",
    "kb:manage",
    "biz:po-tracking:use",
    "org:manage", "skill:manage", "command:confirm", "mcp:manage", "config:manage",
    "apikey:manage", "plugin:manage", "expert:manage", "scope:manage", "model:manage",
    "skill:iter10-demo-skill:use",
    "chat:web-search",
    "webapp:manage",
    "api:manage", "api:invoke",
    "session:read",
    "sync:manage",
    "bizalert:manage",
    "dataapi:manage", "dataapi:invoke", "mcpconn:manage",
    "kb:read", "kb:use",
]

# r_user 种子基线 5 点（2.1.7 收回 command:confirm；2026-10-16 P0-1 补 chat:web-search）
R_USER_BASELINE_CODES = [
    "agent:chat", "biz:po-tracking:use", "chat:web-search", "kb:read", "kb:use",
    "menu:app", "skill:iter10-demo-skill:use",
]  # 052 起含 kb:read/kb:use（业务用户只读检索 + 对话消费）

# r_app_user 基线（052 起含 kb:use——应用对话消费资格）
R_APP_USER_BASELINE_CODES = ["agent:chat", "kb:use", "menu:app"]

# 累加型计数下限（对应迁移/种子的既有产出；版本新增只增不减，故只做下限断言）
BASELINE = {
    "app_category": 20,      # 038 业务分类改版（6 改名 + 10 新增）后基数
    "ai_brain_category": 3,  # 014 yunying/pmc/chengben
    "menu_dev": 26,          # 043 dev-dataapi / dev-mcpconn 后基数
    "menu_sys": 7,           # 042 sys-i18n 后基数
    "quick_action": 3,       # 001 固定种子（无运行期新增路径）
    "biz_agent_codes": ["receive-tracking"],   # 006 基线；po-tracking-agent 依赖 erp-k3
    "biz_entry_rows": 1,     # 006 收料跟踪助手单分类（cangchu）上架；种子源码仅 1 条，
                             # 「双分类」为存量库运行期漂移（SQLite 全新库按种子口径）
    "biz_entry_rows_with_erp": 2,  # 上一条 + 008 采购订单进度跟踪（erp-k3 行存在时）
    "k3_views": 5,           # 008 ④ 视图注册
    "k3_templates": 8,       # 008 ⑤ SQL 模板
}
