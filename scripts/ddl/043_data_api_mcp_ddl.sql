-- ============================================================================
-- M10 Agent 数据 API + MCP 连接 DDL（043）
-- 内容：
--   ① data_api            数据 API 主表（视图/模板投影 → 对外只读 REST）
--   ② data_api_grant      接口级用户授权（双闸第二道，同 api_endpoint_grant 构型）
--   ③ api_data_log 扩列   source_kind（kdsvc|data_api|mcp）+ data_api_id 弱引用
--   ④ agent 扩列          api_write_enabled / mcp_write_enabled（对话生成单点闸）
--   ⑤ artifact.kind 扩枚  + data_api + mcp_conn（CK_art_kind 重建）
--   ⑥ mcp_connection      MCP 连接表（owner 身份锚点 + 1:1 绑 api_key）
-- 口径：全部幂等可重复执行；ORM 不建表，本文件为唯一表结构来源；
--       只读铁律结构性落库（data_api 无写路径；CK_da_source 禁自由 SQL）
-- 执行：sqlcmd -S <host,1433> -U <账号> -P <密码> -d M10AIAgent -f 65001 -i 本文件
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[043] 数据 API + MCP 连接 DDL 开始执行…';
GO

-- ==================== ① data_api：数据 API 主表 ====================

IF OBJECT_ID(N'dbo.data_api', N'U') IS NULL
BEGIN
  CREATE TABLE dbo.data_api (
    id              BIGINT IDENTITY(1,1) NOT NULL CONSTRAINT PK_data_api PRIMARY KEY,
    tenant_id       INT           NOT NULL CONSTRAINT DF_da_tenant DEFAULT (1),
    code            NVARCHAR(64)  NOT NULL,          -- ^[a-z0-9_-]{2,64}$，对外 URL 片段，保存后不可改
    name            NVARCHAR(128) NOT NULL,
    description     NVARCHAR(500) NULL,
    source_type     NVARCHAR(20)  NOT NULL,          -- view | template
    datasource_id   INT           NOT NULL,          -- 冗余落库（过滤/授权复核/越权防线）
    view_id         BIGINT        NULL,              -- source_type=view 时非空（datasource_view.id）
    template_id     BIGINT        NULL,              -- source_type=template 时非空（sql_template.id）
    params_json     NVARCHAR(MAX) NOT NULL,          -- 参数声明数组 [{"name","type","required","desc","from_column"}]（ISJSON）
    method          NVARCHAR(10)  NOT NULL CONSTRAINT DF_da_method DEFAULT (N'GET'),
    max_rows        INT           NOT NULL CONSTRAINT DF_da_rows DEFAULT (100),
    status          NVARCHAR(20)  NOT NULL CONSTRAINT DF_da_status DEFAULT (N'pending'),
                    -- pending（对话/手工新建）| active（审核通过）| disabled | rejected
    review_note     NVARCHAR(500) NULL,
    reviewed_by     INT           NULL,
    reviewed_at     DATETIME2(3)  NULL,
    created_source  NVARCHAR(20)  NOT NULL CONSTRAINT DF_da_src DEFAULT (N'manual'),  -- chat | manual
    expire_at       DATETIME2(3)  NULL,              -- NULL=长期
    invoke_count    BIGINT        NOT NULL CONSTRAINT DF_da_cnt DEFAULT (0),
    last_invoked_at DATETIME2(3)  NULL,
    created_by      INT           NULL,
    created_at      DATETIME2(3)  NOT NULL CONSTRAINT DF_da_ca DEFAULT (SYSUTCDATETIME()),
    updated_at      DATETIME2(3)  NOT NULL CONSTRAINT DF_da_ua DEFAULT (SYSUTCDATETIME()),
    CONSTRAINT UQ_data_api_code UNIQUE (tenant_id, code),
    CONSTRAINT FK_da_ds      FOREIGN KEY (datasource_id) REFERENCES dbo.datasource (id),
    CONSTRAINT FK_da_creator FOREIGN KEY (created_by)    REFERENCES dbo.sys_user (id),
    CONSTRAINT CK_da_source CHECK (
      (source_type = N'view'     AND view_id IS NOT NULL     AND template_id IS NULL)
      OR
      (source_type = N'template' AND template_id IS NOT NULL AND view_id IS NULL)),
    CONSTRAINT CK_da_status CHECK (status IN (N'pending', N'active', N'disabled', N'rejected')),
    CONSTRAINT CK_da_method CHECK (method IN (N'GET', N'POST')),
    CONSTRAINT CK_da_params CHECK (ISJSON(params_json) = 1)
  );
  PRINT N'[043] data_api 已创建';
