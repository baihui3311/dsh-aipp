CREATE TABLE sync_scheme (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id      INT              NOT NULL CONSTRAINT DF_sync_scheme_tenant DEFAULT (1),
    code           NVARCHAR(64)     NOT NULL,               
    name           NVARCHAR(100)    NOT NULL,
    description    NVARCHAR(500)    NULL,
    source_type    NVARCHAR(20)     NOT NULL,               
    datasource_id  INT              NULL,                   
    ds_name        NVARCHAR(100)    NULL,                   
    object_name    NVARCHAR(200)    NULL,                   
    column_map     TEXT    NULL,                   
    enabled        BIT              NOT NULL CONSTRAINT DF_sync_scheme_enabled DEFAULT (1),
    built_in       BIT              NOT NULL CONSTRAINT DF_sync_scheme_builtin DEFAULT (0),
                                                            
    created_by     INT              NULL REFERENCES sys_user (id),
    created_at     DATETIME2(3)     NOT NULL CONSTRAINT DF_sync_scheme_created DEFAULT (CURRENT_TIMESTAMP),
    updated_at     DATETIME2(3)     NULL
  );
CREATE UNIQUE INDEX IF NOT EXISTS UX_sync_scheme_code ON sync_scheme (tenant_id, code);
INSERT INTO sync_scheme (tenant_id, code, name, description, source_type, built_in, enabled) SELECT 1, 'k3cloud', '金蝶云星空用户',
          '内置方案：星空 SEC_User → 平台用户（经 API 管理星空接入程序，029 同链路）',
          'k3cloud', 1, 1 WHERE NOT EXISTS (SELECT 1 FROM sync_scheme WHERE tenant_id = 1 AND code = 'k3cloud');
