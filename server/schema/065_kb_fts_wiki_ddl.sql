-- ============================================================================
-- M10 Agent DDL（065 · SQLite 镜像）：kb_folder_fts 加 Wiki 编译列（0.1.52，
-- 语义检索设计说明 v2 20261227：索引时 LLM Wiki 编译）
-- 内容：重建 kb_folder_fts——
--   wiki        LLM 编译元数据文本（title/aliases/summary/topics 拼接，bigram 预切分）
--   wiki_status UNINDEXED  none（裸文本已入，待编译）| compiling | ok | failed
--   wiki_meta   UNINDEXED  编译产物原始 JSON（供 UI 摘要展示，不参与检索）
-- 口径：FTS5 不支持 ADD COLUMN，DROP+CREATE 重建；索引数据由 folderSyncIndex
--       首扫自动重建，Wiki 由编译器后台回填——裸正文检索全程不受影响。
-- 执行：由 applySchemaMigrations 增量应用
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
DROP TABLE IF EXISTS kb_folder_fts;
CREATE VIRTUAL TABLE kb_folder_fts USING fts5(
    path,
    wiki,
    body,
    file_rel UNINDEXED,
    folder_id UNINDEXED,
    mtime UNINDEXED,
    size UNINDEXED,
    wiki_status UNINDEXED,
    wiki_meta UNINDEXED
);
