-- ============================================================================
-- M10 Agent 迭代 1 种子数据（对应任务分解文档第 6 章全量）
-- 内容：8 权限点 / 2 内置角色 / 角色-权限 / 7 目录分类
--       / 通用智能体（agent + agent_version v1 + app_entry published，D-6）
--       / 菜单 dev 13 项 + sys 4 项 / 快捷操作 3 项
-- 铁律：16 个预置业务智能体一律不灌（check_seed.py 断言条目 = 0）
-- 注意：admin / demo 初始用户不在本脚本内，由 init_db.py 现场 bcrypt 哈希创建
-- 执行：scripts/init_db.py（pyodbc 按 GO 分批）；全部幂等（NOT EXISTS 守卫）
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

-- ==================== A. 权限点（8 个，6.2 节） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'menu:app')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'menu:app', N'企业应用面板', N'menu', NULL, N'全员基线');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'menu:dev')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'menu:dev', N'开发面板', N'menu', NULL, N'开发模式整树可见性');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'menu:sys')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'menu:sys', N'用户管理区', N'menu', NULL, N'侧栏底部用户管理折叠区');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'user:manage')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'user:manage', N'用户与组织管理', N'menu', NULL, N'users 接口写操作');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'role:manage')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'role:manage', N'角色权限管理', N'menu', NULL, N'roles 接口写操作');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'catalog:manage')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'catalog:manage', N'目录元数据管理', N'menu', NULL, N'迭代 4 后台启用，本期先建点');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'agent:chat')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'agent:chat', N'发起对话', N'agent', NULL, N'迭代 2 对话接口校验，本期先建点');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'datasource:read')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'datasource:read', N'数据源只读访问', N'datasource', NULL, N'迭代 3 启用，本期先建点');
GO

-- ==================== B. 内置角色（2 个，均 builtin=1） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.sys_role WHERE tenant_id = 1 AND code = N'r_admin')
INSERT INTO dbo.sys_role (code, name, description, builtin)
VALUES (N'r_admin', N'系统管理员', N'平台最高权限', 1);
GO
IF NOT EXISTS (SELECT 1 FROM dbo.sys_role WHERE tenant_id = 1 AND code = N'r_user')
INSERT INTO dbo.sys_role (code, name, description, builtin)
VALUES (N'r_user', N'业务用户', N'业务使用基线角色', 1);
GO

-- ==================== C. 角色-权限（6.1 节） ====================

-- r_admin = 全部 8 个权限点（契约 7.5：r_admin 固定持有全部权限点，随权限点新增自动覆盖）
INSERT INTO dbo.sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM dbo.sys_role r CROSS JOIN dbo.sys_permission p
WHERE r.tenant_id = 1 AND r.code = N'r_admin'
  AND NOT EXISTS (
    SELECT 1 FROM dbo.sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
GO

-- r_user = {menu:app, agent:chat}
INSERT INTO dbo.sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM dbo.sys_role r
JOIN dbo.sys_permission p ON p.code IN (N'menu:app', N'agent:chat')
WHERE r.tenant_id = 1 AND r.code = N'r_user'
  AND NOT EXISTS (
    SELECT 1 FROM dbo.sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
GO

-- ==================== D. 目录分类（7 个，6.3 节；icon_svg 存 SVG 内部元素标记） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.app_category WHERE tenant_id = 1 AND code = N'caigou')
INSERT INTO dbo.app_category (code, name, icon_svg, sort, enabled)
VALUES (N'caigou', N'采购类', N'<path d="M3 7h18l-2 10H5L3 7z"/><path d="M3 7l1-3h16l1 3"/>', 1, 1);
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_category WHERE tenant_id = 1 AND code = N'jihua')
INSERT INTO dbo.app_category (code, name, icon_svg, sort, enabled)
VALUES (N'jihua', N'计划类', N'<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18M8 4v4M16 4v4"/>', 2, 1);
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_category WHERE tenant_id = 1 AND code = N'shengchan')
INSERT INTO dbo.app_category (code, name, icon_svg, sort, enabled)
VALUES (N'shengchan', N'生产类', N'<path d="M3 20h18M5 20V9l7-5 7 5v11M9 20v-7h6v7"/>', 3, 1);
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_category WHERE tenant_id = 1 AND code = N'zhiliang')
INSERT INTO dbo.app_category (code, name, icon_svg, sort, enabled)
VALUES (N'zhiliang', N'质量类', N'<path d="M12 2l8 4v6c0 5-3.5 8-8 10-4.5-2-8-5-8-10V6l8-4z"/><path d="M9 12l2 2 4-4"/>', 4, 1);
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_category WHERE tenant_id = 1 AND code = N'cangchu')
INSERT INTO dbo.app_category (code, name, icon_svg, sort, enabled)
VALUES (N'cangchu', N'仓储物流类', N'<path d="M3 9l9-6 9 6v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V9z"/><path d="M9 21V12h6v9"/>', 5, 1);
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_category WHERE tenant_id = 1 AND code = N'shebei')
INSERT INTO dbo.app_category (code, name, icon_svg, sort, enabled)
VALUES (N'shebei', N'设备类', N'<circle cx="12" cy="12" r="4"/><path d="M12 2v3M12 19v3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M2 12h3M19 12h3M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1"/>', 6, 1);
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_category WHERE tenant_id = 1 AND code = N'general')
INSERT INTO dbo.app_category (code, name, icon_svg, sort, enabled)
VALUES (N'general', N'通用类', N'<path d="M12 2l3 7h7l-5.5 4 2 7L12 16l-6.5 4 2-7L2 9h7z"/>', 7, 1);
GO

