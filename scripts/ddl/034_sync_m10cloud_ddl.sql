-- ============================================================================
-- M10 Agent DDL（034）：内置方案种子——本地 M10 CLOUD 用户同步
-- 内容：sync_scheme 内置方案 code='m10cloud'（source_type='m10cloud' 专用链路）
-- 口径：不建新表；取数走平台现有引擎对业务账套库 M10CloudBH.dbo.T_SEC_USER
--       的固定字段白名单 SELECT（FPWD 为 DES 可逆密文，任何路径不读取不透出）；
--       方案不可删、编码不可改、source_type 不开放 API 新建（内置专用）；
--       全部幂等，可重复执行
-- 复勘修正（2026-09-19）：真表在业务账套库 M10CloudBH（63 行实名用户），
--       管理中心库同名表仅 1 行内设 Administrator；FStatus 口径 1=停用 0=启用
-- 执行：sqlcmd -S localhost,1433 -U <账号> -P <密码> -d M10AIAgent -f 65001 -i 本文件
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[034] 内置方案种子（本地 M10 CLOUD 用户同步）开始执行…';
GO

IF NOT EXISTS (SELECT 1 FROM dbo.sync_scheme WHERE tenant_id = 1 AND code = N'm10cloud')
BEGIN
  INSERT INTO dbo.sync_scheme (tenant_id, code, name, description, source_type, built_in, enabled)
  VALUES (1, N'm10cloud', N'本地 M10 CLOUD 用户',
          N'内置方案：本机 M10 CLOUD 业务账套库（M10CloudBH）T_SEC_USER → 平台用户（须与本平台同 SQL Server 实例）',
          N'm10cloud', 1, 1);
  PRINT N'[034] 已插入内置方案 m10cloud（本地 M10 CLOUD 用户）';
END
ELSE
BEGIN
  UPDATE dbo.sync_scheme
  SET description = N'内置方案：本机 M10 CLOUD 业务账套库（M10CloudBH）T_SEC_USER → 平台用户（须与本平台同 SQL Server 实例）',
      name = N'本地 M10 CLOUD 用户'
  WHERE tenant_id = 1 AND code = N'm10cloud'
    AND (description IS NULL OR description NOT LIKE N'%M10CloudBH%');
  PRINT N'[034] 跳过插入：内置方案 m10cloud 已存在（幂等；旧描述已对齐 M10CloudBH 口径）';
END
GO

PRINT N'[034] 内置方案种子执行完成（幂等，可重复执行）';
GO
