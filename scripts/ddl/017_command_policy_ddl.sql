-- ============================================================================
-- M10 Agent 命令确认分档策略 DDL（codex 对照 C-3，docs/codex对照改进建议.md）
-- 内容：新表 command_policy_rule（确认分档规则，三维匹配 + 取最严判定）
--         scope NVARCHAR(10)   — 'global' | 'session'（session 行须带 session_id）
--         session_id BIGINT    — scope='session' 时的会话绑定（FK chat_session）
--         scene_code NVARCHAR(50)  — 命令场景（白名单码，如 demo.report_write）
--         action NVARCHAR(50)      — 影响预览动作（'INSERT'…；'*' 通配）
--         table_name NVARCHAR(128) — 影响预览目标表（'*' 通配）
--         decision NVARCHAR(10)    — 'allow'（自动执行）| 'prompt'（出卡确认）| 'forbidden'（拒绝起草）
--         source NVARCHAR(10)      — 'seed' | 'approved'（用户批准固化）| 'manual'
--       种子 1 行：demo.report_write / INSERT / demo_write_target → prompt
--       （保持现行零漂移：唯一场景仍逐条出卡确认）
-- 判定口径：命中多条取最严（forbidden > prompt > allow）；无命中默认 prompt（fail-closed）
-- 执行：scripts/init_db.py 编排（pyodbc 按 GO 分批）；幂等（表/种子已存在则跳过）
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[017-DDL] 命令确认分档策略表开始执行（command_policy_rule）…';
GO

IF NOT EXISTS (
  SELECT 1 FROM sys.tables WHERE name = N'command_policy_rule' AND schema_id = SCHEMA_ID(N'dbo')
)
BEGIN
  CREATE TABLE dbo.command_policy_rule (
    id BIGINT IDENTITY(1,1) NOT NULL,
    tenant_id INT NOT NULL CONSTRAINT DF_command_policy_rule_tenant DEFAULT (1),
    scope NVARCHAR(10) NOT NULL,
    session_id BIGINT NULL,
    scene_code NVARCHAR(50) NOT NULL,
    action NVARCHAR(50) NOT NULL,
    table_name NVARCHAR(128) NOT NULL,
    decision NVARCHAR(10) NOT NULL,
    source NVARCHAR(10) NOT NULL,
    created_by INT NULL,
    created_at DATETIME2(3) NOT NULL CONSTRAINT DF_command_policy_rule_created DEFAULT (SYSUTCDATETIME()),
    updated_at DATETIME2(3) NOT NULL CONSTRAINT DF_command_policy_rule_updated DEFAULT (SYSUTCDATETIME()),
    CONSTRAINT PK_command_policy_rule PRIMARY KEY CLUSTERED (id),
    CONSTRAINT CK_command_policy_rule_scope CHECK (scope IN (N'global', N'session')),
    CONSTRAINT CK_command_policy_rule_session CHECK (scope = N'global' OR session_id IS NOT NULL),
    CONSTRAINT CK_command_policy_rule_decision CHECK (decision IN (N'allow', N'prompt', N'forbidden')),
    CONSTRAINT CK_command_policy_rule_source CHECK (source IN (N'seed', N'approved', N'manual')),
    CONSTRAINT FK_command_policy_rule_session FOREIGN KEY (session_id)
      REFERENCES dbo.chat_session (id)
  );
  CREATE NONCLUSTERED INDEX IX_command_policy_rule_match
    ON dbo.command_policy_rule (tenant_id, scene_code, scope);
  PRINT N'[017-DDL] 表 command_policy_rule 已创建';
END
ELSE
  PRINT N'[017-DDL] 表 command_policy_rule 已存在，跳过';
GO

IF NOT EXISTS (
  SELECT 1 FROM dbo.command_policy_rule
  WHERE scope = N'global' AND scene_code = N'demo.report_write'
    AND action = N'INSERT' AND table_name = N'demo_write_target'
)
BEGIN
  INSERT INTO dbo.command_policy_rule
    (tenant_id, scope, session_id, scene_code, action, table_name, decision, source)
  VALUES
    (1, N'global', NULL, N'demo.report_write', N'INSERT', N'demo_write_target', N'prompt', N'seed');
  PRINT N'[017-DDL] 种子规则已插入（demo.report_write → prompt，现行口径零漂移）';
END
ELSE
  PRINT N'[017-DDL] 种子规则已存在，跳过';
GO

PRINT N'[017-DDL] 命令确认分档策略表执行完成（幂等，可重复执行）';
GO
