-- ============================================================================
-- M10 Agent DDL（033）：API 接入程序多协议（auth_mode 扩列）
-- 内容：api_connector.auth_mode  NVARCHAR(20) NOT NULL DEFAULT N'k3cloud'
--       取值：k3cloud（金蝶云星空 kdsvc，存量默认） / m10cloud（本机 M10 CLOUD WebAPI Open API）
-- 口径：存量行由 DEFAULT 回填 k3cloud，语义零漂移；ORM 不建列，本文件为唯一表结构来源；
--       幂等，可重复执行
-- 执行：sqlcmd -S localhost,1433 -U <账号> -P <密码> -d M10AIAgent -f 65001 -i 本文件
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[033] API 接入程序 auth_mode 扩列开始执行…';
GO

IF NOT EXISTS (
  SELECT 1 FROM sys.columns
  WHERE object_id = OBJECT_ID(N'dbo.api_connector') AND name = N'auth_mode'
)
BEGIN
  ALTER TABLE dbo.api_connector
    ADD auth_mode NVARCHAR(20) NOT NULL
      CONSTRAINT DF_api_connector_auth_mode DEFAULT (N'k3cloud');
  PRINT N'[033] 已为 dbo.api_connector 增加 auth_mode（DEFAULT k3cloud，存量行回填）';
END
ELSE
  PRINT N'[033] 跳过：dbo.api_connector.auth_mode 已存在（幂等）';
GO

PRINT N'[033] API 接入程序 auth_mode 扩列执行完成（幂等，可重复执行）';
GO
