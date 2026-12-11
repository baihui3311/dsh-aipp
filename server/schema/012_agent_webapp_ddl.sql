CREATE TABLE IF NOT EXISTS agent_webapp_binding (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id  INT NOT NULL CONSTRAINT DF_awb_tenant DEFAULT (1),
  agent_id   INT NOT NULL CONSTRAINT FK_awb_agent REFERENCES agent(id),
  webapp_id  BIGINT NOT NULL,   
  created_by INT NULL,
  created_at DATETIME2(3) NOT NULL CONSTRAINT DF_awb_ca DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT UQ_awb_agent_webapp UNIQUE (agent_id, webapp_id)
);
CREATE INDEX IF NOT EXISTS IX_awb_webapp ON agent_webapp_binding (webapp_id);
