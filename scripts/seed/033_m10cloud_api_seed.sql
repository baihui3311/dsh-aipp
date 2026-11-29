-- ============================================================================
-- M10 Agent 种子（033 DDL 之后的种子）：M10 CLOUD WebAPI 内置接入
-- 内容：① 接入程序 code='m10cloud-webapi'（auth_mode=m10cloud，
--         base_url=http://localhost:9904，账套/账号/密码留空由管理员 UI 录入）
--       ② 接口定义两条：单据查询 /Open/auth/order/view、单据保存 /Open/auth/order/save
--         （params_json=JSON 对象模板：{"number":"…","json":"…"}，支持 {{var}} 占位符；
--          保存模板 json 留空串，单据 JSON 由执行参数覆盖注入）
-- 口径：本机 WebApi 受厂商硬件授权闸（HDID.CheckSN），授权未激活时连接测试如实回报，
--       拿到本机授权码（configmssql.exe）后即转绿；OpenAPITokenPrefix 经 sys_config
--       键 m10cloud_openapi_prefix 由管理员录入，绝不入库本脚本；
--       全部幂等，可重复执行
-- 执行：033 DDL 之后执行（pyodbc 按 GO 分批）
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[033] M10 CLOUD WebAPI 内置接入种子开始执行…';
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

-- ==================== ① 接入程序：M10 CLOUD WebAPI ====================

IF NOT EXISTS (SELECT 1 FROM dbo.api_connector WHERE tenant_id = 1 AND code = N'm10cloud-webapi')
INSERT INTO dbo.api_connector (tenant_id, name, code, base_url, auth_mode, acct_id, username, description, enabled, created_by)
VALUES (1, N'M10 CLOUD WebAPI', N'm10cloud-webapi', N'http://localhost:9904', N'm10cloud', NULL, NULL,
        N'本机 M10 CLOUD Open API（/Open 链路；账套留空=2052 简体中文，账号/密码请在编辑中录入，密码 DPAPI 加密存储；本机部署须先激活厂商授权码）', 1,
        (SELECT TOP 1 id FROM dbo.sys_user WHERE username = N'admin'));
GO

-- ==================== ② 接口定义：单据查询 / 单据保存 ====================

DECLARE @conn_id INT = (SELECT id FROM dbo.api_connector WHERE tenant_id = 1 AND code = N'm10cloud-webapi');

IF @conn_id IS NOT NULL AND NOT EXISTS (
  SELECT 1 FROM dbo.api_endpoint WHERE tenant_id = 1 AND connector_id = @conn_id AND name = N'单据查询')
INSERT INTO dbo.api_endpoint (tenant_id, connector_id, name, path, params_json, description, enabled, created_by)
VALUES (1, @conn_id, N'单据查询',
        N'/Open/auth/order/view',
        N'{"number":"{{bill_no}}","json":"{}"}',
        N'M10 CLOUD 单据查询（Open API order/view）；{{bill_no}}=单据编号占位符，执行参数中提供', 1,
        (SELECT TOP 1 id FROM dbo.sys_user WHERE username = N'admin'));
GO

DECLARE @conn_id2 INT = (SELECT id FROM dbo.api_connector WHERE tenant_id = 1 AND code = N'm10cloud-webapi');

IF @conn_id2 IS NOT NULL AND NOT EXISTS (
  SELECT 1 FROM dbo.api_endpoint WHERE tenant_id = 1 AND connector_id = @conn_id2 AND name = N'单据保存')
INSERT INTO dbo.api_endpoint (tenant_id, connector_id, name, path, params_json, description, enabled, created_by)
VALUES (1, @conn_id2, N'单据保存',
        N'/Open/auth/order/save',
        N'{"number":"{{bill_no}}","json":"{{bill_json}}"}',
        N'M10 CLOUD 单据保存（Open API order/save）；{{bill_no}}=单据编号，{{bill_json}}=单据 JSON 串（执行参数中提供，缺值 fail-closed 拒发）', 1,
        (SELECT TOP 1 id FROM dbo.sys_user WHERE username = N'admin'));
GO

COMMIT;
GO

PRINT N'[033] M10 CLOUD WebAPI 内置接入种子执行完成（幂等守卫；连接器+单据查询/单据保存两条接口）';
GO
