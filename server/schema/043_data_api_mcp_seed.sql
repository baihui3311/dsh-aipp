INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'dataapi:manage', '数据 API 管理', 'menu', NULL,
          '数据 API 管理页与 /data-apis 管理端点（审核/授权/启停）；持有者调用 open 数据面豁免接口级授权' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'dataapi:manage');
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'dataapi:invoke', '数据 API 调用', 'datasource', NULL,
          '调用 /open/data/{code} 对外数据面（第一道闸；第二道=接口级授权行）' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'dataapi:invoke');
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'mcpconn:manage', 'MCP 连接管理', 'menu', NULL,
          'MCP 连接管理页与 /mcp-connections 管理端点（代开/停用/轮换密钥）；自助端点 /me/mcp-connections 仅要求登录态' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'mcpconn:manage');
INSERT INTO sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM sys_role r
CROSS JOIN sys_permission p
WHERE r.tenant_id = 1 AND r.code = 'r_admin'
  AND p.code IN ('dataapi:manage', 'dataapi:invoke', 'mcpconn:manage')
  AND NOT EXISTS (
    SELECT 1 FROM sys_role_permission x
    WHERE x.role_id = r.id AND x.permission_id = p.id
  );
INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'dev', 'dev-dataapi', '数据 API',
  '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9L12 3z"/><path d="M4 7.5l8 4.5 8-4.5M12 12v9"/>',
  '/dev/data-apis', 2, 20, NULL, 'dataapi:manage' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-dataapi');
INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'dev', 'dev-mcpconn', 'MCP 连接',
  '<circle cx="6" cy="6" r="2.5"/><circle cx="18" cy="18" r="2.5"/><path d="M8 8l8 8M15 5l4 4M5 15l4 4"/>',
  '/dev/mcp-connections', 2, 21, NULL, 'mcpconn:manage' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-mcpconn');
INSERT INTO sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by) SELECT 'dataapi', 'dataapi.enabled', '1', 'bool',
        '数据 API 对外数据面总开关（消费方=open_data 端点热读；置 0 一刀切断全部数据 API 调用，42901→40001 文案）', 1 WHERE NOT EXISTS (SELECT 1 FROM sys_config WHERE tenant_id = 1 AND group_code = 'dataapi' AND cfg_key = 'dataapi.enabled');
INSERT INTO sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by) SELECT 'dataapi', 'dataapi.global_rate_per_minute', '120', 'int',
        '数据 API 对外调用限流（次/分/用户，rl:open 桶；消费方=middleware/rate_limit 热读；Redis 不可用 fail-open 同既有口径）', 1 WHERE NOT EXISTS (SELECT 1 FROM sys_config WHERE tenant_id = 1 AND group_code = 'dataapi' AND cfg_key = 'dataapi.global_rate_per_minute');
INSERT INTO sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by) SELECT 'mcpconn', 'mcpconn.self_service_enabled', '1', 'bool',
        '普通用户自助开 MCP 连接总闸（消费方=/me/mcp-connections 热读；置 0 后自助端点 40301 提示联系管理员；管理页代开不受此闸）', 1 WHERE NOT EXISTS (SELECT 1 FROM sys_config WHERE tenant_id = 1 AND group_code = 'mcpconn' AND cfg_key = 'mcpconn.self_service_enabled');
INSERT INTO sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by) SELECT 'mcpconn', 'mcpconn.default_expire_days', '90', 'int',
        '自助/对话生成 MCP 连接的默认有效期（天）；过期自动 expired，管理页可延长', 1 WHERE NOT EXISTS (SELECT 1 FROM sys_config WHERE tenant_id = 1 AND group_code = 'mcpconn' AND cfg_key = 'mcpconn.default_expire_days');
