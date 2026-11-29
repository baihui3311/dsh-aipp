-- ============================================================================
-- M10 Agent 迭代 4 增量 DDL：sql_template + artifact 新表
--   + llm_call_log.round_no 扩列 + datasource_view.sensitive_json 扩列
-- （对应《任务分解-迭代4》第 5 章全量，照抄执行不得自行改动）
-- 目标库：M10AIAgent @ SQL Server 2016 RTM（兼容级别需 >= 130；禁 2017+ 特性）
-- 执行方式：scripts/init_db.py 编排追加执行（pyodbc 按 GO 分批执行，幂等可重复）
--   ※ 请勿用 sqlcmd -i 执行：含 UTF-8 BOM 的 .sql 会静默失败（已知坑 1）
--   ※ 本文件必须保存为「无 BOM 的 UTF-8」
-- 规范：SET XACT_ABORT ON + 显式事务包裹；OBJECT_ID/COL_LENGTH/sys.indexes 守卫
--       可重复执行；ALTER 带命名 DEFAULT；全部命名约束；FK 全部 NO ACTION；
--       不改动 001/002/003 任何语句与既有种子数据
-- ============================================================================
SET NOCOUNT ON;
PRINT N'[004] 迭代 4 增量 DDL 开始执行（sql_template + artifact + 2 扩列）…';
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

-- ==================== 5.1 sql_template（新表，R4-08/D2） ====================

