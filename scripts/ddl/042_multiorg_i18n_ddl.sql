-- ============================================================================
-- M10 Agent 多组织 + 多语言 DDL（042）
-- 内容：
--   ① sys_dept.level            三级组织（1=集团 2=公司 3=部门）+ 存量回填
--      （种子「默认集团/默认公司」承接存量根节点；递归 CTE 重算 level）
--   ② sys_user.group_id/company_id     用户组织冗余列（由部门向上推导）
--   ③ sys_role.group_id/company_id     角色组织限定（NULL=不限定=全集团；
--      超级用户 builtin 行不参与约束）
--   ④ app_category.group_id/company_id 分类组织限定（NULL=全集团可见）
--   ⑤ sys_i18n                  多语言数据库表（ns+key+locale 唯一）
-- 口径：全部幂等可重复执行；存量数据零漂移（NULL 组织字段=不限定=现行为）；
--       ORM 不建表，本文件为唯一表结构来源
-- 执行：sqlcmd -S <host,1433> -U <账号> -P <密码> -d M10AIAgent -f 65001 -i 本文件
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[042] 多组织 + 多语言 DDL 开始执行…';
GO

-- ==================== ① sys_dept.level：三级组织 ====================

IF COL_LENGTH(N'dbo.sys_dept', N'level') IS NULL
BEGIN
  ALTER TABLE dbo.sys_dept ADD level INT NOT NULL CONSTRAINT DF_dept_level DEFAULT (3);
  PRINT N'[042] sys_dept.level 已添加（INT NOT NULL DEFAULT 3）';
END
ELSE
  PRINT N'[042] 跳过：sys_dept.level 已存在（幂等）';
GO

-- 存量回填 A：无任何根节点（异常空树）时建「默认集团」；有根节点则只补缺失锚点
IF NOT EXISTS (SELECT 1 FROM dbo.sys_dept WHERE tenant_id = 1 AND code = N'SYS-DEFAULT-GROUP')
BEGIN
  INSERT INTO dbo.sys_dept (tenant_id, parent_id, code, name, sort, status, [level])
  VALUES (1, NULL, N'SYS-DEFAULT-GROUP', N'默认集团', 9999, N'active', 1);
  PRINT N'[042] 种子节点「默认集团」已插入';
END
ELSE
  PRINT N'[042] 跳过：「默认集团」已存在';
GO

IF NOT EXISTS (SELECT 1 FROM dbo.sys_dept WHERE tenant_id = 1 AND code = N'SYS-DEFAULT-COMPANY')
BEGIN
  INSERT INTO dbo.sys_dept (tenant_id, parent_id, code, name, sort, status, [level])
  SELECT 1, d.id, N'SYS-DEFAULT-COMPANY', N'默认公司', 9999, N'active', 2
  FROM dbo.sys_dept d WHERE d.tenant_id = 1 AND d.code = N'SYS-DEFAULT-GROUP';
  PRINT N'[042] 种子节点「默认公司」已插入';
END
ELSE
  PRINT N'[042] 跳过：「默认公司」已存在';
GO

-- 存量回填 B：存量根节点挂接锚点——有子树的根挂「默认集团」下作公司（level=2）；
-- 叶子根挂「默认公司」下作部门（level=3）。保证三级结构完整且不产生 level>3。
UPDATE d
SET d.parent_id = c.id, d.level = 2, d.updated_at = SYSUTCDATETIME()
FROM dbo.sys_dept d
CROSS JOIN dbo.sys_dept c
WHERE d.tenant_id = 1
  AND d.parent_id IS NULL
  AND d.code NOT IN (N'SYS-DEFAULT-GROUP')
  AND EXISTS (SELECT 1 FROM dbo.sys_dept k WHERE k.tenant_id = 1 AND k.parent_id = d.id)
  AND c.tenant_id = 1 AND c.code = N'SYS-DEFAULT-GROUP';
PRINT N'[042] 存量根节点（有子树）已挂接默认集团作公司';

UPDATE d
SET d.parent_id = c.id, d.level = 3, d.updated_at = SYSUTCDATETIME()
FROM dbo.sys_dept d
CROSS JOIN dbo.sys_dept c
WHERE d.tenant_id = 1
  AND d.parent_id IS NULL
  AND d.code NOT IN (N'SYS-DEFAULT-GROUP')
  AND NOT EXISTS (SELECT 1 FROM dbo.sys_dept k WHERE k.tenant_id = 1 AND k.parent_id = d.id)
  AND c.tenant_id = 1 AND c.code = N'SYS-DEFAULT-COMPANY';
PRINT N'[042] 存量根节点（叶子）已挂接默认公司作部门（0 行=此前已回填，幂等）';
GO

-- 存量回填 C：递归 CTE 重算全部节点 level（根=1，逐层 +1），并封顶 min(depth,3)
-- （真实存量树可能深于三级——共享库「演示公司→采购部」实测 4 深；超出部分钳在
-- 3，保持「集团→公司→部门」语义可读，深层遗留节点由管理员后续整理）
;WITH anc AS (
  SELECT id, CAST(1 AS INT) AS depth
  FROM dbo.sys_dept WHERE tenant_id = 1 AND parent_id IS NULL
  UNION ALL
  SELECT d.id, a.depth + 1
  FROM dbo.sys_dept d JOIN anc a ON d.parent_id = a.id
)
UPDATE d
SET d.[level] = CASE WHEN a.depth > 3 THEN 3 ELSE a.depth END
FROM dbo.sys_dept d JOIN anc a ON d.id = a.id;
PRINT N'[042] sys_dept.level 已按深度重算（封顶 3）';
GO

