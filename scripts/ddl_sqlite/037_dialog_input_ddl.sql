ALTER TABLE app_entry
    ADD chat_input_enabled BIT NOT NULL CONSTRAINT DF_app_entry_chat_input_enabled DEFAULT (1);
ALTER TABLE sys_user
    ADD chat_input_enabled BIT NOT NULL CONSTRAINT DF_sys_user_chat_input_enabled DEFAULT (1);
