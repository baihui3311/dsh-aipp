-- ============================================================================
-- M10 Agent DDL（040）：数据源多类型鉴权约束扩展（CK_ds_auth 扩枚举）
-- 内容：CK_ds_auth 由 (sql, windows) 扩为 (sql, windows, none, bearer, basic)
--       —— api 类型数据源鉴权方式（none=免鉴权 / bearer=令牌 / basic=账号密码）
-- 口径：CK_ds_type 在 003 已含 mssql/mysql/postgresql/api 全枚举，无需改动；
--       存量行均为 sql/windows，语义零漂移；幂等，可重复执行
-- 执行：sqlcmd -S localhost,1433 -U <账号> -P <密码> -d M10AIAgent -f 65001 -i 本文件
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[040] 数据源多类型鉴权约束扩展开始执行…';
GO

-- CK_ds_auth 定义已含 bearer 则视为已升级（幂等判据）
IF EXISTS (
  SELECT 1 FROM sys.check_constraints
  WHERE name = N'CK_ds_auth' AND object_id = OBJECT_ID(N'dbo.datasource')
    AND definition NOT LIKE N'%bearer%'
)
BEGIN
  ALTER TABLE dbo.datasource DROP CONSTRAINT CK_ds_auth;
  ALTER TABLE dbo.datasource ADD CONSTRAINT CK_ds_auth
    CHECK (auth_type IN (N'sql', N'windows', N'none', N'bearer', N'basic'));
  PRINT N'[040] CK_ds_auth 已扩为 (sql, windows, none, bearer, basic)';
END
ELSE
  PRINT N'[040] 跳过：CK_ds_auth 已包含 api 鉴权枚举或约束不存在（幂等）';
GO

PRINT N'[040] 数据源多类型鉴权约束扩展执行完成（幂等，可重复执行）';
GO
