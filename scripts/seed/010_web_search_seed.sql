-- ============================================================================
-- M10 Agent 联网搜索种子（纯数据零 DDL，010 DDL 之后的种子）
-- 内容：① 权限点 chat:web-search（联网搜索-使用；type=agent 对话能力闸，
--         五值域内不新增类型；总权限点 28→29，check_seed 同口径更新）
--       ② r_admin 授权块（同 001 C 节 CROSS JOIN + NOT EXISTS 口径，28→29 自动覆盖）
--       ②b r_user 显式授权本点（业务用户可联网搜索；r_app_user 零持有——2026-10-16 补，
--          2026-09-22 当时只补库未回写种子，全新安装环境该功能永久 fail-closed）
--       ③ admin 用户 web_search_enabled=1（演示开箱可验；其余用户默认 0，
--         逐用户开关由用户管理页切换，种子不做批量置位）
--       ④ sys_config 3 KV（websearch.provider='bing' 值域 none/bing /
--         websearch.max_results='8' / websearch.api_key=''——消费方=web_search_service，
--         热读 D10-18 口径；provider='none' 时工具不下发，存量部署升级后行为零变化须显式配置）
-- 执行：scripts/init_db.py 在 010 DDL 之后执行（pyodbc 按 GO 分批）；
--       全部幂等守卫；不动 001~009 任何语句与既有种子数据
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[010] 联网搜索种子开始执行（chat:web-search 权限点 + r_admin 授权 + admin 开关 + sys_config 3 KV）…';
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

-- ==================== ① 权限点 chat:web-search（28→29） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'chat:web-search')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'chat:web-search', N'联网搜索-使用', N'agent', NULL,
        N'联网搜索对话能力闸（三闸之一：角色授权本点 ∧ 用户 web_search_enabled 开关 ∧ sys_config websearch.provider 可用）；全挂本点=对话中 web_search 工具注入与执行');
GO

-- ==================== ② r_admin 授权块（同 001 C 节口径，28→29 自动覆盖） ====================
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

-- ==================== ②b r_user 显式授权 chat:web-search（业务用户可联网搜索） ====================
-- 口径出处：2026-09-22 用户点名「业务用户开启联网搜索后实测能否搜」——三闸全关时补齐为
-- r_user 授本点（r_app_user 仍零持有，企业应用态基线角色不开对话能力）。当时只写了库、
-- 没回写种子，导致**全新安装环境 r_user 无本点、业务用户联网搜索永久 fail-closed**。
-- 本块即补该缺口；NOT EXISTS 幂等，存量库重跑零变化。
INSERT INTO dbo.sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM dbo.sys_role r
JOIN dbo.sys_permission p ON p.code = N'chat:web-search'
WHERE r.tenant_id = 1 AND r.code = N'r_user'
  AND NOT EXISTS (
    SELECT 1 FROM dbo.sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
GO

-- ==================== ③ admin 用户开关置 1（演示开箱可验；仅 admin 单行） ====================

IF EXISTS (SELECT 1 FROM sys.columns WHERE object_id = OBJECT_ID(N'dbo.sys_user') AND name = N'web_search_enabled')
BEGIN
  UPDATE dbo.sys_user
  SET web_search_enabled = 1
  WHERE tenant_id = 1 AND username = N'admin' AND web_search_enabled <> 1;
END
GO

-- ==================== ④ sys_config 3 KV（消费方=web_search_service，热读） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.sys_config WHERE tenant_id = 1 AND group_code = N'websearch' AND cfg_key = N'websearch.provider')
INSERT INTO dbo.sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by)
VALUES (N'websearch', N'websearch.provider', N'bing', N'string',
        N'联网搜索源（值域 none/bing；none=不注入搜索工具，bing=无 key 网页抓取。消费方=web_search_service）', 1);
GO
IF NOT EXISTS (SELECT 1 FROM dbo.sys_config WHERE tenant_id = 1 AND group_code = N'websearch' AND cfg_key = N'websearch.max_results')
INSERT INTO dbo.sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by)
VALUES (N'websearch', N'websearch.max_results', N'8', N'int',
        N'联网搜索返回条数上限（消费方=web_search_service；2026-09-08 由 5 提至 8，多步联网技能信息密度不足补量）', 1);
GO
IF NOT EXISTS (SELECT 1 FROM dbo.sys_config WHERE tenant_id = 1 AND group_code = N'websearch' AND cfg_key = N'websearch.api_key')
INSERT INTO dbo.sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by)
VALUES (N'websearch', N'websearch.api_key', N'', N'string',
        N'联网搜索 API 密钥（预留：key 类搜索源使用；当前 bing 源无需密钥）', 1);
GO

COMMIT;
GO

PRINT N'[010] 联网搜索种子执行完成（幂等守卫，可重复执行；权限点 28→29；admin 开关=1；sys_config websearch.* 3 KV）';
GO
