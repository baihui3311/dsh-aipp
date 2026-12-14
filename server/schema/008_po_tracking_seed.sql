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
-- 采购订单进度跟踪的 app_entry 种子已移除（2026-12-14 用户决定）：删除后曾因种子重放反复重现；
-- biz:po-tracking:use 权限点保留（不影响角色/权限基建）
