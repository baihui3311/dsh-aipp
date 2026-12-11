INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'org:manage', '组织架构-管理', 'menu', NULL,
        '迭代 10：组织架构模块管理点（R10-01；部门树增删改/移动/停用/删除保护全挂本点）' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'org:manage');
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'skill:manage', '技能-管理', 'skill', NULL,
        '迭代 10：技能包模块管理点（R10-03；上传/审查/启停/删除全挂本点）' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'skill:manage');
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'command:confirm', '受控命令-确认', 'write', NULL,
        '迭代 10：受控写命令确认点（R10-07；确认卡片执行写操作的闸门）' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'command:confirm');
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'mcp:manage', 'MCP 服务器-管理', 'datasource', NULL,
        '迭代 10：MCP 服务器模块管理点（R10-10；族归位 datasource，PRD §5）' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'mcp:manage');
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'config:manage', '系统设置-管理', 'menu', NULL,
        '迭代 10：系统设置模块管理点（R10-09；sys_config KV 读写全挂本点）' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'config:manage');
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'apikey:manage', 'API 密钥-管理', 'menu', NULL,
        '迭代 10：API 密钥模块管理点（R10-14 P1；签发/吊销/scope 配置全挂本点）' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'apikey:manage');
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'plugin:manage', '插件-管理', 'skill', NULL,
        '迭代 10：插件模块管理点（R10-15 P1；安装/启停/卸载全挂本点）' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'plugin:manage');
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'expert:manage', '专家中心-管理', 'agent', NULL,
        '迭代 10：专家中心模块管理点（R10-16 P1；SOUL 卡/技能挂载/通道指定全挂本点）' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'expert:manage');
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'scope:manage', '数据范围-管理', 'menu', NULL,
        '迭代 10：数据范围模块管理点（R10-22 P1；用户范围绑定/范围列登记全挂本点）' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'scope:manage');
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'model:manage', '模型通道-管理', 'menu', NULL,
        '迭代 10：模型通道模块管理点（R10-23 P1；通道增删改/默认指定/连通测试全挂本点）' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'model:manage');
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'skill:iter10-demo-skill:use', '演示报工助手-使用', 'skill', NULL,
        '迭代 10：示例技能「演示报工助手」使用点（技能粒度使用点传统；对话 NULL/技能注入闸）' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'skill:iter10-demo-skill:use');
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
JOIN sys_permission p ON p.code IN ('skill:iter10-demo-skill:use')
WHERE r.tenant_id = 1 AND r.code = 'r_user'
  AND NOT EXISTS (
    SELECT 1 FROM sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
UPDATE app_menu SET permission_code = 'org:manage'
WHERE tenant_id = 1 AND panel = 'sys' AND code = 'sys-orgs' AND permission_code <> 'org:manage';
UPDATE app_menu SET permission_code = 'skill:manage'
WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-skills' AND permission_code <> 'skill:manage';
UPDATE app_menu SET permission_code = 'command:confirm'
WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-commands' AND permission_code <> 'command:confirm';
UPDATE app_menu SET permission_code = 'mcp:manage'
WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-mcp' AND permission_code <> 'mcp:manage';
UPDATE app_menu SET permission_code = 'plugin:manage'
WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-plugins' AND permission_code <> 'plugin:manage';
UPDATE app_menu SET permission_code = 'apikey:manage'
WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-apikeys' AND permission_code <> 'apikey:manage';
UPDATE app_menu SET permission_code = 'task:manage'
WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-tasks' AND permission_code <> 'task:manage';
INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'sys', 'sys-config', '系统设置',
  '<path d="M12 2l8 4v6c0 5-3.5 8-8 10-4.5-2-8-5-8-10V6l8-4z"/>',
  '/sys/config', 1, 5, NULL, 'config:manage' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'sys' AND code = 'sys-config');
INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'dev', 'dev-experts', '专家中心',
  '<circle cx="12" cy="8" r="4"/><path d="M4 20c0-4 4-6 8-6s8 2 8 6"/>',
  '/dev/experts', 1, 8, NULL, 'expert:manage' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-experts');
INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'dev', 'dev-models', '模型通道',
  '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>',
  '/dev/models', 1, 9, NULL, 'model:manage' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-models');
