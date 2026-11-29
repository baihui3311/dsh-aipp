UPDATE app_category SET name = '计划控制', updated_at = CURRENT_TIMESTAMP
WHERE tenant_id = 1 AND code = 'jihua';
UPDATE app_category SET name = '采购中心', updated_at = CURRENT_TIMESTAMP
WHERE tenant_id = 1 AND code = 'caigou';
UPDATE app_category SET name = '制造中心', updated_at = CURRENT_TIMESTAMP
WHERE tenant_id = 1 AND code = 'shengchan';
UPDATE app_category SET name = '质量管理', updated_at = CURRENT_TIMESTAMP
WHERE tenant_id = 1 AND code = 'zhiliang';
UPDATE app_category SET name = '仓储中心', updated_at = CURRENT_TIMESTAMP
WHERE tenant_id = 1 AND code = 'cangchu';
UPDATE app_category SET name = '设备工程', updated_at = CURRENT_TIMESTAMP
WHERE tenant_id = 1 AND code = 'shebei';
INSERT INTO app_category (code, name, icon_svg, sort, enabled) SELECT 'zongban', '总经办', '<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>', 1, 1 WHERE NOT EXISTS (SELECT 1 FROM app_category WHERE tenant_id = 1 AND code = 'zongban');
INSERT INTO app_category (code, name, icon_svg, sort, enabled) SELECT 'yanfa', '研发中心', '<path d="M9 3h6M10 3v6l-6 9a2 2 0 0 0 2 3h12a2 2 0 0 0 2-3l-6-9V3"/>', 2, 1 WHERE NOT EXISTS (SELECT 1 FROM app_category WHERE tenant_id = 1 AND code = 'yanfa');
INSERT INTO app_category (code, name, icon_svg, sort, enabled) SELECT 'caiwu', '财务中心', '<circle cx="12" cy="12" r="9"/><path d="M12 7v10M8.5 9.5L12 13l3.5-3.5M9 15h6"/>', 3, 1 WHERE NOT EXISTS (SELECT 1 FROM app_category WHERE tenant_id = 1 AND code = 'caiwu');
INSERT INTO app_category (code, name, icon_svg, sort, enabled) SELECT 'yingxiao', '营销中心', '<path d="M3 10v4h3l8 5V5l-8 5H3z"/><path d="M17.5 9a4.5 4.5 0 0 1 0 6"/>', 4, 1 WHERE NOT EXISTS (SELECT 1 FROM app_category WHERE tenant_id = 1 AND code = 'yingxiao');
INSERT INTO app_category (code, name, icon_svg, sort, enabled) SELECT 'shangwu', '商务中心', '<rect x="3" y="8" width="18" height="12" rx="2"/><path d="M9 8V6a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2v2"/><path d="M8 13h8M8 17h5"/>', 5, 1 WHERE NOT EXISTS (SELECT 1 FROM app_category WHERE tenant_id = 1 AND code = 'shangwu');
INSERT INTO app_category (code, name, icon_svg, sort, enabled) SELECT 'tixi', '体系内控', '<rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 4V3h6v1M9 13l2 2 4-4"/>', 7, 1 WHERE NOT EXISTS (SELECT 1 FROM app_category WHERE tenant_id = 1 AND code = 'tixi');
INSERT INTO app_category (code, name, icon_svg, sort, enabled) SELECT 'xingzheng', '行政中心', '<rect x="5" y="3" width="14" height="18"/><path d="M9 7h2M13 7h2M9 11h2M13 11h2M9 15h2M13 15h2M10 21v-3h4v3"/>', 13, 1 WHERE NOT EXISTS (SELECT 1 FROM app_category WHERE tenant_id = 1 AND code = 'xingzheng');
INSERT INTO app_category (code, name, icon_svg, sort, enabled) SELECT 'renli', '人力中心', '<circle cx="9" cy="8" r="3"/><path d="M3 20a6 6 0 0 1 12 0"/><circle cx="17" cy="9" r="2.5"/><path d="M15.5 14.5A5 5 0 0 1 21 19"/>', 14, 1 WHERE NOT EXISTS (SELECT 1 FROM app_category WHERE tenant_id = 1 AND code = 'renli');
INSERT INTO app_category (code, name, icon_svg, sort, enabled) SELECT 'pingtai', '平台运营', '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18M9 9v12"/>', 15, 1 WHERE NOT EXISTS (SELECT 1 FROM app_category WHERE tenant_id = 1 AND code = 'pingtai');
INSERT INTO app_category (code, name, icon_svg, sort, enabled) SELECT 'xinxi', '信息中心', '<rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/><path d="M7 7.5h.01M7 16.5h.01"/>', 16, 1 WHERE NOT EXISTS (SELECT 1 FROM app_category WHERE tenant_id = 1 AND code = 'xinxi');
UPDATE app_category SET sort = 1,  updated_at = CURRENT_TIMESTAMP WHERE tenant_id = 1 AND code = 'zongban';
UPDATE app_category SET sort = 2,  updated_at = CURRENT_TIMESTAMP WHERE tenant_id = 1 AND code = 'yanfa';
UPDATE app_category SET sort = 3,  updated_at = CURRENT_TIMESTAMP WHERE tenant_id = 1 AND code = 'caiwu';
UPDATE app_category SET sort = 4,  updated_at = CURRENT_TIMESTAMP WHERE tenant_id = 1 AND code = 'yingxiao';
UPDATE app_category SET sort = 5,  updated_at = CURRENT_TIMESTAMP WHERE tenant_id = 1 AND code = 'shangwu';
UPDATE app_category SET sort = 6,  updated_at = CURRENT_TIMESTAMP WHERE tenant_id = 1 AND code = 'jihua';
UPDATE app_category SET sort = 7,  updated_at = CURRENT_TIMESTAMP WHERE tenant_id = 1 AND code = 'tixi';
UPDATE app_category SET sort = 8,  updated_at = CURRENT_TIMESTAMP WHERE tenant_id = 1 AND code = 'caigou';
UPDATE app_category SET sort = 9,  updated_at = CURRENT_TIMESTAMP WHERE tenant_id = 1 AND code = 'shengchan';
UPDATE app_category SET sort = 10, updated_at = CURRENT_TIMESTAMP WHERE tenant_id = 1 AND code = 'zhiliang';
UPDATE app_category SET sort = 11, updated_at = CURRENT_TIMESTAMP WHERE tenant_id = 1 AND code = 'cangchu';
UPDATE app_category SET sort = 12, updated_at = CURRENT_TIMESTAMP WHERE tenant_id = 1 AND code = 'shebei';
UPDATE app_category SET sort = 13, updated_at = CURRENT_TIMESTAMP WHERE tenant_id = 1 AND code = 'xingzheng';
UPDATE app_category SET sort = 14, updated_at = CURRENT_TIMESTAMP WHERE tenant_id = 1 AND code = 'renli';
UPDATE app_category SET sort = 15, updated_at = CURRENT_TIMESTAMP WHERE tenant_id = 1 AND code = 'pingtai';
UPDATE app_category SET sort = 16, updated_at = CURRENT_TIMESTAMP WHERE tenant_id = 1 AND code = 'xinxi';
UPDATE app_category SET sort = 17, updated_at = CURRENT_TIMESTAMP WHERE tenant_id = 1 AND code = 'general';
