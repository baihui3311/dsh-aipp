-- ============================================================================
-- M10 Agent 对话框显示开关 DDL（037）
-- 内容：① app_entry.chat_input_enabled   应用条目维度对话框显示闸（企业应用态
--         输入卡是否渲染；通用类-通用智能体条目不受此闸约束，恒显示）
--       ② sys_user.chat_input_enabled     用户维度对话框显示闸（用户管理逐人切换，
--         与条目闸双闸相交：两闸均开才显示对话框）
-- 口径：默认 1（存量行 DEFAULT 回填 → 全量显示，渲染零漂移）；显示层纯前端闸，
--       不涉服务端会话契约；ORM 不建表，本文件为唯一表结构来源；幂等，可重复执行
-- 执行：sqlcmd -S localhost,1433 -U <账号> -P <密码> -d M10AIAgent -f 65001 -i 本文件
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[037] 对话框显示开关 DDL 开始执行（app_entry / sys_user chat_input_enabled）…';
GO

-- ==================== ① app_entry.chat_input_enabled ====================
IF COL_LENGTH(N'dbo.app_entry', N'chat_input_enabled') IS NULL
BEGIN
  ALTER TABLE dbo.app_entry
    ADD chat_input_enabled BIT NOT NULL CONSTRAINT DF_app_entry_chat_input_enabled DEFAULT (1);
  PRINT N'app_entry.chat_input_enabled 已添加（默认 1）';
END
ELSE
  PRINT N'app_entry.chat_input_enabled 已存在，跳过';
GO

-- ==================== ② sys_user.chat_input_enabled ====================
IF COL_LENGTH(N'dbo.sys_user', N'chat_input_enabled') IS NULL
BEGIN
  ALTER TABLE dbo.sys_user
    ADD chat_input_enabled BIT NOT NULL CONSTRAINT DF_sys_user_chat_input_enabled DEFAULT (1);
  PRINT N'sys_user.chat_input_enabled 已添加（默认 1）';
END
ELSE
  PRINT N'sys_user.chat_input_enabled 已存在，跳过';
GO

PRINT N'[037] 对话框显示开关 DDL 执行完毕';
GO
