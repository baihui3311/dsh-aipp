-- ============================================================================
-- M10 Agent 迭代 6 增量 DDL：app_entry 应用化扩列 + chat_session.source 扩列
--   + job_task / task_run 新表 + apscheduler_jobs 预建
-- （对应《任务分解-迭代6》第 5 章全量，照抄执行不得自行改动）
-- 目标库：M10AIAgent @ SQL Server 2016 RTM（兼容级别需 >= 130；禁 2017+ 特性）
-- 执行方式：scripts/init_db.py 编排追加执行（pyodbc 按 GO 分批执行，幂等可重复）
--   ※ 请勿用 sqlcmd -i 执行：含 UTF-8 BOM 的 .sql 会静默失败（已知坑 1）
--   ※ 本文件必须保存为「无 BOM 的 UTF-8」
-- 规范：SET XACT_ABORT ON + 显式事务包裹；OBJECT_ID/COL_LENGTH/sys.check_constraints/
--       sys.indexes 守卫可重复执行；命名约束；FK 全 NO ACTION（task_run 无 FK 为
--       D6-16 书面例外）；不改动 001/002/003/004/005 任何语句与既有种子数据；
--       ISJSON 自 SQL Server 2016 起可用（CK_ae_preset_json / CK_jt_sched_json）
-- ============================================================================
SET NOCOUNT ON;
PRINT N'[006] 迭代 6 增量 DDL 开始执行（app_entry 扩列 + chat_session.source + job_task + task_run + apscheduler_jobs）…';
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

-- ==================== 5.1 app_entry 应用化扩列（R6-04 / PRD D1） ====================

-- 应用化包装层（NULL=回落 agent 定义，覆盖语义服务端 COALESCE，D6-13）
IF COL_LENGTH(N'dbo.app_entry', N'display_name') IS NULL
  ALTER TABLE dbo.app_entry ADD display_name NVARCHAR(100) NULL;
GO
IF COL_LENGTH(N'dbo.app_entry', N'icon_svg') IS NULL
  ALTER TABLE dbo.app_entry ADD icon_svg NVARCHAR(MAX) NULL;          -- NULL=前端回落分类图标
GO
IF COL_LENGTH(N'dbo.app_entry', N'welcome_prompt') IS NULL
  ALTER TABLE dbo.app_entry ADD welcome_prompt NVARCHAR(500) NULL;    -- NULL=取 agent.welcome_prompt
GO
IF COL_LENGTH(N'dbo.app_entry', N'preset_prompts_json') IS NULL
  ALTER TABLE dbo.app_entry ADD preset_prompts_json NVARCHAR(MAX) NULL; -- JSON 数组，≤4 条每条 ≤50 字（应用层校验）
GO
IF COL_LENGTH(N'dbo.app_entry', N'tools_enabled') IS NULL
  ALTER TABLE dbo.app_entry ADD tools_enabled BIT NOT NULL
    CONSTRAINT DF_ae_tools_enabled DEFAULT (1);                        -- 0=纯对话应用（D6-12 闸口）
GO
IF NOT EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = N'CK_ae_preset_json')
  ALTER TABLE dbo.app_entry ADD CONSTRAINT CK_ae_preset_json
    CHECK (preset_prompts_json IS NULL OR ISJSON(preset_prompts_json) = 1);
GO
-- 存量行零迁移：全 NULL+tools_enabled=1（DEFAULT 回填）→ 渲染零漂移（A1⑥）

-- ==================== 5.2 chat_session 扩列 source（R6-09） ====================

-- 任务系统会话标记；存量行由 DEFAULT 回填 'user'（2012+ NOT NULL 列带 DEFAULT 为元数据级操作）
IF COL_LENGTH(N'dbo.chat_session', N'source') IS NULL
  ALTER TABLE dbo.chat_session ADD [source] NVARCHAR(20) NOT NULL
    CONSTRAINT DF_cs_source DEFAULT ('user');
GO
IF NOT EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = N'CK_cs_source')
  ALTER TABLE dbo.chat_session ADD CONSTRAINT CK_cs_source
    CHECK ([source] IN (N'user', N'task'));
GO

-- ==================== 5.3 job_task（R6-07，对齐 V1.6 §7） ====================

