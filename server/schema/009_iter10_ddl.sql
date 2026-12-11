CREATE TABLE IF NOT EXISTS sys_dept (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id      INT NOT NULL CONSTRAINT DF_sys_dept_tenant DEFAULT (1),
  parent_id      INT NULL CONSTRAINT FK_sys_dept_parent REFERENCES sys_dept(id),
  code           NVARCHAR(50)  NOT NULL,
  name           NVARCHAR(100) NOT NULL,
  sort           INT NOT NULL CONSTRAINT DF_sys_dept_sort DEFAULT (0),
  leader_user_id INT NULL,                     
  status         NVARCHAR(20)  NOT NULL CONSTRAINT DF_sys_dept_status DEFAULT ('active'),
  created_at     DATETIME2(3)  NOT NULL CONSTRAINT DF_sys_dept_ca DEFAULT (CURRENT_TIMESTAMP),
  updated_at     DATETIME2(3)  NOT NULL CONSTRAINT DF_sys_dept_ua DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT UQ_sys_dept_code UNIQUE (tenant_id, code),
  CONSTRAINT CK_sys_dept_status CHECK (status IN ('active', 'disabled'))
);
CREATE INDEX IF NOT EXISTS IX_sys_dept_parent ON sys_dept (parent_id);
CREATE TABLE IF NOT EXISTS skill (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id        INT NOT NULL CONSTRAINT DF_skill_tenant DEFAULT (1),
  code             NVARCHAR(50)  NOT NULL,
  name             NVARCHAR(100) NOT NULL,
  version          NVARCHAR(20)  NOT NULL CONSTRAINT DF_skill_ver DEFAULT ('1.0.0'),
  description      NVARCHAR(500) NULL,
  triggers_json    TEXT NULL,
  source           NVARCHAR(20)  NOT NULL,                  
  install_path     NVARCHAR(300) NOT NULL,                  
  has_scripts      BIT NOT NULL CONSTRAINT DF_skill_hs DEFAULT (0),
  scan_report_json TEXT NULL,
  review_status    NVARCHAR(20)  NOT NULL CONSTRAINT DF_skill_rs DEFAULT ('pending'),
  reviewed_by      INT NULL,
  reviewed_at      DATETIME2(3)  NULL,
  status           NVARCHAR(20)  NOT NULL CONSTRAINT DF_skill_status DEFAULT ('disabled'),
  created_by       INT NULL,
  created_at       DATETIME2(3)  NOT NULL CONSTRAINT DF_skill_ca DEFAULT (CURRENT_TIMESTAMP),
  updated_at       DATETIME2(3)  NOT NULL CONSTRAINT DF_skill_ua DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT UQ_skill_code_ver UNIQUE (tenant_id, code, version),
  CONSTRAINT CK_skill_source CHECK (source IN ('upload', 'dialog', 'market')),
  CONSTRAINT CK_skill_review CHECK (review_status IN ('pending', 'approved', 'rejected')),
  CONSTRAINT CK_skill_status CHECK (status IN ('enabled', 'disabled')),
  CONSTRAINT CK_skill_triggers CHECK (triggers_json IS NULL OR json_valid(triggers_json) = 1),
  CONSTRAINT CK_skill_scan CHECK (scan_report_json IS NULL OR json_valid(scan_report_json) = 1)
);
CREATE TABLE IF NOT EXISTS agent_skill_binding (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id  INT NOT NULL CONSTRAINT DF_asb_tenant DEFAULT (1),
  agent_id   INT NOT NULL CONSTRAINT FK_asb_agent REFERENCES agent(id),
  skill_id   INT NOT NULL CONSTRAINT FK_asb_skill REFERENCES skill(id),
  created_by INT NULL,
  created_at DATETIME2(3) NOT NULL CONSTRAINT DF_asb_ca DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT UQ_asb_agent_skill UNIQUE (agent_id, skill_id)
);
CREATE INDEX IF NOT EXISTS IX_asb_skill ON agent_skill_binding (skill_id);
CREATE TABLE IF NOT EXISTS write_command (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id        INT NOT NULL CONSTRAINT DF_wc_tenant DEFAULT (1),
  command_id       NVARCHAR(64)  NOT NULL,
  scene_code       NVARCHAR(50)  NOT NULL,               
  agent_code       NVARCHAR(50)  NULL,
  session_id       BIGINT NULL CONSTRAINT FK_wc_session REFERENCES chat_session(id),  
  draft_json       TEXT NOT NULL,               
  status           NVARCHAR(20)  NOT NULL CONSTRAINT DF_wc_status DEFAULT ('draft'),
  idempotency_key  NVARCHAR(64)  NOT NULL,
  created_by       INT NOT NULL,
  confirm_by       INT NULL,
  confirm_at       DATETIME2(3)  NULL,
  executed_at      DATETIME2(3)  NULL,
  result_json      TEXT NULL,
  expire_at        DATETIME2(3)  NULL,
  created_at       DATETIME2(3)  NOT NULL CONSTRAINT DF_wc_ca DEFAULT (CURRENT_TIMESTAMP),
  updated_at       DATETIME2(3)  NOT NULL CONSTRAINT DF_wc_ua DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT UQ_wc_command_id UNIQUE (command_id),
  CONSTRAINT UQ_wc_idempotency UNIQUE (idempotency_key),
  CONSTRAINT CK_wc_status CHECK (status IN ('draft', 'confirmed', 'executed', 'failed', 'cancelled')),
  CONSTRAINT CK_wc_draft CHECK (json_valid(draft_json) = 1),
  CONSTRAINT CK_wc_result CHECK (result_json IS NULL OR json_valid(result_json) = 1)
);
CREATE INDEX IF NOT EXISTS IX_wc_expire_scan ON write_command (status, expire_at);
CREATE INDEX IF NOT EXISTS IX_wc_session ON write_command (session_id);
CREATE TABLE IF NOT EXISTS demo_write_target (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id     INT NOT NULL CONSTRAINT DF_dwt_tenant DEFAULT (1),
  work_order_no NVARCHAR(50)  NOT NULL,
  qty           DECIMAL(18,4) NOT NULL,
  remark        NVARCHAR(200) NULL,
  created_by    INT NULL,
  created_at    DATETIME2(3) NOT NULL CONSTRAINT DF_dwt_ca DEFAULT (CURRENT_TIMESTAMP)
);
CREATE TABLE IF NOT EXISTS sys_config (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id   INT NOT NULL CONSTRAINT DF_sys_config_tenant DEFAULT (1),
  group_code  NVARCHAR(50)  NOT NULL,
  cfg_key     NVARCHAR(100) NOT NULL,
  cfg_value   TEXT NOT NULL,
  value_type  NVARCHAR(20)  NOT NULL CONSTRAINT DF_sys_config_vt DEFAULT ('string'),
  description NVARCHAR(300) NULL,
  updated_by  INT NULL,
  updated_at  DATETIME2(3) NOT NULL CONSTRAINT DF_sys_config_ua DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT UQ_sys_config_key UNIQUE (tenant_id, group_code, cfg_key),
  CONSTRAINT CK_sys_config_vt CHECK (value_type IN ('string', 'int', 'bool', 'json'))
);
CREATE TABLE IF NOT EXISTS mcp_server (
  id                  INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id           INT NOT NULL CONSTRAINT DF_mcp_tenant DEFAULT (1),
  code                NVARCHAR(50)  NOT NULL,
  name                NVARCHAR(100) NOT NULL,
  endpoint            NVARCHAR(300) NOT NULL,
  auth_json_encrypted TEXT NULL,              
  status              NVARCHAR(20)  NOT NULL CONSTRAINT DF_mcp_status DEFAULT ('unconfigured'),
  last_test_at        DATETIME2(3)  NULL,
  last_error          NVARCHAR(500) NULL,
  tools_json          TEXT NULL,              
  created_at          DATETIME2(3)  NOT NULL CONSTRAINT DF_mcp_ca DEFAULT (CURRENT_TIMESTAMP),
  updated_at          DATETIME2(3)  NOT NULL CONSTRAINT DF_mcp_ua DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT UQ_mcp_server_code UNIQUE (tenant_id, code),
  CONSTRAINT CK_mcp_status CHECK (status IN ('unconfigured', 'connected', 'error')),
  CONSTRAINT CK_mcp_tools CHECK (tools_json IS NULL OR json_valid(tools_json) = 1)
);
CREATE TABLE IF NOT EXISTS api_key (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id    INT NOT NULL CONSTRAINT DF_api_key_tenant DEFAULT (1),
  name         NVARCHAR(100) NOT NULL,
  key_prefix   NVARCHAR(12)  NOT NULL,                 
  key_hash     NVARCHAR(128) NOT NULL,                 
  scope_json   TEXT NOT NULL,                 
  expire_at    DATETIME2(3)  NULL,
  status       NVARCHAR(20)  NOT NULL CONSTRAINT DF_api_key_status DEFAULT ('active'),
  last_used_at DATETIME2(3)  NULL,
  call_count   BIGINT NOT NULL CONSTRAINT DF_api_key_cc DEFAULT (0),
  created_by   INT NOT NULL,
  created_at   DATETIME2(3)  NOT NULL CONSTRAINT DF_api_key_ca DEFAULT (CURRENT_TIMESTAMP),
  revoked_at   DATETIME2(3)  NULL,
  revoked_by   INT NULL,
  CONSTRAINT UQ_api_key_name UNIQUE (tenant_id, name),        
  CONSTRAINT UQ_api_key_hash UNIQUE (key_hash),
  CONSTRAINT CK_api_key_status CHECK (status IN ('active', 'revoked')),
  CONSTRAINT CK_api_key_scope CHECK (json_valid(scope_json) = 1)
);
CREATE TABLE IF NOT EXISTS plugin (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id     INT NOT NULL CONSTRAINT DF_plugin_tenant DEFAULT (1),
  code          NVARCHAR(50)  NOT NULL,
  name          NVARCHAR(100) NOT NULL,
  version       NVARCHAR(20)  NOT NULL CONSTRAINT DF_plugin_ver DEFAULT ('1.0.0'),
  manifest_json TEXT NOT NULL,                
  install_path  NVARCHAR(300) NOT NULL,                
  status        NVARCHAR(20)  NOT NULL CONSTRAINT DF_plugin_status DEFAULT ('installed'),
  created_by    INT NULL,
  created_at    DATETIME2(3)  NOT NULL CONSTRAINT DF_plugin_ca DEFAULT (CURRENT_TIMESTAMP),
  updated_at    DATETIME2(3)  NOT NULL CONSTRAINT DF_plugin_ua DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT UQ_plugin_code_ver UNIQUE (tenant_id, code, version),
  CONSTRAINT CK_plugin_status CHECK (status IN ('installed', 'enabled', 'disabled', 'uninstalled')),
  CONSTRAINT CK_plugin_manifest CHECK (json_valid(manifest_json) = 1)
);
CREATE TABLE IF NOT EXISTS expert (
  id                INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id         INT NOT NULL CONSTRAINT DF_expert_tenant DEFAULT (1),
  code              NVARCHAR(50)  NOT NULL,
  name              NVARCHAR(100) NOT NULL,
  persona_json      TEXT NOT NULL,            
  system_prompt     TEXT NOT NULL,
  model_name        NVARCHAR(100) NULL,                
  model_params_json TEXT NULL,
  kb_base_id        INT NULL CONSTRAINT FK_expert_kb REFERENCES kb_base(id),
  status            NVARCHAR(20)  NOT NULL CONSTRAINT DF_expert_status DEFAULT ('active'),
  created_by        INT NULL,
  created_at        DATETIME2(3)  NOT NULL CONSTRAINT DF_expert_ca DEFAULT (CURRENT_TIMESTAMP),
  updated_at        DATETIME2(3)  NOT NULL CONSTRAINT DF_expert_ua DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT UQ_expert_code UNIQUE (tenant_id, code),
  CONSTRAINT CK_expert_status CHECK (status IN ('active', 'disabled')),
  CONSTRAINT CK_expert_persona CHECK (json_valid(persona_json) = 1),
  CONSTRAINT CK_expert_params CHECK (model_params_json IS NULL OR json_valid(model_params_json) = 1)
);
CREATE TABLE IF NOT EXISTS expert_skill (
  expert_id INT NOT NULL CONSTRAINT FK_es_expert REFERENCES expert(id),
  skill_id  INT NOT NULL CONSTRAINT FK_es_skill REFERENCES skill(id),
  CONSTRAINT PK_expert_skill PRIMARY KEY (expert_id, skill_id)
);
CREATE INDEX IF NOT EXISTS IX_es_skill ON expert_skill (skill_id);
CREATE TABLE IF NOT EXISTS user_data_scope (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id     INT NOT NULL CONSTRAINT DF_uds_tenant DEFAULT (1),
  user_id       INT NOT NULL CONSTRAINT FK_uds_user REFERENCES sys_user(id),
  datasource_id INT NOT NULL CONSTRAINT FK_uds_ds REFERENCES datasource(id),
  scope_type    NVARCHAR(20)  NOT NULL,                
  scope_json    TEXT NOT NULL,                
  created_by    INT NULL,
  created_at    DATETIME2(3)  NOT NULL CONSTRAINT DF_uds_ca DEFAULT (CURRENT_TIMESTAMP),
  updated_at    DATETIME2(3)  NOT NULL CONSTRAINT DF_uds_ua DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT UQ_user_scope UNIQUE (tenant_id, user_id, datasource_id, scope_type),
  CONSTRAINT CK_uds_type CHECK (scope_type IN ('stock', 'dept')),
  CONSTRAINT CK_uds_scope CHECK (json_valid(scope_json) = 1)
);
CREATE INDEX IF NOT EXISTS IX_uds_ds ON user_data_scope (datasource_id);
ALTER TABLE datasource_view ADD scope_column_json NVARCHAR(500) NULL;
CREATE TABLE IF NOT EXISTS model_channel (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id     INT NOT NULL CONSTRAINT DF_mc_tenant DEFAULT (1),
  code          NVARCHAR(50)  NOT NULL,                
  name          NVARCHAR(100) NOT NULL,
  provider      NVARCHAR(50)  NOT NULL,                
  base_url      NVARCHAR(300) NOT NULL,
  model_name    NVARCHAR(100) NOT NULL,
  key_encrypted TEXT NOT NULL,                
  is_default    BIT NOT NULL CONSTRAINT DF_mc_default DEFAULT (0),
  status        NVARCHAR(20)  NOT NULL CONSTRAINT DF_mc_status DEFAULT ('active'),
  last_test_at  DATETIME2(3)  NULL,
  last_error    NVARCHAR(500) NULL,
  created_at    DATETIME2(3)  NOT NULL CONSTRAINT DF_mc_ca DEFAULT (CURRENT_TIMESTAMP),
  updated_at    DATETIME2(3)  NOT NULL CONSTRAINT DF_mc_ua DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT UQ_model_channel_code UNIQUE (tenant_id, code),
  CONSTRAINT CK_mc_status CHECK (status IN ('active', 'disabled', 'error'))
);
ALTER TABLE agent ADD channel_code NVARCHAR(50) NULL;
ALTER TABLE llm_call_log ADD channel_code NVARCHAR(50) NULL;
ALTER TABLE chat_session ADD expert_id INT NULL;
