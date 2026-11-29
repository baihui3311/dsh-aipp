USE [M10AIAgent]; -- 【换库改此行】与 009_iter10_ddl.sql 同库
-- ============================================================================
-- M10 Agent 迭代 10 增量 DDL 回滚脚本（009）
--
-- 用途：反向撤销 009_iter10_ddl.sql 的全部对象（回滚预案）：
--   13 张新表（sys_dept/skill/agent_skill_binding/write_command/demo_write_target/
--   sys_config/mcp_server/api_key/plugin/expert/expert_skill/user_data_scope/
--   model_channel）+ FK_sys_user_dept 约束 + 4 处增量加列
--   （datasource_view.scope_column_json / agent.channel_code /
--     llm_call_log.channel_code / chat_session.expert_id）+ CK_dv_scope_col。
--   6 个索引（IX_sys_dept_parent/IX_asb_skill/IX_wc_expire_scan/IX_wc_session/
--   IX_es_skill/IX_uds_ds）随所在表 DROP 自动消失，无需单独语句。
-- 顺序：按外键依赖倒序——先子孙后祖先（expert_skill/agent_skill_binding 先于
--   skill；FK_sys_user_dept 先于 sys_dept）；仅撤销 009 引入的对象，
--   不触碰 001~008 任何对象与数据（N1）。
-- 警告：DROP TABLE 连同数据一并删除（本回滚无数据归档步骤），执行前自行备份。
-- 幂等可重复执行（OBJECT_ID/sys.foreign_keys/sys.check_constraints/COL_LENGTH 守卫）。
-- 执行方式：DBA 手执（sqlcmd -f 65001，文件须保存为无 BOM 的 UTF-8）。
-- ============================================================================
SET XACT_ABORT ON;
SET NOCOUNT ON;
PRINT N'[009_rollback] 迭代 10 增量 DDL 回滚开始（13 表+1 FK+4 加列）';
GO

BEGIN TRAN;
GO

-- ---- ① 子表（外键指向 drop 集内/外父表，先撤） ----
IF OBJECT_ID(N'dbo.expert_skill', N'U') IS NOT NULL DROP TABLE dbo.expert_skill;
GO
IF OBJECT_ID(N'dbo.agent_skill_binding', N'U') IS NOT NULL DROP TABLE dbo.agent_skill_binding;
GO
IF OBJECT_ID(N'dbo.expert', N'U') IS NOT NULL DROP TABLE dbo.expert;
GO
IF OBJECT_ID(N'dbo.user_data_scope', N'U') IS NOT NULL DROP TABLE dbo.user_data_scope;
GO
IF OBJECT_ID(N'dbo.write_command', N'U') IS NOT NULL DROP TABLE dbo.write_command;
GO
IF OBJECT_ID(N'dbo.demo_write_target', N'U') IS NOT NULL DROP TABLE dbo.demo_write_target;
GO
IF OBJECT_ID(N'dbo.sys_config', N'U') IS NOT NULL DROP TABLE dbo.sys_config;
GO
IF OBJECT_ID(N'dbo.mcp_server', N'U') IS NOT NULL DROP TABLE dbo.mcp_server;
GO
IF OBJECT_ID(N'dbo.api_key', N'U') IS NOT NULL DROP TABLE dbo.api_key;
GO
IF OBJECT_ID(N'dbo.plugin', N'U') IS NOT NULL DROP TABLE dbo.plugin;
GO
IF OBJECT_ID(N'dbo.model_channel', N'U') IS NOT NULL DROP TABLE dbo.model_channel;
GO

-- ---- ② skill（待 expert_skill / agent_skill_binding 撤销后） ----
IF OBJECT_ID(N'dbo.skill', N'U') IS NOT NULL DROP TABLE dbo.skill;
GO

-- ---- ③ sys_user.dept_id 外键约束 → sys_dept ----
IF EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name = N'FK_sys_user_dept')
  ALTER TABLE dbo.sys_user DROP CONSTRAINT FK_sys_user_dept;
GO
IF OBJECT_ID(N'dbo.sys_dept', N'U') IS NOT NULL DROP TABLE dbo.sys_dept;
GO

-- ---- ④ 4 处增量加列（先撤 CHECK 再撤列） ----
IF EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = N'CK_dv_scope_col')
  ALTER TABLE dbo.datasource_view DROP CONSTRAINT CK_dv_scope_col;
GO
IF COL_LENGTH(N'dbo.datasource_view', N'scope_column_json') IS NOT NULL
  ALTER TABLE dbo.datasource_view DROP COLUMN scope_column_json;
GO
IF COL_LENGTH(N'dbo.agent', N'channel_code') IS NOT NULL
  ALTER TABLE dbo.agent DROP COLUMN channel_code;
GO
IF COL_LENGTH(N'dbo.llm_call_log', N'channel_code') IS NOT NULL
  ALTER TABLE dbo.llm_call_log DROP COLUMN channel_code;
GO
IF COL_LENGTH(N'dbo.chat_session', N'expert_id') IS NOT NULL
  ALTER TABLE dbo.chat_session DROP COLUMN expert_id;
GO

COMMIT;
GO

-- ---- ⑤ 终态自检（只读，残留应全为 0） ----
SELECT
  (SELECT COUNT(*) FROM sys.tables WHERE name IN
     (N'sys_dept', N'skill', N'agent_skill_binding', N'write_command',
      N'demo_write_target', N'sys_config', N'mcp_server', N'api_key',
      N'plugin', N'expert', N'expert_skill', N'user_data_scope', N'model_channel'))
    AS residue_tables,
  (SELECT COUNT(*) FROM sys.foreign_keys WHERE name = N'FK_sys_user_dept')
    AS residue_fk,
  (SELECT COUNT(*) FROM sys.check_constraints WHERE name = N'CK_dv_scope_col')
    AS residue_ck,
  (SELECT COUNT(*) FROM sys.columns c JOIN sys.objects o ON o.object_id = c.object_id
     WHERE o.name IN (N'datasource_view', N'agent', N'llm_call_log', N'chat_session')
       AND c.name IN (N'scope_column_json', N'channel_code', N'expert_id'))
    AS residue_cols;
GO
PRINT N'[009_rollback] 回滚完成（不存在则跳过；上表残留计数应全为 0）';
GO
