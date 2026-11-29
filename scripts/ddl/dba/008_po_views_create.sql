USE [AIS20260424143620]; -- 【换库改此行】切换真实 K3 账套时仅改本行库名（D8-1 解耦口径）
-- ============================================================================
-- M10 Agent 迭代 8 【DBA 双轨】采购订单进度跟踪五视图建置脚本（008）
--
-- 用途：在 AIS（K3 Cloud 账套）库创建五张 v_agent_po_* 只读视图，供平台
--   erp-k3 数据源注册与 SQL 模板查询（D8-1/D8-14）。N1 铁律：本脚本仅创建
--   v_agent_* 前缀视图，不创建任何其他对象。
-- 执行方式：DBA 手执（sqlcmd -f 65001，文件须保存为无 BOM 的 UTF-8）；
--   不进 scripts/init_db.py 编排（双轨先例顺延）。幂等可重复执行：
--   SQL Server 2016 RTM 无 CREATE OR ALTER，采用
--   IF OBJECT_ID(...,'V') IS NOT NULL DROP VIEW + CREATE VIEW（§5.6 自查全过）。
-- 回滚：同目录 008_po_views_rollback.sql。
--
-- 实测回填（T01 spike 2026-09-01，证据 logs/spike_t01_recon*.log）：
--   B1 ENTRY_D=18 行与 ENTRY 1:1（无分批交期多行）→ 保留 LEFT JOIN 全行（D8-13①）
--   B2 收料 FBillTypeID 分布：标准收料单4单6分录/费用物料接收单2单2分录/委外收料单
--      1单1分录/资产接收单4单5分录，14 分录全部回指采购订单（FPOORDERENTRYID 非空）
--      → 不过滤（V2 行数=14，分录级口径；表头口径 11 已书面修订）
--   B3 入库 FBillTypeID 分布：标准采购入库9单14分录/VMI入库单1/委外入库单1/资产入库单1
--      → 不过滤（V3 行数=17，与基线一致；类型枚举留痕本注释）
--   B4 批号解析：T_BD_LOT 不存在；K3 Cloud 实际批号主数据=T_BD_LOTMASTER（FLOTID）
--      JOIN 冒烟出批号文本 → V3 补 [批号] 列；库位表 T_BD_STOCKLOCATION 不存在且
--      FSTOCKLOCID 全 0 → 保留 [库位内码]，无文本列
--   B5 付款 FCONTACTUNITTYPE 字符串枚举实测：BD_Supplier 4 行/BD_Empinfo 2 行/
--      ORG_Organizations 1 行；非供应商行供应商名称解析全 NULL 且无订单关联
--      → V5 WHERE 过滤 BD_Supplier（V5 行数=4；表头全类型 7 已书面修订）
--   B6 币别解析：T_BD_CURRENCY_L 存在 → V5 补 [币别] 列（FLOCALEID=2052）
--   B7 核销回链：T_AP_MATCHBILL(27)/T_AP_MATCHBILLENTRY(110) 存在，但 ENTRY 的
--      FDEBITMATCHBILLID/FCREDITMATCHBILLID 与 T_AP_PAYABLE.FID/T_AP_PAYBILL.FID
--      JOIN 命中率 0/110；T_AP_PAYBILLENTRY.FPURCHASEORDERNO 全空 → 行级回链实测
--      不通，降级口径生效：付款环节按供应商+日期聚合呈现，行级回链以 V4 核销状态代理
--   B9 po-stage-receive 回指：V1 补 [订单分录内码]（e.FENTRYID）列，使
--      「V2.[订单分录内码] IN (SELECT [订单分录内码] FROM V1 WHERE [采购订单号] LIKE …)」
--      子查询纯视图化（V1 行数不变=18；列数 22+2 → 23+2，书面记录）
-- ============================================================================
SET XACT_ABORT ON;
SET NOCOUNT ON;
PRINT N'[008_po_views_create] 五视图建置开始（AIS 库，仅 v_agent_* 前缀）';
GO

