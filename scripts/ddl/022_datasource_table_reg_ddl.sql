-- ============================================================================
-- M10 Agent 迭代 13 DDL（022）：数据源局部数据表注册表
-- 内容：① datasource_table_reg 数据表「局部」注册（数据表页签 全部/局部 的局部清单）
-- 口径：与 021 datasource_grant 同构——管理面（_DsPerm=datasource:manage）录入，
--       每数据源维护一张已选表清单（PUT 全量替换语义）；ORM 不建表，
--       本文件为唯一表结构来源；全部幂等，可重复执行
-- 执行：sqlcmd -S localhost,1433 -U <账号> -P <密码> -d M10AIAgent -f 65001 -i 本文件
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[022] 数据源局部表注册 DDL 开始执行（datasource_table_reg）…';
GO

-- ==================== ① datasource_table_reg：数据源-表注册 ====================

IF OBJECT_ID(N'dbo.datasource_table_reg', N'U') IS NULL
BEGIN
  CREATE TABLE dbo.datasource_table_reg (
    id            INT IDENTITY(1,1) NOT NULL
                 CONSTRAINT PK_datasource_table_reg PRIMARY KEY,
    tenant_id     INT              NOT NULL CONSTRAINT DF_ds_treg_tenant DEFAULT (1),
    datasource_id INT              NOT NULL REFERENCES dbo.datasource (id) ON DELETE CASCADE,
    table_name    NVARCHAR(300)    NOT NULL,
    created_by    INT              NULL,
    created_at    DATETIME2(3)     NOT NULL CONSTRAINT DF_ds_treg_created DEFAULT (SYSUTCDATETIME()),
    CONSTRAINT UQ_ds_treg_ds_table UNIQUE (tenant_id, datasource_id, table_name)
  );
  PRINT N'[022] 已创建表 dbo.datasource_table_reg';
END
ELSE
  PRINT N'[022] 跳过：dbo.datasource_table_reg 已存在';
GO

PRINT N'[022] 数据源局部表注册 DDL 执行完毕。';
GO