-- 定时任务定义（业务真值，D6-2）。表名以 PRD/V1.6 §7「job_task」为准（指令中「agent_task」为同义指代，附录 D-1）
IF OBJECT_ID(N'dbo.job_task', N'U') IS NULL
CREATE TABLE dbo.job_task (
  id               INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_job_task PRIMARY KEY,
  tenant_id        INT NOT NULL CONSTRAINT DF_jt_tenant DEFAULT (1),
  name             NVARCHAR(100) NOT NULL,
  agent_code       NVARCHAR(64) NOT NULL,                              -- 弱关联 agent.code（app_entry 先例不建 FK）
  app_entry_id     INT NULL,                                             -- 创建时选应用带入；entry 下线不阻断任务定义
  input_text       NVARCHAR(4000) NOT NULL,
  schedule_type    NVARCHAR(20) NOT NULL,
  schedule_json    NVARCHAR(500) NOT NULL,                               -- {"hours":4}/{"time":"08:00"}/{"time":"08:00","weekday":1}
  enabled          BIT NOT NULL CONSTRAINT DF_jt_enabled DEFAULT (1),
  owner_user_id    INT NOT NULL,
  disabled_reason  NVARCHAR(50) NULL,                                    -- 'owner_disabled'（D6-8）；手动停用=NULL
  last_run_at      DATETIME2(3) NULL,
  next_run_at      DATETIME2(3) NULL,                                    -- UTC，调度器回写（D6-14）
  created_at       DATETIME2(3) NOT NULL CONSTRAINT DF_jt_ca DEFAULT (SYSUTCDATETIME()),
  updated_at       DATETIME2(3) NOT NULL CONSTRAINT DF_jt_ua DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT CK_jt_sched_type CHECK (schedule_type IN (N'interval_hours', N'daily', N'weekly')),
  CONSTRAINT CK_jt_sched_json CHECK (ISJSON(schedule_json) = 1),
  CONSTRAINT FK_jt_entry FOREIGN KEY (app_entry_id) REFERENCES dbo.app_entry (id),
  CONSTRAINT FK_jt_owner FOREIGN KEY (owner_user_id) REFERENCES dbo.sys_user (id)
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_jt_owner' AND object_id = OBJECT_ID(N'dbo.job_task'))
  CREATE INDEX IX_jt_owner ON dbo.job_task (tenant_id, owner_user_id, enabled);   -- 列表/≤20 闸口
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_jt_nextrun' AND object_id = OBJECT_ID(N'dbo.job_task'))
  CREATE INDEX IX_jt_nextrun ON dbo.job_task (enabled, next_run_at);              -- missed 扫描（D6-4）
GO

-- ==================== 5.4 task_run（R6-07） ====================

-- 运行历史（历史资产解耦：job_task_id/session_id 均不建 FK，D6-16）
IF OBJECT_ID(N'dbo.task_run', N'U') IS NULL
CREATE TABLE dbo.task_run (
  id             BIGINT IDENTITY(1,1) NOT NULL CONSTRAINT PK_task_run PRIMARY KEY,
  tenant_id      INT NOT NULL CONSTRAINT DF_tr_tenant DEFAULT (1),
  job_task_id    INT NOT NULL,                          -- 无 FK：任务删除历史保留（D6-16）
  session_id     BIGINT NULL,                           -- 无 FK：会话清理后悬挂（D6-16）；missed 行=NULL
  [status]       NVARCHAR(20) NOT NULL,
  error_summary  NVARCHAR(500) NULL,
  tokens_in      INT NULL,
  tokens_out     INT NULL,
  latency_ms     INT NULL,
  artifact_count INT NULL,
  [trigger]      NVARCHAR(20) NOT NULL,
  started_at     DATETIME2(3) NOT NULL CONSTRAINT DF_tr_start DEFAULT (SYSUTCDATETIME()),
  finished_at    DATETIME2(3) NULL,
  CONSTRAINT CK_tr_status  CHECK ([status] IN (N'running', N'success', N'error', N'timeout', N'missed')),
  CONSTRAINT CK_tr_trigger CHECK ([trigger] IN (N'schedule', N'manual'))
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_tr_task' AND object_id = OBJECT_ID(N'dbo.task_run'))
  CREATE INDEX IX_tr_task ON dbo.task_run (job_task_id, started_at DESC);  -- 历史分页/最近运行徽标/24h 失败角标（经 job_task 回查 owner）
GO

-- ==================== 5.5 apscheduler_jobs（D6-2，JobStore 落库表预建） ====================

-- APScheduler SQLAlchemyJobStore 持久化表：列定义与其内建 Table 逐列对齐（id Unicode(191) PK /
-- next_run_time Float(25+) index / job_state LargeBinary），预建后 JobStore 直接命中既有表。
-- 业务代码禁止直接读写（共享约定 41）；无 tenant_id（调度器内部表，不入 TENANT_TABLES 断言清单）
IF OBJECT_ID(N'dbo.apscheduler_jobs', N'U') IS NULL
CREATE TABLE dbo.apscheduler_jobs (
  id            NVARCHAR(191) NOT NULL CONSTRAINT PK_apscheduler_jobs PRIMARY KEY,
  next_run_time FLOAT(53) NULL,
  job_state     VARBINARY(MAX) NOT NULL
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_aj_next_run_time' AND object_id = OBJECT_ID(N'dbo.apscheduler_jobs'))
  CREATE INDEX IX_aj_next_run_time ON dbo.apscheduler_jobs (next_run_time);
GO

-- ==================== 5.6 sys_permission.type 域扩充 +'task'（006 种子②前置） ====================
-- 任务分解 §6 记述「sys_permission.type NVARCHAR 无 CHECK 与 001 同构」与 001 现状不符：
-- 001 实际存在 CK_sys_permission_type CHECK (type IN ('menu','agent','skill','datasource','write'))。
-- 006 种子按文档语义落 task:manage type='task'，需先扩域。扩域为增量迁移（同 002 改 001 表
-- 先例），既有行全部合法零影响；守卫=约束定义已含 'task' 则跳过（幂等可重复执行）。
IF EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = N'CK_sys_permission_type')
  AND NOT EXISTS (
    SELECT 1 FROM sys.check_constraints cc
    WHERE cc.name = N'CK_sys_permission_type' AND cc.definition LIKE N'%''task''%'
  )
BEGIN
  ALTER TABLE dbo.sys_permission DROP CONSTRAINT CK_sys_permission_type;
  ALTER TABLE dbo.sys_permission ADD CONSTRAINT CK_sys_permission_type
    CHECK (type IN ('menu', 'agent', 'skill', 'datasource', 'write', 'task'));
END;
GO

COMMIT;
GO

PRINT N'[006] 迭代 6 增量 DDL 执行完成';
GO
