INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'datasource:manage', '数据源管理', 'datasource', NULL,
        '迭代 3：数据源连接器管理（CRUD/连接测试/视图注册/预览）' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'datasource:manage');
INSERT INTO sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM sys_role r CROSS JOIN sys_permission p
WHERE r.tenant_id = 1 AND r.code = 'r_admin'
  AND NOT EXISTS (
    SELECT 1 FROM sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
UPDATE app_menu
SET permission_code = 'datasource:manage'
WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-datasource'
  AND permission_code <> 'datasource:manage';
