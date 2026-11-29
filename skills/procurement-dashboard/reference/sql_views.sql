-- =============================================================================
-- 采购进度监控大屏 · ERP 口径视图（金蝶云星空 K3 Cloud 标准表）
-- 目标库：账套001 AIS20230313212634 @ 192.168.0.28（部署时可改其他同构账套）
-- 口径来源：千问版 fetch_procure_data.py（2026-09-08 对齐）
-- 视图清单：
--   v_agent_proc_dash_kpi      单行 KPI 汇总
--   v_agent_proc_dash_open     在途采购订单行明细（含分类/逾期天数/进度）
--   v_agent_proc_dash_instock  外购入库动态 TOP 40
--   v_agent_proc_dash_monthly  近 12 个月下单/入库金额趋势
-- 说明：M10 Agent 数据面为「视图白名单制」，模板仅可引用已注册视图，
--       因此大屏口径全部固化在这 4 个视图内（分类计算下沉 SQL，模型零计算）。
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 1) 在途采购订单行明细（大屏主表）
--    在途 = 已审核(C) + 未关闭(A) + 未作废(A) + 行未 MRP 关闭 + 行未终止
--    分类：逾期未动（交期已过且剩余比例 >5%）/ 尾差未清（交期已过且剩余 ≤5%）
--          / 已入齐待关（剩余 ≤0）/ 在途正常
--    注：列名用紧凑短键（no/sup/mat/q/si/rm/amt/due/od/pp/st）——run_template
--        给 LLM 的摘要上限 4000 字符，短键保证 33 行全量进模型上下文、
--        save_report 输出减半；中文标签由 SKILL.md 内嵌大屏模板 JS 映射。
-- -----------------------------------------------------------------------------
IF OBJECT_ID('dbo.v_agent_proc_dash_open', 'V') IS NOT NULL DROP VIEW dbo.v_agent_proc_dash_open;
GO
CREATE VIEW dbo.v_agent_proc_dash_open AS
WITH base AS (
    SELECT o.FBILLNO                                   AS billno,
           CONVERT(varchar(10), o.FDATE, 120)          AS billdate,
           s.FNUMBER                                   AS supcode,
           sl.FNAME                                    AS supname,
           m.FNUMBER                                   AS matcode,
           ml.FNAME                                    AS matname,
           e.FQTY                                      AS qty,
           ISNULL(r.FSTOCKINQTY, 0)                    AS stockinqty,
           ISNULL(f.FAMOUNT_LC, 0)                     AS amount_lc,
           CONVERT(varchar(10),
                   COALESCE(d.FDELIVERYDATE, p.mindue, o.FDATE), 120) AS duedate
    FROM T_PUR_POORDER o
    JOIN T_PUR_POORDERENTRY e ON e.FID = o.FID
    LEFT JOIN T_PUR_POORDERENTRY_R r ON r.FENTRYID = e.FENTRYID
    LEFT JOIN T_PUR_POORDERENTRY_F f ON f.FENTRYID = e.FENTRYID
    LEFT JOIN T_PUR_POORDERENTRY_D d ON d.FENTRYID = e.FENTRYID
    LEFT JOIN (SELECT FENTRYID, MIN(FDELIVERYDATE) AS mindue
               FROM T_PUR_POENTRYDELIPLAN GROUP BY FENTRYID) p ON p.FENTRYID = e.FENTRYID
    LEFT JOIN T_BD_SUPPLIER s ON s.FSUPPLIERID = o.FSUPPLIERID
    LEFT JOIN T_BD_SUPPLIER_L sl ON sl.FSUPPLIERID = s.FSUPPLIERID AND sl.FLOCALEID = 2052
    LEFT JOIN T_BD_MATERIAL m ON m.FMATERIALID = e.FMATERIALID
    LEFT JOIN T_BD_MATERIAL_L ml ON ml.FMATERIALID = m.FMATERIALID AND ml.FLOCALEID = 2052
    WHERE o.FDOCUMENTSTATUS = 'C' AND o.FCLOSESTATUS = 'A' AND o.FCANCELSTATUS = 'A'
      AND ISNULL(e.FMRPCLOSESTATUS, 'A') IN ('A', '')
      AND ISNULL(e.FTERMINATESTATUS, 'A') IN ('A', '')
)
SELECT billno                                        AS no,
       supname                                       AS sup,
       matname                                       AS mat,
       CAST(qty AS decimal(18,2))                    AS q,
       CAST(stockinqty AS decimal(18,2))             AS si,
       CAST(qty - stockinqty AS decimal(18,2))       AS rm,
       CAST(amount_lc AS decimal(18,2))              AS amt,
       duedate                                       AS due,
       CASE WHEN qty - stockinqty > 0 AND duedate < CONVERT(varchar(10), GETDATE(), 120)
            THEN DATEDIFF(day, duedate, GETDATE()) ELSE 0 END        AS od,
       CASE WHEN qty = 0 THEN 0
            ELSE CAST(stockinqty * 100.0 / qty AS decimal(5,1)) END  AS pp,
       CASE
         WHEN qty - stockinqty <= 0 THEN N'已入齐待关'
         WHEN duedate < CONVERT(varchar(10), GETDATE(), 120)
              AND (qty - stockinqty) * 1.0 / NULLIF(qty, 0) > 0.05 THEN N'逾期未动'
         WHEN duedate < CONVERT(varchar(10), GETDATE(), 120) THEN N'尾差未清'
         ELSE N'在途正常'
       END                                                            AS st
