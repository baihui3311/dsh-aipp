-- ============================================================================
-- M10 Agent 业务预警种子（036 DDL 之后的种子）
-- 内容：① 权限点 bizalert:manage（业务预警-管理；列表/详情/新建/审核/关闭全挂本点）
--       ② r_admin 授权块（同 001 C 节 CROSS JOIN + NOT EXISTS 口径，自动覆盖）
--       ③ 菜单 dev-bizalerts（dev 侧栏 section=2 sort=5——资源组 dev-kb sort=4
--         之后、dev-api-records 之前；api-records/apikeys 顺次后移避让同 sort=id 兜底）
--       ④ 菜单排序修正（幂等 UPDATE）：dev-apikeys sort 6→7、dev-api-records 5→6，
--         保证落位「知识库(4) < 业务预警(5) < API数据记录(6) < API密钥(7)」
-- 执行：036 DDL 之后执行（pyodbc 按 GO 分批）；全部幂等守卫
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[036] 业务预警种子开始执行（bizalert:manage 权限点 + r_admin 授权 + dev-bizalerts 菜单 + 排序修正 + general-agent 预警闸开启）…';
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

-- ==================== ① 权限点 ====================

IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'bizalert:manage')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'bizalert:manage', N'业务预警管理', N'menu', NULL,
        N'业务预警单据管理点：列表/详情/新建/审核/关闭全挂本点');
GO

-- ==================== ② r_admin 授权块（同 001 C 节口径，自动覆盖） ====================

INSERT INTO dbo.sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM dbo.sys_role r CROSS JOIN dbo.sys_permission p
WHERE r.tenant_id = 1 AND r.code = N'r_admin'
  AND NOT EXISTS (
    SELECT 1 FROM dbo.sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
GO

-- ==================== ③ 菜单 dev-bizalerts（资源组「知识库」正下方，sort=5） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-bizalerts')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'dev', N'dev-bizalerts', N'业务预警',
  N'<path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/>',
  N'/dev/bizalerts', 2, 5, NULL, N'bizalert:manage');
GO

-- ==================== ④ 菜单排序修正（先 apikeys 后 api-records，幂等） ====================

UPDATE dbo.app_menu SET sort = 7
WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-apikeys' AND sort = 6;
GO

UPDATE dbo.app_menu SET sort = 6
WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-api-records' AND sort = 5;
GO

-- ==================== ⑤ general-agent 开启预警单生成闸（2026-09-20 批次3，幂等） ====================
-- 新建对话默认走 general-agent：开启 alert_write_enabled 后装配期下发 save_alert
-- 工具 + 追加【预警生成】守则段，异常数据在对话中即可落业务预警单（管理面仍可关闭）

UPDATE dbo.agent SET alert_write_enabled = 1
WHERE tenant_id = 1 AND code = N'general-agent' AND alert_write_enabled = 0;
GO

COMMIT;
GO

PRINT N'[036] 业务预警种子执行完成（幂等守卫；权限点 bizalert:manage；菜单 dev-bizalerts section=2 sort=5）';
GO
