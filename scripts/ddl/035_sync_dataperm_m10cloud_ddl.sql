-- ============================================================================
-- M10 Agent DDL（035）：数据权限内置方案种子——M10 CLOUD 数据权限同步
-- 内容：sync_dataperm_scheme 内置方案 code='m10cloud'（source_type='m10cloud' 专用链路）
-- 口径：不建新表；派生链=BR_UserRights（FUser=源系统用户名）→ B_FuncList 页面名 +
--       B_DataSourceList 归一化页面码 FSQL 解析（物理表/输出别名），全部元数据查询；
--       生成数据源 code=m10perm-<源系统内码>，凭据重组自探测命中的 M10 账套数据源；
--       方案不可删、编码不可改、source_type 不开放 API 新建（内置专用）；
--       全部幂等，可重复执行
-- 执行：sqlcmd -S localhost,1433 -U <账号> -P <密码> -d M10AIAgent -f 65001 -i 本文件
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[035] 内置方案种子（M10 CLOUD 数据权限同步）开始执行…';
GO

IF NOT EXISTS (SELECT 1 FROM dbo.sync_dataperm_scheme WHERE tenant_id = 1 AND code = N'm10cloud')
BEGIN
  INSERT INTO dbo.sync_dataperm_scheme (tenant_id, code, name, description, source_type, built_in, enabled)
  VALUES (1, N'm10cloud', N'M10 CLOUD 数据权限',
          N'内置方案：本机 M10 CLOUD 业务账套库（M10CloudBH）授权派生（功能授权页面/取数 SQL → 每用户可查表与输出字段）',
          N'm10cloud', 1, 1);
  PRINT N'[035] 已插入内置方案 m10cloud（M10 CLOUD 数据权限）';
END
ELSE
  PRINT N'[035] 跳过：内置方案 m10cloud 已存在（幂等）';
GO

PRINT N'[035] 内置方案种子执行完成（幂等，可重复执行）';
GO