-- SQL 模板注册表（命名参数化查询；admin 在数据源页注册，LLM 经 run_template 消费）
IF OBJECT_ID(N'dbo.sql_template', N'U') IS NULL
CREATE TABLE dbo.sql_template (
  id            INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_sql_template PRIMARY KEY,
  tenant_id     INT NOT NULL CONSTRAINT DF_tpl_tenant DEFAULT (1),
  datasource_id INT NOT NULL,
  code          NVARCHAR(64)  NOT NULL,                 -- ^[a-z0-9-]{2,64}$，保存后不可改（应用层校验）
  name          NVARCHAR(128) NOT NULL,                 -- 中文名
  description   NVARCHAR(500) NULL,                     -- 用途说明（≤200 字，作为工具描述下发 LLM，PRD 5.3）
  sql_text      NVARCHAR(MAX) NOT NULL,                 -- 仅 SELECT/WITH 起始单语句，@name 命名占位
  params_json   NVARCHAR(MAX) NOT NULL,                 -- [{name,type,required,pattern?,example?}]（D4-9④）
  status        NVARCHAR(20)  NOT NULL CONSTRAINT DF_tpl_status DEFAULT (N'active'),
  created_by    INT NULL,
  created_at    DATETIME2(3) NOT NULL CONSTRAINT DF_tpl_ca DEFAULT (SYSUTCDATETIME()),
  updated_at    DATETIME2(3) NOT NULL CONSTRAINT DF_tpl_ua DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT UQ_sql_template_code UNIQUE (datasource_id, code),
  CONSTRAINT FK_tpl_ds   FOREIGN KEY (datasource_id) REFERENCES dbo.datasource (id),
  CONSTRAINT FK_tpl_user FOREIGN KEY (created_by) REFERENCES dbo.sys_user (id),
  CONSTRAINT CK_tpl_status CHECK (status IN (N'active', N'disabled')),
  CONSTRAINT CK_tpl_params CHECK (ISJSON(params_json) = 1)
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_tpl_ds' AND object_id = OBJECT_ID(N'dbo.sql_template'))
  CREATE INDEX IX_tpl_ds ON dbo.sql_template (datasource_id, status);
GO
-- 红线：sql_text 仅经注册五道关（D4-9）后方可入库；执行一律参数绑定（D4-10），
-- 任何代码路径不得对 sql_text 做值级字符串拼接

-- ==================== 5.2 artifact（新表，R4-04/D4/V1.6 §7 口径；拍板②行数据内嵌） ====================

-- 结构化产物表（本期仅 data_table 一种；行数据内嵌 meta_json，storage_key 预留置空）
IF OBJECT_ID(N'dbo.artifact', N'U') IS NULL
CREATE TABLE dbo.artifact (
  id           BIGINT IDENTITY(1,1) NOT NULL CONSTRAINT PK_artifact PRIMARY KEY,
  tenant_id    INT NOT NULL CONSTRAINT DF_art_tenant DEFAULT (1),
  session_id   BIGINT NOT NULL,                         -- 归属校验经 session → user（D4-8）
  message_id   BIGINT NULL,                             -- 终态回填（D4-6④：工具成功先插、assistant 落库后回填）
  kind         NVARCHAR(20)  NOT NULL CONSTRAINT DF_art_kind DEFAULT (N'data_table'),
  title        NVARCHAR(200) NOT NULL,                  -- 表格标题=视图/模板中文名
  storage_key  NVARCHAR(500) NULL,                      -- 预留（图表/大产物期启用），本期一律 NULL（拍板②）
  rows_count   INT NOT NULL CONSTRAINT DF_art_rc DEFAULT (0),
  truncated    BIT NOT NULL CONSTRAINT DF_art_trunc DEFAULT (0),   -- 比较一律 == True（踩坑顺延）
  meta_json    NVARCHAR(MAX) NOT NULL,                  -- {"columns":[{name,data_type}],"rows":[[...]]}（≤100 行）
  created_by   INT NULL,
  created_at   DATETIME2(3) NOT NULL CONSTRAINT DF_art_ca DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT FK_art_session FOREIGN KEY (session_id) REFERENCES dbo.chat_session (id),
  CONSTRAINT FK_art_message FOREIGN KEY (message_id) REFERENCES dbo.chat_message (id),
  CONSTRAINT FK_art_creator FOREIGN KEY (created_by) REFERENCES dbo.sys_user (id),
  CONSTRAINT CK_art_kind CHECK (kind IN (N'data_table', N'chart', N'report', N'file')),  -- 枚举预留（D4-14）
  CONSTRAINT CK_art_meta CHECK (ISJSON(meta_json) = 1)
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_art_session' AND object_id = OBJECT_ID(N'dbo.artifact'))
  CREATE INDEX IX_art_session ON dbo.artifact (session_id);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_art_message' AND object_id = OBJECT_ID(N'dbo.artifact'))
  CREATE INDEX IX_art_message ON dbo.artifact (message_id);
GO
-- 级联口径：FK 全 NO ACTION（项目统一口径）；会话软删不级联（用户拍板①顺延），
-- artifact 随消息物理保留；message_id 可 NULL 的窗口仅为流进行中，终态必回填

-- ============ 5.3 llm_call_log 扩列 round_no（D4-13）+ datasource_view 扩列 sensitive_json（R4-14 P2 预留） ============

-- 工具循环轮次（同一 message 下 round_no 1..N；既有行 DEFAULT 1 语义恰为单轮，无回填成本）
IF COL_LENGTH(N'dbo.llm_call_log', N'round_no') IS NULL
  ALTER TABLE dbo.llm_call_log ADD round_no INT NOT NULL CONSTRAINT DF_lcl_round DEFAULT (1);
GO
-- 列级敏感标记能力预留（本期仅表结构，不启用；真敏感列治理随业务期行级权限一并落地，D3）
IF COL_LENGTH(N'dbo.datasource_view', N'sensitive_json') IS NULL
  ALTER TABLE dbo.datasource_view ADD sensitive_json NVARCHAR(MAX) NULL;
GO
IF NOT EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = N'CK_dsv_sensitive')
  ALTER TABLE dbo.datasource_view ADD CONSTRAINT CK_dsv_sensitive
    CHECK (sensitive_json IS NULL OR ISJSON(sensitive_json) = 1);
GO

COMMIT;
GO

PRINT N'[004] 迭代 4 增量 DDL 执行完成';
GO
