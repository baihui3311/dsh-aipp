CREATE TABLE IF NOT EXISTS datasource (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id     INT NOT NULL CONSTRAINT DF_ds_tenant DEFAULT (1),
  name          NVARCHAR(64)  NOT NULL,
  code          NVARCHAR(64)  NOT NULL,                 
  type          NVARCHAR(20)  NOT NULL CONSTRAINT DF_ds_type DEFAULT ('mssql'),
  host          NVARCHAR(128) NOT NULL,                 
  port          INT           NOT NULL CONSTRAINT DF_ds_port DEFAULT (1433),
  database_name NVARCHAR(128) NOT NULL,                 
  auth_type     NVARCHAR(20)  NOT NULL CONSTRAINT DF_ds_auth DEFAULT ('sql'),
  username      NVARCHAR(128) NULL,                     
  conn_json_encrypted TEXT NOT NULL,           
  readonly      BIT           NOT NULL CONSTRAINT DF_ds_ro DEFAULT (1),     
  status        NVARCHAR(20)  NOT NULL CONSTRAINT DF_ds_status DEFAULT ('untested'),
  last_test_at     DATETIME2(3) NULL,                   
  last_test_reason NVARCHAR(20) NULL,                   
  remark        NVARCHAR(200) NULL,
  created_by    INT NULL,
  created_at    DATETIME2(3) NOT NULL CONSTRAINT DF_ds_ca DEFAULT (CURRENT_TIMESTAMP),
  updated_at    DATETIME2(3) NOT NULL CONSTRAINT DF_ds_ua DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT UQ_datasource_code UNIQUE (tenant_id, code),
  CONSTRAINT CK_ds_type   CHECK (type IN ('mssql', 'mysql', 'postgresql', 'api', 'sqlite')),   
  CONSTRAINT CK_ds_auth   CHECK (auth_type IN ('sql', 'windows')),                     
  CONSTRAINT CK_ds_status CHECK (status IN ('untested', 'connected', 'error', 'disabled')),
  CONSTRAINT CK_ds_ro     CHECK (readonly = 1),                                          
  CONSTRAINT FK_ds_creator FOREIGN KEY (created_by) REFERENCES sys_user (id)
);
CREATE INDEX IF NOT EXISTS IX_ds_tenant ON datasource (tenant_id, status);
CREATE TABLE IF NOT EXISTS datasource_view (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id     INT NOT NULL CONSTRAINT DF_dsv_tenant DEFAULT (1),
  datasource_id INT NOT NULL,
  view_name     NVARCHAR(260) NOT NULL,                 
  display_name  NVARCHAR(128) NOT NULL,                 
  description   NVARCHAR(500) NULL,                     
  columns_json  TEXT NULL,                     
  status        NVARCHAR(20) NOT NULL CONSTRAINT DF_dsv_status DEFAULT ('active'),
  registered_by INT NULL,
  registered_at   DATETIME2(3) NOT NULL CONSTRAINT DF_dsv_ra DEFAULT (CURRENT_TIMESTAMP),
  unregistered_at DATETIME2(3) NULL,
  CONSTRAINT FK_dsv_ds   FOREIGN KEY (datasource_id) REFERENCES datasource (id),
  CONSTRAINT FK_dsv_user FOREIGN KEY (registered_by) REFERENCES sys_user (id),
  CONSTRAINT CK_dsv_status  CHECK (status IN ('active', 'unregistered')),
  CONSTRAINT CK_dsv_columns CHECK (columns_json IS NULL OR json_valid(columns_json) = 1)
);
CREATE UNIQUE INDEX IF NOT EXISTS UX_dsv_active ON datasource_view (datasource_id, view_name)
  WHERE status = 'active';
CREATE INDEX IF NOT EXISTS IX_dsv_ds ON datasource_view (datasource_id, status);
