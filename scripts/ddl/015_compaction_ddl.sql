-- ============================================================================
-- M10 Agent 长会话压缩 DDL（chat_session 扩列）
-- 内容：chat_session.summary_seq BIGINT NULL
--         ——滚动摘要压缩边界（ADK 对照收口 #125）：summary 覆盖至
--         seq <= summary_seq 的历史消息；NULL=从未压缩（全量历史进上下文）。
--         摘要正文存既有 summary 列（NVARCHAR(MAX)，本期起激活——此前零消费）。
-- 执行：scripts/init_db.py 编排（pyodbc 按 GO 分批）；幂等（列已存在则跳过）
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[015-DDL] 长会话压缩扩列开始执行（chat_session.summary_seq）…';
GO

IF NOT EXISTS (
  SELECT 1 FROM sys.columns
  WHERE object_id = OBJECT_ID(N'dbo.chat_session') AND name = N'summary_seq'
)
BEGIN
  ALTER TABLE dbo.chat_session
    ADD summary_seq BIGINT NULL;
  PRINT N'[015-DDL] chat_session.summary_seq 已添加';
END
ELSE
  PRINT N'[015-DDL] chat_session.summary_seq 已存在，跳过';
GO

PRINT N'[015-DDL] 长会话压缩扩列执行完成（幂等，可重复执行）';
GO
