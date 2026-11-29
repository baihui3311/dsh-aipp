-- ============================================================================
-- M10 Agent 工作项管理面菜单种子（2.1.74 批次，dsh 对照 P1）
-- 内容：dev 面板菜单 dev-workitems「工作项与准入」挂 task:manage（复用既有权限点，
--       不扩 selfcheck SEED_PERMISSION_CODES 清单）；路由 /dev/workitems。
-- 口径：幂等（code 已存在跳过）；本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
PRINT N'[057-SEED] 工作项管理面菜单开始执行…';
GO

IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-workitems')
BEGIN
  INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
  VALUES (N'dev', N'dev-workitems', N'工作项与准入',
    N'<path d="M9 6h11M9 12h11M9 18h11"/><path d="M4 5.5h.01M4 11.5h.01M4 17.5h.01"/><path d="M3.5 5.5l1.2 1.2 2.3-2.4"/>',
    N'/dev/workitems', 2, 4, NULL, N'task:manage');
  PRINT N'[057-SEED] dev-workitems 菜单已插入（task:manage，/dev/workitems）';
END
ELSE
BEGIN
  PRINT N'[057-SEED] dev-workitems 菜单已存在，跳过（幂等）';
END
GO

PRINT N'[057-SEED] 完成。';
GO
