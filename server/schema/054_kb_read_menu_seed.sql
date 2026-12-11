INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, permission_code) SELECT 'app', 'app-kb', '知识库检索',
  '<path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v15H6.5A2.5 2.5 0 0 0 4 20.5z"/><path d="M4 20.5V5.5"/><path d="M8 7.5h8M8 11h8"/>',
  '/app/kb', 3, 90, 'kb:read' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'app' AND code = 'app-kb');
