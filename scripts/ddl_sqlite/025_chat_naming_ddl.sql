INSERT INTO sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by) SELECT 'chat', 'chat_naming_enabled', '1', 'bool',
        '新会话自动起名总开关（消费方=chat_service._maybe_schedule_naming 热读；置 0 即回退「首条消息前 20 字」截断标题，零重启生效）', 1 WHERE NOT EXISTS (SELECT 1 FROM sys_config WHERE tenant_id = 1 AND group_code = 'chat' AND cfg_key = 'chat_naming_enabled');
INSERT INTO sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by) SELECT 'chat', 'chat_naming_prompt',
        '你是会话命名助手。请根据用户的第一条消息，为这次对话起一个简短标题。要求：1. 概括用户意图或主题，不逐字复制原文；2. 不超过 12 个字；3. 直接输出标题正文，不要引号、句号或任何前后缀。', 'string',
        '会话自动起名 system prompt（消费方=chat_service._naming_system_prompt 热读；管理面可改，删除/缺省回退内置值）', 1 WHERE NOT EXISTS (SELECT 1 FROM sys_config WHERE tenant_id = 1 AND group_code = 'chat' AND cfg_key = 'chat_naming_prompt');
