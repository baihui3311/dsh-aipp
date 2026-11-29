CREATE TABLE sync_dataperm_scheme (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id      INT              NOT NULL CONSTRAINT DF_sdps_tenant DEFAULT (1),
    code           NVARCHAR(64)     NOT NULL,               
    name           NVARCHAR(100)    NOT NULL,
    description    NVARCHAR(500)    NULL,
    source_type    NVARCHAR(20)     NOT NULL,               
    datasource_id  INT              NULL,                   
    ds_name        NVARCHAR(100)    NULL,                   
    enabled        BIT              NOT NULL CONSTRAINT DF_sdps_enabled DEFAULT (1),
    built_in       BIT              NOT NULL CONSTRAINT DF_sdps_builtin DEFAULT (0),
                                                            
    created_by     INT              NULL REFERENCES sys_user (id),
    created_at     DATETIME2(3)     NOT NULL CONSTRAINT DF_sdps_created DEFAULT (CURRENT_TIMESTAMP),
    updated_at     DATETIME2(3)     NULL
  );
CREATE UNIQUE INDEX IF NOT EXISTS UX_sync_dataperm_scheme_code ON sync_dataperm_scheme (tenant_id, code);
INSERT INTO sync_dataperm_scheme (tenant_id, code, name, description, source_type, built_in, enabled) SELECT 1, 'k3cloud', '金蝶云星空数据权限',
          '内置方案：星空账套授权派生（角色/功能/字段/数据规则 → 每用户可查表与字段）',
          'k3cloud', 1, 1 WHERE NOT EXISTS (SELECT 1 FROM sync_dataperm_scheme WHERE tenant_id = 1 AND code = 'k3cloud');
