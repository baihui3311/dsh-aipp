INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'sys', 'sys-i18n', '多语言管理',
  '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.5 2.6 3.8 5.7 3.8 9S14.5 18.4 12 21c-2.5-2.6-3.8-5.7-3.8-9S9.5 5.6 12 3z"/>',
  '/sys/i18n', 1, 7, NULL, 'i18n:manage' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'sys' AND code = 'sys-i18n');
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'i18n:manage', '多语言管理', 'menu', NULL, '多语言管理页与 /i18n 管理端点' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'i18n:manage');
INSERT INTO sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM sys_role r
CROSS JOIN sys_permission p
WHERE r.tenant_id = 1 AND r.code = 'r_admin'
  AND p.code = 'i18n:manage'
  AND NOT EXISTS (
    SELECT 1 FROM sys_role_permission x
    WHERE x.role_id = r.id AND x.permission_id = p.id
  );
