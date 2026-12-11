INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'chat:web-search', '联网搜索-使用', 'agent', NULL,
        '联网搜索对话能力闸（三闸之一：角色授权本点 ∧ 用户 web_search_enabled 开关 ∧ sys_config websearch.provider 可用）；全挂本点=对话中 web_search 工具注入与执行' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'chat:web-search');
INSERT INTO sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM sys_role r CROSS JOIN sys_permission p
WHERE r.tenant_id = 1 AND r.code = 'r_admin'
  AND NOT EXISTS (
    SELECT 1 FROM sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
INSERT INTO sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM sys_role r
JOIN sys_permission p ON p.code = 'chat:web-search'
WHERE r.tenant_id = 1 AND r.code = 'r_user'
  AND NOT EXISTS (
    SELECT 1 FROM sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
UPDATE sys_user
  SET web_search_enabled = 1
  WHERE tenant_id = 1 AND username = 'admin' AND web_search_enabled <> 1;
INSERT INTO sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by) SELECT 'websearch', 'websearch.provider', 'bing', 'string',
        '联网搜索源（值域 none/bing；none=不注入搜索工具，bing=无 key 网页抓取。消费方=web_search_service）', 1 WHERE NOT EXISTS (SELECT 1 FROM sys_config WHERE tenant_id = 1 AND group_code = 'websearch' AND cfg_key = 'websearch.provider');
INSERT INTO sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by) SELECT 'websearch', 'websearch.max_results', '8', 'int',
        '联网搜索返回条数上限（消费方=web_search_service；2026-09-08 由 5 提至 8，多步联网技能信息密度不足补量）', 1 WHERE NOT EXISTS (SELECT 1 FROM sys_config WHERE tenant_id = 1 AND group_code = 'websearch' AND cfg_key = 'websearch.max_results');
INSERT INTO sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by) SELECT 'websearch', 'websearch.api_key', '', 'string',
        '联网搜索 API 密钥（预留：key 类搜索源使用；当前 bing 源无需密钥）', 1 WHERE NOT EXISTS (SELECT 1 FROM sys_config WHERE tenant_id = 1 AND group_code = 'websearch' AND cfg_key = 'websearch.api_key');
