-- ============================================================================
-- M10 Agent DDL（增补）：专家套件——skill.source 取值域放宽 + 菜单/权限点更名
-- 内容：① CK_skill_source 增补 N'suite'——专家套件安装产生的联动技能
--         （套件完整性背书=安装即 approved+enabled，与散包 upload 三道闸区分）
--       ② dev-experts 菜单更名「专家中心」→「专家套件」+ expert:manage 权限名同步
--         （迭代 10 历史种子 009 不回改，新装库经本脚本对齐现行命名）
-- 目标库：M10AIAgent @ SQL Server 2016 RTM（兼容级别 130；禁 2017+ 特性）
-- 执行方式：scripts/init_db.py 编排追加执行（pyodbc 按 GO 分批执行，幂等可重复）
--   ※ 本文件必须保存为「无 BOM 的 UTF-8」
-- 规范：SET XACT_ABORT ON + 显式事务包裹；OBJECT_ID 守卫可重复执行；
--       命名约束；不改动 001~012 任何语句与既有种子数据
-- ============================================================================
SET NOCOUNT ON;
PRINT N'[013-DDL] 专家套件 skill.source 取值域放宽开始执行…';
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

IF EXISTS (
  SELECT 1 FROM sys.check_constraints
  WHERE name = N'CK_skill_source'
    AND parent_object_id = OBJECT_ID(N'dbo.skill')
    AND definition NOT LIKE N'%suite%'
)
  ALTER TABLE dbo.skill DROP CONSTRAINT CK_skill_source;
GO
IF NOT EXISTS (
  SELECT 1 FROM sys.check_constraints
  WHERE name = N'CK_skill_source'
    AND parent_object_id = OBJECT_ID(N'dbo.skill')
)
  ALTER TABLE dbo.skill ADD CONSTRAINT CK_skill_source
    CHECK (source IN (N'upload', N'dialog', N'market', N'suite'));
GO

COMMIT;
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO
UPDATE dbo.app_menu SET name = N'专家套件', updated_at = SYSUTCDATETIME()
WHERE code = N'dev-experts' AND name <> N'专家套件';
GO
UPDATE dbo.sys_permission SET name = N'专家套件-管理'
WHERE code = N'expert:manage' AND name <> N'专家套件-管理';
GO

COMMIT;
GO

PRINT N'[013-DDL] 专家套件 skill.source 取值域放宽执行完成（幂等，可重复执行）';
GO
