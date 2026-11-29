-- ============================================================================
-- M10 Agent 会话记忆基座 DDL（2026-09-11：ADK 对照「新建对话」优化 024）
-- 内容一：user_profile 新表 —— 用户级偏好状态（ADK get_user_state 对应物：
--         跨会话共享 (tenant_id,user_id,profile_key)；新建对话装配期注入 system；
--         save_user_pref 工具写侧闸=agent.user_pref_enabled）
--         value_json 存储信封口径：恒为 {"v": <值>} 对象——SQL Server 2016 的
--         ISJSON 只认 object/array 根（标量字符串根返回 0，2022 才支持），
--         信封使 CK 严格有效；信封仅在 user_profile_service 内解包
-- 内容二：chat_memory 新表 —— 对话记忆（ADK MemoryService 对应物；
--         embedding VARBINARY 同 kb_chunk 口径 bge-m3 float32x1024=4096 字节；
--         save_memory 工具写侧闸=agent.memory_enabled；_asm_memory_injection
--         每轮检索注入=ADK preload_memory 语义；session_id 弱引用不加 FK——
--         会话软删后记忆留存，归属校验应用层做）
-- 内容三：chat_session / chat_message 扩列
--   initial_state_json NVARCHAR(MAX) NULL —— 新建对话初始状态种子（ADK
--       create_session(state=...) 对应物；仅新建时消费；ISJSON 约束）
--   chat_message.hidden BIT NOT NULL DEFAULT 0 —— 轮级撤回墓碑（ADK rewind
--       对应物；行级标记：撤回=目标用户消息及其后全部可见行 hidden=1，装配/
--       回放/导出/列表预览统一过滤 hidden=0，续聊新消息 hidden=0 天然可见、
--       seq 仍 max+1 不与墓碑行冲突；消息物理保留非破坏性，重复撤回幂等）
-- 内容四：agent 表加列（智能体维度单点闸，同 kb_write_enabled 口径）
--   user_pref_enabled BIT NOT NULL DEFAULT 0 —— save_user_pref 授权开关
--   memory_enabled   BIT NOT NULL DEFAULT 0 —— save_memory 授权开关
-- 口径：运行期能力配置（同 channel_code/kb_write_enabled）——变更不升版本不产快照；
--       幂等（表/列已存在则跳过）；SQL Server 2016 兼容（无 DROP IF EXISTS /
--       CREATE OR ALTER / STRING_AGG）；本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[024-DDL] 会话记忆基座开始执行（user_profile/chat_memory 新表 + chat_session/agent 扩列）…';
GO

-- ==================== 1. user_profile（用户级偏好状态） ====================

IF OBJECT_ID(N'dbo.user_profile', N'U') IS NULL
CREATE TABLE dbo.user_profile (
  id             INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_user_profile PRIMARY KEY,
  tenant_id      INT NOT NULL CONSTRAINT DF_user_profile_tenant DEFAULT (1),
  user_id        INT NOT NULL CONSTRAINT FK_user_profile_user REFERENCES dbo.sys_user (id),
  profile_key    NVARCHAR(64)  NOT NULL,
  value_json     NVARCHAR(MAX) NOT NULL,
  created_at     DATETIME2(3) NOT NULL CONSTRAINT DF_user_profile_ca DEFAULT (SYSUTCDATETIME()),
  updated_at     DATETIME2(3) NOT NULL CONSTRAINT DF_user_profile_ua DEFAULT (SYSUTCDATETIME()),
  CONSTRAINT UQ_user_profile_key UNIQUE (tenant_id, user_id, profile_key),
  CONSTRAINT CK_user_profile_json CHECK (ISJSON(value_json) = 1)
);
PRINT N'[024-DDL] user_profile 已创建';
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_user_profile_user')
  CREATE INDEX IX_user_profile_user ON dbo.user_profile (tenant_id, user_id);
GO

-- ==================== 2. chat_memory（对话记忆） ====================

IF OBJECT_ID(N'dbo.chat_memory', N'U') IS NULL
CREATE TABLE dbo.chat_memory (
  id             BIGINT IDENTITY(1,1) NOT NULL CONSTRAINT PK_chat_memory PRIMARY KEY,
  tenant_id      INT NOT NULL CONSTRAINT DF_chat_memory_tenant DEFAULT (1),
  user_id        INT NOT NULL CONSTRAINT FK_chat_memory_user REFERENCES dbo.sys_user (id),
  session_id     BIGINT NULL,               -- 弱引用 chat_session.id（软删留存，不加 FK）
  content        NVARCHAR(MAX) NOT NULL,
  embedding      VARBINARY(MAX) NULL,       -- L2 归一化 float32x1024 小端=4096 字节；NULL=未嵌入
  content_tokens INT NULL,
  created_at     DATETIME2(3) NOT NULL CONSTRAINT DF_chat_memory_ca DEFAULT (SYSUTCDATETIME())
);
PRINT N'[024-DDL] chat_memory 已创建';
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_chat_memory_user')
  CREATE INDEX IX_chat_memory_user ON dbo.chat_memory (tenant_id, user_id);
GO

-- ==================== 3. chat_session / chat_message 扩列（初始 state 种子 + 撤回墓碑） ====================

IF COL_LENGTH(N'dbo.chat_session', N'initial_state_json') IS NULL
BEGIN
  ALTER TABLE dbo.chat_session ADD initial_state_json NVARCHAR(MAX) NULL;
  PRINT N'[024-DDL] chat_session.initial_state_json 已添加';