-- ==================== ② sys_user 组织冗余列 ====================

IF COL_LENGTH(N'dbo.sys_user', N'group_id') IS NULL
BEGIN
  ALTER TABLE dbo.sys_user ADD group_id INT NULL;
  PRINT N'[042] sys_user.group_id 已添加（INT NULL）';
END
ELSE
  PRINT N'[042] 跳过：sys_user.group_id 已存在';
GO

IF COL_LENGTH(N'dbo.sys_user', N'company_id') IS NULL
BEGIN
  ALTER TABLE dbo.sys_user ADD company_id INT NULL;
  PRINT N'[042] sys_user.company_id 已添加（INT NULL）';
END
ELSE
  PRINT N'[042] 跳过：sys_user.company_id 已存在';
GO

-- 存量用户回填：group=祖先-or-自身 level1；company=祖先-or-自身 level2
;WITH anc AS (
  SELECT id, id AS lvl1, CAST(NULL AS INT) AS lvl2, CAST(1 AS INT) AS depth
  FROM dbo.sys_dept WHERE tenant_id = 1 AND parent_id IS NULL
  UNION ALL
  SELECT d.id, a.lvl1,
         CASE WHEN a.depth = 1 THEN d.id ELSE a.lvl2 END,
         a.depth + 1
  FROM dbo.sys_dept d JOIN anc a ON d.parent_id = a.id
)
UPDATE u
SET u.group_id = a.lvl1,
    u.company_id = COALESCE(a.lvl2, CASE WHEN a.depth = 2 THEN a.id END)
FROM dbo.sys_user u JOIN anc a ON u.dept_id = a.id
WHERE u.tenant_id = 1 AND u.dept_id IS NOT NULL;
PRINT N'[042] sys_user 组织冗余列已回填';
GO

-- ==================== ③ sys_role 组织限定列 ====================

IF COL_LENGTH(N'dbo.sys_role', N'group_id') IS NULL
BEGIN
  ALTER TABLE dbo.sys_role ADD group_id INT NULL;
  PRINT N'[042] sys_role.group_id 已添加（INT NULL=不限定）';
END
ELSE
  PRINT N'[042] 跳过：sys_role.group_id 已存在';
GO

IF COL_LENGTH(N'dbo.sys_role', N'company_id') IS NULL
BEGIN
  ALTER TABLE dbo.sys_role ADD company_id INT NULL;
  PRINT N'[042] sys_role.company_id 已添加（INT NULL=不限定）';
END
ELSE
  PRINT N'[042] 跳过：sys_role.company_id 已存在';
GO

-- ==================== ④ app_category 组织限定列 ====================

IF COL_LENGTH(N'dbo.app_category', N'group_id') IS NULL
BEGIN
  ALTER TABLE dbo.app_category ADD group_id INT NULL;
  PRINT N'[042] app_category.group_id 已添加（INT NULL=全集团）';
END
ELSE
  PRINT N'[042] 跳过：app_category.group_id 已存在';
GO

IF COL_LENGTH(N'dbo.app_category', N'company_id') IS NULL
BEGIN
  ALTER TABLE dbo.app_category ADD company_id INT NULL;
  PRINT N'[042] app_category.company_id 已添加（INT NULL=全集团）';
END
ELSE
  PRINT N'[042] 跳过：app_category.company_id 已存在';
GO

-- ==================== ⑤ sys_i18n：多语言数据库表 ====================

IF OBJECT_ID(N'dbo.sys_i18n', N'U') IS NULL
BEGIN
  CREATE TABLE dbo.sys_i18n (
    id         INT IDENTITY(1,1) NOT NULL
               CONSTRAINT PK_sys_i18n PRIMARY KEY,
    tenant_id  INT               NOT NULL CONSTRAINT DF_i18n_tenant DEFAULT (1),
    ns         NVARCHAR(50)      NOT NULL,
    i18n_key   NVARCHAR(200)     NOT NULL,
    locale     NVARCHAR(10)      NOT NULL,
    [text]     NVARCHAR(500)     NOT NULL,
    source     NVARCHAR(20)      NOT NULL CONSTRAINT DF_i18n_source DEFAULT (N'manual'),
    updated_at DATETIME2(3)      NOT NULL CONSTRAINT DF_i18n_updated DEFAULT (SYSUTCDATETIME())
  );
  PRINT N'[042] sys_i18n 已创建';
END
ELSE
  PRINT N'[042] 跳过：sys_i18n 已存在';
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'UQ_i18n_key' AND object_id = OBJECT_ID(N'dbo.sys_i18n'))
CREATE UNIQUE INDEX UQ_i18n_key ON dbo.sys_i18n (tenant_id, ns, i18n_key, locale);
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_i18n_ns' AND object_id = OBJECT_ID(N'dbo.sys_i18n'))
CREATE INDEX IX_i18n_ns ON dbo.sys_i18n (tenant_id, ns, locale);
GO

PRINT N'[042] 多组织 + 多语言 DDL 执行完毕（幂等，可重复执行）';
GO
