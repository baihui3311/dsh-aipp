-- ============================================================================
-- M10 Agent 迭代 1 核心 DDL（14 张表，对应任务分解文档第 5 章全量）
-- 目标库：M10AIAgent @ SQL Server 2016 RTM（兼容级别需 >= 130，ISJSON 需要）
-- 执行方式：scripts/init_db.py（pyodbc 按 GO 分批执行）
--   ※ 请勿用 sqlcmd -i 执行：含 UTF-8 BOM 的 .sql 会静默失败（已知坑 1）
--   ※ 本文件必须保存为「无 BOM 的 UTF-8」
-- 规范：SET XACT_ABORT ON + 显式事务包裹；每表 IF OBJECT_ID 守卫可重复执行；
--       全部命名外键/约束；禁用 2016 RTM 不支持的语法（决策 D-1）
-- ============================================================================
SET NOCOUNT ON;
DECLARE @compat INT;
SELECT @compat = compatibility_level FROM sys.databases WHERE name = DB_NAME();
PRINT N'当前数据库兼容级别 = ' + CAST(@compat AS NVARCHAR(10)) + N'（要求 >= 130）';
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

-- ==================== A. RBAC（5 张，5.1 节） ====================

-- 用户
IF OBJECT_ID(N'dbo.sys_user', N'U') IS NULL
CREATE TABLE dbo.sys_user (
  id              INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_sys_user PRIMARY KEY,
  tenant_id       INT NOT NULL CONSTRAINT DF_sys_user_tenant DEFAULT (1),
  username        NVARCHAR(64)  NOT NULL,
  pwd_hash        NVARCHAR(128) NOT NULL,               -- bcrypt(60 字符)
  name            NVARCHAR(64)  NOT NULL,               -- 显示姓名
  dept_id         INT NULL,                             -- 预留：组织架构（迭代 4 建 sys_org 后关联）
  status          NVARCHAR(20)  NOT NULL CONSTRAINT DF_sys_user_status DEFAULT ('active'),
  must_change_pwd BIT NOT NULL CONSTRAINT DF_sys_user_mcp DEFAULT (1), -- 首次登录强制改密
  token_version   INT NOT NULL CONSTRAINT DF_sys_user_tv DEFAULT (0),  -- 改密/全端注销 +1，refresh 即失效
  last_login_at   DATETIME2(3) NULL,
  created_at      DATETIME2(3) NOT NULL CONSTRAINT DF_sys_user_ca DEFAULT (SYSUTCDATETIME()),
  updated_at      DATETIME2(3) NOT NULL CONSTRAINT DF_sys_user_ua DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT UQ_sys_user_tenant_username UNIQUE (tenant_id, username),
  CONSTRAINT CK_sys_user_status CHECK (status IN ('active','disabled','pending')) -- 047：pending=自注册待审核
);
GO

-- 角色
IF OBJECT_ID(N'dbo.sys_role', N'U') IS NULL
CREATE TABLE dbo.sys_role (
  id          INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_sys_role PRIMARY KEY,
  tenant_id   INT NOT NULL CONSTRAINT DF_sys_role_tenant DEFAULT (1),
  code        NVARCHAR(64)  NOT NULL,
  name        NVARCHAR(64)  NOT NULL,
  description NVARCHAR(200) NULL,
  builtin     BIT NOT NULL CONSTRAINT DF_sys_role_builtin DEFAULT (0),  -- 内置角色禁删
  created_at  DATETIME2(3) NOT NULL CONSTRAINT DF_sys_role_ca DEFAULT (SYSUTCDATETIME()),
  updated_at  DATETIME2(3) NOT NULL CONSTRAINT DF_sys_role_ua DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT UQ_sys_role_tenant_code UNIQUE (tenant_id, code)
);
GO

