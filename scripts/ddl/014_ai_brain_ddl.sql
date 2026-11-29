-- ============================================================================
-- M10 Agent DDL（增补）：企业应用侧栏「AI大脑」分组
-- 内容：① app_category 新增 group_code NVARCHAR(50) NULL——目录分组字段
--         （NULL=业务分类默认组，N'ai-brain'=AI大脑组，前端组序按 group 优先）
--       ② AI大脑三分类种子：yunying 运营类 / pmc PMC类 / chengben 成本类
--         （sort 8/9/10 延续全表 sort 递增，不回改 001~013 任何语句与种子）
-- 目标库：M10AIAgent @ SQL Server 2016 RTM（兼容级别 130；禁 2017+ 特性）
-- 执行方式：scripts/init_db.py 编排追加执行（pyodbc 按 GO 分批执行，幂等可重复）
--   ※ 本文件必须保存为「无 BOM 的 UTF-8」
-- 规范：SET XACT_ABORT ON + 显式事务包裹；COL_LENGTH/IF EXISTS 守卫可重复执行；
--       命名约束；additive 契约演进（group 下发为可选字段，老前端忽略不受影响）
-- ============================================================================
SET NOCOUNT ON;
PRINT N'[014-DDL] AI大脑分组 group_code 列 + 三分类种子开始执行…';
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

IF COL_LENGTH(N'dbo.app_category', N'group_code') IS NULL
  ALTER TABLE dbo.app_category ADD group_code NVARCHAR(50) NULL;
GO
IF NOT EXISTS (
  SELECT 1 FROM sys.check_constraints
  WHERE name = N'CK_app_category_group'
    AND parent_object_id = OBJECT_ID(N'dbo.app_category')
)
  ALTER TABLE dbo.app_category ADD CONSTRAINT CK_app_category_group
    CHECK (group_code IS NULL OR group_code IN (N'ai-brain'));
GO

COMMIT;
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

IF NOT EXISTS (SELECT 1 FROM dbo.app_category WHERE tenant_id = 1 AND code = N'yunying')
INSERT INTO dbo.app_category (code, name, icon_svg, sort, enabled, group_code)
VALUES (N'yunying', N'运营类', N'<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>', 8, 1, N'ai-brain');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_category WHERE tenant_id = 1 AND code = N'pmc')
INSERT INTO dbo.app_category (code, name, icon_svg, sort, enabled, group_code)
VALUES (N'pmc', N'PMC类', N'<path d="M8 2v4M16 2v4M3 10h18"/><rect x="3" y="4" width="18" height="16" rx="2"/>', 9, 1, N'ai-brain');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_category WHERE tenant_id = 1 AND code = N'chengben')
INSERT INTO dbo.app_category (code, name, icon_svg, sort, enabled, group_code)
VALUES (N'chengben', N'成本类', N'<path d="M21 12V7H5a2 2 0 0 1 0-4h14v4"/><path d="M3 5v14a2 2 0 0 0 2 2h16v-5"/><path d="M18 12a2 2 0 0 0 0 4h4v-4Z"/>', 10, 1, N'ai-brain');
GO

COMMIT;
GO

PRINT N'[014-DDL] AI大脑分组 group_code 列 + 三分类种子执行完成（幂等，可重复执行）';
GO
