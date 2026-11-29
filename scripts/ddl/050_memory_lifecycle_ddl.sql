-- ============================================================================
-- M10 Agent 记忆生命周期 DDL（2.1.47 批次，Codex memories 对照五特性②反馈闭环）
-- 内容：chat_memory 表加三列
--   usage_count  INT NOT NULL DEFAULT 0  — 记忆被检索命中次数（preload 注入与
--       recall_memory 工具命中均 +1，chat_memory_service.recall 单点累加），
--       供管理面板排序与整合/淘汰决策（Codex usage_count 同语义）
--   last_used_at DATETIME2(3) NULL       — 最近命中时间（NULL=从未被命中）
--   is_active    BIT NOT NULL DEFAULT 1  — 存活位：0=已删除/已被整合合并（软删
--       墓碑，保留审计可查），检索/面板/整合候选一律过滤 is_active=1
-- 口径：幂等（列已存在则跳过）；本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[050-DDL] 记忆生命周期三列开始执行（chat_memory.usage_count/last_used_at/is_active）…';
GO

IF COL_LENGTH(N'dbo.chat_memory', N'usage_count') IS NULL
BEGIN
  ALTER TABLE dbo.chat_memory
    ADD usage_count INT NOT NULL CONSTRAINT DF_chat_memory_usagecnt DEFAULT (0);
  PRINT N'[050-DDL] chat_memory.usage_count 已添加（INT NOT NULL DEFAULT 0）';
END
ELSE
BEGIN
  PRINT N'[050-DDL] chat_memory.usage_count 已存在，跳过（幂等）';
END
GO

IF COL_LENGTH(N'dbo.chat_memory', N'last_used_at') IS NULL
BEGIN
  ALTER TABLE dbo.chat_memory
    ADD last_used_at DATETIME2(3) NULL;
  PRINT N'[050-DDL] chat_memory.last_used_at 已添加（DATETIME2(3) NULL）';
END
ELSE
BEGIN
  PRINT N'[050-DDL] chat_memory.last_used_at 已存在，跳过（幂等）';
END
GO

IF COL_LENGTH(N'dbo.chat_memory', N'is_active') IS NULL
BEGIN
  ALTER TABLE dbo.chat_memory
    ADD is_active BIT NOT NULL CONSTRAINT DF_chat_memory_isactive DEFAULT (1);
  PRINT N'[050-DDL] chat_memory.is_active 已添加（BIT NOT NULL DEFAULT 1）';
END
ELSE
BEGIN
  PRINT N'[050-DDL] chat_memory.is_active 已存在，跳过（幂等）';
END
GO

PRINT N'[050-DDL] 完成。记忆生命周期=命中计数 + 软删墓碑（检索/面板/整合过滤 is_active=1）。';
GO
