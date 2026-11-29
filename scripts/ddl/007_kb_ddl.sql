-- ============================================================================
-- M10 Agent 迭代 7 增量 DDL：chat_message.meta_json 扩列
--   + kb_base / kb_doc / kb_chunk / agent_kb_binding 四新表 + 4 索引
-- （对应《任务分解-迭代7》第 5 章终审定稿全量，照抄执行不得自行改动）
-- 目标库：M10AIAgent @ SQL Server 2016 RTM（兼容级别需 >= 130；禁 2017+ 特性）
-- 执行方式：scripts/init_db.py 编排追加执行（pyodbc 按 GO 分批执行，幂等可重复）
--   ※ 请勿用 sqlcmd -i 执行：含 UTF-8 BOM 的 .sql 会静默失败（已知坑 1）
--   ※ 本文件必须保存为「无 BOM 的 UTF-8」
-- 规范：SET XACT_ABORT ON + 显式事务包裹；OBJECT_ID/COL_LENGTH/sys.check_constraints/
--       sys.indexes 守卫可重复执行；命名约束；FK 全 NO ACTION；
--       不改动 001~006 任何语句与既有种子数据；
--       ISJSON 自 SQL Server 2016 起可用（CK_cm_meta / CK_kb_chunk_meta）；
--       2016 兼容性自查见《任务分解-迭代7》§5.6（未用 DROP IF EXISTS/CREATE OR ALTER/
--       STRING_AGG/JSON_TABLE/CONTAINSTABLE）
-- ============================================================================
SET NOCOUNT ON;
PRINT N'[007] 迭代 7 增量 DDL 开始执行（chat_message.meta_json + kb_base/kb_doc/kb_chunk/agent_kb_binding 四表）…';
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

-- ==================== 5.1 chat_message 扩列 meta_json（D7-19，R7-07 留痕载体） ====================

-- RAG 注入事实留痕（kb_hit_count/kb_doc_ids/kb_degraded/kb_latency_ms，助手消息行；
-- 无绑定 agent 恒 NULL 零开销；存量行 NULL 零迁移）
IF COL_LENGTH(N'dbo.chat_message', N'meta_json') IS NULL
  ALTER TABLE dbo.chat_message ADD meta_json NVARCHAR(MAX) NULL;
GO
IF NOT EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = N'CK_cm_meta')
  ALTER TABLE dbo.chat_message ADD CONSTRAINT CK_cm_meta
    CHECK (meta_json IS NULL OR ISJSON(meta_json) = 1);
GO

-- ==================== 5.2 kb_base（R7-02，对齐 PRD §4） ====================

IF OBJECT_ID(N'dbo.kb_base', N'U') IS NULL
CREATE TABLE dbo.kb_base (
  id               INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_kb_base PRIMARY KEY,
  tenant_id        INT NOT NULL CONSTRAINT DF_kb_base_tenant DEFAULT (1),
  name             NVARCHAR(100) NOT NULL,
  description      NVARCHAR(500) NULL,
  embedding_model  NVARCHAR(100) NOT NULL CONSTRAINT DF_kb_base_em DEFAULT (N'bge-m3'), -- 预留：2025 升级/多模型
  status           NVARCHAR(20)  NOT NULL CONSTRAINT DF_kb_base_status DEFAULT (N'active'),
  created_by       INT NULL,
  created_at       DATETIME2(3) NOT NULL CONSTRAINT DF_kb_base_ca DEFAULT (SYSUTCDATETIME()),
  updated_at       DATETIME2(3) NOT NULL CONSTRAINT DF_kb_base_ua DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT UQ_kb_base_tenant_name UNIQUE (tenant_id, name),
  CONSTRAINT CK_kb_base_status CHECK (status IN (N'active', N'disabled'))
);
GO

-- ==================== 5.3 kb_doc（R7-03/R7-04） ====================

