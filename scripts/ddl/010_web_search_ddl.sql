-- ============================================================================
-- M10 Agent 联网搜索 DDL（sys_user 扩列）
-- 内容：sys_user.web_search_enabled BIT NOT NULL DEFAULT 0
--         ——每用户外网联网搜索开关（对话链路 web_search 工具注入的用户级闸之一；
--         与角色权限点 chat:web-search、sys_config websearch.provider 三闸串联）
-- 执行：scripts/init_db.py 编排（pyodbc 按 GO 分批）；幂等（列已存在则跳过）
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[010-DDL] 联网搜索扩列开始执行（sys_user.web_search_enabled）…';
GO

IF NOT EXISTS (
  SELECT 1 FROM sys.columns
  WHERE object_id = OBJECT_ID(N'dbo.sys_user') AND name = N'web_search_enabled'
)
BEGIN
  ALTER TABLE dbo.sys_user
    ADD web_search_enabled BIT NOT NULL CONSTRAINT DF_sys_user_wse DEFAULT (0);
  PRINT N'[010-DDL] sys_user.web_search_enabled 已添加';
END
ELSE
  PRINT N'[010-DDL] sys_user.web_search_enabled 已存在，跳过';
GO

PRINT N'[010-DDL] 联网搜索扩列执行完成（幂等，可重复执行）';
GO
