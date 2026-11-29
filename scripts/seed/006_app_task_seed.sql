-- ============================================================================
-- M10 Agent 迭代 6 种子（对应《任务分解-迭代6》§6 全量）
-- 内容：① 2 新权限点（agent:manage「智能体与应用发布管理」type='agent'、
--         task:manage「定时任务管理」type='task'——type 新值；001 实际存在
--         CK_sys_permission_type（任务分解 §6「无 CHECK」记述与现状不符），
--         域扩充 +'task' 已在 006 DDL §5.6 先行完成，D6-10）
--       ② r_admin 授权块（同 001 C 节 CROSS JOIN + NOT EXISTS 口径，r_admin 13→15 点；
--         r_user / r_app_user 零持有——check_seed 机器断言，A2）
--       ③ 菜单提权 UPDATE（按 code 定位，值已一致零影响行）：
--         dev-agents menu:dev→'agent:manage'、dev-cron menu:dev→'task:manage'
--         （菜单名「定时任务」语义贴合不改名）；
--         P1（R6-14）：dev-cron badge_source NULL→'count:task_failed_recent'
--       ④ r_app_user 角色（拍板②/D6-11：builtin=1）+ 授权 {menu:app, agent:chat}
--       ⑤ appuser 挂 r_app_user（按 username='appuser' 查 id，IF NOT EXISTS 幂等；
--         用户本体由 init_db.py 现场 bcrypt 先行创建，001 admin/demo 同先例）
--       ⑥ 收料跟踪助手三件套（R6-11/D6-11/D6-17）：
--         agent（code='receive-tracking'，status='published'，version=1，
--           system_prompt=收料场景+DS_TOOLS/NO_DS_PERM 标记段——与 004 种子同文模板）
--         + agent_version v1（definition_json=内容字段全量序列化，不含 status——共享约定 46）
--         + app_entry（仓储物流类 cangchu，mode=all，tools_enabled=1，
--           preset_prompts_json 3 条，published）
-- 执行：scripts/init_db.py 在 006 DDL 之后、appuser 创建之后执行（pyodbc 按 GO 分批）；
--       全部幂等守卫；不动 001-005 任何语句与既有种子数据
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
PRINT N'[006] 迭代 6 种子开始执行（2 权限点 + r_admin 授权 + 菜单提权 + r_app_user + appuser 挂角色 + 收料跟踪助手三件套）…';
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

-- ==================== ① 2 新权限点（D6-10：本期恰 2 个，不新增 app:manage） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'agent:manage')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'agent:manage', N'智能体与应用发布管理', N'agent', NULL,
        N'迭代 6：智能体 CRUD/发布/下线与应用发布管理（D6-10：发布接口挂本点，不新增 app:manage）');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'task:manage')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'task:manage', N'定时任务管理', N'task', NULL,
        N'迭代 6：定时任务 CRUD/启停/立即运行/运行历史（数据范围=本人）');
GO

-- ==================== ② r_admin 授权块（同 001 C 节口径，新点自动覆盖；r_user/r_app_user 零持有） ====================
-- r_admin 固定持有全部权限点（契约 7.5：随权限点新增自动覆盖，重跑幂等）
INSERT INTO dbo.sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM dbo.sys_role r CROSS JOIN dbo.sys_permission p
WHERE r.tenant_id = 1 AND r.code = N'r_admin'
  AND NOT EXISTS (
    SELECT 1 FROM dbo.sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
GO

-- ==================== ③ 菜单提权（按 code 定位，幂等 UPDATE；D6-10/R6-14） ====================

-- dev-agents：permission_code menu:dev → agent:manage（点亮智能体管理页）
UPDATE dbo.app_menu
SET permission_code = N'agent:manage'
WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-agents'
  AND permission_code <> N'agent:manage';
GO
-- dev-cron：permission_code menu:dev → task:manage（点亮定时任务页，菜单名不改）
UPDATE dbo.app_menu
SET permission_code = N'task:manage'
WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-cron'
  AND permission_code <> N'task:manage';
GO
-- P1（R6-14）：dev-cron badge_source NULL → count:task_failed_recent
-- （本人 24h 失败+超时计数，resolver 在 T02 catalog_service 注册，0→null 前端隐藏）
UPDATE dbo.app_menu
SET badge_source = N'count:task_failed_recent'
WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-cron'
  AND (badge_source IS NULL OR badge_source <> N'count:task_failed_recent');
GO

-- ==================== ④ r_app_user 角色（拍板②/D6-11：业务用户模板角色） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.sys_role WHERE tenant_id = 1 AND code = N'r_app_user')
INSERT INTO dbo.sys_role (code, name, description, builtin)
VALUES (N'r_app_user', N'业务用户',
        N'真实业务用户模板角色（拍板②/D6-11：demo 永挂 r_user，真实业务用户永挂本角色；task:manage 可授权不默认）', 1);
