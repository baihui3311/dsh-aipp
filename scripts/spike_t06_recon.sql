-- T06 spike 探查实测（库存分析 + 工单管理两标杆） 执行场：AIS20260424143620
-- 全部只读 SELECT；输出留档 logs/spike_t06_recon.log
SET NOCOUNT ON;

PRINT '===== I1 T_STK_INVENTORY 全列清单 =====';
SELECT c.column_id, c.name AS col_name, t.name AS data_type, c.max_length, c.is_nullable
FROM sys.columns c JOIN sys.types t ON t.user_type_id = c.user_type_id
WHERE c.object_id = OBJECT_ID('dbo.T_STK_INVENTORY')
ORDER BY c.column_id;

PRINT '===== I2 T_STK_INVENTORY 行数与关键列非空统计 =====';
SELECT COUNT(*) AS total_rows,
  SUM(CASE WHEN FBASEQTY <> 0 THEN 1 ELSE 0 END) AS baseqty_nonzero,
  SUM(CASE WHEN FAVBQTY <> 0 THEN 1 ELSE 0 END) AS avbqty_nonzero,
  SUM(CASE WHEN FLOCKQTY <> 0 THEN 1 ELSE 0 END) AS lockqty_nonzero,
  SUM(CASE WHEN FLOT IS NOT NULL AND FLOT <> 0 THEN 1 ELSE 0 END) AS lot_nonnull,
  SUM(CASE WHEN FPRODUCEDATE IS NOT NULL THEN 1 ELSE 0 END) AS producedate_nonnull,
  SUM(CASE WHEN FEXPIRYDATE IS NOT NULL THEN 1 ELSE 0 END) AS expirydate_nonnull,
  SUM(CASE WHEN FSTOCKLOCID IS NOT NULL AND FSTOCKLOCID <> 0 THEN 1 ELSE 0 END) AS stockloc_nonzero,
  SUM(CASE WHEN FSTOCKSTATUSID IS NOT NULL AND FSTOCKSTATUSID <> 0 THEN 1 ELSE 0 END) AS stockstatus_nonzero,
  SUM(CASE WHEN FOWNERID IS NOT NULL AND FOWNERID <> 0 THEN 1 ELSE 0 END) AS owner_nonzero,
  SUM(CASE WHEN FSTOCKORGID IS NOT NULL AND FSTOCKORGID <> 0 THEN 1 ELSE 0 END) AS stockorg_nonzero
FROM dbo.T_STK_INVENTORY;

PRINT '===== I3 库存样本行（TOP 5）=====';
SELECT TOP 5 i.FSTOCKID, i.FMATERIALID, i.FLOT, i.FPRODUCEDATE, i.FEXPIRYDATE,
  i.FBASEQTY, i.FAVBQTY, i.FLOCKQTY, i.FSTOCKSTATUSID, i.FOWNERID, i.FOWNERTYPEID, i.FSTOCKORGID,
  mat.FNUMBER AS mat_no, ml.FNAME AS mat_name, ml.FSPECIFICATION AS spec,
  stk.FNAME AS stock_name
FROM dbo.T_STK_INVENTORY i
LEFT JOIN dbo.T_BD_MATERIAL mat ON mat.FMATERIALID = i.FMATERIALID
LEFT JOIN dbo.T_BD_MATERIAL_L ml ON ml.FMATERIALID = i.FMATERIALID AND ml.FLOCALEID = 2052
LEFT JOIN dbo.T_BD_STOCK_L stk ON stk.FSTOCKID = i.FSTOCKID AND stk.FLOCALEID = 2052
ORDER BY i.FBASEQTY DESC;

PRINT '===== I4 库存状态/货主/批号解析表存在性 =====';
SELECT name FROM sys.tables
WHERE name LIKE '%STOCKSTATUS%' OR name LIKE 'T_BD_OWNER%' OR name LIKE 'T_BD_LOTMASTER%';
SELECT COUNT(*) AS lotmaster_cnt FROM dbo.T_BD_LOTMASTER;

