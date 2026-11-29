-- ============================================================================
-- M10 Agent 对话内自主安装技能智能体维度授权 DDL（install_skill 对话安装技能包）
-- 内容：① agent 表加列
--   skill_install_enabled BIT NOT NULL DEFAULT 0 — install_skill（对话安装技能包
--       工具）授权开关，智能体维度单点闸：装配期 True 才下发 install_skill schema，
--       执行侧同口径复核（纵深防御第二道）。默认 0=关闭（安装=审核背书+启用切正式盘
--       +授权落盘三重写敏感操作，与 save_skill 031 同口径），管理面按智能体开启。
--   执行用户侧第二闸=skill:manage 权限点（复用 009 既有权限点，不新增）。
-- 口径：运行期能力配置（同 skill_write_enabled）——变更不升版本不产快照；
--       幂等（列已存在则跳过）；本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[048-DDL] 对话内自主安装技能智能体维度授权开始执行（agent.skill_install_enabled）…';
GO

IF COL_LENGTH(N'dbo.agent', N'skill_install_enabled') IS NULL
BEGIN
  ALTER TABLE dbo.agent
    ADD skill_install_enabled BIT NOT NULL CONSTRAINT DF_agent_skillinstall DEFAULT (0);
  PRINT N'[048-DDL] agent.skill_install_enabled 已添加（BIT NOT NULL DEFAULT 0）';
END
ELSE
BEGIN
  PRINT N'[048-DDL] agent.skill_install_enabled 已存在，跳过（幂等）';
END
GO

PRINT N'[048-DDL] 完成。install_skill 授权=agent.skill_install_enabled 单点（智能体维度）∩ 用户 skill:manage 权限点（既有）。';
GO