-- ==================== E. 通用智能体（6.4 节；第一期唯一条目，D-6） ====================
-- ※ 迭代 6 灌库脚本不得重复插入本条目（D-6 / 风险 R2）

-- agent 定义
IF NOT EXISTS (SELECT 1 FROM dbo.agent WHERE tenant_id = 1 AND code = N'general-agent')
INSERT INTO dbo.agent
  (code, name, category_code, model, system_prompt, welcome_prompt, guardrails_json, datasource_id, status, version, created_by)
VALUES
  (N'general-agent', N'通用智能体', N'general', NULL,
   N'你是 M10 Agent 平台的通用智能助理，面向制造业用户提供问答、分析与办公协助。回答结论先行、条理清晰；不确定时明确说明，不编造数据。',
   N'你好，我是通用智能体。可直接向我提问，例如：帮我润色一份通知、解释一个概念、起草一份周报。',
   N'{"max_steps":8,"timeout_sec":120,"readonly":false}', NULL, N'published', 1, 1);
GO

-- agent_version v1 全量定义快照
IF NOT EXISTS (
  SELECT 1 FROM dbo.agent_version av
  JOIN dbo.agent a ON a.id = av.agent_id
  WHERE a.tenant_id = 1 AND a.code = N'general-agent' AND av.version = 1
)
INSERT INTO dbo.agent_version (agent_id, version, definition_json, change_note, created_by)
SELECT a.id, 1,
  N'{"code":"general-agent","name":"通用智能体","category_code":"general","model":null,'
  + N'"system_prompt":"你是 M10 Agent 平台的通用智能助理，面向制造业用户提供问答、分析与办公协助。回答结论先行、条理清晰；不确定时明确说明，不编造数据。",'
  + N'"welcome_prompt":"你好，我是通用智能体。可直接向我提问，例如：帮我润色一份通知、解释一个概念、起草一份周报。",'
  + N'"guardrails":{"max_steps":8,"timeout_sec":120,"readonly":false},'
  + N'"datasource_id":null,"status":"published","version":1}',
  N'迭代1 初始上架（第一期唯一条目）', 1
FROM dbo.agent a
WHERE a.tenant_id = 1 AND a.code = N'general-agent';
GO

-- app_entry：上架到「通用类」，published，全员可见
IF NOT EXISTS (
  SELECT 1 FROM dbo.app_entry e
  JOIN dbo.app_category c ON c.id = e.category_id
  WHERE e.tenant_id = 1 AND c.code = N'general' AND e.agent_code = N'general-agent'
)
INSERT INTO dbo.app_entry (category_id, agent_code, sort, visibility_json, publish_status, datasource_id, published_at)
SELECT c.id, N'general-agent', 1, N'{"mode":"all"}', N'published', NULL, SYSUTCDATETIME()
FROM dbo.app_category c
WHERE c.tenant_id = 1 AND c.code = N'general';
GO