FROM base;
GO

-- -----------------------------------------------------------------------------
-- 2) KPI 汇总（单行）
-- -----------------------------------------------------------------------------
IF OBJECT_ID('dbo.v_agent_proc_dash_kpi', 'V') IS NOT NULL DROP VIEW dbo.v_agent_proc_dash_kpi;
GO
CREATE VIEW dbo.v_agent_proc_dash_kpi AS
WITH base AS (
    SELECT o.FBILLNO AS billno, e.FQTY AS qty,
           ISNULL(r.FSTOCKINQTY, 0) AS stockinqty,
           ISNULL(f.FAMOUNT_LC, 0) AS amount_lc,
           s.FNUMBER AS supcode,
           CONVERT(varchar(10), COALESCE(d.FDELIVERYDATE, p.mindue, o.FDATE), 120) AS duedate
    FROM T_PUR_POORDER o
    JOIN T_PUR_POORDERENTRY e ON e.FID = o.FID
    LEFT JOIN T_PUR_POORDERENTRY_R r ON r.FENTRYID = e.FENTRYID
    LEFT JOIN T_PUR_POORDERENTRY_F f ON f.FENTRYID = e.FENTRYID
    LEFT JOIN T_PUR_POORDERENTRY_D d ON d.FENTRYID = e.FENTRYID
    LEFT JOIN (SELECT FENTRYID, MIN(FDELIVERYDATE) AS mindue
               FROM T_PUR_POENTRYDELIPLAN GROUP BY FENTRYID) p ON p.FENTRYID = e.FENTRYID
    LEFT JOIN T_BD_SUPPLIER s ON s.FSUPPLIERID = o.FSUPPLIERID
    WHERE o.FDOCUMENTSTATUS = 'C' AND o.FCLOSESTATUS = 'A' AND o.FCANCELSTATUS = 'A'
      AND ISNULL(e.FMRPCLOSESTATUS, 'A') IN ('A', '')
      AND ISNULL(e.FTERMINATESTATUS, 'A') IN ('A', '')
)
SELECT
    COUNT(DISTINCT billno)                                              AS open_bills,
    COUNT(*)                                                            AS open_rows,
    CAST(SUM(amount_lc) AS decimal(18,2))                               AS open_amount,
    CAST(SUM(stockinqty) AS decimal(18,2))                              AS stockin_qty,
    CAST(SUM(CASE WHEN qty - stockinqty > 0 THEN qty - stockinqty ELSE 0 END)
         AS decimal(18,2))                                              AS remain_qty,
    COUNT(CASE WHEN duedate < CONVERT(varchar(10), GETDATE(), 120)
                    AND stockinqty < qty THEN 1 END)                    AS overdue_rows,
    COUNT(DISTINCT CASE WHEN duedate < CONVERT(varchar(10), GETDATE(), 120)
                             AND stockinqty < qty THEN billno END)      AS overdue_bills,
    CAST(ISNULL(SUM(CASE WHEN duedate < CONVERT(varchar(10), GETDATE(), 120)
                              AND stockinqty < qty
                         THEN amount_lc * (qty - stockinqty) / NULLIF(qty, 0) END), 0)
         AS decimal(18,2))                                              AS overdue_amount,
    COUNT(DISTINCT supcode)                                             AS suppliers,
    (SELECT COUNT(*) FROM T_BD_SUPPLIER WHERE FFORBIDSTATUS = 'A')      AS supplier_total,
    (SELECT COUNT(DISTINCT i.FID) FROM T_STK_INSTOCK i
     WHERE i.FDOCUMENTSTATUS = 'C' AND i.FCANCELSTATUS = 'A'
       AND i.FDATE >= DATEADD(day, -30, GETDATE()))                     AS d30_instock_bills,
    (SELECT CAST(ISNULL(SUM(ie.FREALQTY), 0) AS decimal(18,2))
     FROM T_STK_INSTOCK i JOIN T_STK_INSTOCKENTRY ie ON ie.FID = i.FID
     WHERE i.FDOCUMENTSTATUS = 'C' AND i.FCANCELSTATUS = 'A'
       AND i.FDATE >= DATEADD(day, -30, GETDATE()))                     AS d30_instock_qty,
    (SELECT CAST(ISNULL(SUM(ISNULL(f2.FAMOUNT_LC, 0)), 0) AS decimal(18,2))
     FROM T_STK_INSTOCK i JOIN T_STK_INSTOCKENTRY ie ON ie.FID = i.FID
     LEFT JOIN T_STK_INSTOCKENTRY_F f2 ON f2.FENTRYID = ie.FENTRYID
     WHERE i.FDOCUMENTSTATUS = 'C' AND i.FCANCELSTATUS = 'A'
       AND i.FDATE >= DATEADD(day, -30, GETDATE()))                     AS d30_instock_amount,
    (SELECT COUNT(*) FROM T_PUR_RECEIVE WHERE FCANCELSTATUS = 'A')      AS receive_cnt,
    (SELECT CONVERT(varchar(10), MAX(FDATE), 120)
     FROM T_PUR_RECEIVE WHERE FCANCELSTATUS = 'A')                      AS receive_lastdate,
    CONVERT(varchar(10), GETDATE(), 120)                                AS today
