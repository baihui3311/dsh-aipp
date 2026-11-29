INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'dev', 'dev-mcpconn', 'MCP 连接',
  '<circle cx="6" cy="6" r="2.5"/><circle cx="18" cy="18" r="2.5"/><path d="M8 8l8 8M15 5l4 4M5 15l4 4"/>',
  '/dev/mcp-connections', 2, 21, NULL, 'mcpconn:manage' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-mcpconn');
UPDATE app_menu SET sort = sort + 1
  WHERE tenant_id = 1 AND panel = 'dev' AND section = 2
    AND code <> 'dev-mcpconn' AND sort >= 4;
UPDATE app_menu SET sort = 4
  WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-mcpconn';
UPDATE app_menu SET sort = 9
WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-dataapi' AND sort > 9;
UPDATE app_menu SET sort = 1 WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-history';
UPDATE app_menu SET sort = 2 WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-tasks';
UPDATE app_menu SET sort = 3 WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-datasource';
UPDATE app_menu SET sort = 4 WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-mcpconn';
UPDATE app_menu SET sort = 5 WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-kb';
UPDATE app_menu SET sort = 6 WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-bizalerts';
UPDATE app_menu SET sort = 7 WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-api-records';
UPDATE app_menu SET sort = 8 WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-apikeys';
UPDATE app_menu SET sort = 9 WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-dataapi';
