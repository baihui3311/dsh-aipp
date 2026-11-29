CREATE TABLE IF NOT EXISTS sys_user (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id       INT NOT NULL CONSTRAINT DF_sys_user_tenant DEFAULT (1),
  username        NVARCHAR(64)  NOT NULL,
  pwd_hash        NVARCHAR(128) NOT NULL,               
  name            NVARCHAR(64)  NOT NULL,               
  dept_id         INT NULL,                             
  status          NVARCHAR(20)  NOT NULL CONSTRAINT DF_sys_user_status DEFAULT ('active'),
  must_change_pwd BIT NOT NULL CONSTRAINT DF_sys_user_mcp DEFAULT (1), 
  token_version   INT NOT NULL CONSTRAINT DF_sys_user_tv DEFAULT (0),  
  last_login_at   DATETIME2(3) NULL,
  created_at      DATETIME2(3) NOT NULL CONSTRAINT DF_sys_user_ca DEFAULT (CURRENT_TIMESTAMP),
  updated_at      DATETIME2(3) NOT NULL CONSTRAINT DF_sys_user_ua DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT UQ_sys_user_tenant_username UNIQUE (tenant_id, username),
  CONSTRAINT CK_sys_user_status CHECK (status IN ('active','disabled','pending')) 
);
CREATE TABLE IF NOT EXISTS sys_role (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id   INT NOT NULL CONSTRAINT DF_sys_role_tenant DEFAULT (1),
  code        NVARCHAR(64)  NOT NULL,
  name        NVARCHAR(64)  NOT NULL,
  description NVARCHAR(200) NULL,
  builtin     BIT NOT NULL CONSTRAINT DF_sys_role_builtin DEFAULT (0),  
  created_at  DATETIME2(3) NOT NULL CONSTRAINT DF_sys_role_ca DEFAULT (CURRENT_TIMESTAMP),
  updated_at  DATETIME2(3) NOT NULL CONSTRAINT DF_sys_role_ua DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT UQ_sys_role_tenant_code UNIQUE (tenant_id, code)
);
CREATE TABLE IF NOT EXISTS sys_user_role (
  user_id    INT NOT NULL,
  role_id    INT NOT NULL,
  created_at DATETIME2(3) NOT NULL CONSTRAINT DF_sur_ca DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT PK_sys_user_role PRIMARY KEY (user_id, role_id),
  CONSTRAINT FK_sur_user FOREIGN KEY (user_id) REFERENCES sys_user (id),
  CONSTRAINT FK_sur_role FOREIGN KEY (role_id) REFERENCES sys_role (id)
);
CREATE TABLE IF NOT EXISTS sys_permission (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  code        NVARCHAR(100) NOT NULL,                 
  name        NVARCHAR(64)  NOT NULL,
  type        NVARCHAR(20)  NOT NULL,                 
  parent_id   INT NULL,                               
  description NVARCHAR(200) NULL,
  created_at  DATETIME2(3) NOT NULL CONSTRAINT DF_sp_ca DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT UQ_sys_permission_code UNIQUE (code),
  CONSTRAINT CK_sys_permission_type CHECK (type IN ('menu', 'agent', 'skill', 'datasource', 'write', 'task')),
  CONSTRAINT FK_sp_parent FOREIGN KEY (parent_id) REFERENCES sys_permission (id)
);
CREATE TABLE IF NOT EXISTS sys_role_permission (
  role_id       INT NOT NULL,
  permission_id INT NOT NULL,
  created_at    DATETIME2(3) NOT NULL CONSTRAINT DF_srp_ca DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT PK_sys_role_permission PRIMARY KEY (role_id, permission_id),
  CONSTRAINT FK_srp_role FOREIGN KEY (role_id) REFERENCES sys_role (id),
  CONSTRAINT FK_srp_perm FOREIGN KEY (permission_id) REFERENCES sys_permission (id)
);
CREATE TABLE IF NOT EXISTS agent (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id       INT NOT NULL CONSTRAINT DF_agent_tenant DEFAULT (1),
  code            NVARCHAR(64)  NOT NULL,
  name            NVARCHAR(100) NOT NULL,
  category_code   NVARCHAR(50)  NULL,                   
  model           NVARCHAR(100) NULL,                   
  system_prompt   TEXT NOT NULL,
  welcome_prompt  NVARCHAR(500) NULL,                   
  guardrails_json TEXT NULL,                   
  datasource_id   INT NULL,                             
  status          NVARCHAR(20)  NOT NULL CONSTRAINT DF_agent_status DEFAULT ('draft'),
  version         INT NOT NULL CONSTRAINT DF_agent_ver DEFAULT (1),     
  created_by      INT NULL,
  created_at      DATETIME2(3) NOT NULL CONSTRAINT DF_agent_ca DEFAULT (CURRENT_TIMESTAMP),
  updated_at      DATETIME2(3) NOT NULL CONSTRAINT DF_agent_ua DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT UQ_agent_tenant_code UNIQUE (tenant_id, code),
  CONSTRAINT CK_agent_status CHECK (status IN ('draft','published','offline')),
  CONSTRAINT CK_agent_guardrails CHECK (guardrails_json IS NULL OR json_valid(guardrails_json) = 1)
);
CREATE INDEX IF NOT EXISTS IX_agent_status ON agent (tenant_id, status);
CREATE TABLE IF NOT EXISTS agent_version (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  agent_id        INT NOT NULL,
  version         INT NOT NULL,
  definition_json TEXT NOT NULL,               
  change_note     NVARCHAR(500) NULL,
  created_by      INT NULL,
  created_at      DATETIME2(3) NOT NULL CONSTRAINT DF_av_ca DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT UQ_agent_version UNIQUE (agent_id, version),
  CONSTRAINT FK_av_agent FOREIGN KEY (agent_id) REFERENCES agent (id),
  CONSTRAINT CK_av_definition CHECK (json_valid(definition_json) = 1)
);
CREATE TABLE IF NOT EXISTS app_category (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id  INT NOT NULL CONSTRAINT DF_ac_tenant DEFAULT (1),
  code       NVARCHAR(50)  NOT NULL,
  name       NVARCHAR(50)  NOT NULL,
  icon_svg   TEXT NOT NULL,                    
  sort       INT NOT NULL CONSTRAINT DF_ac_sort DEFAULT (0),
  enabled    BIT NOT NULL CONSTRAINT DF_ac_enabled DEFAULT (1),
  created_at DATETIME2(3) NOT NULL CONSTRAINT DF_ac_ca DEFAULT (CURRENT_TIMESTAMP),
  updated_at DATETIME2(3) NOT NULL CONSTRAINT DF_ac_ua DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT UQ_app_category_tenant_code UNIQUE (tenant_id, code)
);
CREATE TABLE IF NOT EXISTS app_entry (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id       INT NOT NULL CONSTRAINT DF_ae_tenant DEFAULT (1),
  category_id     INT NOT NULL,
  agent_code      NVARCHAR(64)  NOT NULL,               
  sort            INT NOT NULL CONSTRAINT DF_ae_sort DEFAULT (0),
  visibility_json TEXT NOT NULL CONSTRAINT DF_ae_vis DEFAULT ('{"mode":"all"}'),
  publish_status  NVARCHAR(20)  NOT NULL CONSTRAINT DF_ae_status DEFAULT ('draft'),
  datasource_id   INT NULL,                             
  published_at    DATETIME2(3) NULL,
  created_at      DATETIME2(3) NOT NULL CONSTRAINT DF_ae_ca DEFAULT (CURRENT_TIMESTAMP),
  updated_at      DATETIME2(3) NOT NULL CONSTRAINT DF_ae_ua DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT UQ_app_entry UNIQUE (tenant_id, category_id, agent_code),
  CONSTRAINT FK_ae_category FOREIGN KEY (category_id) REFERENCES app_category (id),
  CONSTRAINT CK_ae_status CHECK (publish_status IN ('draft','published','offline')),
  CONSTRAINT CK_ae_visibility CHECK (json_valid(visibility_json) = 1)
);
CREATE INDEX IF NOT EXISTS IX_app_entry_agent ON app_entry (tenant_id, agent_code);
CREATE TABLE IF NOT EXISTS app_menu (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id       INT NOT NULL CONSTRAINT DF_am_tenant DEFAULT (1),
  panel           NVARCHAR(10)  NOT NULL,
  code            NVARCHAR(50)  NOT NULL,
  name            NVARCHAR(50)  NOT NULL,
  icon_svg        TEXT NULL,
  route           NVARCHAR(200) NULL,                   
  section         INT NOT NULL CONSTRAINT DF_am_section DEFAULT (1), 
  sort            INT NOT NULL CONSTRAINT DF_am_sort DEFAULT (0),
  badge_source    NVARCHAR(50)  NULL,                   
  permission_code NVARCHAR(100) NULL,                   
  enabled         BIT NOT NULL CONSTRAINT DF_am_enabled DEFAULT (1),
  created_at      DATETIME2(3) NOT NULL CONSTRAINT DF_am_ca DEFAULT (CURRENT_TIMESTAMP),
  updated_at      DATETIME2(3) NOT NULL CONSTRAINT DF_am_ua DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT UQ_app_menu UNIQUE (tenant_id, panel, code),
  CONSTRAINT CK_app_menu_panel CHECK (panel IN ('app','dev','sys'))
);
CREATE TABLE IF NOT EXISTS app_quick_action (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id   INT NOT NULL CONSTRAINT DF_aq_tenant DEFAULT (1),
  code        NVARCHAR(50)  NOT NULL,
  name        NVARCHAR(50)  NOT NULL,
  icon_svg    TEXT NULL,
  action_json TEXT NOT NULL,                   
  sort        INT NOT NULL CONSTRAINT DF_aq_sort DEFAULT (0),
  enabled     BIT NOT NULL CONSTRAINT DF_aq_enabled DEFAULT (1),
  created_at  DATETIME2(3) NOT NULL CONSTRAINT DF_aq_ca DEFAULT (CURRENT_TIMESTAMP),
  updated_at  DATETIME2(3) NOT NULL CONSTRAINT DF_aq_ua DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT UQ_app_qa UNIQUE (tenant_id, code),
  CONSTRAINT CK_aq_action CHECK (json_valid(action_json) = 1)
);
CREATE TABLE IF NOT EXISTS chat_session (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id  INT NOT NULL CONSTRAINT DF_cs_tenant DEFAULT (1),
  user_id    INT NOT NULL,
  agent_code NVARCHAR(64)  NOT NULL,
  title      NVARCHAR(200) NOT NULL CONSTRAINT DF_cs_title DEFAULT ('新对话'),
  summary    TEXT NULL,                        
  is_pinned  BIT NOT NULL CONSTRAINT DF_cs_pinned DEFAULT (0),
  status     NVARCHAR(20)  NOT NULL CONSTRAINT DF_cs_status DEFAULT ('active'),
  created_at DATETIME2(3) NOT NULL CONSTRAINT DF_cs_ca DEFAULT (CURRENT_TIMESTAMP),
  updated_at DATETIME2(3) NOT NULL CONSTRAINT DF_cs_ua DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT FK_cs_user FOREIGN KEY (user_id) REFERENCES sys_user (id),
  CONSTRAINT CK_cs_status CHECK (status IN ('active','archived','deleted'))
);
CREATE INDEX IF NOT EXISTS IX_cs_user_updated ON chat_session (tenant_id, user_id, status, updated_at DESC);
CREATE TABLE IF NOT EXISTS chat_message (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id   BIGINT NOT NULL,
  seq          INT NOT NULL,                            
  role         NVARCHAR(20) NOT NULL,                   
  msg_type     NVARCHAR(20) NOT NULL CONSTRAINT DF_cm_type DEFAULT ('text'),
  content_json TEXT NOT NULL,                  
  tokens_in    INT NULL,
  tokens_out   INT NULL,
  latency_ms   INT NULL,
  created_at   DATETIME2(3) NOT NULL CONSTRAINT DF_cm_ca DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT UQ_cm_session_seq UNIQUE (session_id, seq),
  CONSTRAINT FK_cm_session FOREIGN KEY (session_id) REFERENCES chat_session (id),
  CONSTRAINT CK_cm_role CHECK (role IN ('user','assistant','system','tool')),
  CONSTRAINT CK_cm_type CHECK (msg_type IN ('text','tool_call','tool_result','artifact','confirm')),
  CONSTRAINT CK_cm_content CHECK (json_valid(content_json) = 1)
);
CREATE TABLE IF NOT EXISTS audit_log (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id   INT NOT NULL CONSTRAINT DF_al_tenant DEFAULT (1),
  user_id     INT NULL,                                 
  action      NVARCHAR(50) NOT NULL,                    
  target      NVARCHAR(200) NULL,                       
  detail_json TEXT NULL,                       
  ip          NVARCHAR(45) NULL,
  created_at  DATETIME2(3) NOT NULL CONSTRAINT DF_al_ca DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT FK_al_user FOREIGN KEY (user_id) REFERENCES sys_user (id),
  CONSTRAINT CK_al_detail CHECK (detail_json IS NULL OR json_valid(detail_json) = 1)
);
CREATE INDEX IF NOT EXISTS IX_al_created ON audit_log (tenant_id, created_at DESC);
CREATE INDEX IF NOT EXISTS IX_al_user ON audit_log (user_id, created_at DESC);
