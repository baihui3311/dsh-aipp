INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'webapp:manage', '网页小程序-管理', 'menu', NULL,
        '迭代 11：网页小程序模块管理点（发布/重命名/删除/列表全挂本点；查看详情仅要求登录 agent:chat）' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'webapp:manage');
INSERT INTO sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM sys_role r CROSS JOIN sys_permission p
WHERE r.tenant_id = 1 AND r.code = 'r_admin'
  AND NOT EXISTS (
    SELECT 1 FROM sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'dev', 'dev-webapps', '网页小程序',
  '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18M7 6.5h.01"/>',
  '/dev/webapps', 1, 4, NULL, 'webapp:manage' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-webapps');
