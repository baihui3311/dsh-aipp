CREATE TABLE IF NOT EXISTS webapp (
  id                 INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id          INT NOT NULL CONSTRAINT DF_webapp_tenant DEFAULT (1),
  title              NVARCHAR(200) NOT NULL,
  description        NVARCHAR(500) NULL,
  source_agent_code  NVARCHAR(64)  NULL,   
  source_artifact_id BIGINT        NULL,   
  html               TEXT NOT NULL, 
  created_by         INT NULL,             
  created_at         DATETIME2(3)  NOT NULL CONSTRAINT DF_webapp_ca DEFAULT (CURRENT_TIMESTAMP),
  updated_at         DATETIME2(3)  NOT NULL CONSTRAINT DF_webapp_ua DEFAULT (CURRENT_TIMESTAMP)
);
CREATE INDEX IF NOT EXISTS IX_webapp_created ON webapp (created_at DESC);
