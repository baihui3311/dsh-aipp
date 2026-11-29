-- ============================================================================
-- M10 Agent 长会话压缩 DDL 回滚（015_compaction_ddl.sql 逆操作）
-- 内容：DROP chat_session.summary_seq
-- 注意：summary 列保留（001 建表既有列，非本脚本产物）；
--       summary_seq 删除即回退「未压缩」语义（模型列同步删除后应用回退旧版也不残留脏列）
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[015-RB] 长会话压缩扩列回滚开始…';
GO

IF EXISTS (
  SELECT 1 FROM sys.columns
  WHERE object_id = OBJECT_ID(N'dbo.chat_session') AND name = N'summary_seq'
)
BEGIN
  ALTER TABLE dbo.chat_session DROP CONSTRAINT IF EXISTS DF_chat_session_summary_seq;
  ALTER TABLE dbo.chat_session DROP COLUMN summary_seq;
  PRINT N'[015-RB] chat_session.summary_seq 已删除';
END
ELSE
  PRINT N'[015-RB] chat_session.summary_seq 不存在，跳过';
GO

PRINT N'[015-RB] 长会话压缩扩列回滚完成';
GO
