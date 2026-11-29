-- ============================================================================
-- M10 Agent 迭代 13 DDL（020）：API 管理三表
-- 内容：① api_connector      API 接入程序（如金蝶云星空 kdsvc 站点）
--       ② api_endpoint       接口调用定义（kdsvc 路径 + 参数模板，支持 {{var}} 占位）
--       ③ api_endpoint_grant 用户-接口授权（决定用户可使用哪些 API 接口）
-- 口径：password 仅存 DPAPI(CurrentUser) 密文（同 datasource 红线 D3-2），永不回显；
--       ORM 不建表，本文件为唯一表结构来源；全部幂等，可重复执行
-- 执行：sqlcmd -S localhost,1433 -U <账号> -P <密码> -d M10AIAgent -f 65001 -i 本文件
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[020] API 管理 DDL 开始执行（api_connector / api_endpoint / api_endpoint_grant）…';
GO

-- ==================== ① api_connector：API 接入程序 ====================

IF OBJECT_ID(N'dbo.api_connector', N'U') IS NULL
BEGIN
  CREATE TABLE dbo.api_connector (
    id            INT IDENTITY(1,1) NOT NULL
                 CONSTRAINT PK_api_connector PRIMARY KEY,
    tenant_id     INT              NOT NULL CONSTRAINT DF_api_connector_tenant DEFAULT (1),
    name          NVARCHAR(100)    NOT NULL,
    code          NVARCHAR(64)     NOT NULL,           -- ^[a-z0-9-]{2,64}$，保存后不可改
    base_url      NVARCHAR(500)    NOT NULL,           -- 如 http://localhost/k3cloud（以 / 结尾归一化由服务层负责）
    acct_id       NVARCHAR(100)    NULL,               -- 账套数据中心 ID（ValidateUser 用）
    username      NVARCHAR(128)    NULL,               -- 集成账号（专用集成用户，非 Administrator）
    password_enc  NVARCHAR(1000)   NULL,               -- base64(DPAPI(password))，红线字段永不出接口
    description   NVARCHAR(500)    NULL,
    enabled       BIT              NOT NULL CONSTRAINT DF_api_connector_enabled DEFAULT (1),
    created_by    INT              NULL REFERENCES dbo.sys_user (id),
    created_at    DATETIME2(3)     NOT NULL CONSTRAINT DF_api_connector_created DEFAULT (SYSUTCDATETIME()),
    updated_at    DATETIME2(3)     NOT NULL CONSTRAINT DF_api_connector_updated DEFAULT (SYSUTCDATETIME()),
    CONSTRAINT UQ_api_connector_code UNIQUE (tenant_id, code)
  );
  PRINT N'[020] 已创建表 dbo.api_connector';
END
ELSE
  PRINT N'[020] 跳过：dbo.api_connector 已存在';
GO

-- ==================== ② api_endpoint：接口调用定义 ====================

IF OBJECT_ID(N'dbo.api_endpoint', N'U') IS NULL
BEGIN
  CREATE TABLE dbo.api_endpoint (
    id            INT IDENTITY(1,1) NOT NULL
                 CONSTRAINT PK_api_endpoint PRIMARY KEY,
    tenant_id     INT              NOT NULL CONSTRAINT DF_api_endpoint_tenant DEFAULT (1),
    connector_id  INT              NOT NULL REFERENCES dbo.api_connector (id) ON DELETE CASCADE,
    name          NVARCHAR(100)    NOT NULL,           -- 如「查物料列表」
    path          NVARCHAR(500)    NOT NULL,           -- kdsvc 全路径：/k3cloud/Kingdee.BOS.WebApi.ServicesStub.<类>.<方法>.common.kdsvc
    params_json   NVARCHAR(MAX)    NULL                -- 位置参数数组模板；元素为对象（执行时字符串化）或字符串；
                  CONSTRAINT CK_api_endpoint_params_isjson CHECK (params_json IS NULL OR ISJSON(params_json) = 1),
    description   NVARCHAR(500)    NULL,
    enabled       BIT              NOT NULL CONSTRAINT DF_api_endpoint_enabled DEFAULT (1),
    created_by    INT              NULL REFERENCES dbo.sys_user (id),
    created_at    DATETIME2(3)     NOT NULL CONSTRAINT DF_api_endpoint_created DEFAULT (SYSUTCDATETIME()),
    updated_at    DATETIME2(3)     NOT NULL CONSTRAINT DF_api_endpoint_updated DEFAULT (SYSUTCDATETIME())
  );
  PRINT N'[020] 已创建表 dbo.api_endpoint';
END
ELSE
  PRINT N'[020] 跳过：dbo.api_endpoint 已存在';
GO

-- ==================== ③ api_endpoint_grant：用户-接口授权 ====================

IF OBJECT_ID(N'dbo.api_endpoint_grant', N'U') IS NULL
BEGIN
  CREATE TABLE dbo.api_endpoint_grant (
    id            INT IDENTITY(1,1) NOT NULL
                 CONSTRAINT PK_api_endpoint_grant PRIMARY KEY,
    tenant_id     INT              NOT NULL CONSTRAINT DF_api_grant_tenant DEFAULT (1),
    user_id       INT              NOT NULL REFERENCES dbo.sys_user (id) ON DELETE CASCADE,
    endpoint_id   INT              NOT NULL REFERENCES dbo.api_endpoint (id) ON DELETE CASCADE,
    created_by    INT              NULL,
    created_at    DATETIME2(3)     NOT NULL CONSTRAINT DF_api_grant_created DEFAULT (SYSUTCDATETIME()),
    CONSTRAINT UQ_api_grant_user_ep UNIQUE (tenant_id, user_id, endpoint_id)
  );
  PRINT N'[020] 已创建表 dbo.api_endpoint_grant';
END
ELSE
  PRINT N'[020] 跳过：dbo.api_endpoint_grant 已存在';
GO

-- ==================== 索引 ====================

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_api_endpoint_connector'
               AND object_id = OBJECT_ID(N'dbo.api_endpoint'))
  CREATE INDEX IX_api_endpoint_connector ON dbo.api_endpoint (connector_id);
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_api_grant_endpoint'
               AND object_id = OBJECT_ID(N'dbo.api_endpoint_grant'))
  CREATE INDEX IX_api_grant_endpoint ON dbo.api_endpoint_grant (endpoint_id);
GO

PRINT N'[020] API 管理 DDL 执行完成（幂等，可重复执行）';
GO
