-- ============================================================================
-- M10 Agent DDL（029）：同步（K3 用户同步 + 数据权限同步占位）
-- 内容：① sys_user 扩列 source/ext_id（星空同步来源标记与对方内码，单向星空→平台）
--       ② 权限点 sync:manage（同步管理：执行星空用户同步 / 后续数据权限同步）
--       ③ dev 菜单两条（section 4 新分组「同步」观测组之后）：
--          dev-sync-users「用户同步」/ dev-sync-dataperm「数据权限同步」（口径占位）
-- 口径：synced 用户 upsert 按 username 匹配（tenant 1）；平台内置 admin 永不改写；
--       新建用户随机密码（密文不出），must_change_pwd=0（登录前须管理员重置）；
--       ORM 不建表，本文件为唯一表结构来源；全部幂等，可重复执行
-- 执行：sqlcmd -S localhost,1433 -U <账号> -P <密码> -d M10AIAgent -f 65001 -i 本文件
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[029] 同步 DDL 开始执行（sys_user 扩列 + sync:manage + dev 同步组两条菜单）…';
GO

-- ==================== ① sys_user 扩列：来源标记 ====================

IF COL_LENGTH(N'dbo.sys_user', N'source') IS NULL
BEGIN
  ALTER TABLE dbo.sys_user ADD source NVARCHAR(20) NULL;
  PRINT N'[029] 已增补列 dbo.sys_user.source（NULL=本地创建；k3cloud=星空同步）';
END
ELSE
  PRINT N'[029] 跳过：source 列已存在（幂等）';
GO

IF COL_LENGTH(N'dbo.sys_user', N'ext_id') IS NULL
BEGIN
  ALTER TABLE dbo.sys_user ADD ext_id INT NULL;
  PRINT N'[029] 已增补列 dbo.sys_user.ext_id（星空 FUserID 内码，仅同步行有值）';
END
ELSE
  PRINT N'[029] 跳过：ext_id 列已存在（幂等）';
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_sys_user_source'
               AND object_id = OBJECT_ID(N'dbo.sys_user'))
  CREATE INDEX IX_sys_user_source ON dbo.sys_user (source) WHERE source IS NOT NULL;
GO

-- ==================== ② 权限点：sync:manage ====================

IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'sync:manage')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'sync:manage', N'同步管理', N'menu', NULL,
        N'029：执行星空用户同步与数据权限同步（/dev/sync/*）；r_admin 固定持有全部权限点自动覆盖');
ELSE
  PRINT N'[029] 权限点 sync:manage 已存在，跳过（幂等）';
GO

-- r_admin 授权块（同 024 口径：固定持有全部权限点，新点重跑自动覆盖，幂等）
INSERT INTO dbo.sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM dbo.sys_role r CROSS JOIN dbo.sys_permission p
WHERE r.tenant_id = 1 AND r.code = N'r_admin'
  AND NOT EXISTS (
    SELECT 1 FROM dbo.sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
GO

-- ==================== ③ dev 菜单：同步分组（section 4，观测组之后） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-sync-users')
INSERT INTO dbo.app_menu (tenant_id, panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (1, N'dev', N'dev-sync-users', N'用户同步',
  N'<path d="M17 3l4 4-4 4M21 7H8M7 21l-4-4 4-4M3 17h13"/>',
  N'/dev/sync/users', 4, 1, NULL, N'sync:manage');
ELSE
  PRINT N'[029] 菜单 dev-sync-users 已存在，跳过（幂等）';
GO

IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-sync-dataperm')
INSERT INTO dbo.app_menu (tenant_id, panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (1, N'dev', N'dev-sync-dataperm', N'数据权限同步',
  N'<path d="M12 3l8 4v5c0 5-3.5 8-8 9-4.5-1-8-4-8-9V7l8-4z"/><path d="M9 12l2 2 4-4"/>',
  N'/dev/sync/dataperm', 4, 2, NULL, N'sync:manage');
ELSE
  PRINT N'[029] 菜单 dev-sync-dataperm 已存在，跳过（幂等）';
GO

PRINT N'[029] 同步 DDL 执行完成（幂等，可重复执行）';
GO
