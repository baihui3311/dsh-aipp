INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'agent:manage', '智能体与应用发布管理', 'agent', NULL,
        '迭代 6：智能体 CRUD/发布/下线与应用发布管理（D6-10：发布接口挂本点，不新增 app:manage）' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'agent:manage');
INSERT INTO sys_permission (code, name, type, parent_id, description) SELECT 'task:manage', '定时任务管理', 'task', NULL,
        '迭代 6：定时任务 CRUD/启停/立即运行/运行历史（数据范围=本人）' WHERE NOT EXISTS (SELECT 1 FROM sys_permission WHERE code = 'task:manage');
INSERT INTO sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM sys_role r CROSS JOIN sys_permission p
WHERE r.tenant_id = 1 AND r.code = 'r_admin'
  AND NOT EXISTS (
    SELECT 1 FROM sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
UPDATE app_menu
SET permission_code = 'agent:manage'
WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-agents'
  AND permission_code <> 'agent:manage';
UPDATE app_menu
SET permission_code = 'task:manage'
WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-cron'
  AND permission_code <> 'task:manage';
UPDATE app_menu
SET badge_source = 'count:task_failed_recent'
WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-cron'
  AND (badge_source IS NULL OR badge_source <> 'count:task_failed_recent');
INSERT INTO sys_role (code, name, description, builtin) SELECT 'r_app_user', '业务用户',
        '真实业务用户模板角色（拍板②/D6-11：demo 永挂 r_user，真实业务用户永挂本角色；task:manage 可授权不默认）', 1 WHERE NOT EXISTS (SELECT 1 FROM sys_role WHERE tenant_id = 1 AND code = 'r_app_user');
INSERT INTO sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM sys_role r
JOIN sys_permission p ON p.code IN ('menu:app', 'agent:chat')
WHERE r.tenant_id = 1 AND r.code = 'r_app_user'
  AND NOT EXISTS (
    SELECT 1 FROM sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
INSERT INTO agent (code, name, category_code, model, system_prompt, welcome_prompt, guardrails_json, datasource_id, status, version, created_by) SELECT 'receive-tracking', '收料跟踪助手', 'cangchu', NULL,
   '你是 M10 Agent 平台的收料跟踪助手，面向制造业仓储物流场景，帮助用户查询与跟踪收料记录、供应商到货与入库进度。回答结论先行、条理清晰；涉及具体数量、日期、供应商信息时必须基于数据查询结果作答；不确定时明确说明，不编造数据。'||'

<!--DS_TOOLS:BEGIN-->
【数据查询能力】你可以调用数据查询工具回答数据类问题：先用 list_views 发现可用视图，必要时用 get_view_schema 查看列结构，再用 query_view 查询；用户问题与某个 SQL 模板用途匹配时，优先用 run_template 并按要求传参。查询结果会以表格卡片形式完整呈现给用户，你只需基于返回的摘要进行解读和回答。严禁编造任何数据；工具返回错误时，用自然语言向用户解释原因并给出建议。
<!--DS_TOOLS:END-->
<!--NO_DS_PERM:BEGIN-->
【数据查询权限说明】当前账号未开通数据查询权限。当用户提出查数、取数、统计、报表等数据类请求时，明确告知「当前账号未开通数据查询权限，请联系管理员开通」，并可说明管理员在角色管理中勾选 datasource:read 即可授权。严禁编造、估算或推测任何业务数据；除此之外的其他类型问题正常回答。
<!--NO_DS_PERM:END-->',
   '你好，我是收料跟踪助手。可直接向我提问，例如：查 8 月收料记录、本周收料汇总、按供应商统计到货。',
   NULL, NULL, 'published', 1, 1 WHERE NOT EXISTS (SELECT 1 FROM agent WHERE tenant_id = 1 AND code = 'receive-tracking');
INSERT INTO agent_version (agent_id, version, definition_json, change_note, created_by) SELECT a.id, 1,
  '{"code":"receive-tracking","name":"收料跟踪助手","category_code":"cangchu","model":null,'||'"system_prompt":"'||'你是 M10 Agent 平台的收料跟踪助手，面向制造业仓储物流场景，帮助用户查询与跟踪收料记录、供应商到货与入库进度。回答结论先行、条理清晰；涉及具体数量、日期、供应商信息时必须基于数据查询结果作答；不确定时明确说明，不编造数据。'||'\n\n<!--DS_TOOLS:BEGIN-->\n【数据查询能力】你可以调用数据查询工具回答数据类问题：先用 list_views 发现可用视图，必要时用 get_view_schema 查看列结构，再用 query_view 查询；用户问题与某个 SQL 模板用途匹配时，优先用 run_template 并按要求传参。查询结果会以表格卡片形式完整呈现给用户，你只需基于返回的摘要进行解读和回答。严禁编造任何数据；工具返回错误时，用自然语言向用户解释原因并给出建议。\n<!--DS_TOOLS:END-->\n<!--NO_DS_PERM:BEGIN-->\n【数据查询权限说明】当前账号未开通数据查询权限。当用户提出查数、取数、统计、报表等数据类请求时，明确告知「当前账号未开通数据查询权限，请联系管理员开通」，并可说明管理员在角色管理中勾选 datasource:read 即可授权。严禁编造、估算或推测任何业务数据；除此之外的其他类型问题正常回答。\n<!--NO_DS_PERM:END-->'||'",'||'"welcome_prompt":"你好，我是收料跟踪助手。可直接向我提问，例如：查 8 月收料记录、本周收料汇总、按供应商统计到货。",'||'"guardrails":null,"datasource_id":null,"version":1}',
  '迭代 6 种子上架（收料跟踪助手示范应用，R6-11/D6-17）', 1
FROM agent a
WHERE a.tenant_id = 1 AND a.code = 'receive-tracking' AND NOT EXISTS (SELECT 1 FROM agent_version av
  JOIN agent a ON a.id = av.agent_id
  WHERE a.tenant_id = 1 AND a.code = 'receive-tracking' AND av.version = 1);
INSERT INTO app_entry (category_id, agent_code, sort, visibility_json, publish_status, datasource_id,
   published_at, preset_prompts_json, tools_enabled) SELECT c.id, 'receive-tracking', 1, '{"mode":"all"}', 'published', NULL,
       CURRENT_TIMESTAMP,
       '["查 8 月收料记录","本周收料汇总","按供应商统计到货"]', 1
FROM app_category c
WHERE c.tenant_id = 1 AND c.code = 'cangchu' AND NOT EXISTS (SELECT 1 FROM app_entry e
  JOIN app_category c ON c.id = e.category_id
  WHERE e.tenant_id = 1 AND c.code = 'cangchu' AND e.agent_code = 'receive-tracking');
