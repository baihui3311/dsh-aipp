CREATE TABLE webapp_file (
    id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
    tenant_id INT NOT NULL CONSTRAINT DF_webapp_file_tenant DEFAULT (1),
    webapp_id BIGINT NOT NULL,
    name NVARCHAR(100) NOT NULL,
    kind NVARCHAR(10) NOT NULL CONSTRAINT DF_webapp_file_kind DEFAULT ('data'),
    content TEXT NOT NULL,
    updated_at DATETIME2(3) NOT NULL CONSTRAINT DF_webapp_file_updated DEFAULT (CURRENT_TIMESTAMP),
    CONSTRAINT CK_webapp_file_kind CHECK (kind IN ('data')),
    CONSTRAINT UQ_webapp_file UNIQUE (tenant_id, webapp_id, name)
  );
ALTER TABLE job_task ADD task_kind NVARCHAR(10) NOT NULL CONSTRAINT DF_job_task_task_kind DEFAULT ('chat');
ALTER TABLE job_task ADD webapp_id BIGINT NULL;
ALTER TABLE job_task ADD view_id BIGINT NULL;
ALTER TABLE job_task ADD collect_file NVARCHAR(100) NULL;
