CREATE TABLE IF NOT EXISTS security_policy (
  tenant_id             INT NOT NULL CONSTRAINT PK_security_policy PRIMARY KEY,
  pwd_min_length        INT NOT NULL CONSTRAINT DF_secp_minlen DEFAULT (8),
  pwd_require_upper     BIT NOT NULL CONSTRAINT DF_secp_upper  DEFAULT (1),
  pwd_require_lower     BIT NOT NULL CONSTRAINT DF_secp_lower  DEFAULT (1),
  pwd_require_digit     BIT NOT NULL CONSTRAINT DF_secp_digit  DEFAULT (1),
  pwd_history_count     INT NOT NULL CONSTRAINT DF_secp_hist   DEFAULT (0),   
  pwd_expire_days       INT NOT NULL CONSTRAINT DF_secp_expire DEFAULT (0),   
  login_fail_threshold  INT NOT NULL CONSTRAINT DF_secp_fail   DEFAULT (5),
  login_lock_seconds    INT NOT NULL CONSTRAINT DF_secp_lock   DEFAULT (600),
  session_retention_days INT NOT NULL CONSTRAINT DF_secp_ret   DEFAULT (30),
  purge_last_run_at     DATETIME2(3) NULL,                                    
  updated_by            INT NULL,
  updated_at            DATETIME2(3) NOT NULL CONSTRAINT DF_secp_ua DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT CK_secp_minlen CHECK (pwd_min_length BETWEEN 8 AND 64),
  CONSTRAINT CK_secp_hist   CHECK (pwd_history_count BETWEEN 0 AND 24),
  CONSTRAINT CK_secp_expire CHECK (pwd_expire_days BETWEEN 0 AND 365),
  CONSTRAINT CK_secp_fail   CHECK (login_fail_threshold BETWEEN 3 AND 10),
  CONSTRAINT CK_secp_lock   CHECK (login_lock_seconds BETWEEN 60 AND 3600),
  CONSTRAINT CK_secp_ret    CHECK (session_retention_days BETWEEN 7 AND 365),
  CONSTRAINT FK_secp_editor FOREIGN KEY (updated_by) REFERENCES sys_user (id)
);
ALTER TABLE sys_user ADD pwd_changed_at DATETIME2(3) NULL;
UPDATE sys_user SET pwd_changed_at = created_at WHERE pwd_changed_at IS NULL;
