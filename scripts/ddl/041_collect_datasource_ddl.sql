-- 041：采集任务按数据权限采集（job_task.datasource_id 弱引用扩列）
-- 口径：collect 任务 view_id/datasource_id 选填二选一——
--   选视图 = 定点采集该视图（原行为）；
--   选数据源不选视图 = 按数据权限闸（datasource:read 或 021 使用授权）遍历该
--   数据源全部 active 视图逐个推数据文件；
--   都不选 = 仅刷新 webapp.updated_at 版本水位，不推数据。
-- datasource_id 弱引用不建 FK（与 view_id/webapp_id 同口径，018 约定）。

IF COL_LENGTH(N'dbo.job_task', N'datasource_id') IS NULL
BEGIN
  ALTER TABLE dbo.job_task ADD datasource_id INT NULL;
  PRINT N'[041] job_task.datasource_id 已添加（INT NULL，弱引用）';
END
ELSE
  PRINT N'[041] 跳过：job_task.datasource_id 已存在（幂等）';
GO

PRINT N'[041] 采集任务按数据权限采集 DDL 执行完成（幂等，可重复执行）';
GO
