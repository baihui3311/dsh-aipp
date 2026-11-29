-- ============================================================================
-- M10 Agent DDL（028）：API 数据记录（api_data_log）
-- 内容：① api_data_log   API 执行数据日志（通过双闸后的每次 kdsvc 调用一行；
--                        成功行 record_id=对方系统回写的表序号 ID，星空 Save → Result.Id）
--       ② dev 菜单 dev-api-records「API数据记录」（资源组，API 密钥上方：sort 5，API 密钥 5→6）
-- 口径：endpoint/connector 列不挂 FK（MSSQL 多级联路径 1785 限制），删除溯源靠 *_name 快照列；
--       user_id 挂 FK ON DELETE SET NULL（单路径允许）；
--       parameters 存实际发送参数（{{var}} 已替换）；response_excerpt 截断 2000 字符；
--       business_data 存写入业务数据内容快照（操作名/FormId/渲染后 Model 实值/星空完整 Result）；
--       ORM 不建表，本文件为唯一表结构来源；全部幂等，可重复执行
-- 执行：sqlcmd -S localhost,1433 -U <账号> -P <密码> -d M10AIAgent -f 65001 -i 本文件
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[028] API 数据记录 DDL 开始执行（api_data_log）…';
GO

-- ==================== ① api_data_log：API 执行数据日志 ====================

IF OBJECT_ID(N'dbo.api_data_log', N'U') IS NULL
BEGIN
  CREATE TABLE dbo.api_data_log (
    id               INT IDENTITY(1,1) NOT NULL
                     CONSTRAINT PK_api_data_log PRIMARY KEY,
    tenant_id        INT              NOT NULL CONSTRAINT DF_api_data_log_tenant DEFAULT (1),
    endpoint_id      INT              NULL,               -- 不挂 FK：connector→endpoint→log 与 connector→log 会构成
                                                          -- MSSQL 多级联路径（1785）；删除溯源靠 *_name 快照列
    endpoint_name    NVARCHAR(100)    NOT NULL,           -- 快照（接口删除后日志仍可读）
    connector_id     INT              NULL,               -- 同上，不挂 FK
    connector_name   NVARCHAR(100)    NOT NULL,           -- 快照
    user_id          INT              NULL REFERENCES dbo.sys_user (id) ON DELETE SET NULL,
    username         NVARCHAR(64)     NOT NULL,           -- 快照（执行人）
    parameters       NVARCHAR(MAX)    NULL,               -- 实际发送参数（位置参数数组 JSON）
    status           NVARCHAR(10)     NOT NULL,           -- ok / error
    http_status      INT              NULL,
    latency_ms       INT              NULL,
    record_id        NVARCHAR(100)    NULL,               -- 对方系统回写：新增记录的表序号 ID（星空 Save → Result.Id）
    business_data    NVARCHAR(MAX)    NULL,               -- 写入业务数据内容快照（操作名/FormId/Model 实值/完整 Result）
    response_excerpt NVARCHAR(2000)   NULL,               -- 响应体截断摘要（不落全量）
    error_message    NVARCHAR(1000)   NULL,
    created_at       DATETIME2(3)     NOT NULL CONSTRAINT DF_api_data_log_created DEFAULT (SYSUTCDATETIME())
  );
  PRINT N'[028] 已创建表 dbo.api_data_log';
END
ELSE
  PRINT N'[028] 跳过：dbo.api_data_log 已存在';
GO

-- business_data 增补（幂等：028 早期版本已建表的部署走此 ALTER，新建表由上面 CREATE 自带）
IF COL_LENGTH(N'dbo.api_data_log', N'business_data') IS NULL
BEGIN
  ALTER TABLE dbo.api_data_log ADD business_data NVARCHAR(MAX) NULL;
  PRINT N'[028] 已增补列 dbo.api_data_log.business_data（写入业务数据内容快照）';
END
ELSE
  PRINT N'[028] 跳过：business_data 列已存在（幂等）';
GO

-- ==================== 索引 ====================

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_api_data_log_created'
               AND object_id = OBJECT_ID(N'dbo.api_data_log'))
  CREATE INDEX IX_api_data_log_created ON dbo.api_data_log (created_at DESC);
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_api_data_log_endpoint'
               AND object_id = OBJECT_ID(N'dbo.api_data_log'))
  CREATE INDEX IX_api_data_log_endpoint ON dbo.api_data_log (endpoint_id);
GO

-- ==================== ② dev 菜单：API数据记录（资源组，API 密钥上方） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-api-records')
BEGIN
  INSERT INTO dbo.app_menu (tenant_id, panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
  VALUES (1, N'dev', N'dev-api-records', N'API数据记录',
    N'<path d="M4 6h16M4 12h16M4 18h9"/><circle cx="17.5" cy="18" r="3"/><path d="M15.8 18h3.4"/>',
    N'/dev/api-records', 2, 5, NULL, N'api:manage');
  PRINT N'[028] 已插入菜单 dev-api-records（API数据记录）';
END
ELSE
  PRINT N'[028] 跳过：菜单 dev-api-records 已存在（幂等）';
GO

-- API 密钥顺延（仅从 5 挪 6；重复执行空操作）
UPDATE dbo.app_menu SET sort = 6
WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-apikeys' AND sort = 5;
GO

PRINT N'[028] API 数据记录 DDL 执行完成（幂等，可重复执行）';
GO
