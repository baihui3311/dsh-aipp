-- ============================================================================
-- M10 Agent 多语言种子（042）：sys 面板「多语言管理」菜单（i18n:manage 闸）
-- 口径：与 039 同模式——permission_code 挂菜单，r_admin 运行期 CROSS JOIN
--       自动全量持有；普通业务角色无此权限点 → 菜单不下发；幂等可重复执行
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================

-- sys 面板：多语言管理（sort=7，排分类管理之后）
IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'sys' AND code = N'sys-i18n')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'sys', N'sys-i18n', N'多语言管理',
  N'<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.5 2.6 3.8 5.7 3.8 9S14.5 18.4 12 21c-2.5-2.6-3.8-5.7-3.8-9S9.5 5.6 12 3z"/>',
  N'/sys/i18n', 1, 7, NULL, N'i18n:manage');
GO

-- 权限点 i18n:manage + r_admin 全量授权（同 001 C 节 CROSS JOIN + NOT EXISTS 口径）
IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'i18n:manage')
  INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
  VALUES (N'i18n:manage', N'多语言管理', N'menu', NULL, N'多语言管理页与 /i18n 管理端点');
GO

INSERT INTO dbo.sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM dbo.sys_role r
CROSS JOIN dbo.sys_permission p
WHERE r.tenant_id = 1 AND r.code = N'r_admin'
  AND p.code = N'i18n:manage'
  AND NOT EXISTS (
    SELECT 1 FROM dbo.sys_role_permission x
    WHERE x.role_id = r.id AND x.permission_id = p.id
  );
GO
