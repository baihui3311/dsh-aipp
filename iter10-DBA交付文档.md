# 迭代 10 DBA 交付文档 —— 009 平台能力补齐（组织/技能/写确认/配置/MCP/密钥/插件/专家/范围/通道）

**交付日期**：2026-09-03 ｜ **编制**：eng-i10t26a（T26 验收演练工程师）
**读者**：客户现场 DBA / 运维
**适用环境**：SQL Server 2016 RTM（平台库 M10AIAgent 兼容级别 130，实测）；K3 Cloud 账套库 AIS20260424143620；ERP 主库 M10CloudBH
**证据原则**：本文全部数字取自迁移/种子脚本原文、落盘日志与 2026-09-03 库面只读实测（实测连接口径：ODBC Driver 18，`localhost,1433`，`Encrypt=no`），零编造、逐项可对账。证据文件清单见第 7 章。

---

## 1. 009 迁移清单（scripts/ddl/009_iter10_ddl.sql）

009 增量 DDL 内容 = **12 新表 + 1 关联表（expert_skill）+ sys_user.dept_id 补 FK + 4 处纯增量加列**。全文件 `SET XACT_ABORT ON` + 显式事务包裹；所有对象带 `OBJECT_ID/COL_LENGTH/sys.foreign_keys/sys.indexes/sys.check_constraints` 幂等守卫，可重复执行；命名约束；FK 全 `NO ACTION`；不动 001~008 任何语句与既有种子数据。

### 1.1 新表逐表登记（13 张）

种子行数 = 009 种子文件直插行数（init_db.py 两个 ensure 函数播种的行单列说明）；库面实测 = 2026-09-03 只读查询实测值。

| # | 表名 | 用途 | 主键 | 关键约束 | 种子行数 | 库面实测 |
|---|------|------|------|----------|---------:|--------:|
| 1 | sys_dept | 组织架构部门树（R10-01） | PK_sys_dept (id, IDENTITY) | UQ(tenant_id,code)；CK status∈(active,disabled)；自引用 FK(parent_id→sys_dept.id)；IX_sys_dept_parent；leader_user_id 弱引用不加 FK 防循环 | 3（演示树） | 3 |
| 2 | skill | 技能包登记（R10-03） | PK_skill (id) | UQ(tenant_id,code,version)；CK source/review_status/status；CK triggers_json/scan_report_json ISJSON | 1（ensure_demo_skill 播种，非 SQL 种子） | 1 |
| 3 | agent_skill_binding | 智能体预绑定技能（R10-05） | PK_agent_skill_binding (id) | UQ(agent_id,skill_id)；FK→agent/skill；IX_asb_skill | 0 | 0 |
| 4 | write_command | 受控写命令（R10-07） | PK_write_command (id) | UQ(command_id)；UQ(idempotency_key)；CK status 五值；CK draft_json 必 ISJSON / result_json 可空 ISJSON；FK(session_id→chat_session.id，BIGINT)；IX_wc_expire_scan(status,expire_at)、IX_wc_session | 0 | 1 ※ |
| 5 | demo_write_target | 沙箱演示写目标（R10-08） | PK_demo_write_target (id) | qty DECIMAL(18,4) 非空 | 2 | 2 |
| 6 | sys_config | 系统设置 KV（R10-09） | PK_sys_config (id) | UQ(tenant_id,group_code,cfg_key)；CK value_type∈(string,int,bool,json) | 4 | 4 |
| 7 | mcp_server | MCP 服务器（R10-10） | PK_mcp_server (id) | UQ(tenant_id,code)；CK status∈(unconfigured,connected,error)；CK tools_json ISJSON；auth_json_encrypted 为 DPAPI 信封 | 0 | 0 |
| 8 | api_key | API 密钥（R10-14 P1） | PK_api_key (id) | UQ(tenant_id,name)；UQ(key_hash)；CK status∈(active,revoked)；CK scope_json ISJSON；key_hash=SHA-256 hex 不回显 | 0 | 0 |
| 9 | plugin | 插件（R10-15 P1） | PK_plugin (id) | UQ(tenant_id,code,version)；CK status 四值；CK manifest_json ISJSON | 0 | 0 |
| 10 | expert | 专家中心（R10-16 P1） | PK_expert (id) | UQ(tenant_id,code)；CK status；CK persona_json 必 ISJSON / model_params_json 可空 ISJSON；FK(kb_base_id→kb_base.id)；model_name NULL=按通道解析 | 0 | 0 |
| 11 | expert_skill | 专家-技能关联表 | PK(expert_id,skill_id) 复合 | FK→expert/skill；IX_es_skill | 0 | 0 |
| 12 | user_data_scope | 用户数据范围（R10-22 P1） | PK_user_data_scope (id) | UQ(tenant_id,user_id,datasource_id,scope_type)；CK scope_type∈(stock,dept)；CK scope_json ISJSON；FK→sys_user/datasource；IX_uds_ds | 1（demo 演示绑定） | 1 |
| 13 | model_channel | 模型通道（R10-23 P1） | PK_model_channel (id) | UQ(tenant_id,code)；CK status∈(active,disabled,error)；key_encrypted 为 DPAPI 信封；is_default 唯一性由服务层「清旧置新」约束 | 1（ensure_default_model_channel 播种，非 SQL 种子） | 1 |

