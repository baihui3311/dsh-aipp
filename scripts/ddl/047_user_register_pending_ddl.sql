-- ============================================================================
-- M10 Agent 用户自注册审核 DDL（047）：sys_user.status 枚举扩 'pending'
-- 语义：'pending'=自注册待管理员审核（登录 40305 拦截；admin 审核通过→active，
--       拒绝→删行）。存量行零漂移（active/disabled 不受影响）。
-- 执行：sqlcmd -S <host,1433> -U <账号> -P <密码> -d M10AIAgent -f 65001 -i 本文件
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[047] 用户自注册审核 DDL 开始执行…';
GO

IF EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = N'CK_sys_user_status')
  AND NOT EXISTS (
    SELECT 1 FROM sys.check_constraints
    WHERE name = N'CK_sys_user_status'
      AND definition LIKE N'%pending%'
  )
BEGIN
  ALTER TABLE dbo.sys_user DROP CONSTRAINT CK_sys_user_status;
  ALTER TABLE dbo.sys_user ADD CONSTRAINT CK_sys_user_status
    CHECK (status IN ('active','disabled','pending'));
  PRINT N'[047] CK_sys_user_status 已重建（active/disabled/pending）';
END
ELSE
  PRINT N'[047] 跳过：CK_sys_user_status 已含 pending 或不存在（幂等）';
GO

PRINT N'[047] 用户自注册审核 DDL 执行完毕。';
GO
