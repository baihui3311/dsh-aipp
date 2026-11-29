-- ============================================================================
-- M10 Agent 技能生成智能体维度授权 DDL（save_skill 对话生成技能包）
-- 内容：① agent 表加列
--   skill_write_enabled BIT NOT NULL DEFAULT 0 — save_skill（对话生成技能包工具）
--       授权开关，智能体维度单点闸：装配期 True 才下发 save_skill schema，
--       执行侧同口径复核（纵深防御第二道）。默认 0=关闭（写敏感操作：技能包
--       落盘 skills/ 并入库，与 save_kb_doc/write 类闸同口径），管理面按智能体开启。
--       ② CK_skill_source 增补 N'generate'——对话生成的技能行（review_status=
--       pending+disabled 保守语义同 upload，与套件 suite 区分）
-- 口径：运行期能力配置（同 report_enabled/kb_write_enabled）——变更不升版本不产
--       快照；幂等（列已存在/约束已含则跳过）；本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[031-DDL] 技能生成智能体维度授权开始执行（agent.skill_write_enabled + CK_skill_source.generate）…';
GO

IF COL_LENGTH(N'dbo.agent', N'skill_write_enabled') IS NULL
BEGIN
  ALTER TABLE dbo.agent
    ADD skill_write_enabled BIT NOT NULL CONSTRAINT DF_agent_skillwrite DEFAULT (0);
  PRINT N'[031-DDL] agent.skill_write_enabled 已添加（BIT NOT NULL DEFAULT 0）';
END
ELSE
BEGIN
  PRINT N'[031-DDL] agent.skill_write_enabled 已存在，跳过（幂等）';
END
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

IF EXISTS (
  SELECT 1 FROM sys.check_constraints
  WHERE name = N'CK_skill_source'
    AND parent_object_id = OBJECT_ID(N'dbo.skill')
    AND definition NOT LIKE N'%generate%'
)
  ALTER TABLE dbo.skill DROP CONSTRAINT CK_skill_source;
GO
IF NOT EXISTS (
  SELECT 1 FROM sys.check_constraints
  WHERE name = N'CK_skill_source'
    AND parent_object_id = OBJECT_ID(N'dbo.skill')
)
  ALTER TABLE dbo.skill ADD CONSTRAINT CK_skill_source
    CHECK (source IN (N'upload', N'dialog', N'market', N'suite', N'generate'));
GO

COMMIT;
GO

PRINT N'[031-DDL] 完成。save_skill 授权=agent.skill_write_enabled 单点（智能体维度）；skill.source 增补 generate。';
GO