IF OBJECT_ID(N'dbo.kb_doc', N'U') IS NULL
CREATE TABLE dbo.kb_doc (
  id               INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_kb_doc PRIMARY KEY,
  tenant_id        INT NOT NULL CONSTRAINT DF_kb_doc_tenant DEFAULT (1),
  base_id          INT NOT NULL CONSTRAINT FK_kb_doc_base REFERENCES dbo.kb_base(id),
  file_name        NVARCHAR(260) NOT NULL,
  file_ext         NVARCHAR(10)  NOT NULL,
  file_size_bytes  BIGINT NOT NULL,
  storage_path     NVARCHAR(500) NOT NULL,               -- 相对 kb_files 根的正斜杠相对路径（D7-20）
  sha256           NVARCHAR(64)  NULL,                   -- 同名重传替换判定辅助（R7-13）
  parse_status     NVARCHAR(20)  NOT NULL CONSTRAINT DF_kb_doc_ps DEFAULT (N'pending'),
  error_summary    NVARCHAR(500) NULL,
  chunk_count      INT NOT NULL CONSTRAINT DF_kb_doc_cc DEFAULT (0),
  uploaded_by      INT NULL,
  created_at       DATETIME2(3) NOT NULL CONSTRAINT DF_kb_doc_ca DEFAULT (SYSUTCDATETIME()),
  updated_at       DATETIME2(3) NOT NULL CONSTRAINT DF_kb_doc_ua DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT CK_kb_doc_ext CHECK (file_ext IN (N'pdf', N'docx', N'xlsx')),
  CONSTRAINT CK_kb_doc_ps CHECK (parse_status IN (N'pending', N'parsing', N'done', N'failed', N'blocked_model'))
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_kb_doc_base_status' AND object_id = OBJECT_ID(N'dbo.kb_doc'))
  CREATE INDEX IX_kb_doc_base_status ON dbo.kb_doc (base_id, parse_status);
GO
-- 拾取队列谓词 (tenant_id, parse_status) 由 IX_kb_doc_base_status 首列 base_id 不覆盖，
-- 管道认领按 parse_status 扫描——行量级小（单库 ≤200），全表扫代价可忽略，不另建索引（终审结论）

-- ==================== 5.4 kb_chunk（R7-04/D7-4，2016 降级路径核心表） ====================

IF OBJECT_ID(N'dbo.kb_chunk', N'U') IS NULL
CREATE TABLE dbo.kb_chunk (
  id               BIGINT IDENTITY(1,1) NOT NULL CONSTRAINT PK_kb_chunk PRIMARY KEY,
  tenant_id        INT NOT NULL CONSTRAINT DF_kb_chunk_tenant DEFAULT (1),
  base_id          INT NOT NULL,                          -- 冗余：预过滤免 JOIN（D7-21）
  doc_id           INT NOT NULL CONSTRAINT FK_kb_chunk_doc REFERENCES dbo.kb_doc(id),
  seq              INT NOT NULL,                          -- 文档内序号 1 起连续（D7-11；kb_chunker 落地口径，2026-09-01 勘误：原注释「0 起」滞后）
  content          NVARCHAR(MAX) NOT NULL,
  token_count      INT NOT NULL,                          -- est_tokens 标尺（D7-11，平台统一口径）
  embedding        VARBINARY(MAX) NULL,                   -- L2 归一化 float32×1024 小端=4096 字节；NULL=未嵌入
  meta_json        NVARCHAR(MAX) NULL,                    -- {"page":3}/{"sheet":"...","row_start":12}/{"para_start":5}
  created_at       DATETIME2(3) NOT NULL CONSTRAINT DF_kb_chunk_ca DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT UQ_kb_chunk_doc_seq UNIQUE (doc_id, seq),
  CONSTRAINT CK_kb_chunk_meta CHECK (meta_json IS NULL OR ISJSON(meta_json) = 1)
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_kb_chunk_prefilter' AND object_id = OBJECT_ID(N'dbo.kb_chunk'))
  CREATE INDEX IX_kb_chunk_prefilter ON dbo.kb_chunk (base_id, doc_id);   -- 元数据预过滤核心索引（D7-21⑤）
GO

-- ==================== 5.5 agent_kb_binding（R7-06） ====================

IF OBJECT_ID(N'dbo.agent_kb_binding', N'U') IS NULL
CREATE TABLE dbo.agent_kb_binding (
  id               INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_agent_kb_binding PRIMARY KEY,
  tenant_id        INT NOT NULL CONSTRAINT DF_akb_tenant DEFAULT (1),
  agent_id         INT NOT NULL CONSTRAINT FK_akb_agent REFERENCES dbo.agent(id),
  base_id          INT NOT NULL CONSTRAINT FK_akb_base REFERENCES dbo.kb_base(id),
  created_by       INT NULL,
  created_at       DATETIME2(3) NOT NULL CONSTRAINT DF_akb_ca DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT UQ_akb_agent_base UNIQUE (agent_id, base_id)
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_akb_base' AND object_id = OBJECT_ID(N'dbo.agent_kb_binding'))
  CREATE INDEX IX_akb_base ON dbo.agent_kb_binding (base_id);        -- 按库查绑定列表/删库 40902 前置计数
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_akb_agent' AND object_id = OBJECT_ID(N'dbo.agent_kb_binding'))
  CREATE INDEX IX_akb_agent ON dbo.agent_kb_binding (agent_id);      -- 对话注入按 agent 反查绑定库（每轮会话热路径）
GO

COMMIT;
GO

PRINT N'[007] 迭代 7 增量 DDL 执行完成（幂等守卫，可重复执行；1 扩列+1 CHECK + 4 新表 + 4 索引）';
GO