-- 用户-角色关联
IF OBJECT_ID(N'dbo.sys_user_role', N'U') IS NULL
CREATE TABLE dbo.sys_user_role (
  user_id    INT NOT NULL,
  role_id    INT NOT NULL,
  created_at DATETIME2(3) NOT NULL CONSTRAINT DF_sur_ca DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT PK_sys_user_role PRIMARY KEY (user_id, role_id),
  CONSTRAINT FK_sur_user FOREIGN KEY (user_id) REFERENCES dbo.sys_user (id),
  CONSTRAINT FK_sur_role FOREIGN KEY (role_id) REFERENCES dbo.sys_role (id)
);
GO

-- 权限点
IF OBJECT_ID(N'dbo.sys_permission', N'U') IS NULL
CREATE TABLE dbo.sys_permission (
  id          INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_sys_permission PRIMARY KEY,
  code        NVARCHAR(100) NOT NULL,                 -- 如 menu:dev / user:manage / agent:chat
  name        NVARCHAR(64)  NOT NULL,
  type        NVARCHAR(20)  NOT NULL,                 -- menu/agent/skill/datasource/write（V1.6 五类）
  parent_id   INT NULL,                               -- 权限树（菜单组→功能点）
  description NVARCHAR(200) NULL,
  created_at  DATETIME2(3) NOT NULL CONSTRAINT DF_sp_ca DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT UQ_sys_permission_code UNIQUE (code),
  CONSTRAINT CK_sys_permission_type CHECK (type IN ('menu','agent','skill','datasource','write')),
  CONSTRAINT FK_sp_parent FOREIGN KEY (parent_id) REFERENCES dbo.sys_permission (id)
);
GO

-- 角色-权限关联
IF OBJECT_ID(N'dbo.sys_role_permission', N'U') IS NULL
CREATE TABLE dbo.sys_role_permission (
  role_id       INT NOT NULL,
  permission_id INT NOT NULL,
  created_at    DATETIME2(3) NOT NULL CONSTRAINT DF_srp_ca DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT PK_sys_role_permission PRIMARY KEY (role_id, permission_id),
  CONSTRAINT FK_srp_role FOREIGN KEY (role_id) REFERENCES dbo.sys_role (id),
  CONSTRAINT FK_srp_perm FOREIGN KEY (permission_id) REFERENCES dbo.sys_permission (id)
);
GO

-- ==================== B. 智能体定义与版本（2 张，5.2 节） ====================

