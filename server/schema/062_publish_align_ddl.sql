-- 062_publish_align_ddl.sql（幂等）：发布域代码依赖对齐（0.1.23 现场报告 P0-4/P0-5）
-- 代码写入路径依赖以下表/列；schema 转换集此前缺失，全新安装后「带数据快照的发布」必 500。
-- ALTER TABLE ADD COLUMN 无法幂等——列级补齐由 server/index.js bootstrapDb 程序化执行
-- （PRAGMA 探测缺列再 ALTER）；本文件只承载可幂等的 CREATE TABLE IF NOT EXISTS。

CREATE TABLE IF NOT EXISTS publish_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id INT NOT NULL DEFAULT 1,
  entry_id INT NOT NULL,
  action NVARCHAR(20) NOT NULL,
  actor NVARCHAR(20) NULL,
  detail_json TEXT NULL,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS tool_call_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id INT NOT NULL DEFAULT 1,
  tool NVARCHAR(50) NOT NULL,
  ok BIT NOT NULL DEFAULT 1,
  ms INT NOT NULL DEFAULT 0,
  source NVARCHAR(20) NULL,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS api_sync_job (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id INT DEFAULT 1,
  datasource_id INTEGER NOT NULL,
  code TEXT NOT NULL,
  name TEXT NOT NULL,
  description TEXT,
  path TEXT NOT NULL,
  query_json TEXT,
  rows_path TEXT,
  page_mode TEXT NOT NULL DEFAULT 'none',
  page_param_json TEXT,
  target_table TEXT NOT NULL,
  columns_json TEXT,
  write_mode TEXT NOT NULL DEFAULT 'replace',
  pk_columns TEXT,
  watermark_column TEXT,
  watermark_value TEXT,
  empty_protect INTEGER NOT NULL DEFAULT 1,
  max_rows INTEGER NOT NULL DEFAULT 50000,
  interval_minutes INTEGER NOT NULL DEFAULT 60,
  enabled INTEGER NOT NULL DEFAULT 1,
  last_run_at DATETIME,
  last_status TEXT,
  last_error TEXT,
  last_rows INTEGER,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  method TEXT NOT NULL DEFAULT 'GET',
  body_json TEXT,
  CONSTRAINT UQ_api_sync_job UNIQUE (tenant_id, code)
);

CREATE TABLE IF NOT EXISTS api_sync_run (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id INT DEFAULT 1,
  job_id BIGINT,
  job_code TEXT,
  conn_name TEXT,
  trigger TEXT,
  started_at DATETIME,
  finished_at DATETIME,
  duration_ms INTEGER,
  http_status INTEGER,
  pages_fetched INTEGER,
  rows_fetched INTEGER,
  rows_written INTEGER,
  truncated INTEGER DEFAULT 0,
  status TEXT,
  error TEXT,
  url_redacted TEXT,
  target_table TEXT,
  schema_drift INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS webapp_refresh_task (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id INTEGER NOT NULL DEFAULT 1,
  webapp_id INTEGER NOT NULL,
  datasource_id INTEGER NOT NULL,
  sql TEXT NOT NULL,
  interval_minutes INTEGER NOT NULL DEFAULT 60,
  enabled INTEGER NOT NULL DEFAULT 1,
  row_limit INTEGER NOT NULL DEFAULT 500,
  last_run_at DATETIME,
  last_status NVARCHAR(20),
  last_error TEXT,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS datasource_grant (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id INT DEFAULT 1,
  datasource_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL DEFAULT 1,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS datasource_table_reg (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id INT DEFAULT 1,
  datasource_id INTEGER NOT NULL,
  table_name TEXT NOT NULL,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
