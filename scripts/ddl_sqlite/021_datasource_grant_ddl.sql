CREATE TABLE datasource_grant (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id     INT              NOT NULL CONSTRAINT DF_ds_grant_tenant DEFAULT (1),
    user_id       INT              NOT NULL REFERENCES sys_user (id) ON DELETE CASCADE,
    datasource_id INT              NOT NULL REFERENCES datasource (id) ON DELETE CASCADE,
    created_by    INT              NULL,
    created_at    DATETIME2(3)     NOT NULL CONSTRAINT DF_ds_grant_created DEFAULT (CURRENT_TIMESTAMP),
    CONSTRAINT UQ_ds_grant_user_ds UNIQUE (tenant_id, user_id, datasource_id)
  );
CREATE INDEX IF NOT EXISTS IX_ds_grant_datasource ON datasource_grant (datasource_id);