※ write_command 库面 1 行非种子：系 2026-09-03 T26 验收演练（A3-③）留痕行（command_id=cmd-12ff0a08…，scene=demo.report_write，status=failed），演示/验收证据，可按需清理。

### 1.2 sys_user.dept_id 补 FK

```sql
ALTER TABLE dbo.sys_user WITH CHECK
  ADD CONSTRAINT FK_sys_user_dept FOREIGN KEY (dept_id) REFERENCES dbo.sys_dept(id);
```

- dept_id 列为 001 已建；009 仅补 FK（守卫 `sys.foreign_keys` 按名查重）。
- 前置实测（2026-09-02，D10-13）：存量 `dept_id` 非 NULL 计数 = 0，故 `WITH CHECK` 零冲突。
- 库面实测（2026-09-03）：`FK_sys_user_dept` 存在 = 1。

### 1.3 四处纯增量加列（NULL 默认，不动存量）

| 表 | 加列 | 类型 | 用途 | 库面实测 |
|----|------|------|------|---------|
| datasource_view | scope_column_json | NVARCHAR(500) NULL + CK_dv_scope_col（ISJSON） | 行级过滤范围列映射登记（D10-15；NULL=不参与过滤） | OK |
| agent | channel_code | NVARCHAR(50) NULL | 智能体指定模型通道；NULL=平台默认通道 | OK |
| llm_call_log | channel_code | NVARCHAR(50) NULL | 用量按通道拆分维度 | OK |
| chat_session | expert_id | INT NULL | 会话级专家绑定（D10-22） | OK |

T01 spike 实测（logs/spike_iter10_t01_summary.log）：4 处 COL_LENGTH 全非空、非 NULL 行 = 0、四表既有 SELECT 回归 OK。

---

## 2. 种子数据清单（scripts/seed/009_iter10_seed.sql + init_db.py 两 ensure 步骤）

009 种子为**纯数据种子零 DDL**，全部 NOT EXISTS/条件 UPDATE 幂等守卫，不产生审计行；连接级显式 `SET QUOTED_IDENTIFIER ON; SET ANSI_NULLS ON;`（筛选索引表 UPDATE 前置要求）。以下各项均经 2026-09-03 库面实测复核。

### 2.1 权限点 17 → 28（11 新点）

| # | code | 名称 | type | 档位 |
|---|------|------|------|------|
| 1 | org:manage | 组织架构-管理 | menu | P0 |
| 2 | skill:manage | 技能-管理 | skill | P0 |
| 3 | command:confirm | 受控命令-确认 | write | P0 |
| 4 | mcp:manage | MCP 服务器-管理 | datasource | P0 |
| 5 | config:manage | 系统设置-管理 | menu | P0 |
| 6 | apikey:manage | API 密钥-管理 | menu | P1 |
| 7 | plugin:manage | 插件-管理 | skill | P1 |
| 8 | expert:manage | 专家中心-管理 | agent | P1 |
| 9 | scope:manage | 数据范围-管理 | menu | P1 |
| 10 | model:manage | 模型通道-管理 | menu | P1 |
| 11 | skill:iter10-demo-skill:use | 演示报工助手-使用 | skill | 使用点 |