BEGIN TRAN;
GO

-- ---------- V1 采购订单全链路进度总览（23 列+2 计算列；PRD §4 V1 全量+D8-13 终审+B9 补列） ----------
IF OBJECT_ID(N'dbo.v_agent_po_progress', N'V') IS NOT NULL DROP VIEW dbo.v_agent_po_progress;
GO
CREATE VIEW dbo.v_agent_po_progress AS
SELECT
  h.FBILLNO            AS [采购订单号],
  e.FSEQ               AS [行号],
  e.FENTRYID           AS [订单分录内码],   -- B9 补列：V2 收料明细回指订单号的子查询锚点
  sup.FNUMBER          AS [供应商编码],
  sl.FNAME             AS [供应商名称],
  mat.FNUMBER          AS [物料编码],
  ml.FNAME             AS [物料名称],
  ml.FSPECIFICATION    AS [规格型号],
  h.FDATE              AS [订单日期],
  d.FDELIVERYDATE      AS [交货日期],
  e.FQTY               AS [订购数量],
  f.FTAXPRICE          AS [含税单价],
  f.FALLAMOUNT         AS [价税合计],
  r.FRECEIVEQTY        AS [累计收料数量],
  r.FSTOCKINQTY        AS [累计入库数量],
  r.FINVOICEQTY        AS [累计开票数量],
  r.FREMAINRECEIVEQTY  AS [剩余收料数量],
  r.FREMAINSTOCKINQTY  AS [剩余入库数量],
  h.FDOCUMENTSTATUS    AS [单据状态],      -- 实测值 'C'=已审核（枚举全集映射交付 DBA 文档）
  h.FCLOSESTATUS       AS [关闭状态],      -- 实测 A=6/B=8（A 未关闭/B 已关闭）
  h.FAPPROVEDATE       AS [审核日期],
  -- 进度状态机计算列（D8-4/D8-13：已完成=入库足额+开票足额，不含付款核销）
  CASE WHEN h.FCLOSESTATUS='B' AND r.FSTOCKINQTY < e.FQTY THEN '异常'
       WHEN r.FSTOCKINQTY >= e.FQTY AND r.FINVOICEQTY >= e.FQTY THEN '已完成'
       WHEN r.FRECEIVEQTY > 0 OR r.FSTOCKINQTY > 0 OR r.FINVOICEQTY > 0 THEN '进行中'
       ELSE '未开始' END AS [进度状态],
  CASE WHEN d.FDELIVERYDATE < CAST(GETDATE() AS date) AND r.FSTOCKINQTY < e.FQTY
       THEN 1 ELSE 0 END AS [逾期标记]
FROM dbo.T_PUR_POORDER h
JOIN dbo.T_PUR_POORDERENTRY e   ON e.FID = h.FID
JOIN dbo.T_PUR_POORDERENTRY_R r ON r.FENTRYID = e.FENTRYID
LEFT JOIN dbo.T_PUR_POORDERENTRY_D d ON d.FENTRYID = e.FENTRYID
LEFT JOIN dbo.T_PUR_POORDERENTRY_F f ON f.FENTRYID = e.FENTRYID
LEFT JOIN dbo.T_BD_SUPPLIER sup ON sup.FSUPPLIERID = h.FSUPPLIERID
LEFT JOIN dbo.T_BD_SUPPLIER_L sl ON sl.FSUPPLIERID = h.FSUPPLIERID AND sl.FLOCALEID = 2052
LEFT JOIN dbo.T_BD_MATERIAL mat ON mat.FMATERIALID = e.FMATERIALID
LEFT JOIN dbo.T_BD_MATERIAL_L ml ON ml.FMATERIALID = e.FMATERIALID AND ml.FLOCALEID = 2052;
GO

