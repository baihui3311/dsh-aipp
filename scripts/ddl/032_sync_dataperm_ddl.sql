-- ============================================================================
-- M10 Agent DDL（032）：数据权限同步方案（sync_dataperm_scheme）
-- 内容：① sync_dataperm_scheme  多系统数据权限同步方案（与用户同步方案同编码对齐；
--                        source_type=k3cloud 内置账套链路 / datasource=指定数据源派生）
--       ② 内置方案种子：code='k3cloud'（旧版扁平链路 GET /sync/dataperm 的方案化对齐）
-- 口径：datasource_id 不挂 FK（删除溯源靠 ds_name 快照列，同 sync_scheme 惯例）；
--       datasource 型派生前须通过该系统安全表探测（T_SEC_USER/T_SEC_USERROLEMAP/
--       T_META_OBJECTTYPE 齐备），缺表=「该系统权限表尚未分析接入」口径；
--       生成数据源 code：内置=k3perm-<星空内码>，datasource=k3perm-<方案编码>-<内码>；
--       ORM 不建表，本文件为唯一表结构来源；全部幂等，可重复执行
-- 执行：sqlcmd -S localhost,1433 -U <账号> -P <密码> -d M10AIAgent -f 65001 -i 本文件
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[032] 数据权限同步方案 DDL 开始执行（sync_dataperm_scheme）…';
GO

-- ==================== ① sync_dataperm_scheme：多系统数据权限同步方案 ====================

IF OBJECT_ID(N'dbo.sync_dataperm_scheme', N'U') IS NULL
BEGIN
  CREATE TABLE dbo.sync_dataperm_scheme (
    id             INT IDENTITY(1,1) NOT NULL
                   CONSTRAINT PK_sync_dataperm_scheme PRIMARY KEY,
    tenant_id      INT              NOT NULL CONSTRAINT DF_sdps_tenant DEFAULT (1),
    code           NVARCHAR(64)     NOT NULL,               -- 与用户同步方案 code 对齐
    name           NVARCHAR(100)    NOT NULL,
    description    NVARCHAR(500)    NULL,
    source_type    NVARCHAR(20)     NOT NULL,               -- k3cloud / datasource
    datasource_id  INT              NULL,                   -- source_type=datasource 必填；不挂 FK
    ds_name        NVARCHAR(100)    NULL,                   -- 快照（数据源删除后方案名仍可读）
    enabled        BIT              NOT NULL CONSTRAINT DF_sdps_enabled DEFAULT (1),
    built_in       BIT              NOT NULL CONSTRAINT DF_sdps_builtin DEFAULT (0),
                                                            -- 内置方案不可删（k3cloud 兼容旧链路）
    created_by     INT              NULL REFERENCES dbo.sys_user (id),
    created_at     DATETIME2(3)     NOT NULL CONSTRAINT DF_sdps_created DEFAULT (SYSUTCDATETIME()),
    updated_at     DATETIME2(3)     NULL
  );
  PRINT N'[032] 已创建表 dbo.sync_dataperm_scheme';
END
ELSE
  PRINT N'[032] 跳过：dbo.sync_dataperm_scheme 已存在';
GO

-- code 唯一（tenant 内，幂等）
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'UX_sync_dataperm_scheme_code'
               AND object_id = OBJECT_ID(N'dbo.sync_dataperm_scheme'))
  CREATE UNIQUE INDEX UX_sync_dataperm_scheme_code ON dbo.sync_dataperm_scheme (tenant_id, code);
GO

-- ==================== ② 内置方案种子：金蝶云星空（k3cloud） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.sync_dataperm_scheme WHERE tenant_id = 1 AND code = N'k3cloud')
BEGIN
  INSERT INTO dbo.sync_dataperm_scheme (tenant_id, code, name, description, source_type, built_in, enabled)
  VALUES (1, N'k3cloud', N'金蝶云星空数据权限',
          N'内置方案：星空账套授权派生（角色/功能/字段/数据规则 → 每用户可查表与字段）',
          N'k3cloud', 1, 1);
  PRINT N'[032] 已插入内置方案 k3cloud（金蝶云星空数据权限）';
END
ELSE
  PRINT N'[032] 跳过：内置方案 k3cloud 已存在（幂等）';
GO

PRINT N'[032] 数据权限同步方案 DDL 执行完成（幂等，可重复执行）';
GO