实测：`sys_permission` 总数 = **28**，11 新点全部在位；六值域（menu/agent/skill/datasource/write/tool）内未新增类型。
（口径说明：任务分解 §6 标题「10 新点 17→27」与其枚举 5+5+1=11 算术不符，按枚举执行总数 = 28，check_seed 断言同口径。）

### 2.2 角色授权

- **r_admin**：CROSS JOIN + NOT EXISTS 自动覆盖全部权限点（同 001 C 节口径），实测持有 **28** 点；
- **r_user**：显式授予 2 点 {`skill:iter10-demo-skill:use`, `command:confirm`}（演示需要，授予只进种子不进代码），实测在位；
- **r_app_user**：零新点（init_db 自检断言 = 0）。

### 2.3 菜单归位（D10-23）：6 行 UPDATE + 3 行 INSERT

归位（仅改 permission_code，按 code 定位幂等）：

| 菜单 | panel | 原 permission_code（001 种子） | 归位后 |
|------|-------|------|--------|
| sys-orgs 组织架构 | sys | menu:sys | org:manage |
| dev-skills 技能 | dev | menu:dev | skill:manage |
| dev-commands 命令 | dev | menu:dev | command:confirm |
| dev-mcp MCP 服务器 | dev | menu:dev | mcp:manage |
| dev-plugins 插件 | dev | menu:dev | plugin:manage |
| dev-apikeys API 密钥 | dev | menu:dev | apikey:manage |

新插 3 行（icon_svg 复用既有图标库同类项，未新造 SVG）：

| 菜单 | panel/route | 名称 | permission_code | sort |
|------|------------|------|-----------------|-----:|
| sys-config | sys / /sys/config | 系统设置 | config:manage | 5 |
| dev-experts | dev / /dev/experts | 专家中心 | expert:manage | 8 |
| dev-models | dev / /dev/models | 模型通道 | model:manage | 9 |

实测：panel=sys **5 行**（4→5）、panel=dev **17 行**（15→17），9 行归位/新增全部复核一致。

### 2.4 sys_config 首批 4 KV

| group_code | cfg_key | 值 | 类型 | 消费方 |
|-----------|---------|-----|------|--------|
| command | command.confirm_expire_hours | 24 | int | command_service.expire_stale_drafts |
| scope | data_scope.enforce | off | string | 预留本期不消费（行为=绑定即过滤，D10-4） |
| skill | skill.upload_max_mb | 20 | int | skill_package |
| skill | skill.zip_max_entries | 200 | int | skill_package |

### 2.5 demo_write_target 示例 2 行

MO-DEMO-001 qty=10 / MO-DEMO-002 qty=20，备注「沙箱演示数据」（受控写命令演示场景 demo.report_write 目标行；场景白名单=代码注册表 D10-24，种子不注册场景）。

### 2.6 演示组织树 sys_dept 3 行（仅建树不挂人）

demo-root「演示公司」（parent=NULL，leader_user_id=1=admin，sort=0）→ demo-cg「采购部」（sort=1）/ demo-sc「生产部」（sort=2）。实测 3 行层级正确（子级 parent_id 指向 demo-root）。

### 2.7 范围列映射登记（D10-15/D10-13b）

| datasource_view id | 视图 | 数据源 | scope_column_json |
|---:|------|------|------|
| 1319 | dbo.v_agent_po_receive | erp-k3 | `{"stock":"仓库"}` |
| 1320 | dbo.v_agent_po_instock | erp-k3 | `{"stock":"仓库"}`（D10-13b 补登记：1319 [仓库] 列实测全 NULL，双登记使行级过滤演示有效） |
| 1317 | v_agent_receive_tracking | erp-main | **不登记**（check_seed 回归断言） |

实测三行登记状态与上表一致。

### 2.8 demo 数据范围演示绑定（user_data_scope 1 行）

demo × erp-k3 × stock，scope_json = erp-k3 仓库域实测 7 值全集：
`["平板成品仓","平板原料仓","手机半成品仓","手机车间仓","手机成品仓","手机原料仓","销售总仓"]`
（取值说明：登记视图 1319 [仓库] 列实测全 NULL，值集取同数据源 1320 [仓库] 列实测 7 值——同 [仓库] 语义列、同数据源仓库域；**仅 demo 账号绑定，admin 不绑**。）

