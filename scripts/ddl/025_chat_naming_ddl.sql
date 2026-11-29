-- ============================================================
-- 025 会话自动起名（codex 对照批次 N，2026-09-11）
-- 幂等种子：sys_config 两条（chat 组）。不建表不建列（chat_session.title 已存在）。
-- 消费方：chat_service._maybe_schedule_naming / _naming_system_prompt（热读，
-- 管理面改后即时生效；删除/缺省回退内置值与默认开启）。
-- ============================================================

-- ==================== 1. 起名总开关（bool，默认开启） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.sys_config WHERE tenant_id = 1 AND group_code = N'chat' AND cfg_key = N'chat_naming_enabled')
INSERT INTO dbo.sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by)
VALUES (N'chat', N'chat_naming_enabled', N'1', N'bool',
        N'新会话自动起名总开关（消费方=chat_service._maybe_schedule_naming 热读；置 0 即回退「首条消息前 20 字」截断标题，零重启生效）', 1);
ELSE
  PRINT N'[025-DDL] sys_config chat_naming_enabled 已存在，跳过（幂等）';
GO

-- ==================== 2. 起名 system prompt（string，单行） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.sys_config WHERE tenant_id = 1 AND group_code = N'chat' AND cfg_key = N'chat_naming_prompt')
INSERT INTO dbo.sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by)
VALUES (N'chat', N'chat_naming_prompt',
        N'你是会话命名助手。请根据用户的第一条消息，为这次对话起一个简短标题。要求：1. 概括用户意图或主题，不逐字复制原文；2. 不超过 12 个字；3. 直接输出标题正文，不要引号、句号或任何前后缀。', N'string',
        N'会话自动起名 system prompt（消费方=chat_service._naming_system_prompt 热读；管理面可改，删除/缺省回退内置值）', 1);
ELSE
  PRINT N'[025-DDL] sys_config chat_naming_prompt 已存在，跳过（幂等）';
GO

PRINT N'[025-DDL] 完成：会话自动起名 sys_config 种子（幂等）';
GO
