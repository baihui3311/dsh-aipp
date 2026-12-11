INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'kb:manage', '知识库管理', 'menu', NULL,
        '迭代 7：知识库 CRUD/文档上传/分块预览/检索测试台/智能体绑定（D7-7：单点管住全部 /api/v1/kb/*）' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'kb:manage');
INSERT INTO sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM sys_role r CROSS JOIN sys_permission p
WHERE r.tenant_id = 1 AND r.code = 'r_admin'
  AND NOT EXISTS (
    SELECT 1 FROM sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
UPDATE app_menu
SET sort = 5
WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-apikeys' AND sort <> 5;
INSERT INTO app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code) SELECT 'dev', 'dev-kb', '知识库',
  '<path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v15H6.5A2.5 2.5 0 0 0 4 20.5z"/><path d="M4 20.5V5.5"/><path d="M8 7.5h8M8 11h8"/>',
  '/dev/kb', 2, 4, 'count:kb_doc_failed_recent', 'kb:manage' WHERE NOT EXISTS (SELECT 1 FROM app_menu WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-kb');
INSERT INTO kb_base (name, description, status, created_by) SELECT '平台使用说明', '平台功能与操作说明演示知识库', 'active', NULL WHERE NOT EXISTS (SELECT 1 FROM kb_base WHERE tenant_id = 1 AND name = '平台使用说明');
INSERT INTO agent_kb_binding (agent_id, base_id, created_by) SELECT a.id, kb.id, NULL
FROM agent a CROSS JOIN kb_base kb
WHERE a.tenant_id = 1 AND a.code = 'general-agent'
  AND kb.tenant_id = 1 AND kb.name = '平台使用说明' AND NOT EXISTS (SELECT 1 FROM agent_kb_binding b
  JOIN agent a ON a.id = b.agent_id
  JOIN kb_base kb ON kb.id = b.base_id
  WHERE b.tenant_id = 1 AND a.code = 'general-agent' AND kb.name = '平台使用说明');
