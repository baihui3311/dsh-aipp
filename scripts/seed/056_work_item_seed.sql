-- ============================================================================
-- M10 Agent 工作项与准入种子（2.1.74 批次，dsh 对照 P1）
-- 内容：biz_alert 默认 observe 规则一条（影子决策：只记「本来会接」不执行）。
--       开 auto 须管理面 PUT /admission/rules/{id} 显式切换（责任边界拍板口径）。
-- 口径：幂等（已存在跳过）；无新权限点（管理 API 挂 task:manage）。
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
PRINT N'[056-SEED] 工作项准入种子开始执行…';
GO

IF NOT EXISTS (
  SELECT 1 FROM dbo.admission_rule
  WHERE tenant_id = 1 AND kind = N'biz_alert' AND name = N'预警默认观察'
)
BEGIN
  INSERT INTO dbo.admission_rule (tenant_id, kind, name, match_json, mode, priority, enabled)
  VALUES (1, N'biz_alert', N'预警默认观察', NULL, N'observe', 100, 1);
  PRINT N'[056-SEED] biz_alert observe 规则已插入（影子决策，不自动执行）';
END
ELSE
BEGIN
  PRINT N'[056-SEED] biz_alert observe 规则已存在，跳过（幂等）';
END
GO

PRINT N'[056-SEED] 完成。';
GO
