CREATE TABLE work_item (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id     INT            NOT NULL
      CONSTRAINT DF_work_item_tenant DEFAULT (1),
    kind          NVARCHAR(32)   NOT NULL,
    source_ref    BIGINT         NOT NULL,
    title         NVARCHAR(200)  NOT NULL,
    payload_json  TEXT  NULL,
    status        NVARCHAR(16)   NOT NULL
      CONSTRAINT DF_work_item_status DEFAULT ('open')
      CONSTRAINT CK_work_item_status
        CHECK (status IN ('open', 'in_progress', 'ended')),
    outcome       NVARCHAR(16)   NULL
      CONSTRAINT CK_work_item_outcome
        CHECK (outcome IN ('completed', 'closed', 'dropped', 'failed')),
    agent_code    NVARCHAR(64)   NULL,
    owner_user_id BIGINT         NULL,
    session_id    BIGINT         NULL,
    summary       NVARCHAR(1000) NULL,
    created_at    DATETIME2      NOT NULL
      CONSTRAINT DF_work_item_created DEFAULT (CURRENT_TIMESTAMP),
    updated_at    DATETIME2      NOT NULL
      CONSTRAINT DF_work_item_updated DEFAULT (CURRENT_TIMESTAMP),
    claimed_at    DATETIME2      NULL,
    ended_at      DATETIME2      NULL
  );
CREATE UNIQUE INDEX IF NOT EXISTS UQ_work_item_source
    ON work_item (tenant_id, kind, source_ref);
CREATE TABLE admission_rule (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id   INT            NOT NULL
      CONSTRAINT DF_adm_rule_tenant DEFAULT (1),
    kind        NVARCHAR(32)   NOT NULL,
    name        NVARCHAR(100)  NOT NULL,
    match_json  TEXT  NULL,   
    mode        NVARCHAR(16)   NOT NULL
      CONSTRAINT DF_adm_rule_mode DEFAULT ('observe')
      CONSTRAINT CK_adm_rule_mode CHECK (mode IN ('observe', 'auto', 'off')),
    priority    INT            NOT NULL
      CONSTRAINT DF_adm_rule_priority DEFAULT (100),
    enabled     BIT            NOT NULL
      CONSTRAINT DF_adm_rule_enabled DEFAULT (1),
    created_at  DATETIME2      NOT NULL
      CONSTRAINT DF_adm_rule_created DEFAULT (CURRENT_TIMESTAMP),
    updated_at  DATETIME2      NOT NULL
      CONSTRAINT DF_adm_rule_updated DEFAULT (CURRENT_TIMESTAMP)
  );
CREATE TABLE admission_log (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id    INT           NOT NULL
      CONSTRAINT DF_adm_log_tenant DEFAULT (1),
    kind         NVARCHAR(32)  NOT NULL,
    source_ref   BIGINT        NOT NULL,
    decision     NVARCHAR(16)  NOT NULL
      CONSTRAINT CK_adm_log_decision CHECK (decision IN ('accept', 'ignore')),
    would_accept BIT           NOT NULL
      CONSTRAINT DF_adm_log_would DEFAULT (0),
    rule_id      BIGINT        NULL,
    reason       NVARCHAR(500) NULL,
    created_at   DATETIME2     NOT NULL
      CONSTRAINT DF_adm_log_created DEFAULT (CURRENT_TIMESTAMP)
  );
CREATE INDEX IF NOT EXISTS IX_admission_log_kind
    ON admission_log (kind, created_at DESC);