### 2.9 默认模型通道 deepseek-main（init_db.py ensure_default_model_channel，D10-20）

非 SQL 种子：init_db.py 读 settings.deepseek_base_url/deepseek_api_key/llm_default_model → **DPAPI 加密** key → 播种 model_channel 行（IF NOT EXISTS 不覆盖；环境变量不删不改，回滚=删行即回退 env 口径）。实测：

| code | name | provider | model_name | is_default | status |
|------|------|----------|------------|:---:|:---|
| deepseek-main | DeepSeek 主通道 | deepseek | deepseek-v4-flash | 1 | active |

key_encrypted 为 DPAPI 信封非明文（init_db 自检断言「key 非明文」通过）。

### 2.10 示例技能 iter10-demo-skill（init_db.py ensure_demo_skill，D8-16 等效校验先例）

scripts/assets/skills/iter10-demo-skill/（「演示报工助手」，纯 Markdown 无 scripts）→ 经 skill_package 解析器 + skill_scanner 扫描**同款函数离线预检**（留档 logs/precheck_009_skill.log，verdict≠pass 即中止）→ 落盘 skills/iter10-demo-skill/ → skill 行。实测：

| code | name | version | source | review_status | status | has_scripts |
|------|------|:---:|------|------|------|:---:|
| iter10-demo-skill | 演示报工助手 | 1.0.0 | upload | approved | enabled | 0 |

---

## 3. 视图清单

### 3.1 AIS 账套库（erp-k3，AIS20260424143620）五视图（008，DBA 双轨手执）

建置脚本 `scripts/ddl/dba/008_po_views_create.sql`（换账套仅改首行 `USE [库名]`；幂等=DROP VIEW+CREATE VIEW，2016 RTM 无 CREATE OR ALTER；回滚脚本同目录 `008_po_views_rollback.sql`；不进 init_db.py 编排）。行数对账口径：基线 = 008 建置/T01 spike 实测（2026-09-01）；2026-09-03 实测为本次只读复核值——**K3 账套为活业务库，行数随业务变动属正常，对账以「视图可查、列数一致」为准**。

| 视图 | 用途 | 列数 | 基线行数 | 2026-09-03 实测 |
|------|------|---:|---:|---:|
| v_agent_po_progress | V1 采购订单全链路进度总览（含进度状态机/逾期标记计算列+B9 [订单分录内码] 补列） | 23（含 2 计算列） | 18 | 18 |
| v_agent_po_receive | V2 收料环节明细（分录级口径，B2 实测不过滤单据类型） | 12 | 14 | 14 |
| v_agent_po_instock | V3 入库环节明细（B4 补 [批号] 文本列；[仓库] 列 7 非空值=行级过滤值集来源） | 15 | 17 | 17 |
| v_agent_po_payable | V4 开票/应付明细（[核销状态] 代理付款回链，B7 降级口径） | 14 | 55 | 55 |
| v_agent_po_paybill | V5 付款明细（B5 仅 BD_Supplier；B6 补 [币别]） | 8 | 4 | 4 |

平台侧注册：erp-k3（datasource id=1156）下 5 行 active（vid 1318~1322）；配套 active SQL 模板 8 个（po-progress-by-no / po-progress-by-supplier / po-progress-open / po-stage-receive / po-stage-instock / po-stage-payable / po-stage-paybill / po-payable-due）。

### 3.2 erp-main（M10CloudBH）两视图

| 视图 | 建置方式 | 平台注册 | 2026-09-03 实测行数 | 说明 |
|------|---------|---------|---:|------|
| v_agent_receive_tracking | 迭代 3 期 DBA 手执（M10CloudBH 库） | vid=1317，active；scope_column_json 不登记（回归断言） | 11 | 定义实测：`SELECT FBillNo AS [收料单号], FStatus, FSupplier, FMDNumber, FMDName, FStock, FStorageLoc, FReceiverDate, FCreater, FCreateDate FROM dbo.T_MD_Receive`（10 列） |
| dbo.v_agent_smoke | smoke_test.py 运行时自建（`EXEC CREATE VIEW`，sys.tables TOP 100 目录视图，冒烟用） | vid=1505，active | 100 | 定义实测：`SELECT TOP (100) t.name AS table_name, SCHEMA_NAME…, t.create_date FROM sys.tables t`（3 列） |

