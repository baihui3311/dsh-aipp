-- ============================================================================
-- M10 Agent 报告工具智能体维度授权 DDL（迭代 12：save_report 与 web_search 三闸解耦）
-- 内容：agent 表加列
--   report_enabled BIT NOT NULL DEFAULT 1 — save_report（HTML 报告产物工具）授权开关，
--       智能体维度单点闸：装配期 True 才下发 save_report schema，执行侧同口径复核。
--       默认 1=开启（存量智能体加列即生效，不回退现状；save_report 仅落本人产物行，
--       非外联面），管理面可按智能体关闭。
-- 口径：运行期能力配置（同 channel_code）——变更不升版本不产快照；
--       幂等（列已存在则跳过）；本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[019-DDL] 报告工具智能体维度授权开始执行（agent.report_enabled）…';
GO

IF COL_LENGTH(N'dbo.agent', N'report_enabled') IS NULL
BEGIN
  ALTER TABLE dbo.agent
    ADD report_enabled BIT NOT NULL CONSTRAINT DF_agent_report DEFAULT (1);
  PRINT N'[019-DDL] agent.report_enabled 已添加（BIT NOT NULL DEFAULT 1）';
END
ELSE
BEGIN
  PRINT N'[019-DDL] agent.report_enabled 已存在，跳过（幂等）';
END
GO

PRINT N'[019-DDL] 完成。save_report 授权=agent.report_enabled 单点（智能体维度）。';
GO
