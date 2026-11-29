-- ============================================================================
-- M10 Agent 会话级模型通道绑定 DDL（2026-09-12：新建对话可选模型通道 027）
-- chat_session 扩列：
--   channel_code NVARCHAR(50) NULL —— 会话级通道绑定（用户在新建对话时显式
--       选择的模型通道；弱引用 model_channel.code 不加 FK——通道删除后会话
--       仍可回放，历史消息的 channel_code 已落 llm_call_log；仅新建会话消费，
--       续聊继承，同 expert_id 会话级绑定先例；NULL=未绑定，走 agent.channel_code
--       > 默认通道既有解析口径）
-- 口径：幂等（列已存在则跳过）；SQL Server 2016 兼容；本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[027-DDL] 会话级模型通道绑定开始执行（chat_session.channel_code）…';
GO

IF COL_LENGTH(N'dbo.chat_session', N'channel_code') IS NULL
BEGIN
  ALTER TABLE dbo.chat_session ADD channel_code NVARCHAR(50) NULL;
  PRINT N'[027-DDL] chat_session.channel_code 已添加';
END
ELSE
  PRINT N'[027-DDL] chat_session.channel_code 已存在，跳过（幂等）';
GO

PRINT N'[027-DDL] 完成。会话级通道绑定=仅新建会话消费+续聊继承；NULL=既有 agent.channel_code>默认通道口径。';
GO
