-- ============================================================================
-- M10 Agent 迭代 3 增量 DDL：datasource + datasource_view 新表 + t05tmp 清理
-- （对应《任务分解-迭代3》第 5 章全量，照抄执行不得自行改动）
-- 目标库：M10AIAgent @ SQL Server 2016 RTM（兼容级别需 >= 130；禁 2017+ 特性）
-- 执行方式：scripts/init_db.py 编排追加执行（pyodbc 按 GO 分批执行，幂等可重复）
--   ※ 请勿用 sqlcmd -i 执行：含 UTF-8 BOM 的 .sql 会静默失败（已知坑 1）
--   ※ 本文件必须保存为「无 BOM 的 UTF-8」
-- 规范：SET XACT_ABORT ON + 显式事务包裹；OBJECT_ID/sys.indexes 守卫可重复执行；
--       全部命名约束；不改动 001/002 任何语句与既有种子数据
-- ============================================================================
SET NOCOUNT ON;
PRINT N'[003] 迭代 3 增量 DDL 开始执行（datasource + datasource_view + t05tmp 清理）…';
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

-- ==================== 5.1 datasource（新表，V1.6 §7 口径对齐） ====================

-- 数据源登记（迭代 3 / R3-01~R3-04；凭据密文列对齐 V1.6 §7 conn_json_encrypted 口径）
IF OBJECT_ID(N'dbo.datasource', N'U') IS NULL
CREATE TABLE dbo.datasource (
  id            INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_datasource PRIMARY KEY,
  tenant_id     INT NOT NULL CONSTRAINT DF_ds_tenant DEFAULT (1),
  name          NVARCHAR(64)  NOT NULL,
  code          NVARCHAR(64)  NOT NULL,                 -- ^[a-z0-9-]{2,64}$，保存后不可改
  type          NVARCHAR(20)  NOT NULL CONSTRAINT DF_ds_type DEFAULT (N'mssql'),
  host          NVARCHAR(128) NOT NULL,                 -- 明文列：列表展示/校验用（非机密）
  port          INT           NOT NULL CONSTRAINT DF_ds_port DEFAULT (1433),
  database_name NVARCHAR(128) NOT NULL,                 -- 'database' 为 T-SQL 保留字，列名用 database_name
  auth_type     NVARCHAR(20)  NOT NULL CONSTRAINT DF_ds_auth DEFAULT (N'sql'),
  username      NVARCHAR(128) NULL,                     -- 明文列（账号非机密；windows 认证预留为 NULL）
  conn_json_encrypted NVARCHAR(MAX) NOT NULL,           -- base64(DPAPI(JSON{host,port,database,auth_type,username,password}))
  readonly      BIT           NOT NULL CONSTRAINT DF_ds_ro DEFAULT (1),     -- 固定 1 不可改（D1）
  status        NVARCHAR(20)  NOT NULL CONSTRAINT DF_ds_status DEFAULT (N'untested'),
  last_test_at     DATETIME2(3) NULL,                   -- 懒心跳缓存列（D3-11）
  last_test_reason NVARCHAR(20) NULL,                   -- ok/unreachable/auth_failed/db_denied
  remark        NVARCHAR(200) NULL,
  created_by    INT NULL,
  created_at    DATETIME2(3) NOT NULL CONSTRAINT DF_ds_ca DEFAULT (SYSUTCDATETIME()),
  updated_at    DATETIME2(3) NOT NULL CONSTRAINT DF_ds_ua DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT UQ_datasource_code UNIQUE (tenant_id, code),
  CONSTRAINT CK_ds_type   CHECK (type IN (N'mssql', N'mysql', N'postgresql', N'api', N'sqlite')),   -- 枚举预留：api=HTTP 拉数，sqlite=本地 warehouse 落库（2026-12-05）
  CONSTRAINT CK_ds_auth   CHECK (auth_type IN (N'sql', N'windows')),                     -- windows 枚举预留本期禁选（R3-14）
  CONSTRAINT CK_ds_status CHECK (status IN (N'untested', N'connected', N'error', N'disabled')),
  CONSTRAINT CK_ds_ro     CHECK (readonly = 1),                                          -- 只读红线机器核验（D1）
  CONSTRAINT FK_ds_creator FOREIGN KEY (created_by) REFERENCES dbo.sys_user (id)
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_ds_tenant' AND object_id = OBJECT_ID(N'dbo.datasource'))
  CREATE INDEX IX_ds_tenant ON dbo.datasource (tenant_id, status);
GO
-- 红线：password 仅存在于 conn_json_encrypted 密文内部（D3-2）；全库任何位置不得出现密码明文

-- ==================== 5.2 datasource_view（注册制语义视图，R3-05/R3-06） ====================

-- 语义视图注册表（注册制：DBA 库内建视图 → 平台注册元数据 → 预览/迭代 4 工具消费）
IF OBJECT_ID(N'dbo.datasource_view', N'U') IS NULL
CREATE TABLE dbo.datasource_view (
  id            BIGINT IDENTITY(1,1) NOT NULL CONSTRAINT PK_dsv PRIMARY KEY,
  tenant_id     INT NOT NULL CONSTRAINT DF_dsv_tenant DEFAULT (1),
  datasource_id INT NOT NULL,
  view_name     NVARCHAR(260) NOT NULL,                 -- 两段式 [schema.]view（注册时正则校验，D3-5①）
  display_name  NVARCHAR(128) NOT NULL,                 -- 中文名
  description   NVARCHAR(500) NULL,                     -- 用途说明
  columns_json  NVARCHAR(MAX) NULL,                     -- 注册时列元数据快照 [{name,data_type,is_nullable,ordinal}]
  status        NVARCHAR(20) NOT NULL CONSTRAINT DF_dsv_status DEFAULT (N'active'),
  registered_by INT NULL,
  registered_at   DATETIME2(3) NOT NULL CONSTRAINT DF_dsv_ra DEFAULT (SYSUTCDATETIME()),
  unregistered_at DATETIME2(3) NULL,
  CONSTRAINT FK_dsv_ds   FOREIGN KEY (datasource_id) REFERENCES dbo.datasource (id),
  CONSTRAINT FK_dsv_user FOREIGN KEY (registered_by) REFERENCES dbo.sys_user (id),
  CONSTRAINT CK_dsv_status  CHECK (status IN (N'active', N'unregistered')),
  CONSTRAINT CK_dsv_columns CHECK (columns_json IS NULL OR ISJSON(columns_json) = 1)
);
GO
-- 同库同视图名唯一（仅 active 生效；注销=软删，可重注册，D3-8）
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'UX_dsv_active' AND object_id = OBJECT_ID(N'dbo.datasource_view'))
  CREATE UNIQUE INDEX UX_dsv_active ON dbo.datasource_view (datasource_id, view_name)
  WHERE status = N'active';
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_dsv_ds' AND object_id = OBJECT_ID(N'dbo.datasource_view'))
  CREATE INDEX IX_dsv_ds ON dbo.datasource_view (datasource_id, status);
GO

-- ==================== 5.3 t05tmp 禁用用户物理清理（D3-9；迭代 2 验收 §6 交接项） ====================

-- t05tmp 物理删除（FK 从子到父；IF 守卫幂等；audit_log 中该用户行属 QA 噪音一并清除）
DECLARE @t05_id INT;
SELECT @t05_id = id FROM dbo.sys_user WHERE tenant_id = 1 AND username = N't05tmp';
IF @t05_id IS NOT NULL
BEGIN
  DELETE FROM dbo.llm_call_log WHERE user_id = @t05_id;
  DELETE FROM dbo.chat_message WHERE session_id IN
    (SELECT id FROM dbo.chat_session WHERE user_id = @t05_id);
  DELETE FROM dbo.chat_session WHERE user_id = @t05_id;
  DELETE FROM dbo.audit_log WHERE user_id = @t05_id;
  DELETE FROM dbo.sys_user_role WHERE user_id = @t05_id;
  DELETE FROM dbo.sys_user WHERE id = @t05_id;
  PRINT N't05tmp 及其关联行已清理';
END
ELSE
  PRINT N't05tmp 不存在，跳过清理';
GO

COMMIT;
GO

PRINT N'[003] 迭代 3 增量 DDL 执行完成';
GO
