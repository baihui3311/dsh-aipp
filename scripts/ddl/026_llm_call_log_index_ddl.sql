-- ============================================================
-- 026 llm_call_log 会话索引兜底（codex 对照批次 N+1：resume 回放 token 用量，2026-09-12）
-- 幂等守卫：仅当 llm_call_log 不存在以 session_id 为首键列的索引时才创建。
-- 本机 8100 已有 IX_lcl_session (session_id)（历史批次手工建，ORM 未声明）——
-- 本脚本在其上零操作；干净安装环境缺索引时兜底创建同形状索引。
-- 消费方：session_service._session_usage——GET /chat/sessions/{id}/messages 首屏
-- 按 session_id 查最后一轮 ok 记录（≈当前上下文）+ SUM 累计消耗。
-- 执行（编码红线见部署手册 §5）：sqlcmd -S <server> -U <user> -P <pwd>
--   -d M10AIAgent -f 65001 -i scripts\ddl\026_llm_call_log_index_ddl.sql
-- ============================================================

IF NOT EXISTS (
    SELECT 1
    FROM sys.indexes i
    JOIN sys.index_columns ic
      ON i.object_id = ic.object_id AND i.index_id = ic.index_id AND ic.key_ordinal = 1
    JOIN sys.columns c
      ON ic.object_id = c.object_id AND ic.column_id = c.column_id
    WHERE i.object_id = OBJECT_ID(N'dbo.llm_call_log')
      AND c.name = N'session_id'
)
    CREATE NONCLUSTERED INDEX IX_lcl_session ON dbo.llm_call_log (session_id, status);
ELSE
  PRINT N'[026-DDL] 已存在 session_id 首列索引，跳过（幂等）';
GO

PRINT N'[026-DDL] 完成：llm_call_log 会话维度索引守卫（幂等）';
GO
