-- ============================================================================
-- M10 Agent 数据 API + MCP 连接种子（043）
-- 内容：
--   ① 权限点 3 个：dataapi:manage / dataapi:invoke / mcpconn:manage
--   ② dev 菜单 2 条：dev-dataapi「数据 API」/ dev-mcpconn「MCP 连接」
--      （section=2 资源区尾部 sort=20/21，不动存量行——避免顺延连锁改动）
--   ③ sys_config 4 KV：dataapi.enabled / dataapi.global_rate_per_minute /
--      mcpconn.self_service_enabled / mcpconn.default_expire_days
-- 口径：与 042 同模式——permission_code 挂菜单，r_admin 运行期 CROSS JOIN
--       自动全量持有；普通业务角色无权限点 → 菜单不下发；幂等可重复执行
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================

-- ==================== ① 权限点 ====================

IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'dataapi:manage')
  INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
  VALUES (N'dataapi:manage', N'数据 API 管理', N'menu', NULL,
          N'数据 API 管理页与 /data-apis 管理端点（审核/授权/启停）；持有者调用 open 数据面豁免接口级授权');
GO

IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'dataapi:invoke')
  INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
  VALUES (N'dataapi:invoke', N'数据 API 调用', N'datasource', NULL,
          N'调用 /open/data/{code} 对外数据面（第一道闸；第二道=接口级授权行）');
GO

IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'mcpconn:manage')
  INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
  VALUES (N'mcpconn:manage', N'MCP 连接管理', N'menu', NULL,
          N'MCP 连接管理页与 /mcp-connections 管理端点（代开/停用/轮换密钥）；自助端点 /me/mcp-connections 仅要求登录态');
GO

-- r_admin 全量授权（同 001/042 CROSS JOIN + NOT EXISTS 口径）
INSERT INTO dbo.sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM dbo.sys_role r
CROSS JOIN dbo.sys_permission p
WHERE r.tenant_id = 1 AND r.code = N'r_admin'
  AND p.code IN (N'dataapi:manage', N'dataapi:invoke', N'mcpconn:manage')
  AND NOT EXISTS (
    SELECT 1 FROM dbo.sys_role_permission x
    WHERE x.role_id = r.id AND x.permission_id = p.id
  );
GO

-- ==================== ② dev 菜单（section=2 资源区尾部追加） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-dataapi')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'dev', N'dev-dataapi', N'数据 API',
  N'<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9L12 3z"/><path d="M4 7.5l8 4.5 8-4.5M12 12v9"/>',
  N'/dev/data-apis', 2, 20, NULL, N'dataapi:manage');
GO

IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-mcpconn')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'dev', N'dev-mcpconn', N'MCP 连接',
  N'<circle cx="6" cy="6" r="2.5"/><circle cx="18" cy="18" r="2.5"/><path d="M8 8l8 8M15 5l4 4M5 15l4 4"/>',
  N'/dev/mcp-connections', 2, 21, NULL, N'mcpconn:manage');
GO

-- ==================== ③ sys_config 4 KV（消费方见描述，热读可改） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.sys_config WHERE tenant_id = 1 AND group_code = N'dataapi' AND cfg_key = N'dataapi.enabled')
INSERT INTO dbo.sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by)
VALUES (N'dataapi', N'dataapi.enabled', N'1', N'bool',
        N'数据 API 对外数据面总开关（消费方=open_data 端点热读；置 0 一刀切断全部数据 API 调用，42901→40001 文案）', 1);
GO

IF NOT EXISTS (SELECT 1 FROM dbo.sys_config WHERE tenant_id = 1 AND group_code = N'dataapi' AND cfg_key = N'dataapi.global_rate_per_minute')
INSERT INTO dbo.sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by)
VALUES (N'dataapi', N'dataapi.global_rate_per_minute', N'120', N'int',
        N'数据 API 对外调用限流（次/分/用户，rl:open 桶；消费方=middleware/rate_limit 热读；Redis 不可用 fail-open 同既有口径）', 1);
GO

IF NOT EXISTS (SELECT 1 FROM dbo.sys_config WHERE tenant_id = 1 AND group_code = N'mcpconn' AND cfg_key = N'mcpconn.self_service_enabled')
INSERT INTO dbo.sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by)
VALUES (N'mcpconn', N'mcpconn.self_service_enabled', N'1', N'bool',
        N'普通用户自助开 MCP 连接总闸（消费方=/me/mcp-connections 热读；置 0 后自助端点 40301 提示联系管理员；管理页代开不受此闸）', 1);
GO

IF NOT EXISTS (SELECT 1 FROM dbo.sys_config WHERE tenant_id = 1 AND group_code = N'mcpconn' AND cfg_key = N'mcpconn.default_expire_days')
INSERT INTO dbo.sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by)
VALUES (N'mcpconn', N'mcpconn.default_expire_days', N'90', N'int',
        N'自助/对话生成 MCP 连接的默认有效期（天）；过期自动 expired，管理页可延长', 1);
GO

PRINT N'[043] 数据 API + MCP 连接种子执行完毕（幂等，可重复执行）';
GO
