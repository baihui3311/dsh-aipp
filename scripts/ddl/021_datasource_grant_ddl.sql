-- ============================================================================
-- M10 Agent 迭代 13 DDL（021）：数据源用户授权表
-- 内容：① datasource_grant 用户-数据源授权（决定用户可使用哪些数据源）
-- 口径：与 020 api_endpoint_grant 同构——第一道闸=datasource:read 权限点（既有），
--       第二道闸=本表授权行，持 datasource:manage 的用户豁免第二道；
--       ORM 不建表，本文件为唯一表结构来源；全部幂等，可重复执行
-- 执行：sqlcmd -S localhost,1433 -U <账号> -P <密码> -d M10AIAgent -f 65001 -i 本文件
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[021] 数据源授权 DDL 开始执行（datasource_grant）…';
GO

-- ==================== ① datasource_grant：用户-数据源授权 ====================

IF OBJECT_ID(N'dbo.datasource_grant', N'U') IS NULL
BEGIN
  CREATE TABLE dbo.datasource_grant (
    id            INT IDENTITY(1,1) NOT NULL
                 CONSTRAINT PK_datasource_grant PRIMARY KEY,
    tenant_id     INT              NOT NULL CONSTRAINT DF_ds_grant_tenant DEFAULT (1),
    user_id       INT              NOT NULL REFERENCES dbo.sys_user (id) ON DELETE CASCADE,
    datasource_id INT              NOT NULL REFERENCES dbo.datasource (id) ON DELETE CASCADE,
    created_by    INT              NULL,
    created_at    DATETIME2(3)     NOT NULL CONSTRAINT DF_ds_grant_created DEFAULT (SYSUTCDATETIME()),
    CONSTRAINT UQ_ds_grant_user_ds UNIQUE (tenant_id, user_id, datasource_id)
  );
  PRINT N'[021] 已创建表 dbo.datasource_grant';
END
ELSE
  PRINT N'[021] 跳过：dbo.datasource_grant 已存在';
GO

-- ==================== 索引 ====================

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_ds_grant_datasource'
               AND object_id = OBJECT_ID(N'dbo.datasource_grant'))
  CREATE INDEX IX_ds_grant_datasource ON dbo.datasource_grant (datasource_id);
GO

PRINT N'[021] 数据源授权 DDL 执行完成（幂等，可重复执行）';
GO
