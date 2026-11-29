-- T01 spike 探查实测 第三批（裁定关键项）
SET NOCOUNT ON;

PRINT '===== C1 V2 分录 FPOORDERENTRYID 按单据类型分布（收料回链采购订单可行性）=====';
SELECT bt.FNAME AS billtype_name,
       COUNT(*) AS entry_rows,
       SUM(CASE WHEN e.FPOORDERENTRYID IS NOT NULL AND e.FPOORDERENTRYID <> 0 THEN 1 ELSE 0 END) AS po_linked
FROM dbo.T_PUR_RECEIVEENTRY e
JOIN dbo.T_PUR_RECEIVE h ON h.FID = e.FID
LEFT JOIN dbo.T_BAS_BILLTYPE_L bt ON bt.FBILLTYPEID = h.FBillTypeID AND bt.FLOCALEID = 2052
GROUP BY bt.FNAME;

PRINT '===== C2 批号主数据 T_BD_LOTMASTER 结构与 JOIN 冒烟 =====';
SELECT c.name FROM sys.columns c WHERE c.object_id = OBJECT_ID('dbo.T_BD_LOTMASTER') AND c.name IN ('FLOTID','FMASTERID','FNUMBER','FID','FMATERIALID');
SELECT c.name FROM sys.columns c WHERE c.object_id = OBJECT_ID('dbo.T_BD_LOTMASTER_L');
SELECT TOP 6 e.FLOT, lm.FNUMBER AS lot_number
FROM dbo.T_STK_INSTOCKENTRY e
LEFT JOIN dbo.T_BD_LOTMASTER lm ON lm.FLOTID = e.FLOT
WHERE e.FLOT IS NOT NULL AND e.FLOT <> 0;
-- 若 FLOTID 不存在则用 FMASTERID 再试（本查询独立可空）
SELECT TOP 6 e.FLOT, lm2.FNUMBER AS lot_number_via_masterid
FROM dbo.T_STK_INSTOCKENTRY e
LEFT JOIN dbo.T_BD_LOTMASTER lm2 ON lm2.FMASTERID = e.FLOT
WHERE e.FLOT IS NOT NULL AND e.FLOT <> 0;

PRINT '===== C3 库位表再确认（全库模糊）=====';
SELECT name FROM sys.tables WHERE name LIKE '%LOCATION%';

PRINT '===== C4 B7 核销回链表 T_AP_MATCHBILL 系实测 =====';
SELECT COUNT(*) AS matchbill_rows FROM dbo.T_AP_MATCHBILL;
SELECT COUNT(*) AS matchbillentry_rows FROM dbo.T_AP_MATCHBILLENTRY;
SELECT c.name, t.name AS col_type, c.max_length
FROM sys.columns c JOIN sys.types t ON t.user_type_id = c.user_type_id
WHERE c.object_id = OBJECT_ID('dbo.T_AP_MATCHBILLENTRY') ORDER BY c.column_id;

PRINT '===== C5 T_AP_PAYBILLENTRY 结构（付款单分录是否含应付回链）=====';
SELECT COUNT(*) AS paybillentry_rows FROM dbo.T_AP_PAYBILLENTRY;
SELECT c.name, t.name AS col_type
FROM sys.columns c JOIN sys.types t ON t.user_type_id = c.user_type_id
WHERE c.object_id = OBJECT_ID('dbo.T_AP_PAYBILLENTRY') AND c.name LIKE '%PAYABLE%' OR c.object_id = OBJECT_ID('dbo.T_AP_PAYBILLENTRY') AND c.name LIKE '%ORDER%' OR c.object_id = OBJECT_ID('dbo.T_AP_PAYBILLENTRY') AND c.name LIKE '%SRC%';

PRINT '===== C6 T_AP_PAYBILLPAYABLE 探查（付款-应付款关联表候选）=====';
SELECT COUNT(*) AS cnt FROM dbo.T_AP_PAYBILLPAYABLE;
SELECT c.name FROM sys.columns c WHERE c.object_id = OBJECT_ID('dbo.T_AP_PAYBILLPAYABLE');

PRINT '===== C7 V5 供应商类型行的币别 =====';
SELECT h.FCURRENCYID, cl.FNAME AS currency_name, COUNT(*) AS cnt
FROM dbo.T_AP_PAYBILL h
LEFT JOIN dbo.T_BD_CURRENCY_L cl ON cl.FCURRENCYID = h.FCURRENCYID AND cl.FLOCALEID = 2052
WHERE h.FCONTACTUNITTYPE = 'BD_Supplier'
GROUP BY h.FCURRENCYID, cl.FNAME;

PRINT '===== C8 V4 分录 FORDERNUMBER 回指采购订单覆盖率 =====';
SELECT COUNT(*) AS total_entry,
       SUM(CASE WHEN e.FORDERNUMBER LIKE 'CGDD%' THEN 1 ELSE 0 END) AS cgdd_like,
       SUM(CASE WHEN e.FORDERNUMBER IS NULL OR e.FORDERNUMBER = '' THEN 1 ELSE 0 END) AS empty_on
FROM dbo.T_AP_PAYABLEENTRY e;

PRINT '===== C9 T_BAS_BILLTYPE 表确认（单据类型解析依据）=====';
SELECT name FROM sys.tables WHERE name LIKE 'T_BAS_BILLTYPE%';
