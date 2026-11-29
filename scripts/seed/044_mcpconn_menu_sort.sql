-- ============================================================================
-- M10 Agent MCP 连接菜单归位种子（044）
-- 需求：开发态资源区菜单顺序调整为 数据源 → MCP 连接 → 知识库
--       （用户连接数据库的 MCP 连接统一收在资源区、数据源之下）
-- 动作：
--   ① dev-mcpconn 菜单补插（幂等，043 首次引入）
--   ② dev-mcpconn sort 归位 4（紧随数据源 sort=3）
--   ③ 资源区原 sort>=4 的菜单整体 +1 顺延（仅当归位未发生时执行，幂等）
-- 口径：按 code 定位幂等；工具名/权限点（mcpconn:manage）沿用 043 不变
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================

-- ① dev-mcpconn 菜单（幂等；043 已建则跳过）
IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-mcpconn')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'dev', N'dev-mcpconn', N'MCP 连接',
  N'<circle cx="6" cy="6" r="2.5"/><circle cx="18" cy="18" r="2.5"/><path d="M8 8l8 8M15 5l4 4M5 15l4 4"/>',
  N'/dev/mcp-connections', 2, 21, NULL, N'mcpconn:manage');
GO

-- ② + ③ 归位：仅当 dev-mcpconn 尚未在 sort=4 时执行（幂等闸）
IF EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-mcpconn' AND sort <> 4)
BEGIN
  -- 资源区 sort>=4 的既有菜单整体 +1（给 MCP 连接腾出 sort=4）
  UPDATE dbo.app_menu SET sort = sort + 1
  WHERE tenant_id = 1 AND panel = N'dev' AND section = 2
    AND code <> N'dev-mcpconn' AND sort >= 4;

  -- MCP 连接归位 sort=4（数据源 3 之后、知识库 5 之前）
  UPDATE dbo.app_menu SET sort = 4
  WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-mcpconn';

  PRINT N'[044] dev-mcpconn 已归位 sort=4，资源区后续菜单顺延';
END
ELSE
  PRINT N'[044] 跳过：dev-mcpconn 已在 sort=4（幂等）';
GO

-- ④ dev-dataapi 尾部漂浮位（20/21）收拢到资源区主体末尾（apikeys 之后）
UPDATE dbo.app_menu SET sort = 9
WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-dataapi' AND sort > 9;
IF EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-dataapi' AND sort = 9)
  PRINT N'[044] dev-dataapi 已收拢 sort=9';

-- ⑤ 资源区终态 sort 钉死（按 code 绝对映射；相对顺延跨种子链重放不确定 → 直接钉终态）
UPDATE dbo.app_menu SET sort = 1 WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-history';
UPDATE dbo.app_menu SET sort = 2 WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-tasks';
UPDATE dbo.app_menu SET sort = 3 WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-datasource';
UPDATE dbo.app_menu SET sort = 4 WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-mcpconn';
UPDATE dbo.app_menu SET sort = 5 WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-kb';
UPDATE dbo.app_menu SET sort = 6 WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-bizalerts';
UPDATE dbo.app_menu SET sort = 7 WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-api-records';
UPDATE dbo.app_menu SET sort = 8 WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-apikeys';
UPDATE dbo.app_menu SET sort = 9 WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-dataapi';
PRINT N'[044] 资源区终态 sort 已钉死（数据源 → MCP 连接 → 知识库 → …）';

PRINT N'[044] MCP 连接菜单归位种子执行完毕（幂等，可重复执行）';
GO