GO

-- r_app_user = {menu:app, agent:chat}（与 r_user 当前同点，D6-11①）
INSERT INTO dbo.sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM dbo.sys_role r
JOIN dbo.sys_permission p ON p.code IN (N'menu:app', N'agent:chat')
WHERE r.tenant_id = 1 AND r.code = N'r_app_user'
  AND NOT EXISTS (
    SELECT 1 FROM dbo.sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
GO

-- ==================== ⑤ appuser 挂 r_app_user（用户本体由 init_db.py 先行 bcrypt 创建） ====================

DECLARE @appuser_id INT;
SELECT @appuser_id = id FROM dbo.sys_user WHERE tenant_id = 1 AND username = N'appuser';
IF @appuser_id IS NOT NULL
  AND NOT EXISTS (
    SELECT 1 FROM dbo.sys_user_role ur
    JOIN dbo.sys_role r ON r.id = ur.role_id
    WHERE ur.user_id = @appuser_id AND r.code = N'r_app_user'
  )
INSERT INTO dbo.sys_user_role (user_id, role_id)
SELECT @appuser_id, r.id
FROM dbo.sys_role r
WHERE r.tenant_id = 1 AND r.code = N'r_app_user';
GO

-- ==================== ⑥ 收料跟踪助手三件套（R6-11/D6-11/D6-17） ====================

-- ⑥-1 agent 定义（system_prompt=收料场景+标记段，标记段与 004 种子同文模板；行内换行 LF 与快照 \n 解析等价）
DECLARE @lf NCHAR(2) = NCHAR(10);
DECLARE @rt_prompt NVARCHAR(1000) =
  N'你是 M10 Agent 平台的收料跟踪助手，面向制造业仓储物流场景，帮助用户查询与跟踪收料记录、供应商到货与入库进度。回答结论先行、条理清晰；涉及具体数量、日期、供应商信息时必须基于数据查询结果作答；不确定时明确说明，不编造数据。';
DECLARE @rt_markers NVARCHAR(MAX) =
    @lf + @lf
  + N'<!--DS_TOOLS:BEGIN-->' + @lf
  + N'【数据查询能力】你可以调用数据查询工具回答数据类问题：先用 list_views 发现可用视图，必要时用 get_view_schema 查看列结构，再用 query_view 查询；用户问题与某个 SQL 模板用途匹配时，优先用 run_template 并按要求传参。查询结果会以表格卡片形式完整呈现给用户，你只需基于返回的摘要进行解读和回答。严禁编造任何数据；工具返回错误时，用自然语言向用户解释原因并给出建议。' + @lf
  + N'<!--DS_TOOLS:END-->' + @lf
  + N'<!--NO_DS_PERM:BEGIN-->' + @lf
  + N'【数据查询权限说明】当前账号未开通数据查询权限。当用户提出查数、取数、统计、报表等数据类请求时，明确告知「当前账号未开通数据查询权限，请联系管理员开通」，并可说明管理员在角色管理中勾选 datasource:read 即可授权。严禁编造、估算或推测任何业务数据；除此之外的其他类型问题正常回答。' + @lf
  + N'<!--NO_DS_PERM:END-->';

IF NOT EXISTS (SELECT 1 FROM dbo.agent WHERE tenant_id = 1 AND code = N'receive-tracking')
INSERT INTO dbo.agent
  (code, name, category_code, model, system_prompt, welcome_prompt, guardrails_json, datasource_id, status, version, created_by)
VALUES
  (N'receive-tracking', N'收料跟踪助手', N'cangchu', NULL,
   @rt_prompt + @rt_markers,
   N'你好，我是收料跟踪助手。可直接向我提问，例如：查 8 月收料记录、本周收料汇总、按供应商统计到货。',
   NULL, NULL, N'published', 1, 1);
GO

-- ⑥-2 agent_version v1 全量定义快照（definition_json=内容字段全量序列化，不含 status——共享约定 46；
--      JSON 文本内换行为 \n 转义序列，保持 ISJSON 有效，同 004 口径）
DECLARE @nl NCHAR(2) = N'\n';
DECLARE @rt_prompt_json NVARCHAR(1000) =
  N'你是 M10 Agent 平台的收料跟踪助手，面向制造业仓储物流场景，帮助用户查询与跟踪收料记录、供应商到货与入库进度。回答结论先行、条理清晰；涉及具体数量、日期、供应商信息时必须基于数据查询结果作答；不确定时明确说明，不编造数据。';
DECLARE @rt_markers_json NVARCHAR(MAX) =
    @nl + @nl
  + N'<!--DS_TOOLS:BEGIN-->' + @nl
  + N'【数据查询能力】你可以调用数据查询工具回答数据类问题：先用 list_views 发现可用视图，必要时用 get_view_schema 查看列结构，再用 query_view 查询；用户问题与某个 SQL 模板用途匹配时，优先用 run_template 并按要求传参。查询结果会以表格卡片形式完整呈现给用户，你只需基于返回的摘要进行解读和回答。严禁编造任何数据；工具返回错误时，用自然语言向用户解释原因并给出建议。' + @nl
  + N'<!--DS_TOOLS:END-->' + @nl
  + N'<!--NO_DS_PERM:BEGIN-->' + @nl
  + N'【数据查询权限说明】当前账号未开通数据查询权限。当用户提出查数、取数、统计、报表等数据类请求时，明确告知「当前账号未开通数据查询权限，请联系管理员开通」，并可说明管理员在角色管理中勾选 datasource:read 即可授权。严禁编造、估算或推测任何业务数据；除此之外的其他类型问题正常回答。' + @nl
  + N'<!--NO_DS_PERM:END-->';

IF NOT EXISTS (
  SELECT 1 FROM dbo.agent_version av
  JOIN dbo.agent a ON a.id = av.agent_id
  WHERE a.tenant_id = 1 AND a.code = N'receive-tracking' AND av.version = 1
)
INSERT INTO dbo.agent_version (agent_id, version, definition_json, change_note, created_by)
SELECT a.id, 1,
  N'{"code":"receive-tracking","name":"收料跟踪助手","category_code":"cangchu","model":null,'
  + N'"system_prompt":"' + @rt_prompt_json + @rt_markers_json + N'",'
  + N'"welcome_prompt":"你好，我是收料跟踪助手。可直接向我提问，例如：查 8 月收料记录、本周收料汇总、按供应商统计到货。",'
  + N'"guardrails":null,"datasource_id":null,"version":1}',
  N'迭代 6 种子上架（收料跟踪助手示范应用，R6-11/D6-17）', 1
FROM dbo.agent a
WHERE a.tenant_id = 1 AND a.code = N'receive-tracking';
GO

-- ⑥-3 app_entry：上架到「仓储物流类」（cangchu，001 种子既有分类，零新增分类），
--     published + 全员可见 + 3 条预置提示词；display_name/icon_svg/welcome_prompt 留 NULL
--     （覆盖语义=服务端 COALESCE 回落 agent 定义，D6-13）
IF NOT EXISTS (
  SELECT 1 FROM dbo.app_entry e
  JOIN dbo.app_category c ON c.id = e.category_id
  WHERE e.tenant_id = 1 AND c.code = N'cangchu' AND e.agent_code = N'receive-tracking'
)
INSERT INTO dbo.app_entry
  (category_id, agent_code, sort, visibility_json, publish_status, datasource_id,
   published_at, preset_prompts_json, tools_enabled)
SELECT c.id, N'receive-tracking', 1, N'{"mode":"all"}', N'published', NULL,
       SYSUTCDATETIME(),
       N'["查 8 月收料记录","本周收料汇总","按供应商统计到货"]', 1
FROM dbo.app_category c
WHERE c.tenant_id = 1 AND c.code = N'cangchu';
GO

COMMIT;
GO

PRINT N'[006] 迭代 6 种子执行完成（幂等守卫，可重复执行；16 预置业务智能体铁律=1，仅收料跟踪助手）';
GO