T25 登记口径（docs/iter10-数据源核对清单.md，2026-09-02 核对 22/22 通过）：erp-main（datasource id=1，readonly=1，status=connected）恰 2 行 active 视图即上两行；v_agent_receive_tracking 经一次性脚本 scripts/register_receive_view.py 注册并预览验证。

### 3.3 数据源总览（库面实测）

| id | code | 库 | readonly | status | active 视图 |
|---:|------|----|:---:|:---:|---:|
| 1 | erp-main | M10CloudBH | 1 | connected | 2 |
| 1156 | erp-k3 | AIS20260424143620 | 1 | connected | 5 |

凭据均为 DPAPI CurrentUser 信封（`AQAAANCM…` 头），库面无明文（T25 第 18 项实测）。

---

## 4. 部署操作手册

### 4.1 执行前置

| 项 | 要求 | 依据/实测 |
|----|------|----------|
| 数据库兼容级别 | 130（SQL Server 2016 RTM） | M10AIAgent 实测 compatibility_level=130 |
| 客户端驱动 | ODBC Driver 18 for SQL Server，连接串 `Encrypt=no`（内网实例口径；如启用加密须配证书） | backend/app/core/config.py:177 |
| 文件编码 | 009 DDL/种子必须保存为**无 BOM 的 UTF-8** | 两文件头注释红线 |
| sqlcmd 执行 | 中文文件必须加 `-f 65001`；种子含筛选索引表 UPDATE，连接级须 `QUOTED_IDENTIFIER ON`/`ANSI_NULLS ON`（种子文件首已显式 SET，sqlcmd 默认值实测不满足会报错误 1934） | 009 种子头注释实测记录 |
| 执行账号 | 对 M10AIAgent 有 DDL+DML 权限（本环境开发口径 sa；生产建议专用迁移账号，最小权限=db_ddladmin+db_datawriter 当次授予） | — |

### 4.2 标准执行路径（推荐）：scripts/init_db.py 一键编排

```
m10agent-venv/Scripts/python.exe scripts/init_db.py
```

22 步编排中迭代 10 相关步骤（日志前缀实测）：

- `[18/22]` pyodbc 按 GO 分批执行 `scripts/ddl/009_iter10_ddl.sql`（出错即中止，单文件事务包裹=整文件回滚）；
- `[19/22]` ensure_default_model_channel（D10-20，必须先于 009 种子）；
- `[20/22]` pyodbc 按 GO 分批执行 `scripts/seed/009_iter10_seed.sql`；
- `[21/22]` ensure_demo_skill（precheck_009_skill 离线预检留档 logs/precheck_009_skill.log → 落盘 → skill 行，必须后于 009 DDL/种子）；
- `[22/22]` 自检（40 表/28 权限点/菜单/4 KV/组织树/通道/技能/加列等 19 项 009 相关断言，全 PASS 方打印「初始化完成」）。

完成后铁律复核：`m10agent-venv/Scripts/python.exe scripts/check_seed.py`（期望「断言结果：219/219 通过」，索引见第 6 章）。

### 4.3 手执路径（DBA 单独执行 009，不经 init_db.py）

```bat
sqlcmd -S localhost,1433 -U <账号> -P <密码> -d M10AIAgent -f 65001 -i scripts\ddl\009_iter10_ddl.sql
sqlcmd -S localhost,1433 -U <账号> -P <密码> -d M10AIAgent -f 65001 -i scripts\seed\009_iter10_seed.sql
```

注意：手执路径不覆盖 ensure_default_model_channel / ensure_demo_skill 两个 Python 播种步骤（默认通道与示例技能须由 init_db.py 补齐，或接受缺失）；AIS 五视图由 `scripts/ddl/dba/008_po_views_create.sql` 单独手执（双轨口径，见 3.1）。

### 4.4 幂等双跑证据