FROM base;
GO

-- -----------------------------------------------------------------------------
-- 3) 外购入库动态（最近 40 笔，已审核未作废）
-- -----------------------------------------------------------------------------
IF OBJECT_ID('dbo.v_agent_proc_dash_instock', 'V') IS NOT NULL DROP VIEW dbo.v_agent_proc_dash_instock;
GO
CREATE VIEW dbo.v_agent_proc_dash_instock AS
SELECT TOP 40
       i.FBILLNO                                        AS no,
       CONVERT(varchar(16), i.FAPPROVEDATE, 120)        AS t,
       sl.FNAME                                         AS sup,
       ml.FNAME                                         AS mat,
       CAST(ie.FREALQTY AS decimal(18,2))               AS q,
       CAST(ISNULL(f2.FAMOUNT_LC, 0) AS decimal(18,2))  AS amt
FROM T_STK_INSTOCK i
JOIN T_STK_INSTOCKENTRY ie ON ie.FID = i.FID
LEFT JOIN T_STK_INSTOCKENTRY_F f2 ON f2.FENTRYID = ie.FENTRYID
LEFT JOIN T_BD_SUPPLIER s ON s.FSUPPLIERID = i.FSUPPLIERID
LEFT JOIN T_BD_SUPPLIER_L sl ON sl.FSUPPLIERID = s.FSUPPLIERID AND sl.FLOCALEID = 2052
LEFT JOIN T_BD_MATERIAL m ON m.FMATERIALID = ie.FMATERIALID
LEFT JOIN T_BD_MATERIAL_L ml ON ml.FMATERIALID = m.FMATERIALID AND ml.FLOCALEID = 2052
WHERE i.FDOCUMENTSTATUS = 'C' AND i.FCANCELSTATUS = 'A'
ORDER BY i.FDATE DESC, i.FBILLNO DESC, ie.FSEQ;
GO

-- -----------------------------------------------------------------------------
-- 4) 近 12 个月下单/入库金额趋势（月粒度，FULL JOIN 补齐两侧月份）
-- -----------------------------------------------------------------------------
IF OBJECT_ID('dbo.v_agent_proc_dash_monthly', 'V') IS NOT NULL DROP VIEW dbo.v_agent_proc_dash_monthly;
GO
CREATE VIEW dbo.v_agent_proc_dash_monthly AS
SELECT ISNULL(po.ym, ins.ym)                                   AS ym,
       CAST(ISNULL(po.amt, 0) AS decimal(18,2))                AS po_amount,
       CAST(ISNULL(ins.amt, 0) AS decimal(18,2))               AS instock_amount
FROM (SELECT CONVERT(varchar(7), o.FDATE, 120) AS ym,
             SUM(ISNULL(f.FAMOUNT_LC, 0)) AS amt
      FROM T_PUR_POORDER o
      JOIN T_PUR_POORDERENTRY e ON e.FID = o.FID
      LEFT JOIN T_PUR_POORDERENTRY_F f ON f.FENTRYID = e.FENTRYID
      WHERE o.FDOCUMENTSTATUS = 'C' AND o.FCANCELSTATUS = 'A'
        AND o.FDATE >= DATEADD(month, -12, GETDATE())
      GROUP BY CONVERT(varchar(7), o.FDATE, 120)) po
FULL JOIN
     (SELECT CONVERT(varchar(7), i.FDATE, 120) AS ym,
             SUM(ISNULL(f2.FAMOUNT_LC, 0)) AS amt
      FROM T_STK_INSTOCK i
      JOIN T_STK_INSTOCKENTRY ie ON ie.FID = i.FID
      LEFT JOIN T_STK_INSTOCKENTRY_F f2 ON f2.FENTRYID = ie.FENTRYID
      WHERE i.FDOCUMENTSTATUS = 'C' AND i.FCANCELSTATUS = 'A'
        AND i.FDATE >= DATEADD(month, -12, GETDATE())
      GROUP BY CONVERT(varchar(7), i.FDATE, 120)) ins ON ins.ym = po.ym;
GO
