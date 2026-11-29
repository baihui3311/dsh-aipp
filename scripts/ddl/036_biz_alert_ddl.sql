-- ============================================================================
-- M10 Agent 业务预警 DDL（036）：业务单据模式（表头+表体）
-- 内容：① biz_alert          业务预警单据表头（金蝶单据模式：审核×关闭双维状态）
--       ② biz_alert_item     业务预警表体（明细行，监控看板异常数据按行落单）
--       ③ agent.alert_write_enabled BIT 单点闸（save_alert 对话生成业务预警，
--         授权语义同 kb_write_enabled/skill_write_enabled——写敏感默认关闭）
-- 口径：audit_status unaudited→audited（审核动作一次性单向）；close_status
--       open→closed（须已审核才可关闭）；code=YJ+日期+当日序号（服务层生成）；
--       ORM 不建表，本文件为唯一表结构来源；全部幂等，可重复执行
-- 执行：sqlcmd -S localhost,1433 -U <账号> -P <密码> -d M10AIAgent -f 65001 -i 本文件
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[036] 业务预警 DDL 开始执行（biz_alert / biz_alert_item / agent.alert_write_enabled）…';
GO

-- ==================== ① biz_alert：业务预警表头 ====================

IF OBJECT_ID(N'dbo.biz_alert', N'U') IS NULL
BEGIN
  CREATE TABLE dbo.biz_alert (
    id                INT IDENTITY(1,1) NOT NULL
                      CONSTRAINT PK_biz_alert PRIMARY KEY,
    tenant_id         INT              NOT NULL CONSTRAINT DF_biz_alert_tenant DEFAULT (1),
    code              NVARCHAR(32)     NOT NULL,           -- YJ+yyyyMMdd+N2 序号，服务层生成
    title             NVARCHAR(200)    NOT NULL,           -- 预警主题（如「3月成本异常预警」）
    summary           NVARCHAR(500)    NULL,               -- 一句话概述
    source_type       NVARCHAR(20)     NOT NULL CONSTRAINT DF_biz_alert_src DEFAULT (N'chat')
                      CONSTRAINT CK_biz_alert_src CHECK (source_type IN (N'chat', N'manual')),
    source_session_id INT              NULL,               -- 来源对话会话（chat 产生时回填）
    alert_date        DATE             NOT NULL CONSTRAINT DF_biz_alert_date DEFAULT (CONVERT(date, SYSUTCDATETIME())),
    audit_status      NVARCHAR(20)     NOT NULL CONSTRAINT DF_biz_alert_audit DEFAULT (N'unaudited')
                      CONSTRAINT CK_biz_alert_audit CHECK (audit_status IN (N'unaudited', N'audited')),
    audit_by          INT              NULL REFERENCES dbo.sys_user (id),
    audit_at          DATETIME2(3)     NULL,
    audit_remark      NVARCHAR(500)    NULL,
    close_status      NVARCHAR(20)     NOT NULL CONSTRAINT DF_biz_alert_close DEFAULT (N'open')
                      CONSTRAINT CK_biz_alert_close CHECK (close_status IN (N'open', N'closed')),
    close_by          INT              NULL REFERENCES dbo.sys_user (id),
    close_at          DATETIME2(3)     NULL,
    close_remark      NVARCHAR(500)    NULL,
    remark            NVARCHAR(500)    NULL,
    created_by        INT              NULL REFERENCES dbo.sys_user (id),
    created_at        DATETIME2(3)     NOT NULL CONSTRAINT DF_biz_alert_created DEFAULT (SYSUTCDATETIME()),
    updated_at        DATETIME2(3)     NOT NULL CONSTRAINT DF_biz_alert_updated DEFAULT (SYSUTCDATETIME()),
    CONSTRAINT UQ_biz_alert_code UNIQUE (tenant_id, code)
  );
  PRINT N'[036] 已创建表 dbo.biz_alert';
END
ELSE
  PRINT N'[036] 跳过：dbo.biz_alert 已存在';
GO

-- ==================== ② biz_alert_item：业务预警表体 ====================

IF OBJECT_ID(N'dbo.biz_alert_item', N'U') IS NULL
BEGIN
  CREATE TABLE dbo.biz_alert_item (
    id            INT IDENTITY(1,1) NOT NULL
                  CONSTRAINT PK_biz_alert_item PRIMARY KEY,
    tenant_id     INT              NOT NULL CONSTRAINT DF_biz_alert_item_tenant DEFAULT (1),
    alert_id      INT              NOT NULL REFERENCES dbo.biz_alert (id) ON DELETE CASCADE,
    seq           INT              NOT NULL,               -- 行号（1 起，表内连续）
    content       NVARCHAR(500)    NOT NULL,               -- 异常行摘要（如「工单X 完工率低于阈值」）
    detail        NVARCHAR(MAX)    NULL,                   -- 行明细（数值/口径/建议等长文本）
    created_at    DATETIME2(3)     NOT NULL CONSTRAINT DF_biz_alert_item_created DEFAULT (SYSUTCDATETIME()),
    CONSTRAINT UQ_biz_alert_item_seq UNIQUE (alert_id, seq)
  );
  PRINT N'[036] 已创建表 dbo.biz_alert_item';
END
ELSE
  PRINT N'[036] 跳过：dbo.biz_alert_item 已存在';
GO

-- ==================== ③ agent.alert_write_enabled：save_alert 单点闸 ====================

IF COL_LENGTH(N'dbo.agent', N'alert_write_enabled') IS NULL
BEGIN
  ALTER TABLE dbo.agent
    ADD alert_write_enabled BIT NOT NULL CONSTRAINT DF_agent_alertwrite DEFAULT (0);
  PRINT N'[036] agent.alert_write_enabled 已添加（BIT NOT NULL DEFAULT 0）';
END
ELSE
BEGIN
  PRINT N'[036] agent.alert_write_enabled 已存在，跳过（幂等）';
END
GO

-- ==================== 索引 ====================

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_biz_alert_item_alert'
               AND object_id = OBJECT_ID(N'dbo.biz_alert_item'))
  CREATE INDEX IX_biz_alert_item_alert ON dbo.biz_alert_item (alert_id);
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_biz_alert_status'
               AND object_id = OBJECT_ID(N'dbo.biz_alert'))
  CREATE INDEX IX_biz_alert_status ON dbo.biz_alert (audit_status, close_status);
GO

PRINT N'[036] 业务预警 DDL 执行完成（幂等，可重复执行）';
GO
