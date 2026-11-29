-- ============================================================================
-- M10 Agent 知识库只读检索面菜单种子（054，设计稿 §5.3）
-- 内容：app 面板「知识库检索」菜单挂 kb:read（业务用户只读检索面，
--       企业应用态「资源」区可见；管理控件由前端 my_perm 渲染收口）
-- 执行：scripts/init_db.py 迁移链；幂等；无 BOM UTF-8
-- ============================================================================
SET NOCOUNT ON;
PRINT N'[054-SEED] 知识库只读检索面菜单开始执行…';
GO

IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'app' AND code = N'app-kb')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, permission_code)
VALUES (N'app', N'app-kb', N'知识库检索',
  N'<path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v15H6.5A2.5 2.5 0 0 0 4 20.5z"/><path d="M4 20.5V5.5"/><path d="M8 7.5h8M8 11h8"/>',
  N'/app/kb', 3, 90, N'kb:read');
GO

PRINT N'[054-SEED] 完成（幂等）。';
GO