END
ELSE
  PRINT N'[043] 跳过：data_api 已存在（幂等）';
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_da_status' AND object_id = OBJECT_ID(N'dbo.data_api'))
  CREATE INDEX IX_da_status ON dbo.data_api (tenant_id, status);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_da_ds' AND object_id = OBJECT_ID(N'dbo.data_api'))
  CREATE INDEX IX_da_ds ON dbo.data_api (datasource_id);
GO

-- ==================== ② data_api_grant：接口级用户授权 ====================

IF OBJECT_ID(N'dbo.data_api_grant', N'U') IS NULL
BEGIN
  CREATE TABLE dbo.data_api_grant (
    id          INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_data_api_grant PRIMARY KEY,
    tenant_id   INT          NOT NULL CONSTRAINT DF_dag_tenant DEFAULT (1),
    user_id     INT          NOT NULL,
    data_api_id BIGINT       NOT NULL,
    created_by  INT          NULL,
    created_at  DATETIME2(3) NOT NULL CONSTRAINT DF_dag_ca DEFAULT (SYSUTCDATETIME()),
    CONSTRAINT UQ_dag UNIQUE (tenant_id, user_id, data_api_id),
    CONSTRAINT FK_dag_user FOREIGN KEY (user_id)     REFERENCES dbo.sys_user (id) ON DELETE CASCADE,
    CONSTRAINT FK_dag_api  FOREIGN KEY (data_api_id) REFERENCES dbo.data_api (id) ON DELETE CASCADE
  );
  PRINT N'[043] data_api_grant 已创建';
END
ELSE
  PRINT N'[043] 跳过：data_api_grant 已存在（幂等）';
GO

-- ==================== ③ api_data_log 扩列（留痕复用，零新表） ====================

IF COL_LENGTH(N'dbo.api_data_log', N'source_kind') IS NULL
BEGIN
  ALTER TABLE dbo.api_data_log
    ADD source_kind NVARCHAR(10) NOT NULL CONSTRAINT DF_adl_sk DEFAULT (N'kdsvc');  -- kdsvc | data_api | mcp
  PRINT N'[043] api_data_log.source_kind 已添加';
END
ELSE
  PRINT N'[043] 跳过：api_data_log.source_kind 已存在';
GO

IF COL_LENGTH(N'dbo.api_data_log', N'data_api_id') IS NULL
BEGIN
  ALTER TABLE dbo.api_data_log ADD data_api_id BIGINT NULL;
  PRINT N'[043] api_data_log.data_api_id 已添加（弱引用）';
END
ELSE
  PRINT N'[043] 跳过：api_data_log.data_api_id 已存在';
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_adl_kind' AND object_id = OBJECT_ID(N'dbo.api_data_log'))
  CREATE INDEX IX_adl_kind ON dbo.api_data_log (tenant_id, source_kind, created_at);
GO

-- ==================== ④ agent 对话生成单点闸扩列 ====================

IF COL_LENGTH(N'dbo.agent', N'api_write_enabled') IS NULL
BEGIN
  ALTER TABLE dbo.agent ADD api_write_enabled BIT NOT NULL CONSTRAINT DF_agent_apiw DEFAULT (0);
  PRINT N'[043] agent.api_write_enabled 已添加（默认 0）';
END
ELSE
  PRINT N'[043] 跳过：agent.api_write_enabled 已存在';
GO

IF COL_LENGTH(N'dbo.agent', N'mcp_write_enabled') IS NULL
BEGIN
  ALTER TABLE dbo.agent ADD mcp_write_enabled BIT NOT NULL CONSTRAINT DF_agent_mcpw DEFAULT (0);
  PRINT N'[043] agent.mcp_write_enabled 已添加（默认 0）';
END
ELSE
  PRINT N'[043] 跳过：agent.mcp_write_enabled 已存在';
GO

-- ==================== ⑤ artifact.kind 枚举扩展（重建 CHECK，幂等判 sys.check_constraints） ====================

