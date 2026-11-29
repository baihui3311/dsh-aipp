-- ============================================================================
-- M10 Agent 迭代 13 种子（020 DDL 之后的种子）：API 管理
-- 内容：① 权限点 api:manage（API管理-管理；type=menu 管理面闸）
--              api:invoke（API管理-调用；执行接口闸，授予后仍需接口级授权行）
--       ② r_admin 授权块（同 001 C 节 CROSS JOIN + NOT EXISTS 口径，自动覆盖）
--       ③ 菜单 dev-apis（dev 侧栏 section=1 sort=4——与 dev-skills/dev-webapps 同值，
--         catalog_service order_by(sort, id) 同 sort 按 id 兜底，新行 id 最大
--         即落在「网页小程序」正下方，无需改动既有菜单行）
--       ④ 种子数据：金蝶云星空接入程序 + 查物料列表接口（凭据留空由管理员 UI 录入）
-- 执行：020 DDL 之后执行（pyodbc 按 GO 分批）；全部幂等守卫
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[020] API 管理种子开始执行（api:manage/api:invoke 权限点 + r_admin 授权 + dev-apis 菜单 + 星空种子）…';
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

-- ==================== ① 权限点 ====================

IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'api:manage')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'api:manage', N'API管理-管理', N'menu', NULL,
        N'迭代 13：API 管理模块管理点（接入程序/接口定义/用户授权的管理面全挂本点；持有者调用执行豁免接口级授权）');

IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'api:invoke')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'api:invoke', N'API管理-调用', N'menu', NULL,
        N'迭代 13：API 接口调用点（执行入口第一道闸；第二道闸=api_endpoint_grant 接口级授权行）');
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

-- ==================== ③ 菜单 dev-apis（dev 侧栏「网页小程序」正下方，sort=4 同值 id 兜底） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-apis')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'dev', N'dev-apis', N'API管理',
  N'<path d="M8 4H6a2 2 0 0 0-2 2v3l-2 3 2 3v3a2 2 0 0 0 2 2h2M16 4h2a2 2 0 0 1 2 2v3l2 3-2 3v3a2 2 0 0 1-2 2h-2"/>',
  N'/dev/apis', 1, 4, NULL, N'api:manage');
GO

-- ==================== ④ 种子数据：金蝶云星空接入程序 + 查物料列表接口 ====================

IF NOT EXISTS (SELECT 1 FROM dbo.api_connector WHERE tenant_id = 1 AND code = N'k3cloud')
INSERT INTO dbo.api_connector (tenant_id, name, code, base_url, acct_id, username, description, enabled, created_by)
VALUES (1, N'金蝶云星空', N'k3cloud', N'http://localhost/k3cloud', NULL, NULL,
        N'金蝶云星空 WebAPI（kdsvc 统一路由；账套/集成账号/密码请在编辑中录入，密码 DPAPI 加密存储）', 1,
        (SELECT TOP 1 id FROM dbo.sys_user WHERE username = N'admin'));
GO

DECLARE @conn_id INT = (SELECT id FROM dbo.api_connector WHERE tenant_id = 1 AND code = N'k3cloud');

IF @conn_id IS NOT NULL AND NOT EXISTS (
  SELECT 1 FROM dbo.api_endpoint WHERE tenant_id = 1 AND connector_id = @conn_id AND name = N'查物料列表')
INSERT INTO dbo.api_endpoint (tenant_id, connector_id, name, path, params_json, description, enabled, created_by)
VALUES (1, @conn_id, N'查物料列表',
        N'/k3cloud/Kingdee.BOS.WebApi.ServicesStub.DynamicFormService.ExecuteBillQuery.common.kdsvc',
        N'[{"FormId":"BD_Material","FieldKeys":"FMaterialId,FNumber,FName,FSpecification","FilterString":"","OrderString":"FNumber","TopRowCount":50,"StartRow":0}]',
        N'星空 ExecuteBillQuery 查物料（FormId=BD_Material）；FilterString 支持 {{where}} 占位符，如 FNumber LIKE ''%01%''', 1,
        (SELECT TOP 1 id FROM dbo.sys_user WHERE username = N'admin'));
GO

COMMIT;
GO

PRINT N'[020] API 管理种子执行完成（幂等守卫；权限点 api:manage/api:invoke；菜单 dev-apis sort=4；星空+查物料列表种子）';
GO
