-- ============================================================================
-- M10 Agent 知识库权限增强 DDL（052，设计稿-企业知识库权限增强-20261023 §三）
-- 内容：
--   ① kb_base 扩列：visibility_json（库级默认可见性，NULL=all 存量零漂移）/
--      owner_user_id（拥有者，回填 created_by）/ is_active + deleted_at（软删墓碑，
--      替代物理删，对齐"仅下线不删除"红线）
--   ② kb_doc  扩列：visibility_json（文档级收紧，NULL=继承库级）/ owner_user_id
--      （回填 uploaded_by）/ is_active + deleted_at
--   ③ 新表 kb_grant：点状授权（scope base|doc × 主体 user|role|org × 权限
--      read|write|manage），范式对齐 021 datasource_grant / 039 category_grant；
--      并集生效、只放不收（收紧走 visibility_json）
-- 口径：幂等（列/表已存在则跳过）；本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[052-DDL] 知识库权限增强开始执行（kb_base/kb_doc 扩列 + kb_grant 表）…';
GO

-- ==================== ① kb_base 扩列 ====================

IF COL_LENGTH(N'dbo.kb_base', N'visibility_json') IS NULL
BEGIN
  ALTER TABLE dbo.kb_base
    ADD visibility_json NVARCHAR(400) NULL;
  PRINT N'[052-DDL] kb_base.visibility_json 已添加（NULL=all，存量零漂移）';
END
ELSE
BEGIN
  PRINT N'[052-DDL] kb_base.visibility_json 已存在，跳过（幂等）';
END
GO

IF COL_LENGTH(N'dbo.kb_base', N'owner_user_id') IS NULL
BEGIN
  ALTER TABLE dbo.kb_base
    ADD owner_user_id INT NOT NULL CONSTRAINT DF_kb_base_owner DEFAULT (1);
  PRINT N'[052-DDL] kb_base.owner_user_id 已添加（INT NOT NULL DEFAULT 1）';
END
ELSE
BEGIN
  PRINT N'[052-DDL] kb_base.owner_user_id 已存在，跳过（幂等）';
END
GO

-- 回填须独立批次（同批 ALTER 后 UPDATE 会因列编译期不存在而 207）
IF COL_LENGTH(N'dbo.kb_base', N'owner_user_id') IS NOT NULL
  AND EXISTS (SELECT 1 FROM dbo.kb_base WHERE owner_user_id = 1 AND ISNULL(created_by, 1) <> 1)
BEGIN
  UPDATE dbo.kb_base SET owner_user_id = ISNULL(created_by, 1);
  PRINT N'[052-DDL] kb_base.owner_user_id 已回填 created_by（NULL→1）';
END
ELSE
BEGIN
  PRINT N'[052-DDL] kb_base.owner_user_id 回填跳过（已回填或无差异）';
END
GO

IF COL_LENGTH(N'dbo.kb_base', N'is_active') IS NULL
BEGIN
  ALTER TABLE dbo.kb_base
    ADD is_active BIT NOT NULL CONSTRAINT DF_kb_base_isactive DEFAULT (1);
  PRINT N'[052-DDL] kb_base.is_active 已添加（软删墓碑，DEFAULT 1）';
END
ELSE
BEGIN
  PRINT N'[052-DDL] kb_base.is_active 已存在，跳过（幂等）';
END
GO

IF COL_LENGTH(N'dbo.kb_base', N'deleted_at') IS NULL
BEGIN
  ALTER TABLE dbo.kb_base
    ADD deleted_at DATETIME2(3) NULL;
  PRINT N'[052-DDL] kb_base.deleted_at 已添加（软删时间墓碑）';
END
ELSE
BEGIN
  PRINT N'[052-DDL] kb_base.deleted_at 已存在，跳过（幂等）';
END
GO

-- ==================== ② kb_doc 扩列 ====================

IF COL_LENGTH(N'dbo.kb_doc', N'visibility_json') IS NULL
BEGIN
  ALTER TABLE dbo.kb_doc
    ADD visibility_json NVARCHAR(400) NULL;
  PRINT N'[052-DDL] kb_doc.visibility_json 已添加（NULL=继承库级）';
END
ELSE
BEGIN
  PRINT N'[052-DDL] kb_doc.visibility_json 已存在，跳过（幂等）';
END
GO

IF COL_LENGTH(N'dbo.kb_doc', N'owner_user_id') IS NULL
BEGIN
  ALTER TABLE dbo.kb_doc
    ADD owner_user_id INT NOT NULL CONSTRAINT DF_kb_doc_owner DEFAULT (1);
  PRINT N'[052-DDL] kb_doc.owner_user_id 已添加（INT NOT NULL DEFAULT 1）';
END
ELSE
BEGIN
  PRINT N'[052-DDL] kb_doc.owner_user_id 已存在，跳过（幂等）';
END
GO

-- 回填须独立批次（同批 ALTER 后 UPDATE 会因列编译期不存在而 207）
IF COL_LENGTH(N'dbo.kb_doc', N'owner_user_id') IS NOT NULL
  AND EXISTS (SELECT 1 FROM dbo.kb_doc WHERE owner_user_id = 1 AND ISNULL(uploaded_by, 1) <> 1)
BEGIN
  UPDATE dbo.kb_doc SET owner_user_id = ISNULL(uploaded_by, 1);
  PRINT N'[052-DDL] kb_doc.owner_user_id 已回填 uploaded_by（NULL→1）';
