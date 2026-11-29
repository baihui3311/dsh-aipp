-- ============================================================================
-- M10 Agent 迭代 10 增量 DDL：12 新表 + 1 关联表 + sys_user.dept_id 补 FK
--   + 4 处纯增量加列（datasource_view.scope_column_json / agent.channel_code /
--     llm_call_log.channel_code / chat_session.expert_id）
-- （对应《任务分解-迭代10》第 5 章 §5.1~5.12 基线稿全量，照抄执行不得自行改动）
-- 目标库：M10AIAgent @ SQL Server 2016 RTM（兼容级别 130；禁 2017+ 特性）
-- 执行方式：scripts/init_db.py 编排追加执行（pyodbc 按 GO 分批执行，幂等可重复）；
--   T01 spike 可用 sqlcmd -i 执行，中文文件必须加 -f 65001
--   ※ 本文件必须保存为「无 BOM 的 UTF-8」
-- 规范：SET XACT_ABORT ON + 显式事务包裹；OBJECT_ID/COL_LENGTH/sys.check_constraints/
--       sys.indexes/sys.foreign_keys 守卫可重复执行；命名约束；FK 全 NO ACTION；
--       不改动 001~008 任何语句与既有种子数据；
--       ISJSON 自 SQL Server 2016 起可用（007 先例）；
--       2016 RTM 兼容性自查见《任务分解-迭代10》§5.13（禁词清单以该节为准，
--       本文件正文零命中，spike_iter10_t01.py 留档 grep 证据）
-- ============================================================================
SET NOCOUNT ON;
PRINT N'[009] 迭代 10 增量 DDL 开始执行（12 新表+1 关联表+sys_user FK+4 处增量加列）…';
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

-- ==================== 5.1 T1 · sys_dept（组织架构，R10-01） ====================

IF OBJECT_ID(N'dbo.sys_dept', N'U') IS NULL
CREATE TABLE dbo.sys_dept (
  id             INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_sys_dept PRIMARY KEY,
  tenant_id      INT NOT NULL CONSTRAINT DF_sys_dept_tenant DEFAULT (1),
  parent_id      INT NULL CONSTRAINT FK_sys_dept_parent REFERENCES dbo.sys_dept(id),
  code           NVARCHAR(50)  NOT NULL,
  name           NVARCHAR(100) NOT NULL,
  sort           INT NOT NULL CONSTRAINT DF_sys_dept_sort DEFAULT (0),
  leader_user_id INT NULL,                     -- 弱引用 sys_user.id，不加 FK 防循环（PRD T1）
  status         NVARCHAR(20)  NOT NULL CONSTRAINT DF_sys_dept_status DEFAULT (N'active'),
  created_at     DATETIME2(3)  NOT NULL CONSTRAINT DF_sys_dept_ca DEFAULT (SYSUTCDATETIME()),
  updated_at     DATETIME2(3)  NOT NULL CONSTRAINT DF_sys_dept_ua DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT UQ_sys_dept_code UNIQUE (tenant_id, code),
  CONSTRAINT CK_sys_dept_status CHECK (status IN (N'active', N'disabled'))
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_sys_dept_parent' AND object_id = OBJECT_ID(N'dbo.sys_dept'))
  CREATE INDEX IX_sys_dept_parent ON dbo.sys_dept (parent_id);   -- 树展开/子级计数热路径
GO
-- sys_user.dept_id 补 FK（列 001 已建，2026-09-02 实测存量全 NULL → WITH CHECK 零冲突，D10-13）
IF NOT EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name = N'FK_sys_user_dept')
  ALTER TABLE dbo.sys_user WITH CHECK
    ADD CONSTRAINT FK_sys_user_dept FOREIGN KEY (dept_id) REFERENCES dbo.sys_dept(id);
GO

-- ==================== 5.2 T2 · skill（技能包登记，R10-03） ====================

