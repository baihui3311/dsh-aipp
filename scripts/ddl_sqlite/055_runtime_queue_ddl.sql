CREATE TABLE sys_effect (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id    INT           NOT NULL
      CONSTRAINT DF_sys_effect_tenant DEFAULT (1),
    kind         NVARCHAR(64)  NOT NULL,
    dedup_key    NVARCHAR(128) NOT NULL,
    payload_json TEXT NULL,
    status       NVARCHAR(16)  NOT NULL
      CONSTRAINT DF_sys_effect_status DEFAULT ('pending')
      CONSTRAINT CK_sys_effect_status
        CHECK (status IN ('pending', 'running', 'done', 'failed', 'later')),
    next_run_at  DATETIME2     NOT NULL
      CONSTRAINT DF_sys_effect_next_run DEFAULT (CURRENT_TIMESTAMP),
    attempts     INT           NOT NULL
      CONSTRAINT DF_sys_effect_attempts DEFAULT (0),
    max_attempts INT           NOT NULL
      CONSTRAINT DF_sys_effect_max_attempts DEFAULT (3),
    last_error   NVARCHAR(2000) NULL,
    run_token    NVARCHAR(64)  NULL,
    created_at   DATETIME2     NOT NULL
      CONSTRAINT DF_sys_effect_created DEFAULT (CURRENT_TIMESTAMP),
    updated_at   DATETIME2     NOT NULL
      CONSTRAINT DF_sys_effect_updated DEFAULT (CURRENT_TIMESTAMP),
    processed_at DATETIME2     NULL
  );
CREATE UNIQUE INDEX IF NOT EXISTS UQ_sys_effect_active
    ON sys_effect (tenant_id, kind, dedup_key)
    WHERE status IN ('pending', 'running', 'later');
CREATE INDEX IF NOT EXISTS IX_sys_effect_claim
    ON sys_effect (status, next_run_at);
CREATE TABLE chat_inflight_shadow (
    session_id BIGINT        NOT NULL
      CONSTRAINT PK_chat_inflight_shadow PRIMARY KEY,
    run_token  NVARCHAR(64)  NOT NULL,
    host       NVARCHAR(128) NULL,
    pid        INT           NULL,
    started_at DATETIME2     NOT NULL
      CONSTRAINT DF_inflight_shadow_started DEFAULT (CURRENT_TIMESTAMP)
  );
CREATE TABLE chat_batch_resume (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id    INT           NOT NULL
      CONSTRAINT DF_batch_resume_tenant DEFAULT (1),
    session_id   BIGINT        NOT NULL,
    key_hash     NVARCHAR(64)  NOT NULL,
    path         NVARCHAR(900) NULL,
    payload_json NVARCHAR(500) NOT NULL,
    expire_at    DATETIME2     NOT NULL,
    updated_at   DATETIME2     NOT NULL
      CONSTRAINT DF_batch_resume_updated DEFAULT (CURRENT_TIMESTAMP)
  );
CREATE UNIQUE INDEX IF NOT EXISTS UQ_chat_batch_resume_key
    ON chat_batch_resume (session_id, key_hash);
CREATE INDEX IF NOT EXISTS IX_chat_batch_resume_expire
    ON chat_batch_resume (expire_at);
