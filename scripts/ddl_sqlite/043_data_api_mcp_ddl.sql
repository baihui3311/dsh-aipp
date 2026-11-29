CREATE TABLE data_api (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id       INT           NOT NULL CONSTRAINT DF_da_tenant DEFAULT (1),
    code            NVARCHAR(64)  NOT NULL,          
    name            NVARCHAR(128) NOT NULL,
    description     NVARCHAR(500) NULL,
    source_type     NVARCHAR(20)  NOT NULL,          
    datasource_id   INT           NOT NULL,          
    view_id         BIGINT        NULL,              
    template_id     BIGINT        NULL,              
    params_json     TEXT NOT NULL,          
    method          NVARCHAR(10)  NOT NULL CONSTRAINT DF_da_method DEFAULT ('GET'),
    max_rows        INT           NOT NULL CONSTRAINT DF_da_rows DEFAULT (100),
    status          NVARCHAR(20)  NOT NULL CONSTRAINT DF_da_status DEFAULT ('pending'),
                    
    review_note     NVARCHAR(500) NULL,
    reviewed_by     INT           NULL,
    reviewed_at     DATETIME2(3)  NULL,
    created_source  NVARCHAR(20)  NOT NULL CONSTRAINT DF_da_src DEFAULT ('manual'),  
    expire_at       DATETIME2(3)  NULL,              
    invoke_count    BIGINT        NOT NULL CONSTRAINT DF_da_cnt DEFAULT (0),
    last_invoked_at DATETIME2(3)  NULL,
    created_by      INT           NULL,
    created_at      DATETIME2(3)  NOT NULL CONSTRAINT DF_da_ca DEFAULT (CURRENT_TIMESTAMP),
    updated_at      DATETIME2(3)  NOT NULL CONSTRAINT DF_da_ua DEFAULT (CURRENT_TIMESTAMP),
    CONSTRAINT UQ_data_api_code UNIQUE (tenant_id, code),
    CONSTRAINT FK_da_ds      FOREIGN KEY (datasource_id) REFERENCES datasource (id),
    CONSTRAINT FK_da_creator FOREIGN KEY (created_by)    REFERENCES sys_user (id),
    CONSTRAINT CK_da_source CHECK (
      (source_type = 'view'     AND view_id IS NOT NULL     AND template_id IS NULL)
      OR
      (source_type = 'template' AND template_id IS NOT NULL AND view_id IS NULL)),
    CONSTRAINT CK_da_status CHECK (status IN ('pending', 'active', 'disabled', 'rejected')),
    CONSTRAINT CK_da_method CHECK (method IN ('GET', 'POST')),
    CONSTRAINT CK_da_params CHECK (json_valid(params_json) = 1)
  );
CREATE INDEX IF NOT EXISTS IX_da_status ON data_api (tenant_id, status);
CREATE INDEX IF NOT EXISTS IX_da_ds ON data_api (datasource_id);
CREATE TABLE data_api_grant (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id   INT          NOT NULL CONSTRAINT DF_dag_tenant DEFAULT (1),
    user_id     INT          NOT NULL,
    data_api_id BIGINT       NOT NULL,
    created_by  INT          NULL,
    created_at  DATETIME2(3) NOT NULL CONSTRAINT DF_dag_ca DEFAULT (CURRENT_TIMESTAMP),
    CONSTRAINT UQ_dag UNIQUE (tenant_id, user_id, data_api_id),
    CONSTRAINT FK_dag_user FOREIGN KEY (user_id)     REFERENCES sys_user (id) ON DELETE CASCADE,
    CONSTRAINT FK_dag_api  FOREIGN KEY (data_api_id) REFERENCES data_api (id) ON DELETE CASCADE
  );
ALTER TABLE api_data_log
    ADD source_kind NVARCHAR(10) NOT NULL CONSTRAINT DF_adl_sk DEFAULT ('kdsvc');
ALTER TABLE api_data_log ADD data_api_id BIGINT NULL;
CREATE INDEX IF NOT EXISTS IX_adl_kind ON api_data_log (tenant_id, source_kind, created_at);
ALTER TABLE agent ADD api_write_enabled BIT NOT NULL CONSTRAINT DF_agent_apiw DEFAULT (0);
ALTER TABLE agent ADD mcp_write_enabled BIT NOT NULL CONSTRAINT DF_agent_mcpw DEFAULT (0);
CREATE TABLE mcp_connection (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id          INT           NOT NULL CONSTRAINT DF_mcpconn_tenant DEFAULT (1),
    code               NVARCHAR(64)  NOT NULL,     
    name               NVARCHAR(128) NOT NULL,
    owner_user_id      INT           NOT NULL,     
    apikey_id          INT           NULL,         
    scope_json         TEXT NOT NULL,     
    max_rows           INT           NOT NULL CONSTRAINT DF_mcpconn_rows DEFAULT (100),
    allow_table_direct BIT           NOT NULL CONSTRAINT DF_mcpconn_tdirect DEFAULT (0),
    status             NVARCHAR(20)  NOT NULL CONSTRAINT DF_mcpconn_status DEFAULT ('active'),  
    expire_at          DATETIME2(3)  NULL,
    created_source     NVARCHAR(20)  NOT NULL CONSTRAINT DF_mcpconn_src DEFAULT ('manual'),     
    call_count         BIGINT        NOT NULL CONSTRAINT DF_mcpconn_cnt DEFAULT (0),
    last_used_at       DATETIME2(3)  NULL,
    note               NVARCHAR(500) NULL,
    created_by         INT           NULL,
    created_at         DATETIME2(3)  NOT NULL CONSTRAINT DF_mcpconn_ca DEFAULT (CURRENT_TIMESTAMP),
    updated_at         DATETIME2(3)  NOT NULL CONSTRAINT DF_mcpconn_ua DEFAULT (CURRENT_TIMESTAMP),
    CONSTRAINT UQ_mcp_conn_code UNIQUE (tenant_id, code),
    CONSTRAINT FK_mcpconn_owner   FOREIGN KEY (owner_user_id) REFERENCES sys_user (id) ON DELETE CASCADE,
    CONSTRAINT FK_mcpconn_key     FOREIGN KEY (apikey_id)     REFERENCES api_key (id) ON DELETE SET NULL,
    CONSTRAINT FK_mcpconn_creator FOREIGN KEY (created_by)    REFERENCES sys_user (id),
    CONSTRAINT CK_mcpconn_status CHECK (status IN ('active', 'disabled', 'expired')),
    CONSTRAINT CK_mcpconn_scope CHECK (json_valid(scope_json) = 1)
  );
CREATE INDEX IF NOT EXISTS IX_mcp_conn_owner ON mcp_connection (owner_user_id, status);
