-- ============================================================================
-- M10 Agent 运行时效果队列与状态恢复 DDL（2.1.73 批次，dsh-superagent 对照 P0）
-- 内容：三张新表
--   dbo.sys_effect          持久效果队（(tenant_id,kind,dedup_key) 活跃行合并、
--                           attempts/next_run_at 退避重试、later=暂缓不计失败）
--   dbo.chat_inflight_shadow 在飞互斥影子行（acquire 写 / release 删，尽力而为；
--                           重启扫描旧 run_token 行 → 审计上报中断后清理）
--   dbo.chat_batch_resume   read_local_file 批量/单文件自动续读游标落库
--                           （进程内 dict 的持久替身，TTL 900s 同口径，重启不丢）
-- 口径：幂等（对象已存在则跳过）；本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[055-DDL] 运行时效果队列与状态恢复开始执行…';
GO

IF OBJECT_ID(N'dbo.sys_effect', N'U') IS NULL
BEGIN
  CREATE TABLE dbo.sys_effect (
    id           BIGINT IDENTITY(1,1) NOT NULL
      CONSTRAINT PK_sys_effect PRIMARY KEY,
    tenant_id    INT           NOT NULL
      CONSTRAINT DF_sys_effect_tenant DEFAULT (1),
    kind         NVARCHAR(64)  NOT NULL,
    dedup_key    NVARCHAR(128) NOT NULL,
    payload_json NVARCHAR(MAX) NULL,
    status       NVARCHAR(16)  NOT NULL
      CONSTRAINT DF_sys_effect_status DEFAULT (N'pending')
      CONSTRAINT CK_sys_effect_status
        CHECK (status IN (N'pending', N'running', N'done', N'failed', N'later')),
    next_run_at  DATETIME2     NOT NULL
      CONSTRAINT DF_sys_effect_next_run DEFAULT (SYSUTCDATETIME()),
    attempts     INT           NOT NULL
      CONSTRAINT DF_sys_effect_attempts DEFAULT (0),
    max_attempts INT           NOT NULL
      CONSTRAINT DF_sys_effect_max_attempts DEFAULT (3),
    last_error   NVARCHAR(2000) NULL,
    run_token    NVARCHAR(64)  NULL,
    created_at   DATETIME2     NOT NULL
      CONSTRAINT DF_sys_effect_created DEFAULT (SYSUTCDATETIME()),
    updated_at   DATETIME2     NOT NULL
      CONSTRAINT DF_sys_effect_updated DEFAULT (SYSUTCDATETIME()),
    processed_at DATETIME2     NULL
  );
  PRINT N'[055-DDL] dbo.sys_effect 已创建';
END
ELSE
BEGIN
  PRINT N'[055-DDL] dbo.sys_effect 已存在，跳过（幂等）';
END
GO

IF NOT EXISTS (
  SELECT 1 FROM sys.indexes
  WHERE name = N'UQ_sys_effect_active' AND object_id = OBJECT_ID(N'dbo.sys_effect')
)
BEGIN
  -- 活跃行合并语义：同一 (tenant_id, kind, dedup_key) 至多一条 pending/running/later；
  -- done/failed 不占名，可重新入队
  CREATE UNIQUE INDEX UQ_sys_effect_active
    ON dbo.sys_effect (tenant_id, kind, dedup_key)
    WHERE status IN (N'pending', N'running', N'later');
  PRINT N'[055-DDL] UQ_sys_effect_active 过滤唯一索引已创建';
END
GO

IF NOT EXISTS (
  SELECT 1 FROM sys.indexes
  WHERE name = N'IX_sys_effect_claim' AND object_id = OBJECT_ID(N'dbo.sys_effect')
)
BEGIN
  CREATE INDEX IX_sys_effect_claim
    ON dbo.sys_effect (status, next_run_at);
  PRINT N'[055-DDL] IX_sys_effect_claim 认领索引已创建';
END
GO

IF OBJECT_ID(N'dbo.chat_inflight_shadow', N'U') IS NULL
BEGIN
  CREATE TABLE dbo.chat_inflight_shadow (
    session_id BIGINT        NOT NULL
      CONSTRAINT PK_chat_inflight_shadow PRIMARY KEY,
    run_token  NVARCHAR(64)  NOT NULL,
    host       NVARCHAR(128) NULL,
    pid        INT           NULL,
    started_at DATETIME2     NOT NULL
      CONSTRAINT DF_inflight_shadow_started DEFAULT (SYSUTCDATETIME())
  );
  PRINT N'[055-DDL] dbo.chat_inflight_shadow 已创建';
END
ELSE
BEGIN
  PRINT N'[055-DDL] dbo.chat_inflight_shadow 已存在，跳过（幂等）';
END
GO

IF OBJECT_ID(N'dbo.chat_batch_resume', N'U') IS NULL
BEGIN
  CREATE TABLE dbo.chat_batch_resume (
    id           BIGINT IDENTITY(1,1) NOT NULL
      CONSTRAINT PK_chat_batch_resume PRIMARY KEY,
    tenant_id    INT           NOT NULL
      CONSTRAINT DF_batch_resume_tenant DEFAULT (1),
    session_id   BIGINT        NOT NULL,
    key_hash     NVARCHAR(64)  NOT NULL,
    path         NVARCHAR(900) NULL,
    payload_json NVARCHAR(500) NOT NULL,
    expire_at    DATETIME2     NOT NULL,
    updated_at   DATETIME2     NOT NULL
      CONSTRAINT DF_batch_resume_updated DEFAULT (SYSUTCDATETIME())
  );
  PRINT N'[055-DDL] dbo.chat_batch_resume 已创建';
END
ELSE
BEGIN
  PRINT N'[055-DDL] dbo.chat_batch_resume 已存在，跳过（幂等）';
END
GO

IF NOT EXISTS (
  SELECT 1 FROM sys.indexes
  WHERE name = N'UQ_chat_batch_resume_key' AND object_id = OBJECT_ID(N'dbo.chat_batch_resume')
)
BEGIN
  CREATE UNIQUE INDEX UQ_chat_batch_resume_key
    ON dbo.chat_batch_resume (session_id, key_hash);
  PRINT N'[055-DDL] UQ_chat_batch_resume_key 唯一索引已创建';
END
GO

IF NOT EXISTS (
  SELECT 1 FROM sys.indexes
  WHERE name = N'IX_chat_batch_resume_expire' AND object_id = OBJECT_ID(N'dbo.chat_batch_resume')
)
BEGIN
  CREATE INDEX IX_chat_batch_resume_expire
    ON dbo.chat_batch_resume (expire_at);
  PRINT N'[055-DDL] IX_chat_batch_resume_expire 过期清理索引已创建';
END
GO

PRINT N'[055-DDL] 完成。效果队 sys_effect + 在飞影子 chat_inflight_shadow + 续读游标 chat_batch_resume。';
GO