END
ELSE
BEGIN
  PRINT N'[052-DDL] kb_doc.owner_user_id 回填跳过（已回填或无差异）';
END
GO

IF COL_LENGTH(N'dbo.kb_doc', N'is_active') IS NULL
BEGIN
  ALTER TABLE dbo.kb_doc
    ADD is_active BIT NOT NULL CONSTRAINT DF_kb_doc_isactive DEFAULT (1);
  PRINT N'[052-DDL] kb_doc.is_active 已添加（软删墓碑，DEFAULT 1）';
END
ELSE
BEGIN
  PRINT N'[052-DDL] kb_doc.is_active 已存在，跳过（幂等）';
END
GO

IF COL_LENGTH(N'dbo.kb_doc', N'deleted_at') IS NULL
BEGIN
  ALTER TABLE dbo.kb_doc
    ADD deleted_at DATETIME2(3) NULL;
  PRINT N'[052-DDL] kb_doc.deleted_at 已添加（软删时间墓碑）';
END
ELSE
BEGIN
  PRINT N'[052-DDL] kb_doc.deleted_at 已存在，跳过（幂等）';
END
GO

-- ==================== ③ kb_grant 点状授权表 ====================

IF OBJECT_ID(N'dbo.kb_grant', N'U') IS NULL
BEGIN
  CREATE TABLE dbo.kb_grant (
    id            INT IDENTITY PRIMARY KEY,
    tenant_id     INT NOT NULL DEFAULT 1,
    scope_type    NVARCHAR(10) NOT NULL,  -- 'base' | 'doc'
    scope_id      INT NOT NULL,           -- kb_base.id / kb_doc.id
    subject_type  NVARCHAR(10) NOT NULL,  -- 'user' | 'role' | 'org'（org 主体 P3 启用）
    subject_id    INT NOT NULL,           -- sys_user / sys_role / sys_dept 主键
    perm          NVARCHAR(10) NOT NULL,  -- 'read' | 'write' | 'manage'（梯度：read<write<manage）
    granted_by    INT NOT NULL,
    granted_at    DATETIME2(3) NOT NULL DEFAULT SYSDATETIME(),
    expire_at     DATETIME2(3) NULL,      -- 预留：临时授权到期自动失效（P3 消费）
    CONSTRAINT UQ_kb_grant UNIQUE (tenant_id, scope_type, scope_id, subject_type, subject_id, perm),
    CONSTRAINT CK_kb_grant_perm CHECK (perm IN (N'read', N'write', N'manage')),
    CONSTRAINT CK_kb_grant_scope CHECK (scope_type IN (N'base', N'doc')),
    CONSTRAINT CK_kb_grant_subject CHECK (subject_type IN (N'user', N'role', N'org'))
  );
  PRINT N'[052-DDL] kb_grant 表已创建（点状授权，并集生效只放不收）';
END
ELSE
BEGIN
  PRINT N'[052-DDL] kb_grant 已存在，跳过（幂等）';
END
GO

IF NOT EXISTS (
  SELECT 1 FROM sys.indexes
  WHERE name = N'IX_kb_grant_subject' AND object_id = OBJECT_ID(N'dbo.kb_grant')
)
BEGIN
  CREATE INDEX IX_kb_grant_subject ON dbo.kb_grant (subject_type, subject_id, scope_type, perm);
  PRINT N'[052-DDL] IX_kb_grant_subject 已创建（检索期按主体取可见集）';
END
GO

IF NOT EXISTS (
  SELECT 1 FROM sys.indexes
  WHERE name = N'IX_kb_grant_scope' AND object_id = OBJECT_ID(N'dbo.kb_grant')
)
BEGIN
  CREATE INDEX IX_kb_grant_scope ON dbo.kb_grant (scope_type, scope_id);
  PRINT N'[052-DDL] IX_kb_grant_scope 已创建（配置页按对象取授权清单）';
END
GO

PRINT N'[052-DDL] 完成。库级+文档级权限载体就绪（visibility_json/kb_grant/软删墓碑）。';
GO

-- ==================== ④ 唯一名约束改过滤唯一索引（软删墓碑不占名，设计稿 §八） ====================
-- UQ_kb_base_tenant_name 全行唯一会挡住"软删后同名重建"；改为 WHERE is_active=1
-- 的过滤唯一索引（存活行同名仍 40901，墓碑行让位）。

IF EXISTS (
  SELECT 1 FROM sys.key_constraints
  WHERE name = N'UQ_kb_base_tenant_name' AND type = N'UQ'
    AND parent_object_id = OBJECT_ID(N'dbo.kb_base')
)
BEGIN
  ALTER TABLE dbo.kb_base DROP CONSTRAINT UQ_kb_base_tenant_name;
  PRINT N'[052-DDL] UQ_kb_base_tenant_name 约束已移除（改过滤唯一索引）';
END
GO

IF NOT EXISTS (
  SELECT 1 FROM sys.indexes
  WHERE name = N'UQ_kb_base_tenant_name_active' AND object_id = OBJECT_ID(N'dbo.kb_base')
)
BEGIN
  CREATE UNIQUE INDEX UQ_kb_base_tenant_name_active
    ON dbo.kb_base (tenant_id, name) WHERE is_active = 1;
  PRINT N'[052-DDL] UQ_kb_base_tenant_name_active 过滤唯一索引已创建（存活行同名 40901，墓碑让位）';
END
GO