-- ---------- V2 收料环节明细（12 列；PRD §4 V2 全量；B2 实测不过滤） ----------
IF OBJECT_ID(N'dbo.v_agent_po_receive', N'V') IS NOT NULL DROP VIEW dbo.v_agent_po_receive;
GO
CREATE VIEW dbo.v_agent_po_receive AS
SELECT
  h.FBILLNO         AS [收料单号],
  h.FDATE           AS [收料日期],
  sup.FNUMBER       AS [供应商编码],
  sl.FNAME          AS [供应商名称],
  mat.FNUMBER       AS [物料编码],
  ml.FNAME          AS [物料名称],
  e.FMUSTQTY        AS [应收数量],
  e.FACTRECEIVEQTY  AS [实收数量],
  stk.FNAME         AS [仓库],
  h.FDOCUMENTSTATUS AS [单据状态],
  h.FAPPROVEDATE    AS [审核日期],
  e.FPOORDERENTRYID AS [订单分录内码]   -- 关联 V1 的订单分录（回查订单号用）
FROM dbo.T_PUR_RECEIVE h
JOIN dbo.T_PUR_RECEIVEENTRY e ON e.FID = h.FID
LEFT JOIN dbo.T_BD_SUPPLIER sup ON sup.FSUPPLIERID = h.FSUPPLIERID
LEFT JOIN dbo.T_BD_SUPPLIER_L sl ON sl.FSUPPLIERID = h.FSUPPLIERID AND sl.FLOCALEID = 2052
LEFT JOIN dbo.T_BD_MATERIAL mat ON mat.FMATERIALID = e.FMATERIALID
LEFT JOIN dbo.T_BD_MATERIAL_L ml ON ml.FMATERIALID = e.FMATERIALID AND ml.FLOCALEID = 2052
LEFT JOIN dbo.T_BD_STOCK_L stk ON stk.FSTOCKID = e.FSTOCKID AND stk.FLOCALEID = 2052;
GO

-- ---------- V3 入库环节明细（15 列；PRD §4 V3 全量+B4 补 [批号] 文本列；B3 实测不过滤） ----------
IF OBJECT_ID(N'dbo.v_agent_po_instock', N'V') IS NOT NULL DROP VIEW dbo.v_agent_po_instock;
GO
CREATE VIEW dbo.v_agent_po_instock AS
SELECT
  h.FBILLNO         AS [入库单号],
  h.FDATE           AS [入库日期],
  e.FPOORDERNO      AS [采购订单号],     -- 实测列存在（17 分录中 8 行有值）
  sl.FNAME          AS [供应商名称],
  mat.FNUMBER       AS [物料编码],
  ml.FNAME          AS [物料名称],
  e.FREALQTY        AS [实收数量],
  stk.FNAME         AS [仓库],
  e.FSTOCKLOCID     AS [库位内码],       -- B4：库位表 AIS 侧不存在，保留内码
  e.FLOT            AS [批号内码],
  lot.FNUMBER       AS [批号],           -- B4：T_BD_LOTMASTER 解析（JOIN 冒烟通过）
  e.FPRODUCEDATE    AS [生产日期],
  e.FEXPIRYDATE     AS [有效期至],
  h.FDOCUMENTSTATUS AS [单据状态],
  h.FAPPROVEDATE    AS [审核日期]
FROM dbo.T_STK_INSTOCK h
JOIN dbo.T_STK_INSTOCKENTRY e ON e.FID = h.FID
LEFT JOIN dbo.T_BD_SUPPLIER_L sl ON sl.FSUPPLIERID = h.FSUPPLIERID AND sl.FLOCALEID = 2052
LEFT JOIN dbo.T_BD_MATERIAL mat ON mat.FMATERIALID = e.FMATERIALID
LEFT JOIN dbo.T_BD_MATERIAL_L ml ON ml.FMATERIALID = e.FMATERIALID AND ml.FLOCALEID = 2052
LEFT JOIN dbo.T_BD_STOCK_L stk ON stk.FSTOCKID = e.FSTOCKID AND stk.FLOCALEID = 2052
LEFT JOIN dbo.T_BD_LOTMASTER lot ON lot.FLOTID = e.FLOT;
GO

