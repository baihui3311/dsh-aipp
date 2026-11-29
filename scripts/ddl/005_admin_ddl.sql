-- ============================================================================
-- M10 Agent 迭代 5 增量 DDL：security_policy 新表（列式单行）
--   + sys_user.pwd_changed_at 扩列与回填
-- （对应《任务分解-迭代5》第 5 章全量，照抄执行不得自行改动）
-- 目标库：M10AIAgent @ SQL Server 2016 RTM（兼容级别需 >= 130；禁 2017+ 特性）
-- 执行方式：scripts/init_db.py 编排追加执行（pyodbc 按 GO 分批执行，幂等可重复）
--   ※ 请勿用 sqlcmd -i 执行：含 UTF-8 BOM 的 .sql 会静默失败（已知坑 1）
--   ※ 本文件必须保存为「无 BOM 的 UTF-8」
-- 规范：SET XACT_ABORT ON + 显式事务包裹；OBJECT_ID/COL_LENGTH 守卫可重复执行；
--       ALTER ADD NULL 列；命名 CHECK 区间约束（BETWEEN）；FK 全部 NO ACTION；
--       不改动 001/002/003/004 任何语句与既有种子数据
-- ============================================================================
SET NOCOUNT ON;
PRINT N'[005] 迭代 5 增量 DDL 开始执行（security_policy + sys_user.pwd_changed_at）…';
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

-- ==================== 5.1 security_policy（新表，R5-05/D5-1） ====================

-- 安全策略单行表（列式，主键 tenant_id 天然保证单行；PRD D4：不建通用 config 键值表）
IF OBJECT_ID(N'dbo.security_policy', N'U') IS NULL
CREATE TABLE dbo.security_policy (
  tenant_id             INT NOT NULL CONSTRAINT PK_security_policy PRIMARY KEY,
  pwd_min_length        INT NOT NULL CONSTRAINT DF_secp_minlen DEFAULT (8),
  pwd_require_upper     BIT NOT NULL CONSTRAINT DF_secp_upper  DEFAULT (1),
  pwd_require_lower     BIT NOT NULL CONSTRAINT DF_secp_lower  DEFAULT (1),
  pwd_require_digit     BIT NOT NULL CONSTRAINT DF_secp_digit  DEFAULT (1),
  pwd_history_count     INT NOT NULL CONSTRAINT DF_secp_hist   DEFAULT (0),   -- 预留不启用（PRD D4：启用需 pwd_history 新表，业务期）
  pwd_expire_days       INT NOT NULL CONSTRAINT DF_secp_expire DEFAULT (0),   -- 0=永不过期
  login_fail_threshold  INT NOT NULL CONSTRAINT DF_secp_fail   DEFAULT (5),
  login_lock_seconds    INT NOT NULL CONSTRAINT DF_secp_lock   DEFAULT (600),
  session_retention_days INT NOT NULL CONSTRAINT DF_secp_ret   DEFAULT (30),
  purge_last_run_at     DATETIME2(3) NULL,                                    -- 懒自动时间锚（D5-9）
  updated_by            INT NULL,
  updated_at            DATETIME2(3) NOT NULL CONSTRAINT DF_secp_ua DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT CK_secp_minlen CHECK (pwd_min_length BETWEEN 8 AND 64),
  CONSTRAINT CK_secp_hist   CHECK (pwd_history_count BETWEEN 0 AND 24),
  CONSTRAINT CK_secp_expire CHECK (pwd_expire_days BETWEEN 0 AND 365),
  CONSTRAINT CK_secp_fail   CHECK (login_fail_threshold BETWEEN 3 AND 10),
  CONSTRAINT CK_secp_lock   CHECK (login_lock_seconds BETWEEN 60 AND 3600),
  CONSTRAINT CK_secp_ret    CHECK (session_retention_days BETWEEN 7 AND 365),
  CONSTRAINT FK_secp_editor FOREIGN KEY (updated_by) REFERENCES dbo.sys_user (id)
);
GO
-- 单行语义：应用层只读写 tenant_id=1 一行；PUT 为全字段替换（schemas 全字段校验与 CHECK 同域）

-- ==================== 5.2 sys_user 扩列 pwd_changed_at（R5-06/D5-4） ====================

-- 密码有效期判定锚（D5-4：pwd_expire_days>0 且超期 → 登录成功路径置 must_change_pwd=1）
IF COL_LENGTH(N'dbo.sys_user', N'pwd_changed_at') IS NULL
  ALTER TABLE dbo.sys_user ADD pwd_changed_at DATETIME2(3) NULL;
GO
-- 存量行回填 created_at（幂等：仅回填 NULL 行，重跑零影响）
UPDATE dbo.sys_user SET pwd_changed_at = created_at WHERE pwd_changed_at IS NULL;
GO

-- ==================== 5.3 既有表 / 审计 action 说明（005 不改动，仅记录） ====================
-- audit_log.action NVARCHAR(50) 无 CHECK：本期新 action policy.update / session.purge /
--   audit.export 为应用层约定（D5-16），无需 DDL
-- llm_call_log / audit_log 不补索引（D5-6 抉择，复评阈值已记录）
-- chat_message / artifact 结构不变：清理级联走 DELETE 语句，无级联 FK 变更（NO ACTION 统一口径）

COMMIT;
GO

PRINT N'[005] 迭代 5 增量 DDL 执行完成';
GO
