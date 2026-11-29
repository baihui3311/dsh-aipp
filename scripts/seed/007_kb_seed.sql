-- ============================================================================
-- M10 Agent 迭代 7 种子（对应《任务分解-迭代7》§6 全量）
-- 内容：① 1 新权限点 kb:manage「知识库管理」type='menu'
--         （sys_permission.type CHECK 已是六值域含 'task'（006 DDL §5.6 先行扩充），
--          归 'menu' 无需扩域——事实校正记录①）
--       ② r_admin 授权块（同 001 C 节 CROSS JOIN + NOT EXISTS 口径，r_admin 15→16 点；
--         r_user / r_app_user 零持有——check_seed 机器断言，A2）
--       ③ 菜单：INSERT dev-kb「知识库」（panel='dev', route='/dev/kb', section=2,
--         sort=4, permission_code='kb:manage', badge_source='count:kb_doc_failed_recent'
--         ——P1 R7-14，resolver 在 catalog_service 注册，0→None 前端隐藏）
--         + UPDATE dev-apikeys sort 4→5（按 code 定位幂等，值已一致零影响行）
--       ④ 演示库「平台使用说明」（R7-13/主理人裁定③：按 tenant_id+name 判存在幂等，
--         description='平台功能与操作说明演示知识库', status='active', created_by=NULL）
--       ⑤ 演示绑定：general-agent ↔ 演示库（按 code/name 查 id，UQ 判存在幂等，
--         created_by=NULL）
-- 执行：scripts/init_db.py 在 007 DDL 之后执行（pyodbc 按 GO 分批）；
--       全部幂等守卫；不动 001~006 任何语句与既有种子数据；
--       演示 docx 的「拷贝+建行」由 init_db.py Python 步骤完成（D7-20④：SQL 做不了的
--       由 Python 做，appuser 现场 bcrypt 同先例）
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
PRINT N'[007] 迭代 7 种子开始执行（kb:manage 权限点 + r_admin 授权 + dev-kb 菜单 + 演示库 + 演示绑定）…';
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

-- ==================== ① 1 新权限点（R7-01：本期恰 1 个，type='menu' 六值域内） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'kb:manage')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'kb:manage', N'知识库管理', N'menu', NULL,
        N'迭代 7：知识库 CRUD/文档上传/分块预览/检索测试台/智能体绑定（D7-7：单点管住全部 /api/v1/kb/*）');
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

-- ==================== ③ dev-kb 菜单 + dev-apikeys sort 顺延（按 code 定位，幂等；D7-7/R7-14） ====================

-- dev-apikeys：sort 4 → 5（为 dev-kb 腾位；按 code 定位幂等 UPDATE，值已一致零影响行）
UPDATE dbo.app_menu
SET sort = 5
WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-apikeys' AND sort <> 5;
GO

-- dev-kb「知识库」：section=2（开发面板第二区，与 dev-datasource/dev-apikeys 同区），sort=4
IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-kb')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'dev', N'dev-kb', N'知识库',
  N'<path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v15H6.5A2.5 2.5 0 0 0 4 20.5z"/><path d="M4 20.5V5.5"/><path d="M8 7.5h8M8 11h8"/>',
  N'/dev/kb', 2, 4, N'count:kb_doc_failed_recent', N'kb:manage');
GO

-- ==================== ④ 演示库「平台使用说明」（R7-13/主理人裁定③，按 tenant_id+name 判存在幂等） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.kb_base WHERE tenant_id = 1 AND name = N'平台使用说明')
INSERT INTO dbo.kb_base (name, description, status, created_by)
VALUES (N'平台使用说明', N'平台功能与操作说明演示知识库', N'active', NULL);
GO

-- ==================== ⑤ 演示绑定：general-agent ↔ 演示库（UQ 判存在幂等） ====================

IF NOT EXISTS (
  SELECT 1 FROM dbo.agent_kb_binding b
  JOIN dbo.agent a ON a.id = b.agent_id
  JOIN dbo.kb_base kb ON kb.id = b.base_id
  WHERE b.tenant_id = 1 AND a.code = N'general-agent' AND kb.name = N'平台使用说明'
)
INSERT INTO dbo.agent_kb_binding (agent_id, base_id, created_by)
SELECT a.id, kb.id, NULL
FROM dbo.agent a CROSS JOIN dbo.kb_base kb
WHERE a.tenant_id = 1 AND a.code = N'general-agent'
  AND kb.tenant_id = 1 AND kb.name = N'平台使用说明';
GO

COMMIT;
GO

PRINT N'[007] 迭代 7 种子执行完成（幂等守卫，可重复执行；演示 docx 拷贝建行由 init_db.py Python 步骤完成）';
GO