IF EXISTS (
  SELECT 1 FROM sys.check_constraints
  WHERE name = N'CK_art_kind'
    AND object_id = OBJECT_ID(N'dbo.artifact')
    AND definition NOT LIKE N'%mcp_conn%')
BEGIN
  ALTER TABLE dbo.artifact DROP CONSTRAINT CK_art_kind;
  ALTER TABLE dbo.artifact ADD CONSTRAINT CK_art_kind
    CHECK (kind IN (N'data_table', N'chart', N'report', N'file', N'data_api', N'mcp_conn'));
  PRINT N'[043] artifact.kind CHECK 已重建（+data_api +mcp_conn）';
END
ELSE
  PRINT N'[043] 跳过：artifact.kind CHECK 已含新枚举或约束缺失（幂等）';
GO

-- ==================== ⑥ mcp_connection：MCP 连接表 ====================

IF OBJECT_ID(N'dbo.mcp_connection', N'U') IS NULL
BEGIN
  CREATE TABLE dbo.mcp_connection (
    id                 BIGINT IDENTITY(1,1) NOT NULL CONSTRAINT PK_mcp_connection PRIMARY KEY,
    tenant_id          INT           NOT NULL CONSTRAINT DF_mcpconn_tenant DEFAULT (1),
    code               NVARCHAR(64)  NOT NULL,     -- ^[a-z0-9_-]{2,64}$，URL 片段 /mcp/srv/{code}，不可改
    name               NVARCHAR(128) NOT NULL,
    owner_user_id      INT           NOT NULL,     -- ★ 身份锚点：权限与 RLS 全按此人算
    apikey_id          INT           NULL,         -- 1:1 绑 api_key（删连接=吊销 Key）
    scope_json         NVARCHAR(MAX) NOT NULL,     -- {"datasource_ids":[],"view_ids":[],"template_codes":[],"allow_table_direct":false}（ISJSON）
    max_rows           INT           NOT NULL CONSTRAINT DF_mcpconn_rows DEFAULT (100),
    allow_table_direct BIT           NOT NULL CONSTRAINT DF_mcpconn_tdirect DEFAULT (0),
    status             NVARCHAR(20)  NOT NULL CONSTRAINT DF_mcpconn_status DEFAULT (N'active'),  -- active | disabled | expired
    expire_at          DATETIME2(3)  NULL,
    created_source     NVARCHAR(20)  NOT NULL CONSTRAINT DF_mcpconn_src DEFAULT (N'manual'),     -- chat | manual | self
    call_count         BIGINT        NOT NULL CONSTRAINT DF_mcpconn_cnt DEFAULT (0),
    last_used_at       DATETIME2(3)  NULL,
    note               NVARCHAR(500) NULL,
    created_by         INT           NULL,
    created_at         DATETIME2(3)  NOT NULL CONSTRAINT DF_mcpconn_ca DEFAULT (SYSUTCDATETIME()),
    updated_at         DATETIME2(3)  NOT NULL CONSTRAINT DF_mcpconn_ua DEFAULT (SYSUTCDATETIME()),
    CONSTRAINT UQ_mcp_conn_code UNIQUE (tenant_id, code),
    CONSTRAINT FK_mcpconn_owner   FOREIGN KEY (owner_user_id) REFERENCES dbo.sys_user (id) ON DELETE CASCADE,
    CONSTRAINT FK_mcpconn_key     FOREIGN KEY (apikey_id)     REFERENCES dbo.api_key (id) ON DELETE SET NULL,
    CONSTRAINT FK_mcpconn_creator FOREIGN KEY (created_by)    REFERENCES dbo.sys_user (id),
    CONSTRAINT CK_mcpconn_status CHECK (status IN (N'active', N'disabled', N'expired')),
    CONSTRAINT CK_mcpconn_scope CHECK (ISJSON(scope_json) = 1)
  );
  PRINT N'[043] mcp_connection 已创建';
END
ELSE
  PRINT N'[043] 跳过：mcp_connection 已存在（幂等）';
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_mcp_conn_owner' AND object_id = OBJECT_ID(N'dbo.mcp_connection'))
  CREATE INDEX IX_mcp_conn_owner ON dbo.mcp_connection (owner_user_id, status);
GO

PRINT N'[043] 数据 API + MCP 连接 DDL 执行完毕（幂等，可重复执行）';
GO
