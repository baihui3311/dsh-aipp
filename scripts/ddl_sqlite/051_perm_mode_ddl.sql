ALTER TABLE chat_session
    ADD permission_mode NVARCHAR(16) NULL
      CONSTRAINT CK_chat_session_perm_mode
      CHECK (permission_mode IN ('readonly', 'auto', 'full'));
