-- ============================================================================
-- M10 Agent 迭代 2 增量 DDL：llm_call_log 新表 + chat_message 扩列 + username 合规检查
-- （对应《任务分解-迭代2》第 5 章全量，照抄执行不得自行改动）
-- 目标库：M10AIAgent @ SQL Server 2016 RTM（兼容级别需 >= 130；禁 2017+ 特性）
-- 执行方式：scripts/init_db.py 编排追加执行（pyodbc 按 GO 分批执行，幂等可重复）
--   ※ 请勿用 sqlcmd -i 执行：含 UTF-8 BOM 的 .sql 会静默失败（已知坑 1）
--   ※ 本文件必须保存为「无 BOM 的 UTF-8」
-- 规范：SET XACT_ABORT ON + 显式事务包裹；OBJECT_ID/COL_LENGTH 守卫可重复执行；
--       全部命名约束；不改动 001 任何语句与既有种子数据
-- ============================================================================
SET NOCOUNT ON;
PRINT N'[002] 迭代 2 增量 DDL 开始执行（llm_call_log + chat_message 扩列）…';
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

-- ==================== 5.1 llm_call_log（新表，PRD R2-07/V1.6 §7 口径） ====================

-- LLM 调用计量日志（每次 provider 尝试一行，含重试/回退链）
IF OBJECT_ID(N'dbo.llm_call_log', N'U') IS NULL
CREATE TABLE dbo.llm_call_log (
  id           BIGINT IDENTITY(1,1) NOT NULL CONSTRAINT PK_llm_call_log PRIMARY KEY,
  tenant_id    INT NOT NULL CONSTRAINT DF_lcl_tenant DEFAULT (1),
  user_id      INT NOT NULL,                          -- 发起用户
  session_id   BIGINT NULL,                           -- 所属会话（首轮创建后回填）
  message_id   BIGINT NULL,                           -- 关联 assistant 消息（done 后回填；失败调用为 NULL）
  provider     NVARCHAR(50)  NOT NULL CONSTRAINT DF_lcl_provider DEFAULT (N'deepseek'),
  model        NVARCHAR(100) NOT NULL,                -- 实际调用模型（flash/pro，回退留痕）
  attempt      INT NOT NULL CONSTRAINT DF_lcl_attempt DEFAULT (1),  -- 本次对话内第几次尝试（1/2/3）
  retry_of     BIGINT NULL,                           -- 重试链：指向上一次失败记录 id（首尝试 NULL）
  tokens_in    INT NULL,
  tokens_out   INT NULL,
  estimated    BIT NOT NULL CONSTRAINT DF_lcl_est DEFAULT (0),      -- 1=usage 缺失走字符估算（D2-5）
  latency_ms   INT NULL,                              -- 请求发出→流结束（或出错）毫秒
  status       NVARCHAR(20)  NOT NULL,                -- ok / error
  error_type   NVARCHAR(50)  NULL,                    -- 脱敏枚举：timeout/rate_limited/auth_failed/bad_request/server/unknown
  created_at   DATETIME2(3)  NOT NULL CONSTRAINT DF_lcl_ca DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT FK_lcl_user FOREIGN KEY (user_id) REFERENCES dbo.sys_user (id),
  CONSTRAINT FK_lcl_retry FOREIGN KEY (retry_of) REFERENCES dbo.llm_call_log (id),
  CONSTRAINT CK_lcl_status CHECK (status IN ('ok','error')),
  CONSTRAINT CK_lcl_error_type CHECK (error_type IS NULL OR error_type IN
    ('timeout','rate_limited','auth_failed','bad_request','server','unknown'))
);
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_lcl_created' AND object_id = OBJECT_ID(N'dbo.llm_call_log'))
  CREATE INDEX IX_lcl_created ON dbo.llm_call_log (tenant_id, created_at DESC);
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_lcl_session' AND object_id = OBJECT_ID(N'dbo.llm_call_log'))
  CREATE INDEX IX_lcl_session ON dbo.llm_call_log (session_id);
GO

-- 红线：本表不存 prompt/响应原文、不存 key、不存堆栈；错误细节仅 error_type 枚举（D2-4/PRD R2-05）

-- ==================== 5.2 chat_message 扩列（truncated / model；tokens/latency 迭代 1 已有） ====================

-- 中断标记（"已停止生成"，PRD D1/D2-3）
IF COL_LENGTH(N'dbo.chat_message', N'truncated') IS NULL
  ALTER TABLE dbo.chat_message ADD truncated BIT NOT NULL CONSTRAINT DF_cm_truncated DEFAULT (0);
GO

-- 实际生成模型（回退留痕，admin 调试悬浮数据来源）
IF COL_LENGTH(N'dbo.chat_message', N'model') IS NULL
  ALTER TABLE dbo.chat_message ADD model NVARCHAR(100) NULL;
GO

-- 既有列复述（本期消费不改结构）：tokens_in/tokens_out/latency_ms 001 已建
-- sys_user.token_version 001 已建，本期仅由 change-password 消费，002 不含该列

COMMIT;
GO

-- ==================== 5.3 username 白名单既有数据只读检查（R2-13①，仅打印不修复） ====================
-- 只读检查：不合规用户名清单（应为 0 行；仅打印不修复）
-- 说明：T-SQL 无正则，精确白名单 ^[A-Za-z0-9._-]{2,64}$ 由应用层 pydantic 校验器执行；
-- 本检查覆盖长度/首尾空白/含空格三类主要脏数据形态，结果记入 init_db.py 输出
SELECT id, username FROM dbo.sys_user
WHERE username NOT LIKE REPLICATE('[A-Za-z0-9._-]', 2) + '%'  -- 粗筛占位，精确校验在应用层正则
   OR LEN(username) < 2 OR LEN(username) > 64
   OR username LIKE '% %' OR LTRIM(RTRIM(username)) <> username;
GO
