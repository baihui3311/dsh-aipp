-- ============================================================================
-- M10 Agent 迭代 7 【DBA 可选】kb_chunk 全文索引建置脚本（D7-16，R7-11 P1）
--
-- 用途：为混合检索的 FtsKeywordEngine（CONTAINSTABLE 路径）提供前置组件。
--   未执行本脚本时应用以 kb_keyword_engine='app'（jieba 应用层打分）正常运行，
--   即使误配 'fts' 也会懒检测回落 app + WARN 日志，不影响业务（D7-16③）。
-- 执行前提：SQL Server 已安装全文检索组件（IsFullTextInstalled=1）。
--   开发机 2016 RTM 实测 =0（未装组件），本脚本属交付遗留项，真机切换窗口
--   由 DBA 维护窗口手执（《任务分解-迭代7》附录 D-7）。
-- 执行方式：DBA 在目标库（M10AIAgent）手执；不进 scripts/init_db.py 编排、
--   不进 007 自动迁移。守卫幂等可重复执行。
-- 注意：全文 DDL 不包显式事务（避免全文 DDL 事务限制版本差异），逐语句守卫
--   保证重复执行安全；本文件必须保存为「无 BOM 的 UTF-8」。
-- ============================================================================
SET NOCOUNT ON;
PRINT N'[kb_fts_optional] kb_chunk 全文索引建置开始…';
GO

-- ---------- 前置探测：全文组件未安装则明示并跳过 ----------
IF CAST(SERVERPROPERTY('IsFullTextInstalled') AS INT) = 0
BEGIN
  PRINT N'[kb_fts_optional] 警告：IsFullTextInstalled=0，全文检索组件未安装；'
    + N'请先经 SQL Server 安装程序添加「全文检索」功能后重跑本脚本。'
    + N'（应用侧不受影响：fts 未就绪自动回落 app 引擎）';
END
GO

-- ---------- 全文目录（幂等） ----------
IF CAST(SERVERPROPERTY('IsFullTextInstalled') AS INT) = 1
   AND NOT EXISTS (SELECT 1 FROM sys.fulltext_catalogs WHERE name = N'kb_fts_catalog')
BEGIN
  CREATE FULLTEXT CATALOG kb_fts_catalog AS DEFAULT;
  PRINT N'[kb_fts_optional] 全文目录 kb_fts_catalog 已创建（AS DEFAULT）。';
END
GO

-- ---------- kb_chunk(content) 全文索引（幂等） ----------
-- LANGUAGE 2052=简体中文断字符（中文 content 主场景）；KEY INDEX=主键 PK_kb_chunk
-- （唯一非空单列，满足全文键要求）；CHANGE_TRACKING AUTO=默认增量填充。
IF CAST(SERVERPROPERTY('IsFullTextInstalled') AS INT) = 1
   AND NOT EXISTS (
     SELECT 1 FROM sys.fulltext_indexes fi
     JOIN sys.tables t ON t.object_id = fi.object_id
     WHERE t.name = N'kb_chunk'
   )
BEGIN
  CREATE FULLTEXT INDEX ON dbo.kb_chunk (content LANGUAGE 2052)
    KEY INDEX PK_kb_chunk ON kb_fts_catalog
    WITH CHANGE_TRACKING AUTO;
  PRINT N'[kb_fts_optional] kb_chunk(content) 全文索引已创建（CHANGE_TRACKING AUTO）。';
END
GO

-- ---------- 复核输出 ----------
SELECT
  CAST(SERVERPROPERTY('IsFullTextInstalled') AS INT) AS is_fulltext_installed,
  (SELECT COUNT(*) FROM sys.fulltext_catalogs WHERE name = N'kb_fts_catalog') AS catalog_exists,
  (SELECT COUNT(*) FROM sys.fulltext_indexes fi
     JOIN sys.tables t ON t.object_id = fi.object_id WHERE t.name = N'kb_chunk') AS kb_chunk_ft_index;
PRINT N'[kb_fts_optional] 完成。应用侧切换：OS 环境变量 KB_KEYWORD_ENGINE=fts 后重启服务；'
  + N'应用每次检索重检组件与索引状态，无需其他改动（D7-16③）。';
GO