PRINT '===== I5 库存状态枚举解析冒烟 =====';
SELECT TOP 10 i.FSTOCKSTATUSID, ss.FNAME AS status_name, COUNT(*) AS cnt
FROM dbo.T_STK_INVENTORY i
LEFT JOIN dbo.T_BD_STOCKSTATUS_L ss ON ss.FSTOCKSTATUSID = i.FSTOCKSTATUSID AND ss.FLOCALEID = 2052
GROUP BY i.FSTOCKSTATUSID, ss.FNAME;

PRINT '===== I6 批号解析冒烟（FLOT -> T_BD_LOTMASTER）=====';
SELECT TOP 5 i.FLOT, lot.FNUMBER AS lot_no
FROM dbo.T_STK_INVENTORY i
LEFT JOIN dbo.T_BD_LOTMASTER lot ON lot.FLOTID = i.FLOT
WHERE i.FLOT IS NOT NULL AND i.FLOT <> 0;

PRINT '===== I7 库存单价/金额列存在性（sys.columns 探测，呆滞金额口径）=====';
SELECT name FROM sys.columns
WHERE object_id = OBJECT_ID('dbo.T_STK_INVENTORY')
  AND (name LIKE '%PRICE%' OR name LIKE '%AMOUNT%' OR name LIKE '%COST%');

PRINT '===== I8 库存流水/余额表存在性（呆滞料最后出入库日期候选）=====';
SELECT t.name AS tbl, p.rows AS approx_rows
FROM sys.tables t JOIN sys.partitions p ON p.object_id = t.object_id AND p.index_id IN (0,1)
WHERE t.name LIKE 'T_STK%' ORDER BY t.name;
GO

PRINT '===== I9 T_STK_INVENTORYLOG 存在性与列 =====';
IF OBJECT_ID('dbo.T_STK_INVENTORYLOG') IS NOT NULL
BEGIN
  SELECT 'T_STK_INVENTORYLOG EXISTS' AS note;
  SELECT c.name AS col_name FROM sys.columns c WHERE c.object_id = OBJECT_ID('dbo.T_STK_INVENTORYLOG') ORDER BY c.column_id;
  SELECT COUNT(*) AS log_rows FROM dbo.T_STK_INVENTORYLOG;
END
ELSE SELECT 'T_STK_INVENTORYLOG ABSENT' AS note;
GO

PRINT '===== M1 T_PRD% 系表全量枚举 =====';
SELECT t.name AS tbl, p.rows AS approx_rows
FROM sys.tables t JOIN sys.partitions p ON p.object_id = t.object_id AND p.index_id IN (0,1)
WHERE t.name LIKE 'T_PRD%' ORDER BY t.name;

PRINT '===== M2 T_PRD_MO 全列清单 =====';
SELECT c.column_id, c.name AS col_name, t.name AS data_type, c.is_nullable
FROM sys.columns c JOIN sys.types t ON t.user_type_id = c.user_type_id
WHERE c.object_id = OBJECT_ID('dbo.T_PRD_MO')
ORDER BY c.column_id;

PRINT '===== M3 T_PRD_MOENTRY 全列清单 =====';
SELECT c.column_id, c.name AS col_name, t.name AS data_type, c.is_nullable
FROM sys.columns c JOIN sys.types t ON t.user_type_id = c.user_type_id
WHERE c.object_id = OBJECT_ID('dbo.T_PRD_MOENTRY')
ORDER BY c.column_id;

PRINT '===== M4 T_PRD_MO 表头状态分布 =====';
SELECT FDOCUMENTSTATUS, COUNT(*) AS cnt FROM dbo.T_PRD_MO GROUP BY FDOCUMENTSTATUS;
SELECT COUNT(*) AS total, SUM(CASE WHEN FAPPROVEDATE IS NOT NULL THEN 1 ELSE 0 END) AS approved_nonnull
FROM dbo.T_PRD_MO;

