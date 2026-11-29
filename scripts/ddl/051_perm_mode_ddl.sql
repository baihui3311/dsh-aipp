-- ============================================================================
-- M10 Agent 对话权限档位 DDL（2.1.48 批次，Codex 三档权限对照）
-- 内容：chat_session 表加一列
--   permission_mode NVARCHAR(16) NULL — 对话权限档位（readonly=只读 / auto=自动 /
--       full=完全控制；NULL=auto 存量兼容）。仅新建会话消费入参并落库，
--       续聊继承（同 channel_code/expert_id 先例）；CK 域约束防脏值。
-- 口径：幂等（列已存在则跳过）；本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[051-DDL] 对话权限档位列开始执行（chat_session.permission_mode）…';
GO

IF COL_LENGTH(N'dbo.chat_session', N'permission_mode') IS NULL
BEGIN
  ALTER TABLE dbo.chat_session
    ADD permission_mode NVARCHAR(16) NULL
      CONSTRAINT CK_chat_session_perm_mode
      CHECK (permission_mode IN (N'readonly', N'auto', N'full'));
  PRINT N'[051-DDL] chat_session.permission_mode 已添加（NVARCHAR(16) NULL + CK 域）';
END
ELSE
BEGIN
  PRINT N'[051-DDL] chat_session.permission_mode 已存在，跳过（幂等）';
END
GO

PRINT N'[051-DDL] 完成。对话权限档位=readonly/auto/full 会话级绑定（NULL=auto）。';
GO
