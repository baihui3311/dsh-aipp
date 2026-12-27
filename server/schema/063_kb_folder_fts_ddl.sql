-- ============================================================================
-- M10 Agent DDL（063 · SQLite 镜像）：知识库文件夹检索索引（0.1.48）
-- 内容：kb_folder_fts FTS5 虚拟表（文件级全文索引，应用层 bigram 预切分）+
--       kb_folder.exclude_json（文件夹级噪音过滤覆盖配置）
-- 口径：body 列存 bigram 切分后的文本（kb.js bigramText 同规则），查询侧
--       用同函数生成短语匹配——中文 2 字词稳定命中（优化报告 20261227 §2.2）
-- 执行：由 applySchemaMigrations 增量应用；重复列错误按幂等成功登记
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
CREATE VIRTUAL TABLE IF NOT EXISTS kb_folder_fts USING fts5(
    path,
    body,
    file_rel UNINDEXED,
    folder_id UNINDEXED,
    mtime UNINDEXED,
    size UNINDEXED
);
ALTER TABLE kb_folder ADD COLUMN exclude_json TEXT;
