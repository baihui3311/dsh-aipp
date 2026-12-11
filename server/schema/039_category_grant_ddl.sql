CREATE TABLE app_user_category (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id     INT               NOT NULL CONSTRAINT DF_auc_tenant DEFAULT (1),
    user_id       INT               NOT NULL REFERENCES sys_user (id),
    category_code NVARCHAR(50)      NOT NULL,
    created_at    DATETIME2(3)      NOT NULL CONSTRAINT DF_auc_created DEFAULT (CURRENT_TIMESTAMP)
  );
CREATE INDEX IF NOT EXISTS IX_auc_user ON app_user_category (tenant_id, user_id);
CREATE UNIQUE INDEX IF NOT EXISTS UQ_auc_user_cat ON app_user_category (tenant_id, user_id, category_code);
