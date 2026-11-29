INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'dev', 'dev-workitems', '工作项与准入',
    '<path d="M9 6h11M9 12h11M9 18h11"/><path d="M4 5.5h.01M4 11.5h.01M4 17.5h.01"/><path d="M3.5 5.5l1.2 1.2 2.3-2.4"/>',
    '/dev/workitems', 2, 4, NULL, 'task:manage' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-workitems');
