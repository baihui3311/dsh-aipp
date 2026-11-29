ALTER TABLE agent
    ADD kb_write_enabled BIT NOT NULL CONSTRAINT DF_agent_kbwrite DEFAULT (0);
