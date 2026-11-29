ALTER TABLE chat_memory
    ADD usage_count INT NOT NULL CONSTRAINT DF_chat_memory_usagecnt DEFAULT (0);
ALTER TABLE chat_memory
    ADD last_used_at DATETIME2(3) NULL;
ALTER TABLE chat_memory
    ADD is_active BIT NOT NULL CONSTRAINT DF_chat_memory_isactive DEFAULT (1);
