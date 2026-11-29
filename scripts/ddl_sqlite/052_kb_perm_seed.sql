INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'kb:read', '知识库检索', 'agent', NULL,
        '052：知识库只读检索面（可见库浏览/文档/分块/检索测试台）；库与文档级可见性由 kb_access 判定' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'kb:read');
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'kb:use', '知识库对话消费', 'agent', NULL,
        '052：对话 RAG 注入装配资格（人 × 智能体绑定双闸的人侧闸）；不持则对话不注入知识库内容' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'kb:use');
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
FROM sys_role r JOIN sys_permission p ON p.code IN ('kb:read', 'kb:use')
WHERE r.tenant_id = 1 AND r.code = 'r_user'
  AND NOT EXISTS (
    SELECT 1 FROM sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
INSERT INTO sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM sys_role r JOIN sys_permission p ON p.code = 'kb:use'
WHERE r.tenant_id = 1 AND r.code = 'r_app_user'
  AND NOT EXISTS (
    SELECT 1 FROM sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
