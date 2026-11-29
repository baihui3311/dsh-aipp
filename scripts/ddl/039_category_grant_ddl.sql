-- ============================================================================
-- M10 Agent 分类管理 DDL（039）：企业应用分类维护 + 按用户可见授权
-- 内容：① app_user_category  用户→业务分类可见授权（allow-list 语义：
--         某用户存在授权行 = 该用户企业应用态仅见所列分类；无任何行 = 见全部分类）
-- 口径：授权存 category_code（弱关联，不建 FK——分类改名保 id 不动 code，
--       删除分类时服务层级联清理授权行）；admin（持 catalog:manage）运行期豁免过滤；
--       ORM 不建表，本文件为唯一表结构来源；全部幂等，可重复执行
-- 执行：sqlcmd -S localhost,1433 -U <账号> -P <密码> -d M10AIAgent -f 65001 -i 本文件
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[039] 分类管理 DDL 开始执行（app_user_category）…';
GO

-- ==================== ① app_user_category：用户分类可见授权 ====================

IF OBJECT_ID(N'dbo.app_user_category', N'U') IS NULL
BEGIN
  CREATE TABLE dbo.app_user_category (
    id            INT IDENTITY(1,1) NOT NULL
                  CONSTRAINT PK_app_user_category PRIMARY KEY,
    tenant_id     INT               NOT NULL CONSTRAINT DF_auc_tenant DEFAULT (1),
    user_id       INT               NOT NULL REFERENCES dbo.sys_user (id),
    category_code NVARCHAR(50)      NOT NULL,
    created_at    DATETIME2(3)      NOT NULL CONSTRAINT DF_auc_created DEFAULT (SYSUTCDATETIME())
  );
END
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_auc_user' AND object_id = OBJECT_ID(N'dbo.app_user_category'))
CREATE INDEX IX_auc_user ON dbo.app_user_category (tenant_id, user_id);
GO

-- 同用户同分类唯一（PUT 全量覆盖语义 + 防并发重复）
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'UQ_auc_user_cat' AND object_id = OBJECT_ID(N'dbo.app_user_category'))
CREATE UNIQUE INDEX UQ_auc_user_cat ON dbo.app_user_category (tenant_id, user_id, category_code);
GO

PRINT N'[039] 分类管理 DDL 执行完毕。';
GO
