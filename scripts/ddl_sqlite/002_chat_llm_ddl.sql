CREATE TABLE IF NOT EXISTS llm_call_log (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id    INT NOT NULL CONSTRAINT DF_lcl_tenant DEFAULT (1),
  user_id      INT NOT NULL,                          
  session_id   BIGINT NULL,                           
  message_id   BIGINT NULL,                           
  provider     NVARCHAR(50)  NOT NULL CONSTRAINT DF_lcl_provider DEFAULT ('deepseek'),
  model        NVARCHAR(100) NOT NULL,                
  attempt      INT NOT NULL CONSTRAINT DF_lcl_attempt DEFAULT (1),  
  retry_of     BIGINT NULL,                           
  tokens_in    INT NULL,
  tokens_out   INT NULL,
  estimated    BIT NOT NULL CONSTRAINT DF_lcl_est DEFAULT (0),      
  latency_ms   INT NULL,                              
  status       NVARCHAR(20)  NOT NULL,                
  error_type   NVARCHAR(50)  NULL,                    
  created_at   DATETIME2(3)  NOT NULL CONSTRAINT DF_lcl_ca DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT FK_lcl_user FOREIGN KEY (user_id) REFERENCES sys_user (id),
  CONSTRAINT FK_lcl_retry FOREIGN KEY (retry_of) REFERENCES llm_call_log (id),
  CONSTRAINT CK_lcl_status CHECK (status IN ('ok','error')),
  CONSTRAINT CK_lcl_error_type CHECK (error_type IS NULL OR error_type IN
    ('timeout','rate_limited','auth_failed','bad_request','server','unknown'))
);
CREATE INDEX IF NOT EXISTS IX_lcl_created ON llm_call_log (tenant_id, created_at DESC);
CREATE INDEX IF NOT EXISTS IX_lcl_session ON llm_call_log (session_id);
ALTER TABLE chat_message ADD truncated BIT NOT NULL CONSTRAINT DF_cm_truncated DEFAULT (0);
ALTER TABLE chat_message ADD model NVARCHAR(100) NULL;
SELECT id, username FROM sys_user
WHERE username NOT LIKE REPLICATE('[A-Za-z0-9._-]', 2) + '%'  
   OR length(username) < 2 OR length(username) > 64
   OR username LIKE '% %' OR LTRIM(RTRIM(username)) <> username;
