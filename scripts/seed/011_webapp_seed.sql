-- ============================================================================
-- M10 Agent 迭代 11 种子（纯数据零 DDL，011 DDL 之后的种子）：网页小程序
-- 内容：① 权限点 webapp:manage（网页小程序-管理；type=menu 管理面闸）
--       ② r_admin 授权块（同 001 C 节 CROSS JOIN + NOT EXISTS 口径，自动覆盖）
--       ③ 菜单 dev-webapps（dev 侧栏 section=1 sort=4——与 dev-skills 同值，
--         catalog_service order_by(sort, id) 同 sort 按 id 兜底，新行 id 更大
--         即落在「技能」正下方，无需改动既有菜单行）
-- 执行：scripts/init_db.py 在 011 DDL 之后执行（pyodbc 按 GO 分批）；
--       全部幂等守卫；不动 001~010 任何语句与既有种子数据
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[011] 网页小程序种子开始执行（webapp:manage 权限点 + r_admin 授权 + dev-webapps 菜单）…';
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

-- ==================== ① 权限点 webapp:manage ====================

IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'webapp:manage')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'webapp:manage', N'网页小程序-管理', N'menu', NULL,
        N'迭代 11：网页小程序模块管理点（发布/重命名/删除/列表全挂本点；查看详情仅要求登录 agent:chat）');
GO

-- ==================== ② r_admin 授权块（同 001 C 节口径，自动覆盖） ====================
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

-- ==================== ③ 菜单 dev-webapps（dev 侧栏「技能」正下方，sort=4 同值 id 兜底） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-webapps')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'dev', N'dev-webapps', N'网页小程序',
  N'<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18M7 6.5h.01"/>',
  N'/dev/webapps', 1, 4, NULL, N'webapp:manage');
GO

COMMIT;
GO

PRINT N'[011] 网页小程序种子执行完成（幂等守卫，可重复执行；权限点 webapp:manage；菜单 dev-webapps sort=4）';
GO
