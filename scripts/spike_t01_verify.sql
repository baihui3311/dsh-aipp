-- T01 spike 行数对账 + B9 子查询冒烟 + 状态机分布
SET NOCOUNT ON;

PRINT '===== 行数对账（对账口径以实测复核值为准）=====';
SELECT (SELECT COUNT(*) FROM dbo.v_agent_po_progress) AS v1_progress,
       (SELECT COUNT(*) FROM dbo.v_agent_po_receive)  AS v2_receive,
       (SELECT COUNT(*) FROM dbo.v_agent_po_instock)  AS v3_instock,
       (SELECT COUNT(*) FROM dbo.v_agent_po_payable)  AS v4_payable,
       (SELECT COUNT(*) FROM dbo.v_agent_po_paybill)  AS v5_paybill;

PRINT '===== V1 状态机分布（四态+逾期命中样本核查）=====';
SELECT [进度状态], COUNT(*) AS cnt, SUM([逾期标记]) AS overdue_cnt
FROM dbo.v_agent_po_progress GROUP BY [进度状态];

PRINT '===== V1 逾期样本 =====';
SELECT [采购订单号],[行号],[交货日期],[订购数量],[累计入库数量],[进度状态],[逾期标记]
FROM dbo.v_agent_po_progress WHERE [逾期标记]=1;

PRINT '===== B9 po-stage-receive 子查询写法冒烟（纯视图，单 SELECT）=====';
SELECT * FROM dbo.v_agent_po_receive
WHERE [订单分录内码] IN (
  SELECT [订单分录内码] FROM dbo.v_agent_po_progress
  WHERE [采购订单号] LIKE N'%CGDD000005%'
);

PRINT '===== B9b 模糊单号冒烟（CGDD00001）=====';
SELECT [收料单号],[收料日期],[物料名称],[实收数量],[订单分录内码]
FROM dbo.v_agent_po_receive
WHERE [订单分录内码] IN (
  SELECT [订单分录内码] FROM dbo.v_agent_po_progress
  WHERE [采购订单号] LIKE N'%'+N'CGDD00001'+N'%'
);

PRINT '===== V5 全量出数（4 行核查）=====';
SELECT * FROM dbo.v_agent_po_paybill;

PRINT '===== V3 批号解析核查（非空批号行）=====';
SELECT [入库单号],[采购订单号],[物料名称],[批号内码],[批号]
FROM dbo.v_agent_po_instock WHERE [批号] IS NOT NULL;
