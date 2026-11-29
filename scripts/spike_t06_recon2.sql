-- T06 spike 二轮探查（完工回链/库存流水/缺料用料清单） 执行场：AIS20260424143620
-- 全部只读 SELECT；输出留档 logs/spike_t06_recon2.log
SET NOCOUNT ON;

PRINT '===== P1 T_PRD_INSTOCKENTRY 全列清单 =====';
SELECT c.column_id, c.name AS col_name, t.name AS data_type
FROM sys.columns c JOIN sys.types t ON t.user_type_id = c.user_type_id
WHERE c.object_id = OBJECT_ID('dbo.T_PRD_INSTOCKENTRY')
ORDER BY c.column_id;

PRINT '===== P2 T_PRD_INSTOCK 表头关键列 =====';
SELECT c.column_id, c.name AS col_name, t.name AS data_type
FROM sys.columns c JOIN sys.types t ON t.user_type_id = c.user_type_id
WHERE c.object_id = OBJECT_ID('dbo.T_PRD_INSTOCK') AND c.column_id <= 30
ORDER BY c.column_id;
GO

PRINT '===== P3 生产入库->工单回链实测（JOIN 冒烟）=====';
SELECT COUNT(*) AS instock_entry_total,
  SUM(CASE WHEN e.FMOID IS NOT NULL AND e.FMOID <> 0 THEN 1 ELSE 0 END) AS fmoid_nonzero,
  SUM(CASE WHEN e.FMOENTRYID IS NOT NULL AND e.FMOENTRYID <> 0 THEN 1 ELSE 0 END) AS fmoentryid_nonzero,
  SUM(CASE WHEN e.FBASEQTY IS NOT NULL AND e.FBASEQTY <> 0 THEN 1 ELSE 0 END) AS baseqty_nonzero
FROM dbo.T_PRD_INSTOCKENTRY e;
SELECT TOP 5 mo.FBILLNO, ie.FREALQTY, ie.FBASEQTY, h.FDATE, h.FDOCUMENTSTATUS
FROM dbo.T_PRD_INSTOCKENTRY ie
JOIN dbo.T_PRD_MOENTRY me ON me.FENTRYID = ie.FMOENTRYID
JOIN dbo.T_PRD_MO mo ON mo.FID = me.FID
JOIN dbo.T_PRD_INSTOCK h ON h.FID = ie.FID;
GO

PRINT '===== P4 MOENTRY 完工/停工/良品统计 =====';
SELECT COUNT(*) AS entry_total,
  SUM(CASE WHEN FBASEYIELDQTY IS NOT NULL AND FBASEYIELDQTY <> 0 THEN 1 ELSE 0 END) AS yield_nonzero,
  SUM(FBASEYIELDQTY) AS yield_sum,
  SUM(CASE WHEN FISSUSPEND = '1' THEN 1 ELSE 0 END) AS suspend_rows,
  SUM(CASE WHEN FYIELDRATE IS NOT NULL AND FYIELDRATE <> 0 THEN 1 ELSE 0 END) AS yieldrate_nonzero
FROM dbo.T_PRD_MOENTRY;
SELECT FISSUSPEND, COUNT(*) AS cnt FROM dbo.T_PRD_MOENTRY GROUP BY FISSUSPEND;
SELECT FCANCELSTATUS, COUNT(*) AS cnt FROM dbo.T_PRD_MO GROUP BY FCANCELSTATUS;

PRINT '===== P5 MOENTRY_Q 质检子表关键列 =====';
SELECT c.name AS col_name FROM sys.columns c
WHERE c.object_id = OBJECT_ID('dbo.T_PRD_MOENTRY_Q') ORDER BY c.column_id;

PRINT '===== P6 汇报单 T_PRD_MORPTENTRY 关键列 =====';
SELECT c.name AS col_name FROM sys.columns c
WHERE c.object_id = OBJECT_ID('dbo.T_PRD_MORPTENTRY') ORDER BY c.column_id;
GO

PRINT '===== P7 汇报->工单回链冒烟 =====';
SELECT TOP 4 mo.FBILLNO, re.FQUAQTY, re.FBASEQUAQTY, rh.FDATE
FROM dbo.T_PRD_MORPTENTRY re
JOIN dbo.T_PRD_MOENTRY me ON me.FENTRYID = re.FMOENTRYID
JOIN dbo.T_PRD_MO mo ON mo.FID = me.FID
JOIN dbo.T_PRD_MORPT rh ON rh.FID = re.FID;
GO

PRINT '===== P8 用料清单 PPBOMENTRY 缺料候选列 =====';
SELECT c.name AS col_name FROM sys.columns c
WHERE c.object_id = OBJECT_ID('dbo.T_PRD_PPBOMENTRY')
  AND (c.name LIKE '%QTY%' OR c.name LIKE '%PICK%' OR c.name LIKE '%MUST%' OR c.name LIKE '%ISSUE%')
ORDER BY c.column_id;

PRINT '===== P9 T_STK_INVENTORYLOG 覆盖率与日期范围 =====';
SELECT COUNT(*) AS log_total, MIN(FUPDATETIME) AS min_dt, MAX(FUPDATETIME) AS max_dt,
  COUNT(DISTINCT FINVENTORYID) AS distinct_inv
FROM dbo.T_STK_INVENTORYLOG;
SELECT COUNT(*) AS inv_total,
  (SELECT COUNT(DISTINCT FINVENTORYID) FROM dbo.T_STK_INVENTORYLOG) AS inv_with_log
FROM dbo.T_STK_INVENTORY;
SELECT TOP 5 i.FID, i.FMATERIALID, l.first_dt, l.last_dt, l.log_cnt
FROM dbo.T_STK_INVENTORY i
JOIN (SELECT FINVENTORYID, MIN(FUPDATETIME) AS first_dt, MAX(FUPDATETIME) AS last_dt, COUNT(*) AS log_cnt
      FROM dbo.T_STK_INVENTORYLOG GROUP BY FINVENTORYID) l ON l.FINVENTORYID = i.FID
ORDER BY l.log_cnt DESC;

PRINT '===== P10 T_STK_INVBAL 列（成本/单价候选）=====';
SELECT c.name AS col_name FROM sys.columns c
WHERE c.object_id = OBJECT_ID('dbo.T_STK_INVBAL')
  AND (c.name LIKE '%PRICE%' OR c.name LIKE '%AMOUNT%' OR c.name LIKE '%COST%' OR c.name LIKE '%QTY%' OR c.name LIKE '%YEAR%' OR c.name LIKE '%PERIOD%')
ORDER BY c.column_id;
SELECT TOP 3 * FROM (
  SELECT TOP 3 FMATERIALID FROM dbo.T_STK_INVBAL
) x;

PRINT '===== P11 入库单成本表 T_STK_INSTOCKENTRY_F 金额列冒烟 =====';
SELECT TOP 5 e.FMATERIALID, f.FPRICE, f.FTAXPRICE, f.FALLAMOUNT
FROM dbo.T_STK_INSTOCKENTRY_F f
JOIN dbo.T_STK_INSTOCKENTRY e ON e.FENTRYID = f.FENTRYID;
GO

PRINT '===== P12 车间解析表候选 =====';
SELECT name FROM sys.tables WHERE name LIKE '%WORKSHOP%' OR name LIKE 'T_BD_FLEX%';
SELECT DISTINCT FWORKSHOPID FROM dbo.T_PRD_MO WHERE FWORKSHOPID IS NOT NULL AND FWORKSHOPID <> 0;
GO
