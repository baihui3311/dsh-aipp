ALTER TABLE sys_user ADD source NVARCHAR(20) NULL;
ALTER TABLE sys_user ADD ext_id INT NULL;
CREATE INDEX IF NOT EXISTS IX_sys_user_source ON sys_user (source) WHERE source IS NOT NULL;
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'sync:manage', '同步管理', 'menu', NULL,
        '029：执行星空用户同步与数据权限同步（/dev/sync/*）；r_admin 固定持有全部权限点自动覆盖' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'sync:manage');
INSERT INTO sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM sys_role r CROSS JOIN sys_permission p
WHERE r.tenant_id = 1 AND r.code = 'r_admin'
  AND NOT EXISTS (
    SELECT 1 FROM sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
INSERT INTO app_menu (tenant_id, panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 1, 'dev', 'dev-sync-users', '用户同步',
  '<path d="M17 3l4 4-4 4M21 7H8M7 21l-4-4 4-4M3 17h13"/>',
  '/dev/sync/users', 4, 1, NULL, 'sync:manage' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-sync-users');
INSERT INTO app_menu (tenant_id, panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 1, 'dev', 'dev-sync-dataperm', '数据权限同步',
  '<path d="M12 3l8 4v5c0 5-3.5 8-8 9-4.5-1-8-4-8-9V7l8-4z"/><path d="M9 12l2 2 4-4"/>',
  '/dev/sync/dataperm', 4, 2, NULL, 'sync:manage' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-sync-dataperm');
