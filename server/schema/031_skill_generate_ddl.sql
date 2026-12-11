ALTER TABLE agent
    ADD skill_write_enabled BIT NOT NULL CONSTRAINT DF_agent_skillwrite DEFAULT (0);
