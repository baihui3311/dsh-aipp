INSERT INTO api_connector (tenant_id, name, code, base_url, auth_mode, acct_id, username, description, enabled, created_by) SELECT 1, 'M10 CLOUD WebAPI', 'm10cloud-webapi', 'http://localhost:9904', 'm10cloud', NULL, NULL,
        '本机 M10 CLOUD Open API（/Open 链路；账套留空=2052 简体中文，账号/密码请在编辑中录入，密码 DPAPI 加密存储；本机部署须先激活厂商授权码）', 1,
        (SELECT id FROM sys_user WHERE username = 'admin' LIMIT 1) WHERE NOT EXISTS (SELECT 1 FROM api_connector WHERE tenant_id = 1 AND code = 'm10cloud-webapi');
