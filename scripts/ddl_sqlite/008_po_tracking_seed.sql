INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'biz:po-tracking:use', '采购订单进度跟踪-使用', 'agent', NULL,
        '迭代 8：业务智能体「采购订单进度跟踪」使用点（D8-7/D8-9：面板可见性+对话闸+绑定数据源数据授权三位一体；与 agent:chat 同族）' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'biz:po-tracking:use');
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
JOIN sys_permission p ON p.code = 'biz:po-tracking:use'
WHERE r.tenant_id = 1 AND r.code = 'r_user'
  AND NOT EXISTS (
    SELECT 1 FROM sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
INSERT INTO app_entry (category_id, agent_code, sort, visibility_json, publish_status, datasource_id,
   published_at, preset_prompts_json, tools_enabled) SELECT c.id, 'po-tracking-agent', 1,
       '{"mode":"perm","permission_code":"biz:po-tracking:use"}', 'published', NULL,
       CURRENT_TIMESTAMP,
       '["查询采购订单 CGDD000005 的进度","金蝶美华公司的订单进行到哪了","有哪些应付即将到期"]', 1
FROM app_category c
WHERE c.tenant_id = 1 AND c.code = 'caigou' AND NOT EXISTS (SELECT 1 FROM app_entry e
  JOIN app_category c ON c.id = e.category_id
  WHERE e.tenant_id = 1 AND c.code = 'caigou' AND e.agent_code = 'po-tracking-agent');
