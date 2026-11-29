-- ============================================================================
-- M10 Agent 知识库写入工具智能体维度授权 DDL（2026-09-10：save_kb_doc）
-- 内容一：agent 表加列
--   kb_write_enabled BIT NOT NULL DEFAULT 0 — save_kb_doc（对话内知识库写入工具）
--       授权开关，智能体维度单点闸：装配期 True 才下发 save_kb_doc schema，
--       执行侧同口径复核。默认 0=关闭（写敏感操作：工具产物直接落知识库参与
--       全员检索，授权语义与只读的 save_report/web_search 相反——存量为零漂移，
--       新智能体按需开启；管理面可按智能体切换）。
-- 内容二：kb_doc.file_ext CHECK 约束放宽（CK_kb_doc_ext 增 'md'）——
--       MD 数据字典落库载体（知识库白名单同步扩展）。
-- 口径：运行期能力配置（同 channel_code）——变更不升版本不产快照；
--       幂等（列已存在/约束已含 md 则跳过）；本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[023-DDL] 知识库写入工具智能体维度授权开始执行（agent.kb_write_enabled）…';
GO

IF COL_LENGTH(N'dbo.agent', N'kb_write_enabled') IS NULL
BEGIN
  ALTER TABLE dbo.agent
    ADD kb_write_enabled BIT NOT NULL CONSTRAINT DF_agent_kbwrite DEFAULT (0);
  PRINT N'[023-DDL] agent.kb_write_enabled 已添加（BIT NOT NULL DEFAULT 0）';
END
ELSE
BEGIN
  PRINT N'[023-DDL] agent.kb_write_enabled 已存在，跳过（幂等）';
END
GO

IF NOT EXISTS (
  SELECT 1 FROM sys.check_constraints
  WHERE name = N'CK_kb_doc_ext' AND definition LIKE N'%N''md''%'
)
BEGIN
  ALTER TABLE dbo.kb_doc DROP CONSTRAINT CK_kb_doc_ext;
  ALTER TABLE dbo.kb_doc ADD CONSTRAINT CK_kb_doc_ext
    CHECK (file_ext IN (N'pdf', N'docx', N'xlsx', N'md'));
  PRINT N'[023-DDL] CK_kb_doc_ext 已放宽（pdf/docx/xlsx/md）';
END
ELSE
BEGIN
  PRINT N'[023-DDL] CK_kb_doc_ext 已含 md，跳过（幂等）';
END
GO

PRINT N'[023-DDL] 完成。save_kb_doc 授权=agent.kb_write_enabled 单点（智能体维度，默认关闭）。';
GO
