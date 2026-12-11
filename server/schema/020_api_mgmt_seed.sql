INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'api:manage', 'API管理-管理', 'menu', NULL,
        '迭代 13：API 管理模块管理点（接入程序/接口定义/用户授权的管理面全挂本点；持有者调用执行豁免接口级授权）' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'api:manage');
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'api:invoke', 'API管理-调用', 'menu', NULL,
        '迭代 13：API 接口调用点（执行入口第一道闸；第二道闸=api_endpoint_grant 接口级授权行）' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'api:invoke');
INSERT INTO sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM sys_role r CROSS JOIN sys_permission p
WHERE r.tenant_id = 1 AND r.code = 'r_admin'
  AND NOT EXISTS (
    SELECT 1 FROM sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'dev', 'dev-apis', 'API管理',
  '<path d="M8 4H6a2 2 0 0 0-2 2v3l-2 3 2 3v3a2 2 0 0 0 2 2h2M16 4h2a2 2 0 0 1 2 2v3l2 3-2 3v3a2 2 0 0 1-2 2h-2"/>',
  '/dev/apis', 1, 4, NULL, 'api:manage' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-apis');
INSERT INTO api_connector (tenant_id, name, code, base_url, acct_id, username, description, enabled, created_by) SELECT 1, '金蝶云星空', 'k3cloud', 'http://localhost/k3cloud', NULL, NULL,
        '金蝶云星空 WebAPI（kdsvc 统一路由；账套/集成账号/密码请在编辑中录入，密码 DPAPI 加密存储）', 1,
        (SELECT id FROM sys_user WHERE username = 'admin' LIMIT 1) WHERE NOT EXISTS (SELECT 1 FROM api_connector WHERE tenant_id = 1 AND code = 'k3cloud');
