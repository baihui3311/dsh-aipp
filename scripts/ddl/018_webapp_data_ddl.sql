-- ============================================================================
-- M10 Agent 网页小程序动态数据 DDL（迭代 12：webapp 动态页 + 数据推送批次）
-- 内容：
--   1. 新表 webapp_file（网页小程序数据文件，JSONP 形态 .js 快照）
--        webapp_id BIGINT   — 所属小程序（弱引用不建 FK，webapp 硬删时服务层清理）
--        name NVARCHAR(100) — 文件名（如 data.js；同小程序唯一）
--        kind NVARCHAR(10)  — 'data'（数据文件；壳 html 仍存 webapp.html）
--        content NVARCHAR(MAX) — window.M10_DATA_FILES[...] 赋值形态 JS 文本
--        updated_at DATETIME2(3) — 该文件最近采集时间（客户端刷新判定依据）
--   2. job_task 采集任务加列（task_kind 分派对话/采集两类管线）：
--        task_kind NVARCHAR(10) NOT NULL DEFAULT 'chat' — 'chat'|'collect'
--        webapp_id BIGINT NULL  — collect：目标小程序（弱引用）
--        view_id BIGINT NULL    — collect：数据源视图（弱引用；查询面=视图白名单）
--        collect_file NVARCHAR(100) NULL — collect：目标文件名（默认 data.js）
--        agent_code / input_text 放宽为 NULL（collect 任务两列无语义；
--        chat 管线由服务层继续强制非空，数据库层不收紧）
-- 口径：不建 FK（webapp/视图可物理删除，执行时存在性校验，诚实落 error run）；
--       幂等（表/列已存在则跳过）；本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[018-DDL] 网页小程序动态数据表开始执行（webapp_file + job_task 加列）…';
GO

IF NOT EXISTS (
  SELECT 1 FROM sys.tables WHERE name = N'webapp_file' AND schema_id = SCHEMA_ID(N'dbo')
)
BEGIN
  CREATE TABLE dbo.webapp_file (
    id BIGINT IDENTITY(1,1) NOT NULL,
    tenant_id INT NOT NULL CONSTRAINT DF_webapp_file_tenant DEFAULT (1),
    webapp_id BIGINT NOT NULL,
    name NVARCHAR(100) NOT NULL,
    kind NVARCHAR(10) NOT NULL CONSTRAINT DF_webapp_file_kind DEFAULT (N'data'),
    content NVARCHAR(MAX) NOT NULL,
    updated_at DATETIME2(3) NOT NULL CONSTRAINT DF_webapp_file_updated DEFAULT (SYSUTCDATETIME()),
    CONSTRAINT PK_webapp_file PRIMARY KEY CLUSTERED (id),
    CONSTRAINT CK_webapp_file_kind CHECK (kind IN (N'data')),
    CONSTRAINT UQ_webapp_file UNIQUE (tenant_id, webapp_id, name)
  );
  PRINT N'[018-DDL] 表 webapp_file 已创建';
END
ELSE
  PRINT N'[018-DDL] 表 webapp_file 已存在，跳过';
GO

IF NOT EXISTS (
  SELECT 1 FROM sys.columns
  WHERE object_id = OBJECT_ID(N'dbo.job_task') AND name = N'task_kind'
)
BEGIN
  ALTER TABLE dbo.job_task ADD
    task_kind NVARCHAR(10) NOT NULL CONSTRAINT DF_job_task_task_kind DEFAULT (N'chat'),
    webapp_id BIGINT NULL,
    view_id BIGINT NULL,
    collect_file NVARCHAR(100) NULL;
  PRINT N'[018-DDL] job_task 采集任务列已添加（task_kind/webapp_id/view_id/collect_file）';
END
ELSE
  PRINT N'[018-DDL] job_task.task_kind 已存在，跳过加列';
GO

IF NOT EXISTS (
  SELECT 1 FROM sys.check_constraints
  WHERE name = N'CK_job_task_task_kind' AND parent_object_id = OBJECT_ID(N'dbo.job_task')
)
BEGIN
  ALTER TABLE dbo.job_task ADD CONSTRAINT CK_job_task_task_kind
    CHECK (task_kind IN (N'chat', N'collect'));
  PRINT N'[018-DDL] 约束 CK_job_task_task_kind 已添加';
END
ELSE
  PRINT N'[018-DDL] 约束 CK_job_task_task_kind 已存在，跳过';
GO

-- agent_code 放宽 NULL（collect 任务无对话智能体；chat 由服务层强制非空）
IF EXISTS (
  SELECT 1 FROM sys.columns
  WHERE object_id = OBJECT_ID(N'dbo.job_task') AND name = N'agent_code' AND is_nullable = 1
)
  PRINT N'[018-DDL] job_task.agent_code 已允许 NULL，跳过';
ELSE
BEGIN
  ALTER TABLE dbo.job_task ALTER COLUMN agent_code NVARCHAR(64) NULL;
  PRINT N'[018-DDL] job_task.agent_code 已放宽为 NULL';
END
GO

-- input_text 放宽 NULL（collect 任务无提示词；chat 由服务层强制非空）
IF EXISTS (
  SELECT 1 FROM sys.columns
  WHERE object_id = OBJECT_ID(N'dbo.job_task') AND name = N'input_text' AND is_nullable = 1
)
  PRINT N'[018-DDL] job_task.input_text 已允许 NULL，跳过';
ELSE
BEGIN
  ALTER TABLE dbo.job_task ALTER COLUMN input_text NVARCHAR(4000) NULL;
  PRINT N'[018-DDL] job_task.input_text 已放宽为 NULL';
END
GO

PRINT N'[018-DDL] 网页小程序动态数据表执行完成（幂等，可重复执行）';
GO
