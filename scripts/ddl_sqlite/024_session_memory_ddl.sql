CREATE TABLE IF NOT EXISTS user_profile (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id      INT NOT NULL CONSTRAINT DF_user_profile_tenant DEFAULT (1),
  user_id        INT NOT NULL CONSTRAINT FK_user_profile_user REFERENCES sys_user (id),
  profile_key    NVARCHAR(64)  NOT NULL,
  value_json     TEXT NOT NULL,
  created_at     DATETIME2(3) NOT NULL CONSTRAINT DF_user_profile_ca DEFAULT (CURRENT_TIMESTAMP),
  updated_at     DATETIME2(3) NOT NULL CONSTRAINT DF_user_profile_ua DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT UQ_user_profile_key UNIQUE (tenant_id, user_id, profile_key),
  CONSTRAINT CK_user_profile_json CHECK (json_valid(value_json) = 1)
);
CREATE INDEX IF NOT EXISTS IX_user_profile_user ON user_profile (tenant_id, user_id);
CREATE TABLE IF NOT EXISTS chat_memory (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id      INT NOT NULL CONSTRAINT DF_chat_memory_tenant DEFAULT (1),
  user_id        INT NOT NULL CONSTRAINT FK_chat_memory_user REFERENCES sys_user (id),
  session_id     BIGINT NULL,               
  content        TEXT NOT NULL,
  embedding      BLOB NULL,       
  content_tokens INT NULL,
  created_at     DATETIME2(3) NOT NULL CONSTRAINT DF_chat_memory_ca DEFAULT (CURRENT_TIMESTAMP)
);
CREATE INDEX IF NOT EXISTS IX_chat_memory_user ON chat_memory (tenant_id, user_id);
ALTER TABLE chat_session ADD initial_state_json TEXT NULL;
ALTER TABLE chat_message
    ADD hidden BIT NOT NULL CONSTRAINT DF_chat_message_hidden DEFAULT (0);
ALTER TABLE agent
    ADD user_pref_enabled BIT NOT NULL CONSTRAINT DF_agent_userpref DEFAULT (0);
ALTER TABLE agent
    ADD memory_enabled BIT NOT NULL CONSTRAINT DF_agent_memory DEFAULT (0);
INSERT INTO sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by) SELECT 'chat', 'chat_compaction_prompt',
        '你是对话摘要助手。请把用户提供的多轮对话压缩为一份**交接摘要（handoff summary）**——读者是另一个 AI 助手，它只能看到这份摘要就要无缝接手任务。按以下固定结构分节输出：'||char(13) + char(10)
      + '1.【任务与进度】用户的原始目标、当前推进到哪一步、还剩什么没做；'||char(13) + char(10)
      + '2.【关键决策与口径】已确认的决定、用户纠正过的偏好、约定的口径与术语；'||char(13) + char(10)
      + '3.【数据引用】出现过的表/视图/指标名称与关键数值结论（原样保留数字，不得改写）；'||char(13) + char(10)
      + '4.【未完成事项与下一步】明确的待办与建议的继续方式。'||char(13) + char(10)
      + '约束：只陈述对话中存在的信息，不评价、不编造；【数据引用】中的数字必须与原文一致；直接输出摘要正文，不要开场白。', 'string',
        '滚动摘要压缩 system prompt（消费方=chat_service._compaction_system_prompt 热读；管理面可改，删除/缺省回退内置值）', 1 WHERE NOT EXISTS (SELECT 1 FROM sys_config WHERE tenant_id = 1 AND group_code = 'chat' AND cfg_key = 'chat_compaction_prompt');
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'session:read', '会话审计查看', 'menu', NULL,
        '024 批次5③：管理面只读会话查看器（原始消息流+meta，含撤回墓碑行）' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'session:read');
INSERT INTO sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM sys_role r CROSS JOIN sys_permission p
WHERE r.tenant_id = 1 AND r.code = 'r_admin'
  AND NOT EXISTS (
    SELECT 1 FROM sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
INSERT INTO app_menu (tenant_id, panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 1, 'dev', 'dev-sessions', '会话审计',
  '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 9h6M7 13h10M17 9h.01"/>',
  '/dev/sessions', 3, 9, NULL, 'session:read' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-sessions');