PRINT '===== M5 工单样本行（TOP 5）=====';
SELECT TOP 5 mo.FBILLNO, mo.FDOCUMENTSTATUS, mo.FAPPROVEDATE, mo.FPRDORGID,
  e.FMATERIALID, mat.FNUMBER AS mat_no, ml.FNAME AS mat_name,
  e.FQTY, e.FBASEUNITQTY, e.FPLANSTARTDATE, e.FPLANFINISHDATE
FROM dbo.T_PRD_MO mo
JOIN dbo.T_PRD_MOENTRY e ON e.FID = mo.FID
LEFT JOIN dbo.T_BD_MATERIAL mat ON mat.FMATERIALID = e.FMATERIALID
LEFT JOIN dbo.T_BD_MATERIAL_L ml ON ml.FMATERIALID = e.FMATERIALID AND ml.FLOCALEID = 2052;

PRINT '===== M6 完工数量候选列存在性（sys.columns 探测）=====';
SELECT name FROM sys.columns
WHERE object_id IN (OBJECT_ID('dbo.T_PRD_MOENTRY'), OBJECT_ID('dbo.T_PRD_MO'))
  AND (name LIKE '%FINISH%' OR name LIKE '%YIELD%' OR name LIKE '%RPT%' OR name LIKE '%OUTPUT%'
       OR name LIKE '%STOCKIN%' OR name LIKE '%SCRAP%' OR name LIKE '%REPAIR%');

PRINT '===== M7 生产领料/入库/汇报/用料清单表存在性 =====';
SELECT name FROM sys.tables WHERE name IN
  ('T_PRD_PICKMTRL','T_PRD_PICKMTRLENTRY','T_PRD_PPBOM','T_PRD_PPBOMENTRY','T_PRD_INSTOCK','T_PRD_INSTOCKENTRY',
   'T_PRD_RPT','T_PRD_RPTENTRY','T_PRD_QUA','T_PRD_FEEDBACK','T_PRD_FEEDBACKENTRY','T_PRD_MOFEEDBACK');

PRINT '===== M8 生产入库倒推实测（T_STK_INSTOCK 单据类型分布）=====';
SELECT bt.FNAME AS billtype_name, COUNT(*) AS header_rows
FROM dbo.T_STK_INSTOCK h
LEFT JOIN dbo.T_BAS_BILLTYPE_L bt ON bt.FBILLTYPEID = h.FBillTypeID AND bt.FLOCALEID = 2052
GROUP BY bt.FNAME;
SELECT COL_LENGTH('dbo.T_STK_INSTOCKENTRY','FMOID') AS fmoid,
  COL_LENGTH('dbo.T_STK_INSTOCKENTRY','FMOENTRYID') AS fmoentryid,
  COL_LENGTH('dbo.T_STK_INSTOCKENTRY','FMONUMBER') AS fmonumber,
  COL_LENGTH('dbo.T_STK_INSTOCKENTRY','FMOBILLNO') AS fmobillno;

PRINT '===== M9 工单关闭状态/车间/生产组织列存在性 =====';
SELECT COL_LENGTH('dbo.T_PRD_MO','FCLOSESTATUS') AS fclosestatus,
  COL_LENGTH('dbo.T_PRD_MO','FWORKSHOPID') AS fworkshopid,
  COL_LENGTH('dbo.T_PRD_MO','FISURGENT') AS fisurgent;
SELECT name FROM sys.tables WHERE name LIKE 'T_ORG_ORGANIZATIONS%' OR name LIKE '%WORKSHOP%';

PRINT '===== M10 生产组织名称解析冒烟 =====';
SELECT mo.FPRDORGID, o.FNAME AS org_name, COUNT(*) AS cnt
FROM dbo.T_PRD_MO mo
LEFT JOIN dbo.T_ORG_ORGANIZATIONS_L o ON o.FORGID = mo.FPRDORGID AND o.FLOCALEID = 2052
GROUP BY mo.FPRDORGID, o.FNAME;
