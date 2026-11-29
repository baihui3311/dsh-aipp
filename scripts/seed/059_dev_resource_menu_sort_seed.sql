-- ============================================================================
-- M10 Agent 开发态资源组菜单排序种子（2.1.75 追加）
-- 背景：section 2（资源）此前 dev-mcpconn 与 dev-workitems 同为 sort=4（057 插入时
--       撞号），且用户拍板「工作项与准入放到任务运行记录下面」。
-- 内容：资源组按「历史对话 → 任务运行记录 → 工作项与准入 → 数据源 → MCP 连接 →
--       知识库 → 业务预警 → API数据记录 → API 密钥 → 数据 API」连续重排（sort 1..10）。
-- 口径：幂等（值已为目标则跳过）；本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
PRINT N'[059-SEED] 资源组菜单排序重排开始执行…';
GO

-- (code, 目标 sort) 顺序即最终展示顺序
DECLARE @order TABLE (code NVARCHAR(64) NOT NULL, sort INT NOT NULL);
INSERT INTO @order (code, sort) VALUES
  (N'dev-history', 1),
  (N'dev-tasks', 2),
  (N'dev-workitems', 3),
  (N'dev-datasource', 4),
  (N'dev-mcpconn', 5),
  (N'dev-kb', 6),
  (N'dev-bizalerts', 7),
  (N'dev-api-records', 8),
  (N'dev-apikeys', 9),
  (N'dev-dataapi', 10);

UPDATE m
SET m.sort = o.sort, m.updated_at = SYSUTCDATETIME()
FROM dbo.app_menu AS m
INNER JOIN @order AS o ON o.code = m.code
WHERE m.tenant_id = 1 AND m.panel = N'dev' AND m.section = 2 AND m.sort <> o.sort;

PRINT N'[059-SEED] 资源组 sort 重排行数：' + CAST(@@ROWCOUNT AS NVARCHAR(10));
GO

PRINT N'[059-SEED] 完成。';
GO
