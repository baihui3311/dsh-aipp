-- ============================================================================
-- M10 Agent DDL（076）：知识库文件夹链接（「发现/知识库」本地目录挂载面）
-- 内容：kb_folder 表（tenant,name 唯一约束）——修复干净机器 kb 页 500
--       （no such table: kb_folder，报告 §4 P0；ORM backend/app/models/kb.py KbFolder）
-- 口径：幂等可重复执行；与 scripts/ddl_sqlite/061 镜像同步；
--       (tenant_id,name) 唯一用表级约束（桥接层对 sys.indexes 守卫语句会整体丢弃）
-- 执行：scripts/init_db.py 自动执行（无需 sqlcmd）
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
IF NOT EXISTS (SELECT 1 FROM sysobjects WHERE name = 'kb_folder' AND xtype = 'U')
BEGIN
    CREATE TABLE kb_folder (
        id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        tenant_id BIGINT NOT NULL CONSTRAINT DF_kb_folder_tenant DEFAULT (1),
        name NVARCHAR(100) NOT NULL,
        path NVARCHAR(500) NOT NULL,
        enabled BIT NOT NULL CONSTRAINT DF_kb_folder_enabled DEFAULT (1),
        created_at DATETIME2(3) NOT NULL CONSTRAINT DF_kb_folder_created DEFAULT (GETDATE()),
        updated_at DATETIME2(3) NOT NULL CONSTRAINT DF_kb_folder_updated DEFAULT (GETDATE()),
        CONSTRAINT ux_kb_folder_tenant_name UNIQUE (tenant_id, name)
    );
END
GO

PRINT N'[076] kb_folder（知识库文件夹链接）就绪';
GO
