-- ============================================================================
-- M10 Agent DDL（030）：用户同步方案（sync_scheme）
-- 内容：① sync_scheme  多系统用户同步方案（列表页「新建方案」载体；
--                        source_type=k3cloud 内置星空链路 / datasource=MSSQL 数据源取数）
--       ② 内置方案种子：code='k3cloud'（迭代 15 / 029 已同步的 18 行 source 与其对齐）
-- 口径：datasource_id 不挂 FK（删除溯源靠 ds_name 快照列，同 api_data_log 惯例）；
--       column_map JSON：{username,name,status,ext_id,active_value,disabled_value}——
--       username 必填，其余可空；status 映射=命中 disabled_value → 停用，否则启用；
--       ORM 不建表，本文件为唯一表结构来源；全部幂等，可重复执行
-- 执行：sqlcmd -S localhost,1433 -U <账号> -P <密码> -d M10AIAgent -f 65001 -i 本文件
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[030] 用户同步方案 DDL 开始执行（sync_scheme）…';
GO

-- ==================== ① sync_scheme：多系统用户同步方案 ====================

IF OBJECT_ID(N'dbo.sync_scheme', N'U') IS NULL
BEGIN
  CREATE TABLE dbo.sync_scheme (
    id             INT IDENTITY(1,1) NOT NULL
                   CONSTRAINT PK_sync_scheme PRIMARY KEY,
    tenant_id      INT              NOT NULL CONSTRAINT DF_sync_scheme_tenant DEFAULT (1),
    code           NVARCHAR(64)     NOT NULL,               -- ^[a-z0-9-]{2,64}$；sys_user.source 对齐
    name           NVARCHAR(100)    NOT NULL,
    description    NVARCHAR(500)    NULL,
    source_type    NVARCHAR(20)     NOT NULL,               -- k3cloud / datasource
    datasource_id  INT              NULL,                   -- source_type=datasource 必填；不挂 FK
    ds_name        NVARCHAR(100)    NULL,                   -- 快照（数据源删除后方案名仍可读）
    object_name    NVARCHAR(200)    NULL,                   -- 表/视图名（标识符白名单在服务层校验）
    column_map     NVARCHAR(MAX)    NULL,                   -- JSON 列映射（见文件头口径）
    enabled        BIT              NOT NULL CONSTRAINT DF_sync_scheme_enabled DEFAULT (1),
    built_in       BIT              NOT NULL CONSTRAINT DF_sync_scheme_builtin DEFAULT (0),
                                                            -- 内置方案不可删（k3cloud 兼容 029 链路）
    created_by     INT              NULL REFERENCES dbo.sys_user (id),
    created_at     DATETIME2(3)     NOT NULL CONSTRAINT DF_sync_scheme_created DEFAULT (SYSUTCDATETIME()),
    updated_at     DATETIME2(3)     NULL
  );
  PRINT N'[030] 已创建表 dbo.sync_scheme';
END
ELSE
  PRINT N'[030] 跳过：dbo.sync_scheme 已存在';
GO

-- code 唯一（tenant 内，幂等）
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'UX_sync_scheme_code'
               AND object_id = OBJECT_ID(N'dbo.sync_scheme'))
  CREATE UNIQUE INDEX UX_sync_scheme_code ON dbo.sync_scheme (tenant_id, code);
GO

-- ==================== ② 内置方案种子：金蝶云星空（k3cloud） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.sync_scheme WHERE tenant_id = 1 AND code = N'k3cloud')
BEGIN
  INSERT INTO dbo.sync_scheme (tenant_id, code, name, description, source_type, built_in, enabled)
  VALUES (1, N'k3cloud', N'金蝶云星空用户',
          N'内置方案：星空 SEC_User → 平台用户（经 API 管理星空接入程序，029 同链路）',
          N'k3cloud', 1, 1);
  PRINT N'[030] 已插入内置方案 k3cloud（金蝶云星空用户）';
END
ELSE
  PRINT N'[030] 跳过：内置方案 k3cloud 已存在（幂等）';
GO

PRINT N'[030] 用户同步方案 DDL 执行完成（幂等，可重复执行）';
GO
