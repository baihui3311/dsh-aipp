CREATE TABLE command_policy_rule (
    id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
    tenant_id INT NOT NULL CONSTRAINT DF_command_policy_rule_tenant DEFAULT (1),
    scope NVARCHAR(10) NOT NULL,
    session_id BIGINT NULL,
    scene_code NVARCHAR(50) NOT NULL,
    action NVARCHAR(50) NOT NULL,
    table_name NVARCHAR(128) NOT NULL,
    decision NVARCHAR(10) NOT NULL,
    source NVARCHAR(10) NOT NULL,
    created_by INT NULL,
    created_at DATETIME2(3) NOT NULL CONSTRAINT DF_command_policy_rule_created DEFAULT (CURRENT_TIMESTAMP),
    updated_at DATETIME2(3) NOT NULL CONSTRAINT DF_command_policy_rule_updated DEFAULT (CURRENT_TIMESTAMP),
    CONSTRAINT CK_command_policy_rule_scope CHECK (scope IN ('global', 'session')),
    CONSTRAINT CK_command_policy_rule_session CHECK (scope = 'global' OR session_id IS NOT NULL),
    CONSTRAINT CK_command_policy_rule_decision CHECK (decision IN ('allow', 'prompt', 'forbidden')),
    CONSTRAINT CK_command_policy_rule_source CHECK (source IN ('seed', 'approved', 'manual')),
    CONSTRAINT FK_command_policy_rule_session FOREIGN KEY (session_id)
      REFERENCES chat_session (id)
  );
CREATE INDEX IX_command_policy_rule_match
    ON command_policy_rule (tenant_id, scene_code, scope);
INSERT INTO command_policy_rule (tenant_id, scope, session_id, scene_code, action, table_name, decision, source) SELECT 1, 'global', NULL, 'demo.report_write', 'INSERT', 'demo_write_target', 'prompt', 'seed' WHERE NOT EXISTS (SELECT 1 FROM command_policy_rule
  WHERE scope = 'global' AND scene_code = 'demo.report_write'
    AND action = 'INSERT' AND table_name = 'demo_write_target');
