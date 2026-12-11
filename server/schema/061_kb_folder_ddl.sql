-- ============================================================================
-- M10 Agent DDL（061 · SQLite 镜像）：知识库文件夹链接
-- 内容：kb_folder 表（tenant,name 唯一约束）
-- 口径：镜像文件——发布台 init_db 实际执行 scripts/ddl/076_kb_folder_ddl.sql
--       （经 db_bridge2 翻译）；本文件为 SQLite 原生形态，供手工建库/核对用
-- 执行：sqlite3 data/m10agent.db < 本文件（幂等）
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
CREATE TABLE IF NOT EXISTS kb_folder (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    name TEXT NOT NULL,
    path TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT,
    updated_at TEXT,
    CONSTRAINT ux_kb_folder_tenant_name UNIQUE (tenant_id, name)
);
