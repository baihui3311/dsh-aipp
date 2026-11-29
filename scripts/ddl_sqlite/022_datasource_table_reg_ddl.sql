CREATE TABLE datasource_table_reg (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id     INT              NOT NULL CONSTRAINT DF_ds_treg_tenant DEFAULT (1),
    datasource_id INT              NOT NULL REFERENCES datasource (id) ON DELETE CASCADE,
    table_name    NVARCHAR(300)    NOT NULL,
    created_by    INT              NULL,
    created_at    DATETIME2(3)     NOT NULL CONSTRAINT DF_ds_treg_created DEFAULT (CURRENT_TIMESTAMP),
    CONSTRAINT UQ_ds_treg_ds_table UNIQUE (tenant_id, datasource_id, table_name)
  );
