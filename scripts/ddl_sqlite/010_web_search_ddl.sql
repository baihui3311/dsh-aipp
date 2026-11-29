ALTER TABLE sys_user
    ADD web_search_enabled BIT NOT NULL CONSTRAINT DF_sys_user_wse DEFAULT (0);
