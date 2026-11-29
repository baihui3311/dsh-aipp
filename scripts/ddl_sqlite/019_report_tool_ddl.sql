ALTER TABLE agent
    ADD report_enabled BIT NOT NULL CONSTRAINT DF_agent_report DEFAULT (1);
