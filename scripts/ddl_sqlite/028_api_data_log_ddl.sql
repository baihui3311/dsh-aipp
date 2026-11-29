CREATE TABLE api_data_log (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id        INT              NOT NULL CONSTRAINT DF_api_data_log_tenant DEFAULT (1),
    endpoint_id      INT              NULL,               
                                                          
    endpoint_name    NVARCHAR(100)    NOT NULL,           
    connector_id     INT              NULL,               
    connector_name   NVARCHAR(100)    NOT NULL,           
    user_id          INT              NULL REFERENCES sys_user (id) ON DELETE SET NULL,
    username         NVARCHAR(64)     NOT NULL,           
    parameters       TEXT    NULL,               
    status           NVARCHAR(10)     NOT NULL,           
    http_status      INT              NULL,
    latency_ms       INT              NULL,
    record_id        NVARCHAR(100)    NULL,               
    business_data    TEXT    NULL,               
    response_excerpt NVARCHAR(2000)   NULL,               
    error_message    NVARCHAR(1000)   NULL,
    created_at       DATETIME2(3)     NOT NULL CONSTRAINT DF_api_data_log_created DEFAULT (CURRENT_TIMESTAMP)
  );
ALTER TABLE api_data_log ADD business_data TEXT NULL;
CREATE INDEX IF NOT EXISTS IX_api_data_log_created ON api_data_log (created_at DESC);
CREATE INDEX IF NOT EXISTS IX_api_data_log_endpoint ON api_data_log (endpoint_id);
INSERT INTO app_menu (tenant_id, panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 1, 'dev', 'dev-api-records', 'API数据记录',
    '<path d="M4 6h16M4 12h16M4 18h9"/><circle cx="17.5" cy="18" r="3"/><path d="M15.8 18h3.4"/>',
    '/dev/api-records', 2, 5, NULL, 'api:manage' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-api-records');
UPDATE app_menu SET sort = 6
WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-apikeys' AND sort = 5;