| 证据 | 结果 |
|------|------|
| T01 spike sqlcmd 双跑（logs/spike_iter10_t01_ddl_run1.log / run2.log） | run1 rc=0 错误模式 0 命中；run2 rc=0 错误模式 0 命中（spike_iter10_t01_summary.log：「PASS ① 009 DDL 两跑幂等」） |
| init_db.py 编排双跑（logs/_initdb_run1.txt / _initdb_run2.txt，EXIT 码见同名 .exit） | run1 EXIT=0、run2 EXIT=0；run2 摘要实测「deepseek-main 已存在跳过/iter10-demo-skill 已在册跳过/用户已存在跳过」幂等语义正确，22 步自检全 PASS |
| 收尾全量复核（logs/t26_drill/check_seed_a3_final.log，停服窗口内执行） | **断言结果：219/219 通过** |

### 4.5 回滚口径

1. **执行中失败**：009 DDL/种子各自单事务包裹 + XACT_ABORT ON——任一批次失败整文件自动回滚，无半拉子状态；修复后原样重跑即可（幂等守卫跳过已成对象）。
2. **整体回退（卸载迭代 10 库面变更）**：无随附回滚脚本，按以下顺序手执（先子后父；旧表新增行先删）：
   - a. 删旧表中的 009 种子行：`sys_role_permission`（按 11 个新权限点 id）、`app_menu` 新插 3 行（sys-config/dev-experts/dev-models）、6 行归位菜单 permission_code 恢复原值（见 §2.3 原值列）、`sys_permission` 11 新点；
   - b. 删 Python 播种行：`model_channel`（code='deepseek-main'）、`skill`（code='iter10-demo-skill'）；落盘目录 skills/iter10-demo-skill/ 手工删除；
   - c. 删 FK：`ALTER TABLE dbo.sys_user DROP CONSTRAINT FK_sys_user_dept`；
   - d. 删加列：`datasource_view` 先 `DROP CONSTRAINT CK_dv_scope_col` 再 `DROP COLUMN scope_column_json`；`agent/llm_call_log DROP COLUMN channel_code`；`chat_session DROP COLUMN expert_id`；
   - e. 删新表（序）：`expert_skill`、`agent_skill_binding` → `expert`、`user_data_scope`、`write_command`、`demo_write_target`、`mcp_server`、`api_key`、`plugin`、`sys_config`、`model_channel`、`skill`、`sys_dept`；
   - f. AIS 五视图回退：`scripts/ddl/dba/008_po_views_rollback.sql`（DBA 手执）。
3. **模型通道迁移回退**（仅回退通道体系，保留 009 其余）：删 model_channel 行即回退 .env 口径（环境变量全程未删未改，D10-20 设计使本回退零成本）。

---

## 5. SQL Server 2016 RTM 兼容性自查结论（任务分解 §5.13）

| 检查项 | 结论 |
|--------|------|
| CREATE TABLE + IDENTITY/命名约束/自引用 FK（sys_dept.parent_id） | ✅ 全版本支持（001 既有表先例） |
| ALTER TABLE … WITH CHECK ADD FK（sys_user.dept_id） | ✅ 全版本；存量全 NULL 实测零冲突（D10-13） |
| 纯增量加列（COL_LENGTH 守卫 + NULL 默认） | ✅ 全版本（007 meta_json 先例） |
| ISJSON CHECK 约束 | ✅ SQL Server 2016 起可用（007 CK_cm_meta 先例） |
| DATETIME2(3) + SYSUTCDATETIME() 默认值 | ✅ 全版本（001~007 统一） |
| UNIQUE 约束含 NULL 列 | ✅ 无（唯一键全 NOT NULL 列，规避 NULL 多行歧义） |
| sys.foreign_keys/sys.indexes/sys.check_constraints 守卫 | ✅ 全版本（007 先例） |
| 2017+ 特性禁词清单 | ❌ **零命中**（见下） |