IF OBJECT_ID(N'dbo.skill', N'U') IS NULL
CREATE TABLE dbo.skill (
  id               INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_skill PRIMARY KEY,
  tenant_id        INT NOT NULL CONSTRAINT DF_skill_tenant DEFAULT (1),
  code             NVARCHAR(50)  NOT NULL,
  name             NVARCHAR(100) NOT NULL,
  version          NVARCHAR(20)  NOT NULL CONSTRAINT DF_skill_ver DEFAULT (N'1.0.0'),
  description      NVARCHAR(500) NULL,
  triggers_json    NVARCHAR(MAX) NULL,
  source           NVARCHAR(20)  NOT NULL,                  -- upload/dialog/market(P2)
  install_path     NVARCHAR(300) NOT NULL,                  -- skills/{code}/ 相对仓库根
  has_scripts      BIT NOT NULL CONSTRAINT DF_skill_hs DEFAULT (0),
  scan_report_json NVARCHAR(MAX) NULL,
  review_status    NVARCHAR(20)  NOT NULL CONSTRAINT DF_skill_rs DEFAULT (N'pending'),
  reviewed_by      INT NULL,
  reviewed_at      DATETIME2(3)  NULL,
  status           NVARCHAR(20)  NOT NULL CONSTRAINT DF_skill_status DEFAULT (N'disabled'),
  created_by       INT NULL,
  created_at       DATETIME2(3)  NOT NULL CONSTRAINT DF_skill_ca DEFAULT (SYSUTCDATETIME()),
  updated_at       DATETIME2(3)  NOT NULL CONSTRAINT DF_skill_ua DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT UQ_skill_code_ver UNIQUE (tenant_id, code, version),
  CONSTRAINT CK_skill_source CHECK (source IN (N'upload', N'dialog', N'market')),
  CONSTRAINT CK_skill_review CHECK (review_status IN (N'pending', N'approved', N'rejected')),
  CONSTRAINT CK_skill_status CHECK (status IN (N'enabled', N'disabled')),
  CONSTRAINT CK_skill_triggers CHECK (triggers_json IS NULL OR ISJSON(triggers_json) = 1),
  CONSTRAINT CK_skill_scan CHECK (scan_report_json IS NULL OR ISJSON(scan_report_json) = 1)
);
GO

-- ==================== 5.3 T3 · agent_skill_binding（智能体预绑定技能，R10-05） ====================

