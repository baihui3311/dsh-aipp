-- ============================================================================
-- M10 Agent DDL（064 · SQLite 镜像）：知识库列对齐（0.1.49，发布评审 20261227 P2）
-- 内容：007 建表与 Node 代码引用的列差补齐——
--   kb_doc  补 is_active（kbIngest/kbSearch/store_kbw 均引用；全新库缺此列 →
--           MCP kb_ingest 报 no such column / kb_search 静默空结果）+ deleted_at
--           （store_kbw deleteDoc 软删时间戳）
--   kb_base 补 is_active / deleted_at（createBase/restoreBase/deleteBase）+
--           owner_user_id / visibility_json（setBaseAccess）
--   ext CHECK 放宽（md/txt 入集）由 bootstrap 的 kb_doc 程序化重建承担
--   （SQLite 无法 ALTER CHECK，纯 SQL 无法条件重建，见 index.js bootstrapDb）
-- 执行：由 applySchemaMigrations 增量应用；重复列错误按幂等成功登记
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
ALTER TABLE kb_doc ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1;
ALTER TABLE kb_doc ADD COLUMN deleted_at DATETIME2(3) NULL;
ALTER TABLE kb_base ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1;
ALTER TABLE kb_base ADD COLUMN deleted_at DATETIME2(3) NULL;
ALTER TABLE kb_base ADD COLUMN owner_user_id INT NULL;
ALTER TABLE kb_base ADD COLUMN visibility_json NVARCHAR(500) NULL;
