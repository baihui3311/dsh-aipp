-- ============================================================================
-- M10 Agent MCP 服务器定向下发 DDL（046）：mcp_server.visibility_json
-- 语义：NULL=全量下发（现行为零漂移）；{"user_ids":[...]}=仅名单内用户的
--       对话装配下发该服务器的 readonly 工具（管理面可编辑）。
-- 执行：sqlcmd -S <host,1433> -U <账号> -P <密码> -d M10AIAgent -f 65001 -i 本文件
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[046] MCP 服务器定向下发 DDL 开始执行…';
GO

IF COL_LENGTH(N'dbo.mcp_server', N'visibility_json') IS NULL
BEGIN
  ALTER TABLE dbo.mcp_server ADD visibility_json NVARCHAR(MAX) NULL;
  PRINT N'[046] mcp_server.visibility_json 已添加（NVARCHAR(MAX) NULL）';
END
ELSE
  PRINT N'[046] 跳过：mcp_server.visibility_json 已存在（幂等）';
GO

PRINT N'[046] MCP 服务器定向下发 DDL 执行完毕（幂等，可重复执行）';
GO