-- ---------- V4 开票/应付环节明细（13 列；PRD §4 V4 全量，无待确认项） ----------
IF OBJECT_ID(N'dbo.v_agent_po_payable', N'V') IS NOT NULL DROP VIEW dbo.v_agent_po_payable;
GO
CREATE VIEW dbo.v_agent_po_payable AS
SELECT
  h.FBILLNO           AS [应付单号],
  e.FORDERNUMBER      AS [来源订单号],   -- 实测：55 分录中 15 行回指 CGDD 采购订单
  h.FDATE             AS [业务日期],
  sl.FNAME            AS [供应商名称],
  mat.FNUMBER         AS [物料编码],
  ml.FNAME            AS [物料名称],
  e.FPRICEQTY         AS [计价数量],
  e.FTAXPRICE         AS [含税单价],
  e.FALLAMOUNTFOR     AS [价税合计],
  e.FIVALLAMOUNTFOR   AS [开票金额],
  h.FENDDATE          AS [到期日],
  h.FWRITTENOFFSTATUS AS [核销状态],     -- 实测 A=未核销36/B=部分1/C=完全核销5
  h.FDOCUMENTSTATUS   AS [单据状态],
  h.FAPPROVEDATE      AS [审核日期]
FROM dbo.T_AP_PAYABLE h
JOIN dbo.T_AP_PAYABLEENTRY e ON e.FID = h.FID
LEFT JOIN dbo.T_BD_SUPPLIER_L sl ON sl.FSUPPLIERID = h.FSUPPLIERID AND sl.FLOCALEID = 2052
LEFT JOIN dbo.T_BD_MATERIAL mat ON mat.FMATERIALID = e.FMATERIALID
LEFT JOIN dbo.T_BD_MATERIAL_L ml ON ml.FMATERIALID = e.FMATERIALID AND ml.FLOCALEID = 2052;
GO

-- ---------- V5 付款环节明细（8 列；PRD §4 V5+B5 供应商类型过滤+B6 补 [币别]；B7 降级口径） ----------
IF OBJECT_ID(N'dbo.v_agent_po_paybill', N'V') IS NOT NULL DROP VIEW dbo.v_agent_po_paybill;
GO
CREATE VIEW dbo.v_agent_po_paybill AS
SELECT
  h.FBILLNO            AS [付款单号],
  h.FDATE              AS [付款日期],
  sl.FNAME             AS [供应商名称],   -- FCONTACTUNIT=往来单位内码，按供应商解析
  h.FREALPAYAMOUNTFOR  AS [实付金额],
  h.FCURRENCYID        AS [币别内码],
  cur.FNAME            AS [币别],         -- B6：T_BD_CURRENCY_L 解析（FLOCALEID=2052）
  h.FDOCUMENTSTATUS    AS [单据状态],
  h.FAPPROVEDATE       AS [审核日期]
FROM dbo.T_AP_PAYBILL h
LEFT JOIN dbo.T_BD_SUPPLIER_L sl
  ON sl.FSUPPLIERID = h.FCONTACTUNIT AND sl.FLOCALEID = 2052
LEFT JOIN dbo.T_BD_CURRENCY_L cur
  ON cur.FCURRENCYID = h.FCURRENCYID AND cur.FLOCALEID = 2052
WHERE h.FCONTACTUNITTYPE = 'BD_Supplier';  -- B5：仅供应商付款（员工/组织付款非采购链路）
GO

COMMIT;
GO
PRINT N'[008_po_views_create] 五视图建置完成：v_agent_po_progress/receive/instock/payable/paybill';
GO