END
ELSE
  PRINT N'[024-DDL] chat_session.initial_state_json 已存在，跳过（幂等）';
GO

IF NOT EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = N'CK_cs_initial_state')
  ALTER TABLE dbo.chat_session ADD CONSTRAINT CK_cs_initial_state
    CHECK (initial_state_json IS NULL OR ISJSON(initial_state_json) = 1);
GO

IF COL_LENGTH(N'dbo.chat_message', N'hidden') IS NULL
BEGIN
  ALTER TABLE dbo.chat_message
    ADD hidden BIT NOT NULL CONSTRAINT DF_chat_message_hidden DEFAULT (0);
  PRINT N'[024-DDL] chat_message.hidden 已添加（BIT NOT NULL DEFAULT 0）';
END
ELSE
  PRINT N'[024-DDL] chat_message.hidden 已存在，跳过（幂等）';
GO

-- ==================== 4. agent 扩列（双工具智能体维度单点闸） ====================

IF COL_LENGTH(N'dbo.agent', N'user_pref_enabled') IS NULL
BEGIN
  ALTER TABLE dbo.agent
    ADD user_pref_enabled BIT NOT NULL CONSTRAINT DF_agent_userpref DEFAULT (0);
  PRINT N'[024-DDL] agent.user_pref_enabled 已添加（BIT NOT NULL DEFAULT 0）';
END
ELSE
  PRINT N'[024-DDL] agent.user_pref_enabled 已存在，跳过（幂等）';
GO

IF COL_LENGTH(N'dbo.agent', N'memory_enabled') IS NULL
BEGIN
  ALTER TABLE dbo.agent
    ADD memory_enabled BIT NOT NULL CONSTRAINT DF_agent_memory DEFAULT (0);
  PRINT N'[024-DDL] agent.memory_enabled 已添加（BIT NOT NULL DEFAULT 0）';
END
ELSE
  PRINT N'[024-DDL] agent.memory_enabled 已存在，跳过（幂等）';
GO

-- ==================== 5. sys_config 会话摘要 prompt 种子（批次4，热读可改） ====================
-- value 换行用 NCHAR(13)+NCHAR(10) 显式拼接（跨行字面量会被 sqlcmd 压平成单行）；读取侧 CRLF→LF 归一。

IF NOT EXISTS (SELECT 1 FROM dbo.sys_config WHERE tenant_id = 1 AND group_code = N'chat' AND cfg_key = N'chat_compaction_prompt')
INSERT INTO dbo.sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by)
VALUES (N'chat', N'chat_compaction_prompt',
        N'你是对话摘要助手。请把用户提供的多轮对话压缩为一份**交接摘要（handoff summary）**——读者是另一个 AI 助手，它只能看到这份摘要就要无缝接手任务。按以下固定结构分节输出：' + NCHAR(13) + NCHAR(10)
      + N'1.【任务与进度】用户的原始目标、当前推进到哪一步、还剩什么没做；' + NCHAR(13) + NCHAR(10)
      + N'2.【关键决策与口径】已确认的决定、用户纠正过的偏好、约定的口径与术语；' + NCHAR(13) + NCHAR(10)
      + N'3.【数据引用】出现过的表/视图/指标名称与关键数值结论（原样保留数字，不得改写）；' + NCHAR(13) + NCHAR(10)
      + N'4.【未完成事项与下一步】明确的待办与建议的继续方式。' + NCHAR(13) + NCHAR(10)
      + N'约束：只陈述对话中存在的信息，不评价、不编造；【数据引用】中的数字必须与原文一致；直接输出摘要正文，不要开场白。', N'string',
        N'滚动摘要压缩 system prompt（消费方=chat_service._compaction_system_prompt 热读；管理面可改，删除/缺省回退内置值）', 1);
ELSE
  PRINT N'[024-DDL] sys_config chat_compaction_prompt 已存在，跳过（幂等）';
GO

-- ==================== 6. 权限点 + 菜单种子（批次5③ 管理面会话查看器） ====================
-- session:read：跨用户只读会话审计（GET /chat/admin/sessions[/id]，chat.py 管理面段）；
-- r_admin 固定持有全部权限点（契约 7.5），新点自动覆盖，无需单独授权块。

IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'session:read')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'session:read', N'会话审计查看', N'menu', NULL,
        N'024 批次5③：管理面只读会话查看器（原始消息流+meta，含撤回墓碑行）');
ELSE
  PRINT N'[024-DDL] 权限点 session:read 已存在，跳过（幂等）';
GO

-- r_admin 授权块（同 001/005 C 节口径：固定持有全部权限点，新点重跑自动覆盖，幂等）

INSERT INTO dbo.sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM dbo.sys_role r CROSS JOIN dbo.sys_permission p
WHERE r.tenant_id = 1 AND r.code = N'r_admin'
  AND NOT EXISTS (
    SELECT 1 FROM dbo.sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
GO

-- dev-sessions 菜单（dev 面板「会话审计」，section 3 sort 9；可见性 catalog 按 session:read 过滤）

IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-sessions')
INSERT INTO dbo.app_menu (tenant_id, panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (1, N'dev', N'dev-sessions', N'会话审计',
  N'<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 9h6M7 13h10M17 9h.01"/>',
  N'/dev/sessions', 3, 9, NULL, N'session:read');
ELSE
  PRINT N'[024-DDL] 菜单 dev-sessions 已存在，跳过（幂等）';
GO

PRINT N'[024-DDL] 完成。用户偏好/对话记忆双工具授权=agent 单点闸（默认关闭，管理面按智能体开启）。';
GO
