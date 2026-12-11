ALTER TABLE app_entry ADD display_name NVARCHAR(100) NULL;
ALTER TABLE app_entry ADD icon_svg TEXT NULL;
ALTER TABLE app_entry ADD welcome_prompt NVARCHAR(500) NULL;
ALTER TABLE app_entry ADD preset_prompts_json TEXT NULL;
ALTER TABLE app_entry ADD tools_enabled BIT NOT NULL
    CONSTRAINT DF_ae_tools_enabled DEFAULT (1);
ALTER TABLE chat_session ADD [source] NVARCHAR(20) NOT NULL
    CONSTRAINT DF_cs_source DEFAULT ('user');
CREATE TABLE IF NOT EXISTS job_task (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id        INT NOT NULL CONSTRAINT DF_jt_tenant DEFAULT (1),
  name             NVARCHAR(100) NOT NULL,
  agent_code       NVARCHAR(64) NOT NULL,                              
  app_entry_id     INT NULL,                                             
  input_text       NVARCHAR(4000) NOT NULL,
  schedule_type    NVARCHAR(20) NOT NULL,
  schedule_json    NVARCHAR(500) NOT NULL,                               
  enabled          BIT NOT NULL CONSTRAINT DF_jt_enabled DEFAULT (1),
  owner_user_id    INT NOT NULL,
  disabled_reason  NVARCHAR(50) NULL,                                    
  last_run_at      DATETIME2(3) NULL,
  next_run_at      DATETIME2(3) NULL,                                    
  created_at       DATETIME2(3) NOT NULL CONSTRAINT DF_jt_ca DEFAULT (CURRENT_TIMESTAMP),
  updated_at       DATETIME2(3) NOT NULL CONSTRAINT DF_jt_ua DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT CK_jt_sched_type CHECK (schedule_type IN ('interval_hours', 'daily', 'weekly')),
  CONSTRAINT CK_jt_sched_json CHECK (json_valid(schedule_json) = 1),
  CONSTRAINT FK_jt_entry FOREIGN KEY (app_entry_id) REFERENCES app_entry (id),
  CONSTRAINT FK_jt_owner FOREIGN KEY (owner_user_id) REFERENCES sys_user (id)
);
CREATE INDEX IF NOT EXISTS IX_jt_owner ON job_task (tenant_id, owner_user_id, enabled);
CREATE INDEX IF NOT EXISTS IX_jt_nextrun ON job_task (enabled, next_run_at);
CREATE TABLE IF NOT EXISTS task_run (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id      INT NOT NULL CONSTRAINT DF_tr_tenant DEFAULT (1),
  job_task_id    INT NOT NULL,                          
  session_id     BIGINT NULL,                           
  [status]       NVARCHAR(20) NOT NULL,
  error_summary  NVARCHAR(500) NULL,
  tokens_in      INT NULL,
  tokens_out     INT NULL,
  latency_ms     INT NULL,
  artifact_count INT NULL,
  [trigger]      NVARCHAR(20) NOT NULL,
  started_at     DATETIME2(3) NOT NULL CONSTRAINT DF_tr_start DEFAULT (CURRENT_TIMESTAMP),
  finished_at    DATETIME2(3) NULL,
  CONSTRAINT CK_tr_status  CHECK ([status] IN ('running', 'success', 'error', 'timeout', 'missed')),
  CONSTRAINT CK_tr_trigger CHECK ([trigger] IN ('schedule', 'manual'))
);
CREATE INDEX IF NOT EXISTS IX_tr_task ON task_run (job_task_id, started_at DESC);
CREATE TABLE IF NOT EXISTS apscheduler_jobs (
  id            NVARCHAR(191) NOT NULL CONSTRAINT PK_apscheduler_jobs PRIMARY KEY,
  next_run_time FLOAT(53) NULL,
  job_state     BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS IX_aj_next_run_time ON apscheduler_jobs (next_run_time);