-- ==================== F. 菜单（6.5 节：dev 13 项 + sys 4 项） ====================
-- 角标规则：count:agents = agent 表 published 计数（迭代 1 = 1）；
--           count:skills 本期 resolver 未注册 → 返回 null，前端隐藏角标（严禁回填假数字）

-- ---- dev 面板 section 1 ----
IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-new-chat')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'dev', N'dev-new-chat', N'新建对话',
  N'<path d="M21 11.5a8.5 8.5 0 0 1-8.5 8.5H4l2.3-2.9A8.5 8.5 0 1 1 21 11.5z"/><path d="M12 8.5v6M9 11.5h6"/>',
  N'/chat/new', 1, 1, NULL, N'menu:dev');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-cron')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'dev', N'dev-cron', N'定时任务',
  N'<circle cx="12" cy="13" r="8"/><path d="M12 9v4l3 2M9 2h6"/>',
  N'/dev/cron', 1, 2, NULL, N'menu:dev');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-agents')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'dev', N'dev-agents', N'智能体',
  N'<rect x="5" y="8" width="14" height="11" rx="2"/><path d="M12 4v4M9 13h.01M15 13h.01M2 12v4M22 12v4"/>',
  N'/dev/agents', 1, 3, N'count:agents', N'menu:dev');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-skills')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'dev', N'dev-skills', N'技能',
  N'<path d="M14 4l1.8 4.2L20 10l-4.2 1.8L14 16l-1.8-4.2L8 10l4.2-1.8L14 4z"/><path d="M5 15l4.5 4.5M4 20l1-1"/>',
  N'/dev/skills', 1, 4, N'count:skills', N'menu:dev');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-commands')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'dev', N'dev-commands', N'命令',
  N'<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 10l3 3-3 3M13 16h4"/>',
  N'/dev/commands', 1, 5, NULL, N'menu:dev');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-mcp')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'dev', N'dev-mcp', N'MCP 服务器',
  N'<rect x="4" y="4" width="16" height="6" rx="1.5"/><rect x="4" y="14" width="16" height="6" rx="1.5"/><path d="M8 7h.01M8 17h.01M13 7h3M13 17h3"/>',
  N'/dev/mcp', 1, 6, NULL, N'menu:dev');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-plugins')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'dev', N'dev-plugins', N'插件',
  N'<path d="M9 7V4M15 7V4M7 7h10v4a5 5 0 0 1-10 0V7zM12 16v5"/>',
  N'/dev/plugins', 1, 7, NULL, N'menu:dev');
GO

-- ---- dev 面板 section 2 ----
IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-history')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'dev', N'dev-history', N'历史对话',
  N'<path d="M3.5 12a8.5 8.5 0 1 0 2.5-6L3.5 8.5"/><path d="M3.5 3.5v5h5M12 8v4.5l3 2"/>',
  N'/dev/history', 2, 1, NULL, N'menu:dev');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-tasks')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'dev', N'dev-tasks', N'任务管理',
  N'<path d="M9 6h11M9 12h11M9 18h11"/><path d="M3.5 5.5l1.2 1.2 2.3-2.4M3.5 11.5l1.2 1.2 2.3-2.4M3.5 17.5l1.2 1.2 2.3-2.4"/>',
  N'/dev/tasks', 2, 2, NULL, N'menu:dev');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-datasource')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'dev', N'dev-datasource', N'数据源',
  N'<ellipse cx="12" cy="5.5" rx="7.5" ry="3"/><path d="M4.5 5.5v13c0 1.7 3.4 3 7.5 3s7.5-1.3 7.5-3v-13"/><path d="M4.5 12c0 1.7 3.4 3 7.5 3s7.5-1.3 7.5-3"/>',
  N'/dev/datasources', 2, 3, NULL, N'menu:dev');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-apikeys')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'dev', N'dev-apikeys', N'API 密钥',
  N'<circle cx="8" cy="12" r="4.5"/><path d="M12 12h9M17.5 12v4M21 12v2.8"/>',
  N'/dev/api-keys', 2, 4, NULL, N'menu:dev');
