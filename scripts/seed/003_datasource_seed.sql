-- ============================================================================
-- M10 Agent 迭代 3 种子（对应《任务分解-迭代3》§6）
-- 内容：① datasource:manage 权限点（type='datasource'）
--       ② r_admin 全量授权块（同 001 C 节 CROSS JOIN + NOT EXISTS 口径，重跑幂等）
--       ③ dev-datasource 菜单提权（permission_code 'menu:dev' → 'datasource:manage'，D3-12）
-- 说明：datasource:read 已建未用保持不动（R3-08：迭代 4 预留，本期不挂任何接口）
--       预置数据源 erp-main 不在本脚本内：凭据需 DPAPI 加密，由 init_db.py
--       ensure_erp_datasource() 在 Python 侧播种（D3-10）
-- 执行：scripts/init_db.py（pyodbc 按 GO 分批）；全部幂等（NOT EXISTS / 条件 UPDATE 守卫）
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
PRINT N'[003] 迭代 3 种子开始执行（datasource:manage 权限点 + r_admin 授权 + 菜单提权）…';
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

-- ==================== ① datasource:manage 权限点 ====================
IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'datasource:manage')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'datasource:manage', N'数据源管理', N'datasource', NULL,
        N'迭代 3：数据源连接器管理（CRUD/连接测试/视图注册/预览）');
GO

-- ==================== ② r_admin 全量授权（同 001 C 节口径，新点自动覆盖） ====================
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

-- ==================== ③ dev-datasource 菜单提权（D3-12：改种子不改代码） ====================
-- 菜单可见性=服务端 catalog 按 permission_code ∈ 用户权限集过滤：
-- 提权后 demo（r_user 无 datasource:manage）目录响应自动不含数据源菜单，前端零改动
UPDATE dbo.app_menu
SET permission_code = N'datasource:manage'
WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-datasource'
  AND permission_code <> N'datasource:manage';
GO

COMMIT;
GO

PRINT N'[003] 迭代 3 种子执行完成';
GO
