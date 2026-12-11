INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'stats:read', '用量统计与系统状态', 'menu', NULL,
        '迭代 5：用量统计接口/页与简版系统监控（D5-10 复用本点）' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'stats:read');
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'audit:read', '审计查看', 'menu', NULL,
        '迭代 5：审计日志筛选查看与 CSV 导出' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'audit:read');
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'policy:manage', '安全策略管理', 'menu', NULL,
        '迭代 5：security_policy 单行读写（密码策略/锁定/会话保留期）' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'policy:manage');
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'session:purge', '会话清理执行', 'menu', NULL,
        '迭代 5：软删超期会话物理清理（dry-run/执行）' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'session:purge');
INSERT INTO sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM sys_role r CROSS JOIN sys_permission p
WHERE r.tenant_id = 1 AND r.code = 'r_admin'
  AND NOT EXISTS (
    SELECT 1 FROM sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
UPDATE app_menu
SET name = '用量统计', permission_code = 'stats:read'
WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-logs'
  AND (name <> '用量统计' OR permission_code <> 'stats:read');
UPDATE app_menu
SET permission_code = 'audit:read'
WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-audit'
  AND permission_code <> 'audit:read';
UPDATE app_menu
SET permission_code = 'policy:manage'
WHERE tenant_id = 1 AND panel = 'sys' AND code = 'sys-security'
  AND permission_code <> 'policy:manage';
UPDATE app_menu
SET permission_code = 'user:manage'
WHERE tenant_id = 1 AND panel = 'sys' AND code = 'sys-users'
  AND permission_code <> 'user:manage';
UPDATE app_menu
SET permission_code = 'role:manage'
WHERE tenant_id = 1 AND panel = 'sys' AND code = 'sys-roles'
  AND permission_code <> 'role:manage';
INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'dev', 'dev-monitor', '系统监控',
  '<rect x="2.5" y="4" width="19" height="13" rx="2"/><path d="M8 21h8M12 17v4"/><path d="M6 10.5h2.5l1.5-3 2.5 6 1.5-3H18"/>',
  '/dev/monitor', 3, 3, NULL, 'stats:read' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-monitor');
INSERT INTO security_policy (tenant_id, pwd_min_length, pwd_require_upper, pwd_require_lower, pwd_require_digit,
   pwd_history_count, pwd_expire_days, login_fail_threshold, login_lock_seconds,
   session_retention_days, purge_last_run_at, updated_by) SELECT 1, 8, 1, 1, 1, 0, 0, 5, 600, 30, NULL, NULL WHERE NOT EXISTS (SELECT 1 FROM security_policy WHERE tenant_id = 1);
