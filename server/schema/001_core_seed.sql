INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'menu:app', '企业应用面板', 'menu', NULL, '全员基线' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'menu:app');
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'menu:dev', '开发面板', 'menu', NULL, '开发模式整树可见性' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'menu:dev');
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'menu:sys', '用户管理区', 'menu', NULL, '侧栏底部用户管理折叠区' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'menu:sys');
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'user:manage', '用户与组织管理', 'menu', NULL, 'users 接口写操作' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'user:manage');
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'role:manage', '角色权限管理', 'menu', NULL, 'roles 接口写操作' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'role:manage');
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'catalog:manage', '目录元数据管理', 'menu', NULL, '迭代 4 后台启用，本期先建点' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'catalog:manage');
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'agent:chat', '发起对话', 'agent', NULL, '迭代 2 对话接口校验，本期先建点' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'agent:chat');
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'datasource:read', '数据源只读访问', 'datasource', NULL, '迭代 3 启用，本期先建点' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'datasource:read');
INSERT INTO sys_role (code, name, description, builtin) SELECT 'r_admin', '系统管理员', '平台最高权限', 1 WHERE NOT EXISTS (SELECT 1 FROM sys_role WHERE tenant_id = 1 AND code = 'r_admin');
INSERT INTO sys_role (code, name, description, builtin) SELECT 'r_user', '业务用户', '业务使用基线角色', 1 WHERE NOT EXISTS (SELECT 1 FROM sys_role WHERE tenant_id = 1 AND code = 'r_user');
INSERT INTO sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM sys_role r CROSS JOIN sys_permission p
WHERE r.tenant_id = 1 AND r.code = 'r_admin'
  AND NOT EXISTS (
    SELECT 1 FROM sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
INSERT INTO sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM sys_role r
JOIN sys_permission p ON p.code IN ('menu:app', 'agent:chat')
WHERE r.tenant_id = 1 AND r.code = 'r_user'
  AND NOT EXISTS (
    SELECT 1 FROM sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
INSERT INTO app_category (code, name, icon_svg, sort, enabled) SELECT 'caigou', '采购类', '<path d="M3 7h18l-2 10H5L3 7z"/><path d="M3 7l1-3h16l1 3"/>', 1, 1 WHERE NOT EXISTS (SELECT 1 FROM app_category WHERE tenant_id = 1 AND code = 'caigou');
INSERT INTO app_category (code, name, icon_svg, sort, enabled) SELECT 'jihua', '计划类', '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18M8 4v4M16 4v4"/>', 2, 1 WHERE NOT EXISTS (SELECT 1 FROM app_category WHERE tenant_id = 1 AND code = 'jihua');
INSERT INTO app_category (code, name, icon_svg, sort, enabled) SELECT 'shengchan', '生产类', '<path d="M3 20h18M5 20V9l7-5 7 5v11M9 20v-7h6v7"/>', 3, 1 WHERE NOT EXISTS (SELECT 1 FROM app_category WHERE tenant_id = 1 AND code = 'shengchan');
INSERT INTO app_category (code, name, icon_svg, sort, enabled) SELECT 'zhiliang', '质量类', '<path d="M12 2l8 4v6c0 5-3.5 8-8 10-4.5-2-8-5-8-10V6l8-4z"/><path d="M9 12l2 2 4-4"/>', 4, 1 WHERE NOT EXISTS (SELECT 1 FROM app_category WHERE tenant_id = 1 AND code = 'zhiliang');
INSERT INTO app_category (code, name, icon_svg, sort, enabled) SELECT 'cangchu', '仓储物流类', '<path d="M3 9l9-6 9 6v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V9z"/><path d="M9 21V12h6v9"/>', 5, 1 WHERE NOT EXISTS (SELECT 1 FROM app_category WHERE tenant_id = 1 AND code = 'cangchu');
INSERT INTO app_category (code, name, icon_svg, sort, enabled) SELECT 'shebei', '设备类', '<circle cx="12" cy="12" r="4"/><path d="M12 2v3M12 19v3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M2 12h3M19 12h3M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1"/>', 6, 1 WHERE NOT EXISTS (SELECT 1 FROM app_category WHERE tenant_id = 1 AND code = 'shebei');
INSERT INTO app_category (code, name, icon_svg, sort, enabled) SELECT 'general', '通用类', '<path d="M12 2l3 7h7l-5.5 4 2 7L12 16l-6.5 4 2-7L2 9h7z"/>', 7, 1 WHERE NOT EXISTS (SELECT 1 FROM app_category WHERE tenant_id = 1 AND code = 'general');
INSERT INTO agent (code, name, category_code, model, system_prompt, welcome_prompt, guardrails_json, datasource_id, status, version, created_by) SELECT 'general-agent', '通用智能体', 'general', NULL,
   '你是 M10 Agent 平台的通用智能助理，面向制造业用户提供问答、分析与办公协助。回答结论先行、条理清晰；不确定时明确说明，不编造数据。',
   '你好，我是通用智能体。可直接向我提问，例如：帮我润色一份通知、解释一个概念、起草一份周报。',
   '{"max_steps":8,"timeout_sec":120,"readonly":false}', NULL, 'published', 1, 1 WHERE NOT EXISTS (SELECT 1 FROM agent WHERE tenant_id = 1 AND code = 'general-agent');
INSERT INTO agent_version (agent_id, version, definition_json, change_note, created_by) SELECT a.id, 1,
  '{"code":"general-agent","name":"通用智能体","category_code":"general","model":null,'||'"system_prompt":"你是 M10 Agent 平台的通用智能助理，面向制造业用户提供问答、分析与办公协助。回答结论先行、条理清晰；不确定时明确说明，不编造数据。",'||'"welcome_prompt":"你好，我是通用智能体。可直接向我提问，例如：帮我润色一份通知、解释一个概念、起草一份周报。",'||'"guardrails":{"max_steps":8,"timeout_sec":120,"readonly":false},'||'"datasource_id":null,"status":"published","version":1}',
  '迭代1 初始上架（第一期唯一条目）', 1
FROM agent a
WHERE a.tenant_id = 1 AND a.code = 'general-agent' AND NOT EXISTS (SELECT 1 FROM agent_version av
  JOIN agent a ON a.id = av.agent_id
  WHERE a.tenant_id = 1 AND a.code = 'general-agent' AND av.version = 1);
INSERT INTO app_entry (category_id, agent_code, sort, visibility_json, publish_status, datasource_id, published_at) SELECT c.id, 'general-agent', 1, '{"mode":"all"}', 'published', NULL, CURRENT_TIMESTAMP
FROM app_category c
WHERE c.tenant_id = 1 AND c.code = 'general' AND NOT EXISTS (SELECT 1 FROM app_entry e
  JOIN app_category c ON c.id = e.category_id
  WHERE e.tenant_id = 1 AND c.code = 'general' AND e.agent_code = 'general-agent');
INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'dev', 'dev-new-chat', '新建对话',
  '<path d="M21 11.5a8.5 8.5 0 0 1-8.5 8.5H4l2.3-2.9A8.5 8.5 0 1 1 21 11.5z"/><path d="M12 8.5v6M9 11.5h6"/>',
  '/chat/new', 1, 1, NULL, 'menu:dev' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-new-chat');
INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'dev', 'dev-cron', '定时任务',
  '<circle cx="12" cy="13" r="8"/><path d="M12 9v4l3 2M9 2h6"/>',
  '/dev/cron', 1, 2, NULL, 'menu:dev' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-cron');
INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'dev', 'dev-agents', '智能体',
  '<rect x="5" y="8" width="14" height="11" rx="2"/><path d="M12 4v4M9 13h.01M15 13h.01M2 12v4M22 12v4"/>',
  '/dev/agents', 1, 3, 'count:agents', 'menu:dev' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-agents');
INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'dev', 'dev-skills', '技能',
  '<path d="M14 4l1.8 4.2L20 10l-4.2 1.8L14 16l-1.8-4.2L8 10l4.2-1.8L14 4z"/><path d="M5 15l4.5 4.5M4 20l1-1"/>',
  '/dev/skills', 1, 4, 'count:skills', 'menu:dev' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-skills');
INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'dev', 'dev-commands', '命令',
  '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 10l3 3-3 3M13 16h4"/>',
  '/dev/commands', 1, 5, NULL, 'menu:dev' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-commands');
INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'dev', 'dev-mcp', 'MCP 服务器',
  '<rect x="4" y="4" width="16" height="6" rx="1.5"/><rect x="4" y="14" width="16" height="6" rx="1.5"/><path d="M8 7h.01M8 17h.01M13 7h3M13 17h3"/>',
  '/dev/mcp', 1, 6, NULL, 'menu:dev' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-mcp');
INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'dev', 'dev-plugins', '插件',
  '<path d="M9 7V4M15 7V4M7 7h10v4a5 5 0 0 1-10 0V7zM12 16v5"/>',
  '/dev/plugins', 1, 7, NULL, 'menu:dev' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-plugins');
INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'dev', 'dev-history', '历史对话',
  '<path d="M3.5 12a8.5 8.5 0 1 0 2.5-6L3.5 8.5"/><path d="M3.5 3.5v5h5M12 8v4.5l3 2"/>',
  '/dev/history', 2, 1, NULL, 'menu:dev' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-history');
INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'dev', 'dev-tasks', '任务管理',
  '<path d="M9 6h11M9 12h11M9 18h11"/><path d="M3.5 5.5l1.2 1.2 2.3-2.4M3.5 11.5l1.2 1.2 2.3-2.4M3.5 17.5l1.2 1.2 2.3-2.4"/>',
  '/dev/tasks', 2, 2, NULL, 'menu:dev' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-tasks');
INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'dev', 'dev-datasource', '数据源',
  '<ellipse cx="12" cy="5.5" rx="7.5" ry="3"/><path d="M4.5 5.5v13c0 1.7 3.4 3 7.5 3s7.5-1.3 7.5-3v-13"/><path d="M4.5 12c0 1.7 3.4 3 7.5 3s7.5-1.3 7.5-3"/>',
  '/dev/datasources', 2, 3, NULL, 'menu:dev' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-datasource');
INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'dev', 'dev-apikeys', 'API 密钥',
  '<circle cx="8" cy="12" r="4.5"/><path d="M12 12h9M17.5 12v4M21 12v2.8"/>',
  '/dev/api-keys', 2, 4, NULL, 'menu:dev' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-apikeys');
INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'dev', 'dev-logs', '运行日志',
  '<path d="M6 2.5h8.5L20 8v13.5H6V2.5z"/><path d="M14 2.5V8h6M9.5 13h5M9.5 16.5h5"/>',
  '/dev/logs', 3, 1, NULL, 'menu:dev' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-logs');
INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'dev', 'dev-audit', '安全审计',
  '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/>',
  '/dev/audit', 3, 2, NULL, 'menu:dev' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-audit');
INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'sys', 'sys-users', '用户列表',
  '<circle cx="9" cy="8" r="3.8"/><path d="M2.5 20.5c0-3.8 2.9-6 6.5-6s6.5 2.2 6.5 6"/><path d="M16.5 4.6a3.8 3.8 0 0 1 0 7M18.8 14.9c1.7 1 2.7 2.8 2.7 5.6"/>',
  '/sys/users', 1, 1, NULL, 'menu:sys' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'sys' AND code = 'sys-users');
INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'sys', 'sys-roles', '角色权限',
  '<path d="M12 2.5l7.5 3.7v5.6c0 4.7-3.3 7.5-7.5 9.2-4.2-1.7-7.5-4.5-7.5-9.2V6.2L12 2.5z"/><circle cx="12" cy="10.5" r="2.2"/><path d="M12 12.7V16"/>',
  '/sys/roles', 1, 2, NULL, 'menu:sys' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'sys' AND code = 'sys-roles');
INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'sys', 'sys-orgs', '组织架构',
  '<rect x="9" y="2.5" width="6" height="5" rx="1"/><rect x="3" y="16.5" width="6" height="5" rx="1"/><rect x="15" y="16.5" width="6" height="5" rx="1"/><path d="M12 7.5V12M6 16.5v-3a1.5 1.5 0 0 1 1.5-1.5h9a1.5 1.5 0 0 1 1.5 1.5v3"/>',
  '/sys/orgs', 1, 3, NULL, 'menu:sys' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'sys' AND code = 'sys-orgs');
INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'sys', 'sys-security', '安全策略',
  '<rect x="5" y="10.5" width="14" height="10" rx="2"/><path d="M8 10.5V7.5a4 4 0 0 1 8 0v3M12 14.5v2.5"/>',
  '/sys/security', 1, 4, NULL, 'menu:sys' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'sys' AND code = 'sys-security');
INSERT INTO app_quick_action (code, name, icon_svg, action_json, sort, enabled) SELECT 'qa-saas', '查询SaaS',
  '<circle cx="11" cy="11" r="7"/><path d="M20.5 20.5L16 16"/>',
  '{"type":"fill_input","text":"查询SaaS"}', 1, 1 WHERE NOT EXISTS (SELECT 1 FROM app_quick_action WHERE tenant_id = 1 AND code = 'qa-saas');
INSERT INTO app_quick_action (code, name, icon_svg, action_json, sort, enabled) SELECT 'qa-data', '企业数据分析',
  '<path d="M3.5 3.5v17h17"/><path d="M8 16.5v-4M12.5 16.5v-8M17 16.5v-6"/>',
  '{"type":"fill_input","text":"企业数据分析"}', 2, 1 WHERE NOT EXISTS (SELECT 1 FROM app_quick_action WHERE tenant_id = 1 AND code = 'qa-data');
INSERT INTO app_quick_action (code, name, icon_svg, action_json, sort, enabled) SELECT 'qa-report', '生成生产报表',
  '<path d="M6 2.5h8.5L20 8v13.5H6V2.5z"/><path d="M14 2.5V8h6M9 17v-3M12 17v-5M15 17v-2"/>',
  '{"type":"fill_input","text":"生成生产报表"}', 3, 1 WHERE NOT EXISTS (SELECT 1 FROM app_quick_action WHERE tenant_id = 1 AND code = 'qa-report');
