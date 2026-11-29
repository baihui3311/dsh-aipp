CREATE TABLE biz_alert (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id         INT              NOT NULL CONSTRAINT DF_biz_alert_tenant DEFAULT (1),
    code              NVARCHAR(32)     NOT NULL,           
    title             NVARCHAR(200)    NOT NULL,           
    summary           NVARCHAR(500)    NULL,               
    source_type       NVARCHAR(20)     NOT NULL CONSTRAINT DF_biz_alert_src DEFAULT ('chat')
                      CONSTRAINT CK_biz_alert_src CHECK (source_type IN ('chat', 'manual')),
    source_session_id INT              NULL,               
    alert_date        DATE             NOT NULL ,
    audit_status      NVARCHAR(20)     NOT NULL CONSTRAINT DF_biz_alert_audit DEFAULT ('unaudited')
                      CONSTRAINT CK_biz_alert_audit CHECK (audit_status IN ('unaudited', 'audited')),
    audit_by          INT              NULL REFERENCES sys_user (id),
    audit_at          DATETIME2(3)     NULL,
    audit_remark      NVARCHAR(500)    NULL,
    close_status      NVARCHAR(20)     NOT NULL CONSTRAINT DF_biz_alert_close DEFAULT ('open')
                      CONSTRAINT CK_biz_alert_close CHECK (close_status IN ('open', 'closed')),
    close_by          INT              NULL REFERENCES sys_user (id),
    close_at          DATETIME2(3)     NULL,
    close_remark      NVARCHAR(500)    NULL,
    remark            NVARCHAR(500)    NULL,
    created_by        INT              NULL REFERENCES sys_user (id),
    created_at        DATETIME2(3)     NOT NULL CONSTRAINT DF_biz_alert_created DEFAULT (CURRENT_TIMESTAMP),
    updated_at        DATETIME2(3)     NOT NULL CONSTRAINT DF_biz_alert_updated DEFAULT (CURRENT_TIMESTAMP),
    CONSTRAINT UQ_biz_alert_code UNIQUE (tenant_id, code)
  );
CREATE TABLE biz_alert_item (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id     INT              NOT NULL CONSTRAINT DF_biz_alert_item_tenant DEFAULT (1),
    alert_id      INT              NOT NULL REFERENCES biz_alert (id) ON DELETE CASCADE,
    seq           INT              NOT NULL,               
    content       NVARCHAR(500)    NOT NULL,               
    detail        TEXT    NULL,                   
    created_at    DATETIME2(3)     NOT NULL CONSTRAINT DF_biz_alert_item_created DEFAULT (CURRENT_TIMESTAMP),
    CONSTRAINT UQ_biz_alert_item_seq UNIQUE (alert_id, seq)
  );
ALTER TABLE agent
    ADD alert_write_enabled BIT NOT NULL CONSTRAINT DF_agent_alertwrite DEFAULT (0);
CREATE INDEX IF NOT EXISTS IX_biz_alert_item_alert ON biz_alert_item (alert_id);
CREATE INDEX IF NOT EXISTS IX_biz_alert_status ON biz_alert (audit_status, close_status);
