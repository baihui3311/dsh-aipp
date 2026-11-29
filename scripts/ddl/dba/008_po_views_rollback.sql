USE [AIS20260424143620]; -- 【换库改此行】与 008_po_views_create.sql 同库
-- ============================================================================
-- M10 Agent 迭代 8 【DBA 双轨】采购订单进度跟踪五视图回滚脚本（008）
--
-- 用途：DROP 008_po_views_create.sql 创建的五张 v_agent_po_* 视图（回滚预案，
--   N8 运维交付）。幂等可重复执行；不触碰任何其他对象（N1）。
-- 执行方式：DBA 手执（sqlcmd -f 65001，文件须保存为无 BOM 的 UTF-8）。
-- ============================================================================
SET XACT_ABORT ON;
SET NOCOUNT ON;
PRINT N'[008_po_views_rollback] 五视图回滚开始';
GO

BEGIN TRAN;
GO

IF OBJECT_ID(N'dbo.v_agent_po_progress', N'V') IS NOT NULL DROP VIEW dbo.v_agent_po_progress;
GO
IF OBJECT_ID(N'dbo.v_agent_po_receive', N'V') IS NOT NULL DROP VIEW dbo.v_agent_po_receive;
GO
IF OBJECT_ID(N'dbo.v_agent_po_instock', N'V') IS NOT NULL DROP VIEW dbo.v_agent_po_instock;
GO
IF OBJECT_ID(N'dbo.v_agent_po_payable', N'V') IS NOT NULL DROP VIEW dbo.v_agent_po_payable;
GO
IF OBJECT_ID(N'dbo.v_agent_po_paybill', N'V') IS NOT NULL DROP VIEW dbo.v_agent_po_paybill;
GO

COMMIT;
GO
PRINT N'[008_po_views_rollback] 五视图已全部 DROP（不存在则跳过）';
GO
