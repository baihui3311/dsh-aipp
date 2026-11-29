-- ============================================================================
-- M10 Agent 知识库权限增强种子（052，设计稿-企业知识库权限增强-20261023 §3.3）
-- 内容：
--   ① 2 新权限点：kb:read「知识库检索」（type='perm'，只读检索/看分块/下载面）
--                 kb:use「知识库对话消费」（type='perm'，RAG 注入装配资格）
--   ② r_admin 授权块（CROSS JOIN + NOT EXISTS，新点自动覆盖，重跑幂等）
--   ③ r_user 授权 kb:read + kb:use（P1 设计口径：业务用户只读检索；
--     对话消费现状零漂移——存量 RAG 对 r_user 开放）
--   ④ r_app_user 授权 kb:use（应用对话消费现状零漂移；只读检索面不开放）
-- 口径：全部幂等守卫；本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
PRINT N'[052-SEED] 知识库权限点种子开始执行（kb:read / kb:use + 三角色授权）…';
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

-- ==================== ① 2 新权限点（type='agent' 功能闸，与 chat:web-search 等使用点同型） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'kb:read')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'kb:read', N'知识库检索', N'agent', NULL,
        N'052：知识库只读检索面（可见库浏览/文档/分块/检索测试台）；库与文档级可见性由 kb_access 判定');
GO

IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'kb:use')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'kb:use', N'知识库对话消费', N'agent', NULL,
        N'052：对话 RAG 注入装配资格（人 × 智能体绑定双闸的人侧闸）；不持则对话不注入知识库内容');
GO

-- ==================== ② r_admin 授权块（CROSS JOIN 自动覆盖，幂等） ====================

INSERT INTO dbo.sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM dbo.sys_role r CROSS JOIN dbo.sys_permission p
WHERE r.tenant_id = 1 AND r.code = N'r_admin'
  AND NOT EXISTS (
    SELECT 1 FROM dbo.sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
GO

-- ==================== ③ r_user：kb:read + kb:use（零漂移：对话 RAG 现状即开放） ====================

INSERT INTO dbo.sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM dbo.sys_role r JOIN dbo.sys_permission p ON p.code IN (N'kb:read', N'kb:use')
WHERE r.tenant_id = 1 AND r.code = N'r_user'
  AND NOT EXISTS (
    SELECT 1 FROM dbo.sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
GO

-- ==================== ④ r_app_user：kb:use（应用对话消费零漂移；无只读检索面） ====================

INSERT INTO dbo.sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM dbo.sys_role r JOIN dbo.sys_permission p ON p.code = N'kb:use'
WHERE r.tenant_id = 1 AND r.code = N'r_app_user'
  AND NOT EXISTS (
    SELECT 1 FROM dbo.sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
GO

COMMIT;
GO

PRINT N'[052-SEED] 执行完成（幂等守卫，可重复执行）。';
GO