INSERT INTO sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by) SELECT 'command', 'command.confirm_expire_hours', '24', 'int',
        '待确认命令超时小时数（消费方=command_service.expire_stale_drafts）', 1 WHERE NOT EXISTS (SELECT 1 FROM sys_config WHERE tenant_id = 1 AND group_code = 'command' AND cfg_key = 'command.confirm_expire_hours');
INSERT INTO sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by) SELECT 'scope', 'data_scope.enforce', 'off', 'string',
        '行级过滤总开关（预留，本期不消费——行为=绑定即过滤，D10-4）', 1 WHERE NOT EXISTS (SELECT 1 FROM sys_config WHERE tenant_id = 1 AND group_code = 'scope' AND cfg_key = 'data_scope.enforce');
INSERT INTO sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by) SELECT 'skill', 'skill.upload_max_mb', '20', 'int',
        '技能包上传大小上限 MB（消费方=skill_package）', 1 WHERE NOT EXISTS (SELECT 1 FROM sys_config WHERE tenant_id = 1 AND group_code = 'skill' AND cfg_key = 'skill.upload_max_mb');
INSERT INTO sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by) SELECT 'skill', 'skill.zip_max_entries', '200', 'int',
        '技能包条目数上限（消费方=skill_package）', 1 WHERE NOT EXISTS (SELECT 1 FROM sys_config WHERE tenant_id = 1 AND group_code = 'skill' AND cfg_key = 'skill.zip_max_entries');
INSERT INTO demo_write_target (work_order_no, qty, remark, created_by) SELECT 'MO-DEMO-001', 10, '沙箱演示数据（迭代 10 受控写命令演示场景 demo.report_write 目标行）', 1 WHERE NOT EXISTS (SELECT 1 FROM demo_write_target WHERE tenant_id = 1 AND work_order_no = 'MO-DEMO-001');
INSERT INTO demo_write_target (work_order_no, qty, remark, created_by) SELECT 'MO-DEMO-002', 20, '沙箱演示数据（迭代 10 受控写命令演示场景 demo.report_write 目标行）', 1 WHERE NOT EXISTS (SELECT 1 FROM demo_write_target WHERE tenant_id = 1 AND work_order_no = 'MO-DEMO-002');
INSERT INTO sys_dept (parent_id, code, name, sort, leader_user_id, status) SELECT NULL, 'demo-root', '演示公司', 0, 1, 'active' WHERE NOT EXISTS (SELECT 1 FROM sys_dept WHERE tenant_id = 1 AND code = 'demo-root');
INSERT INTO sys_dept (parent_id, code, name, sort, leader_user_id, status) SELECT d.id, 'demo-cg', '采购部', 1, NULL, 'active'
FROM sys_dept d
WHERE d.tenant_id = 1 AND d.code = 'demo-root' AND NOT EXISTS (SELECT 1 FROM sys_dept WHERE tenant_id = 1 AND code = 'demo-cg');
INSERT INTO sys_dept (parent_id, code, name, sort, leader_user_id, status) SELECT d.id, 'demo-sc', '生产部', 2, NULL, 'active'
FROM sys_dept d
WHERE d.tenant_id = 1 AND d.code = 'demo-root' AND NOT EXISTS (SELECT 1 FROM sys_dept WHERE tenant_id = 1 AND code = 'demo-sc');
UPDATE datasource_view AS dv SET scope_column_json = '{"stock":"仓库"}' WHERE dv.rowid IN (SELECT dv.rowid FROM datasource_view AS dv JOIN datasource ds ON ds.id = dv.datasource_id WHERE ds.tenant_id = 1 AND ds.code = 'erp-k3' AND dv.view_name = 'v_agent_po_receive' AND (dv.scope_column_json IS NULL OR dv.scope_column_json <> '{"stock":"仓库"}'));
UPDATE datasource_view AS dv SET scope_column_json = '{"stock":"仓库"}' WHERE dv.rowid IN (SELECT dv.rowid FROM datasource_view AS dv JOIN datasource ds ON ds.id = dv.datasource_id WHERE ds.tenant_id = 1 AND ds.code = 'erp-k3' AND dv.view_name = 'v_agent_po_instock' AND (dv.scope_column_json IS NULL OR dv.scope_column_json <> '{"stock":"仓库"}'));
