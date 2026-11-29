-- ============================================================================
-- M10 Agent 工作项与准入 DDL（2.1.74 批次，dsh-superagent 对照 P1）
-- 内容：三张新表 + 一个种子
--   dbo.work_item      工作项一等公民（一个事件源引用至多一张工单；状态机
--                      open→in_progress→ended + outcome completed/closed/dropped/failed；
--                      交付=关单 + 会话 save_report 报告卡，不挂审批流）
--   dbo.admission_rule 准入规则（kind+match_json 纯代码判定；mode observe=影子
--                      决策只记不执行 / auto=接单 / off=停用；fail-closed 默认）
--   dbo.admission_log  准入判定留痕（observe 影子决策「本来会接」在此可观测）
--   SEED: biz_alert 默认 observe 规则一条（默认零自动执行）
-- 口径：幂等（对象已存在则跳过）；本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[056-DDL] 工作项与准入开始执行…';
GO

IF OBJECT_ID(N'dbo.work_item', N'U') IS NULL
BEGIN
  CREATE TABLE dbo.work_item (
    id            BIGINT IDENTITY(1,1) NOT NULL
      CONSTRAINT PK_work_item PRIMARY KEY,
    tenant_id     INT            NOT NULL
      CONSTRAINT DF_work_item_tenant DEFAULT (1),
    kind          NVARCHAR(32)   NOT NULL,
    source_ref    BIGINT         NOT NULL,
    title         NVARCHAR(200)  NOT NULL,
    payload_json  NVARCHAR(MAX)  NULL,
    status        NVARCHAR(16)   NOT NULL
      CONSTRAINT DF_work_item_status DEFAULT (N'open')
      CONSTRAINT CK_work_item_status
        CHECK (status IN (N'open', N'in_progress', N'ended')),
    outcome       NVARCHAR(16)   NULL
      CONSTRAINT CK_work_item_outcome
        CHECK (outcome IN (N'completed', N'closed', N'dropped', N'failed')),
    agent_code    NVARCHAR(64)   NULL,
    owner_user_id BIGINT         NULL,
    session_id    BIGINT         NULL,
    summary       NVARCHAR(1000) NULL,
    created_at    DATETIME2      NOT NULL
      CONSTRAINT DF_work_item_created DEFAULT (SYSUTCDATETIME()),
    updated_at    DATETIME2      NOT NULL
      CONSTRAINT DF_work_item_updated DEFAULT (SYSUTCDATETIME()),
    claimed_at    DATETIME2      NULL,
    ended_at      DATETIME2      NULL
  );
  PRINT N'[056-DDL] dbo.work_item 已创建';
END
ELSE
BEGIN
  PRINT N'[056-DDL] dbo.work_item 已存在，跳过（幂等）';
END
GO

IF NOT EXISTS (
  SELECT 1 FROM sys.indexes
  WHERE name = N'UQ_work_item_source' AND object_id = OBJECT_ID(N'dbo.work_item')
)
BEGIN
  -- 一个事件源引用（如一张预警单）至多一张工单
  CREATE UNIQUE INDEX UQ_work_item_source
    ON dbo.work_item (tenant_id, kind, source_ref);
  PRINT N'[056-DDL] UQ_work_item_source 唯一索引已创建';
END
GO

IF OBJECT_ID(N'dbo.admission_rule', N'U') IS NULL
BEGIN
  CREATE TABLE dbo.admission_rule (
    id          BIGINT IDENTITY(1,1) NOT NULL
      CONSTRAINT PK_admission_rule PRIMARY KEY,
    tenant_id   INT            NOT NULL
      CONSTRAINT DF_adm_rule_tenant DEFAULT (1),
    kind        NVARCHAR(32)   NOT NULL,
    name        NVARCHAR(100)  NOT NULL,
    match_json  NVARCHAR(MAX)  NULL,   -- NULL=全匹配；{"level":["high"]} / {"keyword":"…"}
    mode        NVARCHAR(16)   NOT NULL
      CONSTRAINT DF_adm_rule_mode DEFAULT (N'observe')
      CONSTRAINT CK_adm_rule_mode CHECK (mode IN (N'observe', N'auto', N'off')),
    priority    INT            NOT NULL
      CONSTRAINT DF_adm_rule_priority DEFAULT (100),
    enabled     BIT            NOT NULL
      CONSTRAINT DF_adm_rule_enabled DEFAULT (1),
    created_at  DATETIME2      NOT NULL
      CONSTRAINT DF_adm_rule_created DEFAULT (SYSUTCDATETIME()),
    updated_at  DATETIME2      NOT NULL
      CONSTRAINT DF_adm_rule_updated DEFAULT (SYSUTCDATETIME())
  );
  PRINT N'[056-DDL] dbo.admission_rule 已创建';
END
ELSE
BEGIN
  PRINT N'[056-DDL] dbo.admission_rule 已存在，跳过（幂等）';
END
GO

IF OBJECT_ID(N'dbo.admission_log', N'U') IS NULL
BEGIN
  CREATE TABLE dbo.admission_log (
    id           BIGINT IDENTITY(1,1) NOT NULL
      CONSTRAINT PK_admission_log PRIMARY KEY,
    tenant_id    INT           NOT NULL
      CONSTRAINT DF_adm_log_tenant DEFAULT (1),
    kind         NVARCHAR(32)  NOT NULL,
    source_ref   BIGINT        NOT NULL,
    decision     NVARCHAR(16)  NOT NULL
      CONSTRAINT CK_adm_log_decision CHECK (decision IN (N'accept', N'ignore')),
    would_accept BIT           NOT NULL
      CONSTRAINT DF_adm_log_would DEFAULT (0),
    rule_id      BIGINT        NULL,
    reason       NVARCHAR(500) NULL,
    created_at   DATETIME2     NOT NULL
      CONSTRAINT DF_adm_log_created DEFAULT (SYSUTCDATETIME())
  );
  PRINT N'[056-DDL] dbo.admission_log 已创建';
END
ELSE
BEGIN
  PRINT N'[056-DDL] dbo.admission_log 已存在，跳过（幂等）';
END
GO

IF NOT EXISTS (
  SELECT 1 FROM sys.indexes
  WHERE name = N'IX_admission_log_kind' AND object_id = OBJECT_ID(N'dbo.admission_log')
)
BEGIN
  CREATE INDEX IX_admission_log_kind
    ON dbo.admission_log (kind, created_at DESC);
  PRINT N'[056-DDL] IX_admission_log_kind 索引已创建';
END
GO

PRINT N'[056-DDL] 完成。工作项 work_item + 准入规则 admission_rule + 判定留痕 admission_log。';
GO
