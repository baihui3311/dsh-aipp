-- ============================================================================
-- M10 Agent 分类管理种子（039）：sys 面板「分类管理」菜单（catalog:manage 闸）
-- 口径：permission_code=catalog:manage——r_admin 运行期 CROSS JOIN 自动全量持有，
--       无需手工授权；普通业务角色（r_user 等）无此权限点 → 菜单不下发；
--       菜单图标存 SVG 内部元素标记，前端包 viewBox；幂等可重复执行
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================

-- sys 面板：分类管理（sort=6，排系统设置之后）
IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'sys' AND code = N'sys-catalog')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'sys', N'sys-catalog', N'分类管理',
  N'<rect x="3" y="3" width="7.5" height="7.5" rx="1.5"/><rect x="13.5" y="3" width="7.5" height="7.5" rx="1.5"/><rect x="3" y="13.5" width="7.5" height="7.5" rx="1.5"/><path d="M17.2 13.8v6.4M14 17h6.4"/>',
  N'/sys/categories', 1, 6, NULL, N'catalog:manage');
GO
