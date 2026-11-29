-- ============================================================================
-- M10 Agent 对话注册定时任务单点闸 DDL（2.1.76 批次，060）
-- 内容：dbo.agent 加一列
--   task_write_enabled BIT NOT NULL DEFAULT 0 — 智能体维度单点闸，授权该智能体在
--       对话内用 save_task 工具创建/注册定时任务（默认关闭=写敏感能力按智能体授权）。
--   双闸口径：agent.task_write_enabled ∧ 用户持 task:manage（与 install_skill 的
--       「agent 单点 ∧ 用户权限点」同构）；readonly 档位再剥离（写副作用工具）。
-- 口径：幂等（列已存在则跳过）；本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[060-DDL] 对话注册定时任务单点闸开始执行（agent.task_write_enabled）…';
GO

IF COL_LENGTH(N'dbo.agent', N'task_write_enabled') IS NULL
BEGIN
  ALTER TABLE dbo.agent
    ADD task_write_enabled BIT NOT NULL
      CONSTRAINT DF_agent_task_write DEFAULT (0);
  PRINT N'[060-DDL] agent.task_write_enabled 已添加（BIT NOT NULL DEFAULT 0）';
END
ELSE
BEGIN
  PRINT N'[060-DDL] agent.task_write_enabled 已存在，跳过（幂等）';
END
GO

PRINT N'[060-DDL] 完成。save_task 授权=agent.task_write_enabled ∧ task:manage。';
GO
