ALTER TABLE agent
    ADD skill_install_enabled BIT NOT NULL CONSTRAINT DF_agent_skillinstall DEFAULT (0);