GO

-- ---- dev 面板 section 3 ----
IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-logs')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'dev', N'dev-logs', N'运行日志',
  N'<path d="M6 2.5h8.5L20 8v13.5H6V2.5z"/><path d="M14 2.5V8h6M9.5 13h5M9.5 16.5h5"/>',
  N'/dev/logs', 3, 1, NULL, N'menu:dev');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-audit')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'dev', N'dev-audit', N'安全审计',
  N'<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/>',
  N'/dev/audit', 3, 2, NULL, N'menu:dev');
GO

-- ---- sys 面板（用户管理区，D-7：panel='sys'） ----
IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'sys' AND code = N'sys-users')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'sys', N'sys-users', N'用户列表',
  N'<circle cx="9" cy="8" r="3.8"/><path d="M2.5 20.5c0-3.8 2.9-6 6.5-6s6.5 2.2 6.5 6"/><path d="M16.5 4.6a3.8 3.8 0 0 1 0 7M18.8 14.9c1.7 1 2.7 2.8 2.7 5.6"/>',
  N'/sys/users', 1, 1, NULL, N'menu:sys');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'sys' AND code = N'sys-roles')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'sys', N'sys-roles', N'角色权限',
  N'<path d="M12 2.5l7.5 3.7v5.6c0 4.7-3.3 7.5-7.5 9.2-4.2-1.7-7.5-4.5-7.5-9.2V6.2L12 2.5z"/><circle cx="12" cy="10.5" r="2.2"/><path d="M12 12.7V16"/>',
  N'/sys/roles', 1, 2, NULL, N'menu:sys');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'sys' AND code = N'sys-orgs')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'sys', N'sys-orgs', N'组织架构',
  N'<rect x="9" y="2.5" width="6" height="5" rx="1"/><rect x="3" y="16.5" width="6" height="5" rx="1"/><rect x="15" y="16.5" width="6" height="5" rx="1"/><path d="M12 7.5V12M6 16.5v-3a1.5 1.5 0 0 1 1.5-1.5h9a1.5 1.5 0 0 1 1.5 1.5v3"/>',
  N'/sys/orgs', 1, 3, NULL, N'menu:sys');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'sys' AND code = N'sys-security')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'sys', N'sys-security', N'安全策略',
  N'<rect x="5" y="10.5" width="14" height="10" rx="2"/><path d="M8 10.5V7.5a4 4 0 0 1 8 0v3M12 14.5v2.5"/>',
  N'/sys/security', 1, 4, NULL, N'menu:sys');
GO

-- ==================== G. 快捷操作（3 项，6.6 节；行为=回填输入框） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.app_quick_action WHERE tenant_id = 1 AND code = N'qa-saas')
INSERT INTO dbo.app_quick_action (code, name, icon_svg, action_json, sort, enabled)
VALUES (N'qa-saas', N'查询SaaS',
  N'<circle cx="11" cy="11" r="7"/><path d="M20.5 20.5L16 16"/>',
  N'{"type":"fill_input","text":"查询SaaS"}', 1, 1);
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_quick_action WHERE tenant_id = 1 AND code = N'qa-data')
INSERT INTO dbo.app_quick_action (code, name, icon_svg, action_json, sort, enabled)
VALUES (N'qa-data', N'企业数据分析',
  N'<path d="M3.5 3.5v17h17"/><path d="M8 16.5v-4M12.5 16.5v-8M17 16.5v-6"/>',
  N'{"type":"fill_input","text":"企业数据分析"}', 2, 1);
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_quick_action WHERE tenant_id = 1 AND code = N'qa-report')
INSERT INTO dbo.app_quick_action (code, name, icon_svg, action_json, sort, enabled)
VALUES (N'qa-report', N'生成生产报表',
  N'<path d="M6 2.5h8.5L20 8v13.5H6V2.5z"/><path d="M14 2.5V8h6M9 17v-3M12 17v-5M15 17v-2"/>',
  N'{"type":"fill_input","text":"生成生产报表"}', 3, 1);
GO

COMMIT;
GO

PRINT N'001_core_seed.sql 执行完成（幂等守卫，可重复执行；16 个预置业务智能体未灌入）';
GO
