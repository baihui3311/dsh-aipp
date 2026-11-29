-- ============================================================================
-- M10 Agent 迭代 5 种子（对应《任务分解-迭代5》§6 全量）
-- 内容：① 4 新权限点（stats:read / audit:read / policy:manage / session:purge，
--         type='menu' 同 user:manage 先例）
--       ② r_admin 授权块（同 001 C 节 CROSS JOIN + NOT EXISTS 口径，r_admin 9→13 点；
--         r_user 零持有——check_seed 机器断言，A2④）
--       ③ 占位菜单权限映射升级（D5-11，按 code 定位 UPDATE，值已一致则零影响行）：
--         dev-logs → stats:read 且 name 「运行日志」→「用量统计」（拍板②，route 不变）、
--         dev-audit → audit:read、sys-security → policy:manage、
--         sys-users → user:manage、sys-roles → role:manage；
--         sys-orgs 保持 menu:sys 不动（组织页继续占位）
--       ④ dev-monitor 新菜单「系统监控」（D5-10，拍板③：dev 菜单 13→14）
--       ⑤ security_policy 默认行（默认值与 settings 旧硬编码完全一致：
--         8 位+大小写+数字 / 历史 0 / 有效期 0 / 5 次 / 600s / 保留 30 天——
--         R1 缓释核心，默认行为零漂移，回归不翻绿的第一道保险）
-- 执行：scripts/init_db.py 在 005 DDL 之后执行（pyodbc 按 GO 分批）；全部幂等守卫
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
PRINT N'[005] 迭代 5 种子开始执行（4 权限点 + r_admin 授权 + 菜单映射升级 + dev-monitor + 策略默认行）…';
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

-- ==================== ① 4 新权限点（type='menu' 同 user:manage 先例） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'stats:read')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'stats:read', N'用量统计与系统状态', N'menu', NULL,
        N'迭代 5：用量统计接口/页与简版系统监控（D5-10 复用本点）');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'audit:read')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'audit:read', N'审计查看', N'menu', NULL,
        N'迭代 5：审计日志筛选查看与 CSV 导出');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'policy:manage')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'policy:manage', N'安全策略管理', N'menu', NULL,
        N'迭代 5：security_policy 单行读写（密码策略/锁定/会话保留期）');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'session:purge')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'session:purge', N'会话清理执行', N'menu', NULL,
        N'迭代 5：软删超期会话物理清理（dry-run/执行）');
GO

-- ==================== ② r_admin 授权块（同 001 C 节口径，新点自动覆盖；r_user 零持有） ====================
-- r_admin 固定持有全部权限点（契约 7.5：随权限点新增自动覆盖，重跑幂等）
INSERT INTO dbo.sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM dbo.sys_role r CROSS JOIN dbo.sys_permission p
WHERE r.tenant_id = 1 AND r.code = N'r_admin'
  AND NOT EXISTS (
    SELECT 1 FROM dbo.sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
GO

-- ==================== ③ 占位菜单权限映射升级（D5-11，按 code 定位，幂等 UPDATE） ====================

-- dev-logs：permission_code → stats:read 且 name 「运行日志」→「用量统计」（拍板②，route 不变）
UPDATE dbo.app_menu
SET name = N'用量统计', permission_code = N'stats:read'
WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-logs'
  AND (name <> N'用量统计' OR permission_code <> N'stats:read');
GO
-- dev-audit → audit:read
UPDATE dbo.app_menu
SET permission_code = N'audit:read'
WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-audit'
  AND permission_code <> N'audit:read';
GO
-- sys-security → policy:manage
UPDATE dbo.app_menu
SET permission_code = N'policy:manage'
WHERE tenant_id = 1 AND panel = N'sys' AND code = N'sys-security'
  AND permission_code <> N'policy:manage';
GO
-- sys-users → user:manage
UPDATE dbo.app_menu
SET permission_code = N'user:manage'
WHERE tenant_id = 1 AND panel = N'sys' AND code = N'sys-users'
  AND permission_code <> N'user:manage';
GO
-- sys-roles → role:manage
UPDATE dbo.app_menu
SET permission_code = N'role:manage'
WHERE tenant_id = 1 AND panel = N'sys' AND code = N'sys-roles'
  AND permission_code <> N'role:manage';
GO
-- sys-orgs 保持 menu:sys 不动（组织页继续占位，拍板①修订版红线）

-- ==================== ④ dev-monitor 新菜单「系统监控」（D5-10，拍板③；dev 菜单 13→14） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-monitor')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'dev', N'dev-monitor', N'系统监控',
  N'<rect x="2.5" y="4" width="19" height="13" rx="2"/><path d="M8 21h8M12 17v4"/><path d="M6 10.5h2.5l1.5-3 2.5 6 1.5-3H18"/>',
  N'/dev/monitor', 3, 3, NULL, N'stats:read');
GO

-- ==================== ⑤ security_policy 默认行（与 settings 旧硬编码完全一致，D5-1/R1） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.security_policy WHERE tenant_id = 1)
INSERT INTO dbo.security_policy
  (tenant_id, pwd_min_length, pwd_require_upper, pwd_require_lower, pwd_require_digit,
   pwd_history_count, pwd_expire_days, login_fail_threshold, login_lock_seconds,
   session_retention_days, purge_last_run_at, updated_by)
VALUES (1, 8, 1, 1, 1, 0, 0, 5, 600, 30, NULL, NULL);
GO

COMMIT;
GO

PRINT N'[005] 迭代 5 种子执行完成';
GO