IF OBJECT_ID(N'dbo.agent_skill_binding', N'U') IS NULL
CREATE TABLE dbo.agent_skill_binding (
  id         INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_agent_skill_binding PRIMARY KEY,
  tenant_id  INT NOT NULL CONSTRAINT DF_asb_tenant DEFAULT (1),
  agent_id   INT NOT NULL CONSTRAINT FK_asb_agent REFERENCES dbo.agent(id),
  skill_id   INT NOT NULL CONSTRAINT FK_asb_skill REFERENCES dbo.skill(id),
  created_by INT NULL,
  created_at DATETIME2(3) NOT NULL CONSTRAINT DF_asb_ca DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT UQ_asb_agent_skill UNIQUE (agent_id, skill_id)
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_asb_skill' AND object_id = OBJECT_ID(N'dbo.agent_skill_binding'))
  CREATE INDEX IX_asb_skill ON dbo.agent_skill_binding (skill_id);
GO

-- ==================== 5.4 T4 · write_command（受控写命令，R10-07） ====================

IF OBJECT_ID(N'dbo.write_command', N'U') IS NULL
CREATE TABLE dbo.write_command (
  id               INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_write_command PRIMARY KEY,
  tenant_id        INT NOT NULL CONSTRAINT DF_wc_tenant DEFAULT (1),
  command_id       NVARCHAR(64)  NOT NULL,
  scene_code       NVARCHAR(50)  NOT NULL,               -- 白名单场景（本期仅 demo.report_write）
  agent_code       NVARCHAR(50)  NULL,
  session_id       BIGINT NULL CONSTRAINT FK_wc_session REFERENCES dbo.chat_session(id),  -- D10-13a 勘误：chat_session.id 实为 BIGINT（spike 实证消息 1778）
  draft_json       NVARCHAR(MAX) NOT NULL,               -- 含 confirm_token（D10-17）与影响预览
  status           NVARCHAR(20)  NOT NULL CONSTRAINT DF_wc_status DEFAULT (N'draft'),
  idempotency_key  NVARCHAR(64)  NOT NULL,
  created_by       INT NOT NULL,
  confirm_by       INT NULL,
  confirm_at       DATETIME2(3)  NULL,
  executed_at      DATETIME2(3)  NULL,
  result_json      NVARCHAR(MAX) NULL,
  expire_at        DATETIME2(3)  NULL,
  created_at       DATETIME2(3)  NOT NULL CONSTRAINT DF_wc_ca DEFAULT (SYSUTCDATETIME()),
  updated_at       DATETIME2(3)  NOT NULL CONSTRAINT DF_wc_ua DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT UQ_wc_command_id UNIQUE (command_id),
  CONSTRAINT UQ_wc_idempotency UNIQUE (idempotency_key),
  CONSTRAINT CK_wc_status CHECK (status IN (N'draft', N'confirmed', N'executed', N'failed', N'cancelled')),
  CONSTRAINT CK_wc_draft CHECK (ISJSON(draft_json) = 1),
  CONSTRAINT CK_wc_result CHECK (result_json IS NULL OR ISJSON(result_json) = 1)
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_wc_expire_scan' AND object_id = OBJECT_ID(N'dbo.write_command'))
  CREATE INDEX IX_wc_expire_scan ON dbo.write_command (status, expire_at);   -- 超时扫描（D10-24）
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_wc_session' AND object_id = OBJECT_ID(N'dbo.write_command'))
  CREATE INDEX IX_wc_session ON dbo.write_command (session_id);
GO

-- ==================== 5.5 T5 · demo_write_target（沙箱演示写目标，R10-08） ====================

IF OBJECT_ID(N'dbo.demo_write_target', N'U') IS NULL
CREATE TABLE dbo.demo_write_target (
  id            INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_demo_write_target PRIMARY KEY,
  tenant_id     INT NOT NULL CONSTRAINT DF_dwt_tenant DEFAULT (1),
  work_order_no NVARCHAR(50)  NOT NULL,
  qty           DECIMAL(18,4) NOT NULL,
  remark        NVARCHAR(200) NULL,
  created_by    INT NULL,
  created_at    DATETIME2(3) NOT NULL CONSTRAINT DF_dwt_ca DEFAULT (SYSUTCDATETIME())
);
GO

-- ==================== 5.6 T6 · sys_config（系统设置，R10-09） ====================

IF OBJECT_ID(N'dbo.sys_config', N'U') IS NULL
CREATE TABLE dbo.sys_config (
  id          INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_sys_config PRIMARY KEY,
  tenant_id   INT NOT NULL CONSTRAINT DF_sys_config_tenant DEFAULT (1),
  group_code  NVARCHAR(50)  NOT NULL,
  cfg_key     NVARCHAR(100) NOT NULL,
  cfg_value   NVARCHAR(MAX) NOT NULL,
  value_type  NVARCHAR(20)  NOT NULL CONSTRAINT DF_sys_config_vt DEFAULT (N'string'),
  description NVARCHAR(300) NULL,
  updated_by  INT NULL,
  updated_at  DATETIME2(3) NOT NULL CONSTRAINT DF_sys_config_ua DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT UQ_sys_config_key UNIQUE (tenant_id, group_code, cfg_key),
  CONSTRAINT CK_sys_config_vt CHECK (value_type IN (N'string', N'int', N'bool', N'json'))
);
GO

-- ==================== 5.7 T7 · mcp_server（MCP 服务器，R10-10） ====================

IF OBJECT_ID(N'dbo.mcp_server', N'U') IS NULL
CREATE TABLE dbo.mcp_server (
  id                  INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_mcp_server PRIMARY KEY,
  tenant_id           INT NOT NULL CONSTRAINT DF_mcp_tenant DEFAULT (1),
  code                NVARCHAR(50)  NOT NULL,
  name                NVARCHAR(100) NOT NULL,
  endpoint            NVARCHAR(300) NOT NULL,
  auth_json_encrypted NVARCHAR(MAX) NULL,              -- DPAPI 信封，接口零回显
  status              NVARCHAR(20)  NOT NULL CONSTRAINT DF_mcp_status DEFAULT (N'unconfigured'),
  last_test_at        DATETIME2(3)  NULL,
  last_error          NVARCHAR(500) NULL,
  tools_json          NVARCHAR(MAX) NULL,              -- P1 R10-19 工具清单缓存
  created_at          DATETIME2(3)  NOT NULL CONSTRAINT DF_mcp_ca DEFAULT (SYSUTCDATETIME()),
  updated_at          DATETIME2(3)  NOT NULL CONSTRAINT DF_mcp_ua DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT UQ_mcp_server_code UNIQUE (tenant_id, code),
  CONSTRAINT CK_mcp_status CHECK (status IN (N'unconfigured', N'connected', N'error')),
  CONSTRAINT CK_mcp_tools CHECK (tools_json IS NULL OR ISJSON(tools_json) = 1)
);
GO

-- ==================== 5.8 T8 · api_key（API 密钥，R10-14 P1） ====================

IF OBJECT_ID(N'dbo.api_key', N'U') IS NULL
CREATE TABLE dbo.api_key (
  id           INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_api_key PRIMARY KEY,
  tenant_id    INT NOT NULL CONSTRAINT DF_api_key_tenant DEFAULT (1),
  name         NVARCHAR(100) NOT NULL,
  key_prefix   NVARCHAR(12)  NOT NULL,                 -- 明文前 12 字符（展示+定位）
  key_hash     NVARCHAR(128) NOT NULL,                 -- SHA-256 hex（D10-19），不回显
  scope_json   NVARCHAR(MAX) NOT NULL,                 -- 权限点 code 数组（子集）
  expire_at    DATETIME2(3)  NULL,
  status       NVARCHAR(20)  NOT NULL CONSTRAINT DF_api_key_status DEFAULT (N'active'),
  last_used_at DATETIME2(3)  NULL,
  call_count   BIGINT NOT NULL CONSTRAINT DF_api_key_cc DEFAULT (0),
  created_by   INT NOT NULL,
  created_at   DATETIME2(3)  NOT NULL CONSTRAINT DF_api_key_ca DEFAULT (SYSUTCDATETIME()),
  revoked_at   DATETIME2(3)  NULL,
  revoked_by   INT NULL,
  CONSTRAINT UQ_api_key_name UNIQUE (tenant_id, name),        -- 事实校正记录③（架构师补充）
  CONSTRAINT UQ_api_key_hash UNIQUE (key_hash),
  CONSTRAINT CK_api_key_status CHECK (status IN (N'active', N'revoked')),
  CONSTRAINT CK_api_key_scope CHECK (ISJSON(scope_json) = 1)
);
GO

-- ==================== 5.9 T9 · plugin（插件，R10-15 P1） ====================

IF OBJECT_ID(N'dbo.plugin', N'U') IS NULL
CREATE TABLE dbo.plugin (
  id            INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_plugin PRIMARY KEY,
  tenant_id     INT NOT NULL CONSTRAINT DF_plugin_tenant DEFAULT (1),
  code          NVARCHAR(50)  NOT NULL,
  name          NVARCHAR(100) NOT NULL,
  version       NVARCHAR(20)  NOT NULL CONSTRAINT DF_plugin_ver DEFAULT (N'1.0.0'),
  manifest_json NVARCHAR(MAX) NOT NULL,                -- plugin.json 原文
  install_path  NVARCHAR(300) NOT NULL,                -- plugins/{code}/ 相对仓库根
  status        NVARCHAR(20)  NOT NULL CONSTRAINT DF_plugin_status DEFAULT (N'installed'),
  created_by    INT NULL,
  created_at    DATETIME2(3)  NOT NULL CONSTRAINT DF_plugin_ca DEFAULT (SYSUTCDATETIME()),
  updated_at    DATETIME2(3)  NOT NULL CONSTRAINT DF_plugin_ua DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT UQ_plugin_code_ver UNIQUE (tenant_id, code, version),
  CONSTRAINT CK_plugin_status CHECK (status IN (N'installed', N'enabled', N'disabled', N'uninstalled')),
  CONSTRAINT CK_plugin_manifest CHECK (ISJSON(manifest_json) = 1)
);
GO

-- ==================== 5.10 T10 · expert / expert_skill（专家中心，R10-16 P1） ====================

IF OBJECT_ID(N'dbo.expert', N'U') IS NULL
CREATE TABLE dbo.expert (
  id                INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_expert PRIMARY KEY,
  tenant_id         INT NOT NULL CONSTRAINT DF_expert_tenant DEFAULT (1),
  code              NVARCHAR(50)  NOT NULL,
  name              NVARCHAR(100) NOT NULL,
  persona_json      NVARCHAR(MAX) NOT NULL,            -- SOUL 卡：角色/语气/边界
  system_prompt     NVARCHAR(MAX) NOT NULL,
  model_name        NVARCHAR(100) NULL,                -- NULL=按通道解析（D10-20 顺序）
  model_params_json NVARCHAR(MAX) NULL,
  kb_base_id        INT NULL CONSTRAINT FK_expert_kb REFERENCES dbo.kb_base(id),
  status            NVARCHAR(20)  NOT NULL CONSTRAINT DF_expert_status DEFAULT (N'active'),
  created_by        INT NULL,
  created_at        DATETIME2(3)  NOT NULL CONSTRAINT DF_expert_ca DEFAULT (SYSUTCDATETIME()),
  updated_at        DATETIME2(3)  NOT NULL CONSTRAINT DF_expert_ua DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT UQ_expert_code UNIQUE (tenant_id, code),
  CONSTRAINT CK_expert_status CHECK (status IN (N'active', N'disabled')),
  CONSTRAINT CK_expert_persona CHECK (ISJSON(persona_json) = 1),
  CONSTRAINT CK_expert_params CHECK (model_params_json IS NULL OR ISJSON(model_params_json) = 1)
);
GO
IF OBJECT_ID(N'dbo.expert_skill', N'U') IS NULL
CREATE TABLE dbo.expert_skill (
  expert_id INT NOT NULL CONSTRAINT FK_es_expert REFERENCES dbo.expert(id),
  skill_id  INT NOT NULL CONSTRAINT FK_es_skill REFERENCES dbo.skill(id),
  CONSTRAINT PK_expert_skill PRIMARY KEY (expert_id, skill_id)
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_es_skill' AND object_id = OBJECT_ID(N'dbo.expert_skill'))
  CREATE INDEX IX_es_skill ON dbo.expert_skill (skill_id);
GO

-- ==================== 5.11 T11 · user_data_scope（用户数据范围，R10-22 P1）+ datasource_view 范围列映射加列 ====================

IF OBJECT_ID(N'dbo.user_data_scope', N'U') IS NULL
CREATE TABLE dbo.user_data_scope (
  id            INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_user_data_scope PRIMARY KEY,
  tenant_id     INT NOT NULL CONSTRAINT DF_uds_tenant DEFAULT (1),
  user_id       INT NOT NULL CONSTRAINT FK_uds_user REFERENCES dbo.sys_user(id),
  datasource_id INT NOT NULL CONSTRAINT FK_uds_ds REFERENCES dbo.datasource(id),
  scope_type    NVARCHAR(20)  NOT NULL,                -- stock（仓库）/ dept（部门）
  scope_json    NVARCHAR(MAX) NOT NULL,                -- 仓库内码数组 或 部门 id 数组
  created_by    INT NULL,
  created_at    DATETIME2(3)  NOT NULL CONSTRAINT DF_uds_ca DEFAULT (SYSUTCDATETIME()),
  updated_at    DATETIME2(3)  NOT NULL CONSTRAINT DF_uds_ua DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT UQ_user_scope UNIQUE (tenant_id, user_id, datasource_id, scope_type),
  CONSTRAINT CK_uds_type CHECK (scope_type IN (N'stock', N'dept')),
  CONSTRAINT CK_uds_scope CHECK (ISJSON(scope_json) = 1)
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_uds_ds' AND object_id = OBJECT_ID(N'dbo.user_data_scope'))
  CREATE INDEX IX_uds_ds ON dbo.user_data_scope (datasource_id);
GO
-- 范围列映射登记（D10-15；NULL=未登记不参与行级过滤；增量加列零迁移）
IF COL_LENGTH(N'dbo.datasource_view', N'scope_column_json') IS NULL
  ALTER TABLE dbo.datasource_view ADD scope_column_json NVARCHAR(500) NULL;
GO
IF NOT EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = N'CK_dv_scope_col')
  ALTER TABLE dbo.datasource_view ADD CONSTRAINT CK_dv_scope_col
    CHECK (scope_column_json IS NULL OR ISJSON(scope_column_json) = 1);
GO

-- ==================== 5.12 T12 · model_channel（模型通道，R10-23 P1）+ 三处增量加列 ====================

IF OBJECT_ID(N'dbo.model_channel', N'U') IS NULL
CREATE TABLE dbo.model_channel (
  id            INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_model_channel PRIMARY KEY,
  tenant_id     INT NOT NULL CONSTRAINT DF_mc_tenant DEFAULT (1),
  code          NVARCHAR(50)  NOT NULL,                -- 如 deepseek-main / deepseek-backup
  name          NVARCHAR(100) NOT NULL,
  provider      NVARCHAR(50)  NOT NULL,                -- deepseek/openai-compatible/…
  base_url      NVARCHAR(300) NOT NULL,
  model_name    NVARCHAR(100) NOT NULL,
  key_encrypted NVARCHAR(MAX) NOT NULL,                -- DPAPI 信封，接口零回显
  is_default    BIT NOT NULL CONSTRAINT DF_mc_default DEFAULT (0),
  status        NVARCHAR(20)  NOT NULL CONSTRAINT DF_mc_status DEFAULT (N'active'),
  last_test_at  DATETIME2(3)  NULL,
  last_error    NVARCHAR(500) NULL,
  created_at    DATETIME2(3)  NOT NULL CONSTRAINT DF_mc_ca DEFAULT (SYSUTCDATETIME()),
  updated_at    DATETIME2(3)  NOT NULL CONSTRAINT DF_mc_ua DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT UQ_model_channel_code UNIQUE (tenant_id, code),
  CONSTRAINT CK_mc_status CHECK (status IN (N'active', N'disabled', N'error'))
);
GO
-- 增量加列（NULL 默认，不动存量；PRD §1.3 例外类② + D10-22 补充项）
IF COL_LENGTH(N'dbo.agent', N'channel_code') IS NULL
  ALTER TABLE dbo.agent ADD channel_code NVARCHAR(50) NULL;        -- NULL=平台默认通道
GO
IF COL_LENGTH(N'dbo.llm_call_log', N'channel_code') IS NULL
  ALTER TABLE dbo.llm_call_log ADD channel_code NVARCHAR(50) NULL; -- 用量按通道拆分维度
GO
IF COL_LENGTH(N'dbo.chat_session', N'expert_id') IS NULL
  ALTER TABLE dbo.chat_session ADD expert_id INT NULL;             -- 会话级专家（D10-22）
GO

COMMIT;
GO

PRINT N'[009] 迭代 10 增量 DDL 执行完成（幂等守卫，可重复执行；12 新表+1 关联表+sys_user FK+4 处增量加列）';
GO
