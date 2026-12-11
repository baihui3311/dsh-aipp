INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'bizalert:manage', '业务预警管理', 'menu', NULL,
        '业务预警单据管理点：列表/详情/新建/审核/关闭全挂本点' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'bizalert:manage');
INSERT INTO sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM sys_role r CROSS JOIN sys_permission p
WHERE r.tenant_id = 1 AND r.code = 'r_admin'
  AND NOT EXISTS (
    SELECT 1 FROM sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'dev', 'dev-bizalerts', '业务预警',
  '<path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/>',
  '/dev/bizalerts', 2, 5, NULL, 'bizalert:manage' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-bizalerts');
UPDATE app_menu SET sort = 7
WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-apikeys' AND sort = 6;
UPDATE app_menu SET sort = 6
WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-api-records' AND sort = 5;
UPDATE agent SET alert_write_enabled = 1
WHERE tenant_id = 1 AND code = 'general-agent' AND alert_write_enabled = 0;
