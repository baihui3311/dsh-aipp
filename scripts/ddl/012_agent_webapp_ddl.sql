-- ============================================================================
-- M10 Agent 迭代 11 DDL（增补）：智能体绑定网页小程序表
-- 内容：dbo.agent_webapp_binding 1 张表——智能体与网页小程序多对多绑定
--       （对称 agent_skill_binding；发布网页时自动绑定来源智能体，
--        管理面 PUT /agents/{id} webapp_ids 全量替换式维护）
-- 目标库：M10AIAgent @ SQL Server 2016 RTM（兼容级别 130；禁 2017+ 特性）
-- 执行方式：scripts/init_db.py 编排追加执行（pyodbc 按 GO 分批执行，幂等可重复）
--   ※ 本文件必须保存为「无 BOM 的 UTF-8」
-- 规范：SET XACT_ABORT ON + 显式事务包裹；OBJECT_ID 守卫可重复执行；
--       命名约束；FK 全 NO ACTION；不改动 001~011 任何语句与既有种子数据
-- ============================================================================
SET NOCOUNT ON;
PRINT N'[012-DDL] 智能体绑定网页小程序 DDL 开始执行（dbo.agent_webapp_binding）…';
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

IF OBJECT_ID(N'dbo.agent_webapp_binding', N'U') IS NULL
CREATE TABLE dbo.agent_webapp_binding (
  id         BIGINT IDENTITY(1,1) NOT NULL CONSTRAINT PK_agent_webapp_binding PRIMARY KEY,
  tenant_id  INT NOT NULL CONSTRAINT DF_awb_tenant DEFAULT (1),
  agent_id   INT NOT NULL CONSTRAINT FK_awb_agent REFERENCES dbo.agent(id),
  webapp_id  BIGINT NOT NULL,   -- 弱引用 webapp.id（网页快照行删除时随清理，不级联硬删）
  created_by INT NULL,
  created_at DATETIME2(3) NOT NULL CONSTRAINT DF_awb_ca DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT UQ_awb_agent_webapp UNIQUE (agent_id, webapp_id)
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_awb_webapp' AND object_id = OBJECT_ID(N'dbo.agent_webapp_binding'))
  CREATE INDEX IX_awb_webapp ON dbo.agent_webapp_binding (webapp_id);  -- 按网页组查绑定（删除时清理）
GO

COMMIT;
GO

PRINT N'[012-DDL] 智能体绑定网页小程序 DDL 执行完成（幂等，可重复执行）';
GO
