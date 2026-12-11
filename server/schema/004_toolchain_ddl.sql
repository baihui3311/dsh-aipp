CREATE TABLE IF NOT EXISTS sql_template (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id     INT NOT NULL CONSTRAINT DF_tpl_tenant DEFAULT (1),
  datasource_id INT NOT NULL,
  code          NVARCHAR(64)  NOT NULL,                 
  name          NVARCHAR(128) NOT NULL,                 
  description   NVARCHAR(500) NULL,                     
  sql_text      TEXT NOT NULL,                 
  params_json   TEXT NOT NULL,                 
  status        NVARCHAR(20)  NOT NULL CONSTRAINT DF_tpl_status DEFAULT ('active'),
  created_by    INT NULL,
  created_at    DATETIME2(3) NOT NULL CONSTRAINT DF_tpl_ca DEFAULT (CURRENT_TIMESTAMP),
  updated_at    DATETIME2(3) NOT NULL CONSTRAINT DF_tpl_ua DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT UQ_sql_template_code UNIQUE (datasource_id, code),
  CONSTRAINT FK_tpl_ds   FOREIGN KEY (datasource_id) REFERENCES datasource (id),
  CONSTRAINT FK_tpl_user FOREIGN KEY (created_by) REFERENCES sys_user (id),
  CONSTRAINT CK_tpl_status CHECK (status IN ('active', 'disabled')),
  CONSTRAINT CK_tpl_params CHECK (json_valid(params_json) = 1)
);
CREATE INDEX IF NOT EXISTS IX_tpl_ds ON sql_template (datasource_id, status);
CREATE TABLE IF NOT EXISTS artifact (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id    INT NOT NULL CONSTRAINT DF_art_tenant DEFAULT (1),
  session_id   BIGINT NOT NULL,                         
  message_id   BIGINT NULL,                             
  kind         NVARCHAR(20)  NOT NULL CONSTRAINT DF_art_kind DEFAULT ('data_table'),
  title        NVARCHAR(200) NOT NULL,                  
  storage_key  NVARCHAR(500) NULL,                      
  rows_count   INT NOT NULL CONSTRAINT DF_art_rc DEFAULT (0),
  truncated    BIT NOT NULL CONSTRAINT DF_art_trunc DEFAULT (0),   
  meta_json    TEXT NOT NULL,                  
  created_by   INT NULL,
  created_at   DATETIME2(3) NOT NULL CONSTRAINT DF_art_ca DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT FK_art_session FOREIGN KEY (session_id) REFERENCES chat_session (id),
  CONSTRAINT FK_art_message FOREIGN KEY (message_id) REFERENCES chat_message (id),
  CONSTRAINT FK_art_creator FOREIGN KEY (created_by) REFERENCES sys_user (id),
  CONSTRAINT CK_art_kind CHECK (kind IN ('data_table', 'chart', 'report', 'file')),  
  CONSTRAINT CK_art_meta CHECK (json_valid(meta_json) = 1)
);
CREATE INDEX IF NOT EXISTS IX_art_session ON artifact (session_id);
CREATE INDEX IF NOT EXISTS IX_art_message ON artifact (message_id);
ALTER TABLE llm_call_log ADD round_no INT NOT NULL CONSTRAINT DF_lcl_round DEFAULT (1);
ALTER TABLE datasource_view ADD sensitive_json TEXT NULL;
