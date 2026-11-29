CREATE TABLE api_connector (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id     INT              NOT NULL CONSTRAINT DF_api_connector_tenant DEFAULT (1),
    name          NVARCHAR(100)    NOT NULL,
    code          NVARCHAR(64)     NOT NULL,           
    base_url      NVARCHAR(500)    NOT NULL,           
    acct_id       NVARCHAR(100)    NULL,               
    username      NVARCHAR(128)    NULL,               
    password_enc  NVARCHAR(1000)   NULL,               
    description   NVARCHAR(500)    NULL,
    enabled       BIT              NOT NULL CONSTRAINT DF_api_connector_enabled DEFAULT (1),
    created_by    INT              NULL REFERENCES sys_user (id),
    created_at    DATETIME2(3)     NOT NULL CONSTRAINT DF_api_connector_created DEFAULT (CURRENT_TIMESTAMP),
    updated_at    DATETIME2(3)     NOT NULL CONSTRAINT DF_api_connector_updated DEFAULT (CURRENT_TIMESTAMP),
    CONSTRAINT UQ_api_connector_code UNIQUE (tenant_id, code)
  );
CREATE TABLE api_endpoint (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id     INT              NOT NULL CONSTRAINT DF_api_endpoint_tenant DEFAULT (1),
    connector_id  INT              NOT NULL REFERENCES api_connector (id) ON DELETE CASCADE,
    name          NVARCHAR(100)    NOT NULL,           
    path          NVARCHAR(500)    NOT NULL,           
    params_json   TEXT    NULL                
                  CONSTRAINT CK_api_endpoint_params_isjson CHECK (params_json IS NULL OR json_valid(params_json) = 1),
    description   NVARCHAR(500)    NULL,
    enabled       BIT              NOT NULL CONSTRAINT DF_api_endpoint_enabled DEFAULT (1),
    created_by    INT              NULL REFERENCES sys_user (id),
    created_at    DATETIME2(3)     NOT NULL CONSTRAINT DF_api_endpoint_created DEFAULT (CURRENT_TIMESTAMP),
    updated_at    DATETIME2(3)     NOT NULL CONSTRAINT DF_api_endpoint_updated DEFAULT (CURRENT_TIMESTAMP)
  );
CREATE TABLE api_endpoint_grant (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id     INT              NOT NULL CONSTRAINT DF_api_grant_tenant DEFAULT (1),
    user_id       INT              NOT NULL REFERENCES sys_user (id) ON DELETE CASCADE,
    endpoint_id   INT              NOT NULL REFERENCES api_endpoint (id) ON DELETE CASCADE,
    created_by    INT              NULL,
    created_at    DATETIME2(3)     NOT NULL CONSTRAINT DF_api_grant_created DEFAULT (CURRENT_TIMESTAMP),
    CONSTRAINT UQ_api_grant_user_ep UNIQUE (tenant_id, user_id, endpoint_id)
  );
CREATE INDEX IF NOT EXISTS IX_api_endpoint_connector ON api_endpoint (connector_id);
CREATE INDEX IF NOT EXISTS IX_api_grant_endpoint ON api_endpoint_grant (endpoint_id);
