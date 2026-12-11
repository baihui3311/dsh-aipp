ALTER TABLE agent
    ADD task_write_enabled BIT NOT NULL
      CONSTRAINT DF_agent_task_write DEFAULT (0);
