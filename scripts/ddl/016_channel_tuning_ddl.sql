-- ============================================================================
-- M10 Agent 模型通道调优参数 DDL（R-codex-fix B-2，codex 对照改进建议 #131）
-- 内容：model_channel 扩两列（全 NULLABLE，NULL=现行平台口径零漂移）
--         stream_idle_timeout_ms INT NULL
--           ——流式读空闲超时（毫秒）；NULL=网关回退 settings.llm_read_timeout_seconds；
--             传网关 read_timeout（秒）覆盖默认口径。
--         request_max_retries INT NULL
--           ——同模型重试档位 0..4；NULL=1（现行轮内回退链 [主,主,回退]）；
--             N → [主]*(N+1)+[回退]（全流式已下发 delta 不可重发，
--             emitted_any 即终止链，Codex request/stream 双重试塌缩为单列）。
-- 执行：scripts/init_db.py 编排（pyodbc 按 GO 分批）；幂等（列已存在则跳过）
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[016-DDL] 模型通道调优参数扩列开始执行（stream_idle_timeout_ms / request_max_retries）…';
GO

IF NOT EXISTS (
  SELECT 1 FROM sys.columns
  WHERE object_id = OBJECT_ID(N'dbo.model_channel') AND name = N'stream_idle_timeout_ms'
)
BEGIN
  ALTER TABLE dbo.model_channel
    ADD stream_idle_timeout_ms INT NULL;
  PRINT N'[016-DDL] model_channel.stream_idle_timeout_ms 已添加';
END
ELSE
  PRINT N'[016-DDL] model_channel.stream_idle_timeout_ms 已存在，跳过';
GO

IF NOT EXISTS (
  SELECT 1 FROM sys.columns
  WHERE object_id = OBJECT_ID(N'dbo.model_channel') AND name = N'request_max_retries'
)
BEGIN
  ALTER TABLE dbo.model_channel
    ADD request_max_retries INT NULL;
  PRINT N'[016-DDL] model_channel.request_max_retries 已添加';
END
ELSE
  PRINT N'[016-DDL] model_channel.request_max_retries 已存在，跳过';
GO

PRINT N'[016-DDL] 模型通道调优参数扩列执行完成（幂等，可重复执行）';
GO