**禁词清单零命中复核**：清单 = `STRING_AGG / TRIM( / FOR JSON / JSON_TABLE / OPENJSON / DROP IF EXISTS / CREATE OR ALTER / GRAPH / NODE / EDGE`（§5.13 定稿，命中即返工；OPENJSON 未用于 DDL，服务层亦不用——范围值集走参数化 IN 列表，D10-14）。
- T01 spike 原始证据：logs/spike_iter10_t01_summary.log「PASS ② RTM 自查——禁词命中=无；compatibility_level=130；实跑 rc2=0」；
- 2026-09-03 本文编制时按同清单对 `009_iter10_ddl.sql` / `009_iter10_seed.sql` 重跑复核：**两文件均零命中**。

---

## 6. check_seed 219 条断言索引（按段分组）

客户验收复跑命令：`m10agent-venv/Scripts/python.exe scripts/check_seed.py`
终版证据：logs/t26_drill/check_seed_a3_final.log「断言结果：219/219 通过」（2026-09-03 停服窗口内执行）。分段计数取自该日志逐行统计：

| 段 | 内容 | 断言数 |
|----|------|---:|
| [1] | 表结构（业务表数量=40 且清单一致，含 009 十三新表） | 2 |
| [1+] | 迭代 2 增量（002：llm_call_log + chat_message 扩列） | 3 |
| [2] | 预置业务智能体铁律（恰 2 个：收料跟踪助手+采购订单进度跟踪） | 4 |
| [3] | 通用智能体条目恰=1 | 4 |
| [4] | 目录元数据数量 | 4 |
| [5] | RBAC 种子（权限点=28/内置角色=3/r_admin 持 28 点等） | 5 |
| [6] | 一致性断言（权限点×菜单授权×角色持有三者对齐） | 5 |
| [7] | 初始用户（bcrypt 哈希禁明文） | 15 |
| [8] | 多租户口径（tenant_id 恒=1） | 33 |
| [9] | 迭代 3 增量（003：数据源连接器） | 15 |
| [10] | 迭代 4 增量（004：工具链 2 表+2 扩列） | 10 |
| [11] | 迭代 5 增量（005：security_policy+4 权限点+菜单映射） | 17 |
| [12] | 迭代 6 增量（006：应用发布+定时任务基础设施） | 31 |
| [13] | 迭代 7 增量（007：知识库 RAG 基础设施） | 14 |
| [14] | 迭代 8 增量（008：erp-k3 数据源+采购订单进度跟踪） | 24 |
| [15] | **迭代 10 增量（009：十三新表/11 权限点/授权/菜单/4 KV/演示数据/范围登记/通道/技能）** | 21 |
| [16] | 迭代 10 T26 收录（T24/T25 核对清单防漂移断言：双源并存/密文 DPAPI 形态/列快照/孤儿引用/懒心跳值域/模板只读形态等） | 12 |
| **合计** | | **219** |

---

## 7. 证据文件清单

| 类别 | 文件 |
|------|------|
| 迁移/种子脚本 | scripts/ddl/009_iter10_ddl.sql；scripts/seed/009_iter10_seed.sql；scripts/init_db.py（[18]~[22] 编排+两 ensure+自检） |
| 视图脚本 | scripts/ddl/dba/008_po_views_create.sql / 008_po_views_rollback.sql；scripts/register_receive_view.py |
| 幂等/RTM 证据 | logs/spike_iter10_t01_ddl_run1.log、run2.log、spike_iter10_t01_summary.log、spike_iter10_t01_view_columns_backfill.log；logs/_initdb_run1.txt/.exit、_initdb_run2.txt/.exit、_initdb_run2_summary.txt；logs/precheck_009_skill.log |
| 验收终版 | logs/t26_drill/check_seed_a3_final.log（219/219）；logs/t26_drill/pytest_a3_final.log（681 passed）；logs/t26_a123_drill.log（A1/A2/A3 总清单） |
| 核对清单 | docs/iter10-数据源核对清单.md（T25，22/22）；docs/迭代8-DBA交付文档.md（008 视图枚举映射/换账套口径，配套阅读） |
| 设计依据 | iter10-arch/任务分解-迭代10.md（§5 DDL 基线/§5.13 RTM 自查/§6 种子口径） |

**库面实测说明**：本文实测数据由 2026-09-03 只读查询采集（平台库 M10AIAgent / AIS20260424143620 / M10CloudBH 三库），采集过程零写入；AIS 账套为活业务库，行数后续变动属正常业务现象，不作为漂移判定依据。
