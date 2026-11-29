-- ============================================================================
-- M10 Agent 迭代 11 DDL：网页小程序表
-- 内容：dbo.webapp 1 张表——对话产物（artifact kind='report'）的发布快照
--       （html 全文内嵌 NVARCHAR(MAX)；source_agent_code/source_artifact_id
--        记录来源血缘，均 NULL 允许——产物删除不影响已发布小程序）
-- 目标库：M10AIAgent @ SQL Server 2016 RTM（兼容级别 130；禁 2017+ 特性）
-- 执行方式：scripts/init_db.py 编排追加执行（pyodbc 按 GO 分批执行，幂等可重复）
--   ※ 本文件必须保存为「无 BOM 的 UTF-8」
-- 规范：SET XACT_ABORT ON + 显式事务包裹；OBJECT_ID 守卫可重复执行；
--       命名约束；FK 全 NO ACTION；不改动 001~010 任何语句与既有种子数据
-- ============================================================================
SET NOCOUNT ON;
PRINT N'[011-DDL] 网页小程序 DDL 开始执行（dbo.webapp）…';
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

IF OBJECT_ID(N'dbo.webapp', N'U') IS NULL
CREATE TABLE dbo.webapp (
  id                 BIGINT IDENTITY(1,1) NOT NULL CONSTRAINT PK_webapp PRIMARY KEY,
  tenant_id          INT NOT NULL CONSTRAINT DF_webapp_tenant DEFAULT (1),
  title              NVARCHAR(200) NOT NULL,
  description        NVARCHAR(500) NULL,
  source_agent_code  NVARCHAR(64)  NULL,   -- 来源智能体 code（发布时会话反查，弱引用不加 FK）
  source_artifact_id BIGINT        NULL,   -- 来源产物 id（artifact 删除不级联，弱引用）
  html               NVARCHAR(MAX) NOT NULL, -- HTML 报告发布快照
  created_by         INT NULL,             -- 弱引用 sys_user.id
  created_at         DATETIME2(3)  NOT NULL CONSTRAINT DF_webapp_ca DEFAULT (SYSUTCDATETIME()),
  updated_at         DATETIME2(3)  NOT NULL CONSTRAINT DF_webapp_ua DEFAULT (SYSUTCDATETIME())
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_webapp_created' AND object_id = OBJECT_ID(N'dbo.webapp'))
  CREATE INDEX IX_webapp_created ON dbo.webapp (created_at DESC);  -- 管理页列表按发布时间倒序
GO

COMMIT;
GO

PRINT N'[011-DDL] 网页小程序 DDL 执行完成（幂等，可重复执行）';
GO