-- 智能体定义
IF OBJECT_ID(N'dbo.agent', N'U') IS NULL
CREATE TABLE dbo.agent (
  id              INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_agent PRIMARY KEY,
  tenant_id       INT NOT NULL CONSTRAINT DF_agent_tenant DEFAULT (1),
  code            NVARCHAR(64)  NOT NULL,
  name            NVARCHAR(100) NOT NULL,
  category_code   NVARCHAR(50)  NULL,                   -- 冗余主分类码；目录归属以 app_entry 为准
  model           NVARCHAR(100) NULL,                   -- NULL=走全局默认模型（.env LLM_DEFAULT_MODEL）
  system_prompt   NVARCHAR(MAX) NOT NULL,
  welcome_prompt  NVARCHAR(500) NULL,                   -- 选中后回填输入框的引导词
  guardrails_json NVARCHAR(MAX) NULL,                   -- {"max_steps":8,"timeout_sec":120,"readonly":false}
  datasource_id   INT NULL,                             -- ★预留：迭代 3 ERP 数据源（datasource 表迭代 3 建）
  status          NVARCHAR(20)  NOT NULL CONSTRAINT DF_agent_status DEFAULT ('draft'),
  version         INT NOT NULL CONSTRAINT DF_agent_ver DEFAULT (1),     -- 当前发布版本号
  created_by      INT NULL,
  created_at      DATETIME2(3) NOT NULL CONSTRAINT DF_agent_ca DEFAULT (SYSUTCDATETIME()),
  updated_at      DATETIME2(3) NOT NULL CONSTRAINT DF_agent_ua DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT UQ_agent_tenant_code UNIQUE (tenant_id, code),
  CONSTRAINT CK_agent_status CHECK (status IN ('draft','published','offline')),
  CONSTRAINT CK_agent_guardrails CHECK (guardrails_json IS NULL OR ISJSON(guardrails_json) = 1)
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_agent_status' AND object_id = OBJECT_ID(N'dbo.agent'))
  CREATE INDEX IX_agent_status ON dbo.agent (tenant_id, status);
GO

-- 智能体版本快照（上架/变更即快照，回滚=指向历史版本）
IF OBJECT_ID(N'dbo.agent_version', N'U') IS NULL
CREATE TABLE dbo.agent_version (
  id              INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_agent_version PRIMARY KEY,
  agent_id        INT NOT NULL,
  version         INT NOT NULL,
  definition_json NVARCHAR(MAX) NOT NULL,               -- 定义全量快照（同 4.2 配置模型）
  change_note     NVARCHAR(500) NULL,
  created_by      INT NULL,
  created_at      DATETIME2(3) NOT NULL CONSTRAINT DF_av_ca DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT UQ_agent_version UNIQUE (agent_id, version),
  CONSTRAINT FK_av_agent FOREIGN KEY (agent_id) REFERENCES dbo.agent (id),
  CONSTRAINT CK_av_definition CHECK (ISJSON(definition_json) = 1)
);
GO

-- ==================== C. 应用目录元数据（4 张，5.3 节） ====================

-- 业务分类（一级手风琴）
IF OBJECT_ID(N'dbo.app_category', N'U') IS NULL
CREATE TABLE dbo.app_category (
  id         INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_app_category PRIMARY KEY,
  tenant_id  INT NOT NULL CONSTRAINT DF_ac_tenant DEFAULT (1),
  code       NVARCHAR(50)  NOT NULL,
  name       NVARCHAR(50)  NOT NULL,
  icon_svg   NVARCHAR(MAX) NOT NULL,                    -- SVG 内部元素标记（<path/>…，前端包 viewBox）
  sort       INT NOT NULL CONSTRAINT DF_ac_sort DEFAULT (0),
  enabled    BIT NOT NULL CONSTRAINT DF_ac_enabled DEFAULT (1),
  created_at DATETIME2(3) NOT NULL CONSTRAINT DF_ac_ca DEFAULT (SYSUTCDATETIME()),
  updated_at DATETIME2(3) NOT NULL CONSTRAINT DF_ac_ua DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT UQ_app_category_tenant_code UNIQUE (tenant_id, code)
);
GO

-- 智能体上架条目（分类 × 智能体 × 授权）
IF OBJECT_ID(N'dbo.app_entry', N'U') IS NULL
CREATE TABLE dbo.app_entry (
  id              INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_app_entry PRIMARY KEY,
  tenant_id       INT NOT NULL CONSTRAINT DF_ae_tenant DEFAULT (1),
  category_id     INT NOT NULL,
  agent_code      NVARCHAR(64)  NOT NULL,               -- 关联 agent.code（弱关联，不建 FK：允许先配条目后建定义）
  sort            INT NOT NULL CONSTRAINT DF_ae_sort DEFAULT (0),
  visibility_json NVARCHAR(MAX) NOT NULL CONSTRAINT DF_ae_vis DEFAULT (N'{"mode":"all"}'),
  publish_status  NVARCHAR(20)  NOT NULL CONSTRAINT DF_ae_status DEFAULT ('draft'),
  datasource_id   INT NULL,                             -- ★预留：迭代 3 条目级数据源覆盖（主理人要求预留）
  published_at    DATETIME2(3) NULL,
  created_at      DATETIME2(3) NOT NULL CONSTRAINT DF_ae_ca DEFAULT (SYSUTCDATETIME()),
  updated_at      DATETIME2(3) NOT NULL CONSTRAINT DF_ae_ua DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT UQ_app_entry UNIQUE (tenant_id, category_id, agent_code),
  CONSTRAINT FK_ae_category FOREIGN KEY (category_id) REFERENCES dbo.app_category (id),
  CONSTRAINT CK_ae_status CHECK (publish_status IN ('draft','published','offline')),
  CONSTRAINT CK_ae_visibility CHECK (ISJSON(visibility_json) = 1)
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_app_entry_agent' AND object_id = OBJECT_ID(N'dbo.app_entry'))
  CREATE INDEX IX_app_entry_agent ON dbo.app_entry (tenant_id, agent_code);
GO
-- visibility_json 三种形态：
--   {"mode":"all"}                                  全员可见
--   {"mode":"roles","role_codes":["r_admin"]}       仅列出的角色可见
--   {"mode":"all_except","exclude_role_codes":[…]}  默认全员可见+例外排除

-- 菜单（panel: app=企业应用面板 / dev=开发面板 13 项 / sys=用户管理区 4 项）
IF OBJECT_ID(N'dbo.app_menu', N'U') IS NULL
CREATE TABLE dbo.app_menu (
  id              INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_app_menu PRIMARY KEY,
  tenant_id       INT NOT NULL CONSTRAINT DF_am_tenant DEFAULT (1),
  panel           NVARCHAR(10)  NOT NULL,
  code            NVARCHAR(50)  NOT NULL,
  name            NVARCHAR(50)  NOT NULL,
  icon_svg        NVARCHAR(MAX) NULL,
  route           NVARCHAR(200) NULL,                   -- 前端路由（迭代 1 全部指向 PlaceholderView）
  section         INT NOT NULL CONSTRAINT DF_am_section DEFAULT (1), -- 面板内分组（渲染分隔线）
  sort            INT NOT NULL CONSTRAINT DF_am_sort DEFAULT (0),
  badge_source    NVARCHAR(50)  NULL,                   -- 角标数据源：count:agents / count:skills；NULL=无角标
  permission_code NVARCHAR(100) NULL,                   -- NULL=全员可见；否则需持该权限点
  enabled         BIT NOT NULL CONSTRAINT DF_am_enabled DEFAULT (1),
  created_at      DATETIME2(3) NOT NULL CONSTRAINT DF_am_ca DEFAULT (SYSUTCDATETIME()),
  updated_at      DATETIME2(3) NOT NULL CONSTRAINT DF_am_ua DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT UQ_app_menu UNIQUE (tenant_id, panel, code),
  CONSTRAINT CK_app_menu_panel CHECK (panel IN ('app','dev','sys'))
);
GO

-- 首页快捷操作
IF OBJECT_ID(N'dbo.app_quick_action', N'U') IS NULL
CREATE TABLE dbo.app_quick_action (
  id          INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_app_qa PRIMARY KEY,
  tenant_id   INT NOT NULL CONSTRAINT DF_aq_tenant DEFAULT (1),
  code        NVARCHAR(50)  NOT NULL,
  name        NVARCHAR(50)  NOT NULL,
  icon_svg    NVARCHAR(MAX) NULL,
  action_json NVARCHAR(MAX) NOT NULL,                   -- {"type":"fill_input","text":"…"}（本期唯一形态，同原型）
  sort        INT NOT NULL CONSTRAINT DF_aq_sort DEFAULT (0),
  enabled     BIT NOT NULL CONSTRAINT DF_aq_enabled DEFAULT (1),
  created_at  DATETIME2(3) NOT NULL CONSTRAINT DF_aq_ca DEFAULT (SYSUTCDATETIME()),
  updated_at  DATETIME2(3) NOT NULL CONSTRAINT DF_aq_ua DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT UQ_app_qa UNIQUE (tenant_id, code),
  CONSTRAINT CK_aq_action CHECK (ISJSON(action_json) = 1)
);
GO

-- ==================== D. 会话与消息（2 张，5.4 节；本期建表无接口） ====================

-- 会话
IF OBJECT_ID(N'dbo.chat_session', N'U') IS NULL
CREATE TABLE dbo.chat_session (
  id         BIGINT IDENTITY(1,1) NOT NULL CONSTRAINT PK_chat_session PRIMARY KEY,
  tenant_id  INT NOT NULL CONSTRAINT DF_cs_tenant DEFAULT (1),
  user_id    INT NOT NULL,
  agent_code NVARCHAR(64)  NOT NULL,
  title      NVARCHAR(200) NOT NULL CONSTRAINT DF_cs_title DEFAULT (N'新对话'),
  summary    NVARCHAR(MAX) NULL,                        -- 滑动窗口溢出后的会话摘要（迭代 2+）
  is_pinned  BIT NOT NULL CONSTRAINT DF_cs_pinned DEFAULT (0),
  status     NVARCHAR(20)  NOT NULL CONSTRAINT DF_cs_status DEFAULT ('active'),
  created_at DATETIME2(3) NOT NULL CONSTRAINT DF_cs_ca DEFAULT (SYSUTCDATETIME()),
  updated_at DATETIME2(3) NOT NULL CONSTRAINT DF_cs_ua DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT FK_cs_user FOREIGN KEY (user_id) REFERENCES dbo.sys_user (id),
  CONSTRAINT CK_cs_status CHECK (status IN ('active','archived','deleted'))
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_cs_user_updated' AND object_id = OBJECT_ID(N'dbo.chat_session'))
  CREATE INDEX IX_cs_user_updated ON dbo.chat_session (tenant_id, user_id, status, updated_at DESC);
GO

-- 消息
IF OBJECT_ID(N'dbo.chat_message', N'U') IS NULL
CREATE TABLE dbo.chat_message (
  id           BIGINT IDENTITY(1,1) NOT NULL CONSTRAINT PK_chat_message PRIMARY KEY,
  session_id   BIGINT NOT NULL,
  seq          INT NOT NULL,                            -- 会话内序号（并发写由服务端取 max+1）
  role         NVARCHAR(20) NOT NULL,                   -- user/assistant/system/tool
  msg_type     NVARCHAR(20) NOT NULL CONSTRAINT DF_cm_type DEFAULT ('text'),
  content_json NVARCHAR(MAX) NOT NULL,                  -- 结构化消息，前端按 msg_type 渲染
  tokens_in    INT NULL,
  tokens_out   INT NULL,
  latency_ms   INT NULL,
  created_at   DATETIME2(3) NOT NULL CONSTRAINT DF_cm_ca DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT UQ_cm_session_seq UNIQUE (session_id, seq),
  CONSTRAINT FK_cm_session FOREIGN KEY (session_id) REFERENCES dbo.chat_session (id),
  CONSTRAINT CK_cm_role CHECK (role IN ('user','assistant','system','tool')),
  CONSTRAINT CK_cm_type CHECK (msg_type IN ('text','tool_call','tool_result','artifact','confirm')),
  CONSTRAINT CK_cm_content CHECK (ISJSON(content_json) = 1)
);
GO

-- ==================== E. 审计（1 张，5.5 节） ====================

IF OBJECT_ID(N'dbo.audit_log', N'U') IS NULL
CREATE TABLE dbo.audit_log (
  id          BIGINT IDENTITY(1,1) NOT NULL CONSTRAINT PK_audit_log PRIMARY KEY,
  tenant_id   INT NOT NULL CONSTRAINT DF_al_tenant DEFAULT (1),
  user_id     INT NULL,                                 -- 登录失败场景可为 NULL
  action      NVARCHAR(50) NOT NULL,                    -- auth.login / user.create / role.assign_perms …
  target      NVARCHAR(200) NULL,                       -- 操作对象（如 user:3 / role:r_admin）
  detail_json NVARCHAR(MAX) NULL,                       -- 变更摘要（禁止记录密码原文与完整 token）
  ip          NVARCHAR(45) NULL,
  created_at  DATETIME2(3) NOT NULL CONSTRAINT DF_al_ca DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT FK_al_user FOREIGN KEY (user_id) REFERENCES dbo.sys_user (id),
  CONSTRAINT CK_al_detail CHECK (detail_json IS NULL OR ISJSON(detail_json) = 1)
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_al_created' AND object_id = OBJECT_ID(N'dbo.audit_log'))
  CREATE INDEX IX_al_created ON dbo.audit_log (tenant_id, created_at DESC);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_al_user' AND object_id = OBJECT_ID(N'dbo.audit_log'))
  CREATE INDEX IX_al_user ON dbo.audit_log (user_id, created_at DESC);
GO

COMMIT;
GO

PRINT N'001_core_ddl.sql 执行完成（14 张表，幂等守卫，可重复执行）';
GO
