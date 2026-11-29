UPDATE app_menu SET name = '专家套件', updated_at = CURRENT_TIMESTAMP
WHERE code = 'dev-experts' AND name <> '专家套件';
UPDATE sys_permission SET name = '专家套件-管理'
WHERE code = 'expert:manage' AND name <> '专家套件-管理';
