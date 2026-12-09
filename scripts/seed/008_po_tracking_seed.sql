-- ============================================================================
-- M10 Agent 迭代 8 种子（对应《任务分解-迭代8》§6 全量，纯数据种子零 DDL）
-- 内容：① 1 新权限点 biz:po-tracking:use「采购订单进度跟踪-使用」type='agent'
--         （六值域内不新增类型，D8-7）
--       ② r_admin 授权块（同 001 C 节 CROSS JOIN + NOT EXISTS 口径，16→17）
--       ③ r_user 显式授权 biz:po-tracking:use（D8-7「使用点显式授予」新传统；
--         r_app_user 不授——真实业务用户模板角色由客户组织落地配置）
--       ④ 5 视图注册（datasource_view，datasource_id 按 code='erp-k3' 反查——
--         erp-k3 行由 init_db.py ensure_erp_k3_datasource() 先行播种，D8-10；
--         columns_json=T01 定稿列元数据快照（V1=23/V2=12/V3=15/V4=14/V5=8），
--         sensitive_json=V1/V4/V5 金额列元数据标注（D8-12：仅标注不启用，demo 全可见））
--       ⑤ 8 SQL 模板（sql_template，code 中划线命名合规化 D8-11①；
--         stage_detail 一拆四 D8-11②；sql_text 均经注册五道关同款函数离线预检
--         （D8-16，证据 logs/precheck_008_templates.log））
--       ⑥ agent 行（code='po-tracking-agent'，category_code='caigou'——001 既有分类，
--         事实校正记录①；system_prompt=角色设定+四环节口径+DS_TOOLS/NO_DS_PERM
--         标记段（004/006 同文模板）+进度卡片输出契约（PRD §7.1）+反编造护栏；
--         datasource_id=erp-k3 反查，status='published'，version=1）
--       ⑦ agent_version v1 快照（definition_json 全量序列化，共享约定 46 同口径）
--       ⑧ app_entry（caigou 分类，visibility_json={"mode":"perm","permission_code":
--         "biz:po-tracking:use"}（D8-9①），published，preset_prompts_json 3 条，
--         tools_enabled=1）
-- 执行：scripts/init_db.py 在 ensure_erp_k3_datasource() 之后执行（pyodbc 按 GO 分批）；
--       全部幂等守卫；不动 001-007 任何语句与既有种子数据；不产生审计行（001~007 同口径）
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
PRINT N'[008] 迭代 8 种子开始执行（biz:po-tracking:use 权限点 + 双角色授权 + 5 视图注册 + 8 模板 + po-tracking-agent 三件套）…';
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

-- ==================== ① 1 新权限点（D8-7：使用点，type='agent' 六值域内不新增类型） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'biz:po-tracking:use')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'biz:po-tracking:use', N'采购订单进度跟踪-使用', N'agent', NULL,
        N'迭代 8：业务智能体「采购订单进度跟踪」使用点（D8-7/D8-9：面板可见性+对话闸+绑定数据源数据授权三位一体；与 agent:chat 同族）');
GO

-- ==================== ② r_admin 授权块（同 001 C 节口径，新点自动覆盖 16→17） ====================
-- r_admin 固定持有全部权限点（契约 7.5：随权限点新增自动覆盖，重跑幂等）
INSERT INTO dbo.sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM dbo.sys_role r CROSS JOIN dbo.sys_permission p
WHERE r.tenant_id = 1 AND r.code = N'r_admin'
  AND NOT EXISTS (
    SELECT 1 FROM dbo.sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
GO

-- ==================== ③ r_user 显式授权（D8-7 使用点显式授予；r_app_user 不授） ====================

INSERT INTO dbo.sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM dbo.sys_role r
JOIN dbo.sys_permission p ON p.code = N'biz:po-tracking:use'
WHERE r.tenant_id = 1 AND r.code = N'r_user'
  AND NOT EXISTS (
    SELECT 1 FROM dbo.sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
GO

-- ==================== ④ 5 视图注册（erp-k3 id 反查；columns_json=T01 定稿快照；D8-12 金额列标注） ====================

-- ④-1 v_agent_po_progress 采购订单全链路进度总览（23 列，含 [订单分录内码] B9 锚点）
DECLARE @ds_k3_id INT;
SELECT @ds_k3_id = id FROM dbo.datasource WHERE tenant_id = 1 AND code = N'erp-k3';
IF @ds_k3_id IS NULL
  PRINT N'[008] 警告：erp-k3 数据源不存在（未配置 ERP 数据源，非 ERP 部署正常现象），④-1 跳过';
INSERT INTO dbo.datasource_view
  (datasource_id, view_name, display_name, description, columns_json, sensitive_json, status, registered_by)
SELECT
    (@ds_k3_id, N'dbo.v_agent_po_progress', N'采购订单全链路进度总览',
   N'采购订单分录级全链路进度：四环节（收料/入库/开票/付款）累计数量、进度状态机计算列 [进度状态]、独立 [逾期标记]；[订单分录内码] 为收料明细回指锚点（B9）',
   N'[{"name":"采购订单号","data_type":"nvarchar","is_nullable":false,"ordinal":1},{"name":"行号","data_type":"int","is_nullable":false,"ordinal":2},{"name":"订单分录内码","data_type":"int","is_nullable":false,"ordinal":3},{"name":"供应商编码","data_type":"nvarchar","is_nullable":true,"ordinal":4},{"name":"供应商名称","data_type":"nvarchar","is_nullable":true,"ordinal":5},{"name":"物料编码","data_type":"nvarchar","is_nullable":true,"ordinal":6},{"name":"物料名称","data_type":"nvarchar","is_nullable":true,"ordinal":7},{"name":"规格型号","data_type":"nvarchar","is_nullable":true,"ordinal":8},{"name":"订单日期","data_type":"datetime","is_nullable":false,"ordinal":9},{"name":"交货日期","data_type":"datetime","is_nullable":true,"ordinal":10},{"name":"订购数量","data_type":"decimal","is_nullable":false,"ordinal":11},{"name":"含税单价","data_type":"decimal","is_nullable":true,"ordinal":12},{"name":"价税合计","data_type":"decimal","is_nullable":true,"ordinal":13},{"name":"累计收料数量","data_type":"decimal","is_nullable":false,"ordinal":14},{"name":"累计入库数量","data_type":"decimal","is_nullable":false,"ordinal":15},{"name":"累计开票数量","data_type":"decimal","is_nullable":false,"ordinal":16},{"name":"剩余收料数量","data_type":"decimal","is_nullable":false,"ordinal":17},{"name":"剩余入库数量","data_type":"decimal","is_nullable":false,"ordinal":18},{"name":"单据状态","data_type":"char","is_nullable":false,"ordinal":19},{"name":"关闭状态","data_type":"char","is_nullable":false,"ordinal":20},{"name":"审核日期","data_type":"datetime","is_nullable":true,"ordinal":21},{"name":"进度状态","data_type":"varchar","is_nullable":false,"ordinal":22},{"name":"逾期标记","data_type":"int","is_nullable":false,"ordinal":23}]',
   N'["含税单价","价税合计"]', N'active', 1)
WHERE
  @ds_k3_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM dbo.datasource_view WHERE datasource_id = @ds_k3_id AND view_name = N'dbo.v_agent_po_progress');
GO

-- ④-2 v_agent_po_receive 收料环节明细（12 列；T_PUR_RECEIVE 主口径 D8-2，B2 实测不过滤）
DECLARE @ds_k3_id INT;
SELECT @ds_k3_id = id FROM dbo.datasource WHERE tenant_id = 1 AND code = N'erp-k3';
INSERT INTO dbo.datasource_view
  (datasource_id, view_name, display_name, description, columns_json, sensitive_json, status, registered_by)
SELECT
    (@ds_k3_id, N'dbo.v_agent_po_receive', N'采购收料环节明细',
   N'收料环节单据分录明细（T_PUR_RECEIVE 主口径，D8-2；B2 实测全类型收料均回指采购订单不过滤）；[订单分录内码] 回指 V1 查订单号',
   N'[{"name":"收料单号","data_type":"nvarchar","is_nullable":false,"ordinal":1},{"name":"收料日期","data_type":"datetime","is_nullable":true,"ordinal":2},{"name":"供应商编码","data_type":"nvarchar","is_nullable":true,"ordinal":3},{"name":"供应商名称","data_type":"nvarchar","is_nullable":true,"ordinal":4},{"name":"物料编码","data_type":"nvarchar","is_nullable":true,"ordinal":5},{"name":"物料名称","data_type":"nvarchar","is_nullable":true,"ordinal":6},{"name":"应收数量","data_type":"decimal","is_nullable":false,"ordinal":7},{"name":"实收数量","data_type":"decimal","is_nullable":false,"ordinal":8},{"name":"仓库","data_type":"nvarchar","is_nullable":true,"ordinal":9},{"name":"单据状态","data_type":"char","is_nullable":false,"ordinal":10},{"name":"审核日期","data_type":"datetime","is_nullable":true,"ordinal":11},{"name":"订单分录内码","data_type":"int","is_nullable":false,"ordinal":12}]',
   NULL, N'active', 1)
WHERE
  @ds_k3_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM dbo.datasource_view WHERE datasource_id = @ds_k3_id AND view_name = N'dbo.v_agent_po_receive');
GO

-- ④-3 v_agent_po_instock 入库环节明细（15 列；B4 补 [批号] 文本列，库位保留内码）
DECLARE @ds_k3_id INT;
SELECT @ds_k3_id = id FROM dbo.datasource WHERE tenant_id = 1 AND code = N'erp-k3';
INSERT INTO dbo.datasource_view
  (datasource_id, view_name, display_name, description, columns_json, sensitive_json, status, registered_by)
SELECT
    (@ds_k3_id, N'dbo.v_agent_po_instock', N'采购入库环节明细',
   N'入库环节单据分录明细（T_STK_INSTOCK；B3 实测不过滤；[批号] 经 T_BD_LOTMASTER 解析 B4，库位表 AIS 侧不存在保留 [库位内码]）；[采购订单号] 实测 8/17 行有值',
   N'[{"name":"入库单号","data_type":"nvarchar","is_nullable":false,"ordinal":1},{"name":"入库日期","data_type":"datetime","is_nullable":false,"ordinal":2},{"name":"采购订单号","data_type":"nvarchar","is_nullable":false,"ordinal":3},{"name":"供应商名称","data_type":"nvarchar","is_nullable":true,"ordinal":4},{"name":"物料编码","data_type":"nvarchar","is_nullable":true,"ordinal":5},{"name":"物料名称","data_type":"nvarchar","is_nullable":true,"ordinal":6},{"name":"实收数量","data_type":"decimal","is_nullable":false,"ordinal":7},{"name":"仓库","data_type":"nvarchar","is_nullable":true,"ordinal":8},{"name":"库位内码","data_type":"int","is_nullable":false,"ordinal":9},{"name":"批号内码","data_type":"int","is_nullable":false,"ordinal":10},{"name":"批号","data_type":"nvarchar","is_nullable":true,"ordinal":11},{"name":"生产日期","data_type":"datetime","is_nullable":true,"ordinal":12},{"name":"有效期至","data_type":"datetime","is_nullable":true,"ordinal":13},{"name":"单据状态","data_type":"char","is_nullable":false,"ordinal":14},{"name":"审核日期","data_type":"datetime","is_nullable":true,"ordinal":15}]',
   NULL, N'active', 1)
WHERE
  @ds_k3_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM dbo.datasource_view WHERE datasource_id = @ds_k3_id AND view_name = N'dbo.v_agent_po_instock');
GO

-- ④-4 v_agent_po_payable 开票/应付环节明细（14 列；T_AP_PAYABLE 立账口径 D8-3）
DECLARE @ds_k3_id INT;
SELECT @ds_k3_id = id FROM dbo.datasource WHERE tenant_id = 1 AND code = N'erp-k3';
INSERT INTO dbo.datasource_view
  (datasource_id, view_name, display_name, description, columns_json, sensitive_json, status, registered_by)
SELECT
    (@ds_k3_id, N'dbo.v_agent_po_payable', N'采购开票应付明细',
   N'开票（应付立账）环节单据分录明细（T_AP_PAYABLE，D8-3；含 [核销状态]/[到期日]，付款环节行级回链以其核销状态代理 B7）；[来源订单号] 实测 15/55 行回指 CGDD 采购订单',
   N'[{"name":"应付单号","data_type":"nvarchar","is_nullable":false,"ordinal":1},{"name":"来源订单号","data_type":"nvarchar","is_nullable":false,"ordinal":2},{"name":"业务日期","data_type":"datetime","is_nullable":false,"ordinal":3},{"name":"供应商名称","data_type":"nvarchar","is_nullable":true,"ordinal":4},{"name":"物料编码","data_type":"nvarchar","is_nullable":true,"ordinal":5},{"name":"物料名称","data_type":"nvarchar","is_nullable":true,"ordinal":6},{"name":"计价数量","data_type":"decimal","is_nullable":false,"ordinal":7},{"name":"含税单价","data_type":"decimal","is_nullable":false,"ordinal":8},{"name":"价税合计","data_type":"decimal","is_nullable":false,"ordinal":9},{"name":"开票金额","data_type":"decimal","is_nullable":false,"ordinal":10},{"name":"到期日","data_type":"datetime","is_nullable":false,"ordinal":11},{"name":"核销状态","data_type":"char","is_nullable":false,"ordinal":12},{"name":"单据状态","data_type":"char","is_nullable":false,"ordinal":13},{"name":"审核日期","data_type":"datetime","is_nullable":true,"ordinal":14}]',
   N'["含税单价","价税合计","开票金额"]', N'active', 1)
WHERE
  @ds_k3_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM dbo.datasource_view WHERE datasource_id = @ds_k3_id AND view_name = N'dbo.v_agent_po_payable');
GO

-- ④-5 v_agent_po_paybill 付款环节明细（8 列；B5 仅供应商付款，B6 补 [币别]）
DECLARE @ds_k3_id INT;
SELECT @ds_k3_id = id FROM dbo.datasource WHERE tenant_id = 1 AND code = N'erp-k3';
INSERT INTO dbo.datasource_view
  (datasource_id, view_name, display_name, description, columns_json, sensitive_json, status, registered_by)
SELECT
    (@ds_k3_id, N'dbo.v_agent_po_paybill', N'供应商付款明细',
   N'付款环节单据表头明细（T_AP_PAYBILL 仅供应商付款 B5；[币别] 经 T_BD_CURRENCY_L 解析 B6；行级回链实测不通，按供应商+日期聚合呈现 B7 降级口径）',
   N'[{"name":"付款单号","data_type":"nvarchar","is_nullable":false,"ordinal":1},{"name":"付款日期","data_type":"datetime","is_nullable":false,"ordinal":2},{"name":"供应商名称","data_type":"nvarchar","is_nullable":true,"ordinal":3},{"name":"实付金额","data_type":"decimal","is_nullable":false,"ordinal":4},{"name":"币别内码","data_type":"int","is_nullable":false,"ordinal":5},{"name":"币别","data_type":"nvarchar","is_nullable":true,"ordinal":6},{"name":"单据状态","data_type":"char","is_nullable":false,"ordinal":7},{"name":"审核日期","data_type":"datetime","is_nullable":true,"ordinal":8}]',
   N'["实付金额"]', N'active', 1)
WHERE
  @ds_k3_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM dbo.datasource_view WHERE datasource_id = @ds_k3_id AND view_name = N'dbo.v_agent_po_paybill');
GO

-- ==================== ⑤ 8 SQL 模板（D8-11 定稿；sql_text 经五道关同款函数离线预检 D8-16） ====================

-- ⑤-1 po-progress-by-no 按订单号查进度
DECLARE @ds_k3_id INT;
SELECT @ds_k3_id = id FROM dbo.datasource WHERE tenant_id = 1 AND code = N'erp-k3';
IF @ds_k3_id IS NOT NULL AND NOT EXISTS (
  SELECT 1 FROM dbo.sql_template WHERE datasource_id = @ds_k3_id AND code = N'po-progress-by-no'
)
INSERT INTO dbo.sql_template
  (datasource_id, code, name, description, sql_text, params_json, status, created_by)
VALUES
  (@ds_k3_id, N'po-progress-by-no', N'按订单号查进度',
   N'按采购订单号（精确或片段模糊）查询订单全链路进度总览：供应商/物料/订购数量/四环节累计数量/进度状态/逾期标记/含税单价/价税合计。入参 po_no 订单号（示例 CGDD000005，可只给片段如 CGDD00001）。',
   N'SELECT * FROM dbo.v_agent_po_progress
WHERE [采购订单号] LIKE N''%'' + @po_no + N''%''
ORDER BY [采购订单号], [行号]',
   N'[{"name":"po_no","type":"string","required":true,"pattern":"^[A-Za-z0-9-]{2,32}$","example":"CGDD000005"}]',
   N'active', 1);
GO

-- ⑤-2 po-progress-by-supplier 按供应商查订单进度
DECLARE @ds_k3_id INT;
SELECT @ds_k3_id = id FROM dbo.datasource WHERE tenant_id = 1 AND code = N'erp-k3';
IF @ds_k3_id IS NOT NULL AND NOT EXISTS (
  SELECT 1 FROM dbo.sql_template WHERE datasource_id = @ds_k3_id AND code = N'po-progress-by-supplier'
)
INSERT INTO dbo.sql_template
  (datasource_id, code, name, description, sql_text, params_json, status, created_by)
VALUES
  (@ds_k3_id, N'po-progress-by-supplier', N'按供应商查订单进度',
   N'按供应商名称模糊查询其采购订单全链路进度列表，可选订单日期范围收窄。入参 supplier 供应商名片段（示例 金蝶美华）；date_from/date_to 可选（ISO 日期）。',
   N'SELECT * FROM dbo.v_agent_po_progress
WHERE [供应商名称] LIKE N''%'' + @supplier + N''%''
  AND (@date_from IS NULL OR [订单日期] >= @date_from)
  AND (@date_to IS NULL OR [订单日期] <= @date_to)
ORDER BY [订单日期], [采购订单号], [行号]',
   N'[{"name":"supplier","type":"string","required":true,"example":"金蝶美华"},{"name":"date_from","type":"date","required":false,"example":"2018-01-01"},{"name":"date_to","type":"date","required":false,"example":"2018-12-31"}]',
   N'active', 1);
GO

-- ⑤-3 po-progress-open 进行中/逾期订单清单
DECLARE @ds_k3_id INT;
SELECT @ds_k3_id = id FROM dbo.datasource WHERE tenant_id = 1 AND code = N'erp-k3';
IF @ds_k3_id IS NOT NULL AND NOT EXISTS (
  SELECT 1 FROM dbo.sql_template WHERE datasource_id = @ds_k3_id AND code = N'po-progress-open'
)
INSERT INTO dbo.sql_template
  (datasource_id, code, name, description, sql_text, params_json, status, created_by)
VALUES
  (@ds_k3_id, N'po-progress-open', N'进行中/逾期订单清单',
   N'查询未齐套（进行中/未开始）或已逾期（交期已过且未足额入库）的采购订单清单，可选供应商与订单日期范围。入参 overdue_only=1 时仅列逾期单；缺省（或 0）列未齐套单；supplier/date_from/date_to 可选。',
   N'SELECT * FROM dbo.v_agent_po_progress
WHERE ((@overdue_only = 1 AND [逾期标记] = 1)
   OR ((@overdue_only IS NULL OR @overdue_only = 0) AND [进度状态] IN (N''进行中'', N''未开始'')))
  AND (@supplier IS NULL OR [供应商名称] LIKE N''%'' + @supplier + N''%'')
  AND (@date_from IS NULL OR [订单日期] >= @date_from)
  AND (@date_to IS NULL OR [订单日期] <= @date_to)
ORDER BY [交货日期], [采购订单号], [行号]',
   N'[{"name":"supplier","type":"string","required":false,"example":"金蝶美华"},{"name":"date_from","type":"date","required":false,"example":"2018-01-01"},{"name":"date_to","type":"date","required":false,"example":"2018-12-31"},{"name":"overdue_only","type":"int","required":false,"example":1}]',
   N'active', 1);
GO

-- ⑤-4 po-payable-due 应付到期/未核销清单
DECLARE @ds_k3_id INT;
SELECT @ds_k3_id = id FROM dbo.datasource WHERE tenant_id = 1 AND code = N'erp-k3';
IF @ds_k3_id IS NOT NULL AND NOT EXISTS (
  SELECT 1 FROM dbo.sql_template WHERE datasource_id = @ds_k3_id AND code = N'po-payable-due'
)
INSERT INTO dbo.sql_template
  (datasource_id, code, name, description, sql_text, params_json, status, created_by)
VALUES
  (@ds_k3_id, N'po-payable-due', N'应付到期/未核销清单',
   N'按到期日范围查询应付（开票立账）单清单，缺省仅列未完全核销单（核销状态<>C）。入参 date_from/date_to 可选（ISO 日期）；unwritten_only=0 时含已完全核销单，缺省=1。',
   N'SELECT * FROM dbo.v_agent_po_payable
WHERE (ISNULL(@unwritten_only, 1) = 0 OR [核销状态] <> N''C'')
  AND (@date_from IS NULL OR [到期日] >= @date_from)
  AND (@date_to IS NULL OR [到期日] <= @date_to)
ORDER BY [到期日], [应付单号]',
   N'[{"name":"date_from","type":"date","required":false,"example":"2018-01-01"},{"name":"date_to","type":"date","required":false,"example":"2018-12-31"},{"name":"unwritten_only","type":"int","required":false,"example":1}]',
   N'active', 1);
GO

-- ⑤-5 po-stage-receive 订单收料明细（V2 无单号列，经 [订单分录内码] 子查询回指 V1，B9 定稿写法）
DECLARE @ds_k3_id INT;
SELECT @ds_k3_id = id FROM dbo.datasource WHERE tenant_id = 1 AND code = N'erp-k3';
IF @ds_k3_id IS NOT NULL AND NOT EXISTS (
  SELECT 1 FROM dbo.sql_template WHERE datasource_id = @ds_k3_id AND code = N'po-stage-receive'
)
INSERT INTO dbo.sql_template
  (datasource_id, code, name, description, sql_text, params_json, status, created_by)
VALUES
  (@ds_k3_id, N'po-stage-receive', N'订单收料明细',
   N'按采购订单号（精确或片段模糊）查询收料环节单据明细：收料单号/收料日期/应收实收数量/仓库/审核日期。入参 po_no 订单号（示例 CGDD000005）。',
   N'SELECT * FROM dbo.v_agent_po_receive
WHERE [订单分录内码] IN (
  SELECT [订单分录内码] FROM dbo.v_agent_po_progress
  WHERE [采购订单号] LIKE N''%'' + @po_no + N''%''
)
ORDER BY [收料日期], [收料单号]',
   N'[{"name":"po_no","type":"string","required":true,"pattern":"^[A-Za-z0-9-]{2,32}$","example":"CGDD000005"}]',
   N'active', 1);
GO

-- ⑤-6 po-stage-instock 订单入库明细
DECLARE @ds_k3_id INT;
SELECT @ds_k3_id = id FROM dbo.datasource WHERE tenant_id = 1 AND code = N'erp-k3';
IF @ds_k3_id IS NOT NULL AND NOT EXISTS (
  SELECT 1 FROM dbo.sql_template WHERE datasource_id = @ds_k3_id AND code = N'po-stage-instock'
)
INSERT INTO dbo.sql_template
  (datasource_id, code, name, description, sql_text, params_json, status, created_by)
VALUES
  (@ds_k3_id, N'po-stage-instock', N'订单入库明细',
   N'按采购订单号（精确或片段模糊）查询入库环节单据明细：入库单号/入库日期/实收数量/仓库/批号/审核日期。入参 po_no 订单号（示例 CGDD000005）。',
   N'SELECT * FROM dbo.v_agent_po_instock
WHERE [采购订单号] LIKE N''%'' + @po_no + N''%''
ORDER BY [入库日期], [入库单号]',
   N'[{"name":"po_no","type":"string","required":true,"pattern":"^[A-Za-z0-9-]{2,32}$","example":"CGDD000005"}]',
   N'active', 1);
GO

-- ⑤-7 po-stage-payable 订单开票/应付明细
DECLARE @ds_k3_id INT;
SELECT @ds_k3_id = id FROM dbo.datasource WHERE tenant_id = 1 AND code = N'erp-k3';
IF @ds_k3_id IS NOT NULL AND NOT EXISTS (
  SELECT 1 FROM dbo.sql_template WHERE datasource_id = @ds_k3_id AND code = N'po-stage-payable'
)
INSERT INTO dbo.sql_template
  (datasource_id, code, name, description, sql_text, params_json, status, created_by)
VALUES
  (@ds_k3_id, N'po-stage-payable', N'订单开票/应付明细',
   N'按采购订单号（精确或片段模糊）查询开票（应付立账）环节明细：应付单号/计价数量/价税合计/开票金额/到期日/核销状态/审核日期。入参 po_no 订单号（示例 CGDD000005）。',
   N'SELECT * FROM dbo.v_agent_po_payable
WHERE [来源订单号] LIKE N''%'' + @po_no + N''%''
ORDER BY [业务日期], [应付单号]',
   N'[{"name":"po_no","type":"string","required":true,"pattern":"^[A-Za-z0-9-]{2,32}$","example":"CGDD000005"}]',
   N'active', 1);
GO

-- ⑤-8 po-stage-paybill 供应商付款明细
DECLARE @ds_k3_id INT;
SELECT @ds_k3_id = id FROM dbo.datasource WHERE tenant_id = 1 AND code = N'erp-k3';
IF @ds_k3_id IS NOT NULL AND NOT EXISTS (
  SELECT 1 FROM dbo.sql_template WHERE datasource_id = @ds_k3_id AND code = N'po-stage-paybill'
)
INSERT INTO dbo.sql_template
  (datasource_id, code, name, description, sql_text, params_json, status, created_by)
VALUES
  (@ds_k3_id, N'po-stage-paybill', N'供应商付款明细',
   N'按供应商名称模糊查询付款单：付款单号/付款日期/实付金额/币别/审核日期，可选付款日期范围。入参 supplier 供应商名片段（示例 金蝶美华）；date_from/date_to 可选（ISO 日期）。',
   N'SELECT * FROM dbo.v_agent_po_paybill
WHERE [供应商名称] LIKE N''%'' + @supplier + N''%''
  AND (@date_from IS NULL OR [付款日期] >= @date_from)
  AND (@date_to IS NULL OR [付款日期] <= @date_to)
ORDER BY [付款日期], [付款单号]',
   N'[{"name":"supplier","type":"string","required":true,"example":"金蝶美华"},{"name":"date_from","type":"date","required":false,"example":"2018-01-01"},{"name":"date_to","type":"date","required":false,"example":"2018-12-31"}]',
   N'active', 1);
GO

-- ==================== ⑥ agent 定义（po-tracking-agent；system_prompt=角色+口径+工具映射+卡片契约+反编造护栏+标记段同文） ====================

DECLARE @ds_k3_id INT;
SELECT @ds_k3_id = id FROM dbo.datasource WHERE tenant_id = 1 AND code = N'erp-k3';
-- 行内换行 LF：与 v1 快照 JSON \n 转义解析结果一致（行=快照字节等价，编辑预填零漂移）
DECLARE @lf NCHAR(2) = NCHAR(10);
DECLARE @po_prompt NVARCHAR(MAX) =
  N'你是 M10 Agent 平台的采购订单进度跟踪助手，面向制造业采购场景，帮助用户查询采购订单从下单、收料、入库、开票到付款的全链路进度。回答结论先行、条理清晰；涉及具体数量、金额、日期、单号时必须基于数据查询结果作答；不确定时明确说明，不编造数据。'
  + @lf + @lf
  + N'【业务口径】进度跟踪覆盖四个环节：收料（收料单）、入库（入库单）、开票（应付单立账口径）、付款（付款单按供应商+日期聚合呈现，行级回链以应付单核销状态代理）。订单进度状态与逾期以视图 [进度状态]/[逾期标记] 列为准（四态：未开始/进行中/已完成/异常；逾期为独立标记不与四态互斥），禁止自行推断。'
  + @lf + @lf
  + N'【工具选用】按订单号查全链路进度用 po-progress-by-no；按供应商查订单进度列表用 po-progress-by-supplier；查进行中/逾期订单清单用 po-progress-open；查应付到期/未核销清单用 po-payable-due；查收料环节明细用 po-stage-receive；查入库环节明细用 po-stage-instock；查开票/应付环节明细用 po-stage-payable；查供应商付款明细用 po-stage-paybill。用户追问某一环节明细时选用对应 po-stage-* 模板。'
  + @lf + @lf
  + N'【进度卡片输出契约】查询单个订单全链路进度时，按以下 markdown 卡片结构输出：' + @lf
  + N'📦 采购订单 {单号} · 进度：{进度状态}' + @lf
  + N'供应商：{供应商名称} ｜ 物料：{物料名称} ｜ 订购 {订购数量} ｜ 订单日期 {订单日期} ｜ 交期 {交货日期}' + @lf
  + @lf
  + N'| 环节 | 状态 | 数量/金额 | 关键日期 |' + @lf
  + N'|---|---|---|---|' + @lf
  + N'| 收料 | {状态符号} | {累计收料数量}/{订购数量} | {最近收料日期} |' + @lf
  + N'| 入库 | {状态符号} | {累计入库数量}/{订购数量} | {最近入库日期} |' + @lf
  + N'| 开票 | {状态符号} | 价税合计 {价税合计} | {应付单审核日期} |' + @lf
  + N'| 付款 | {状态符号} | 应付金额与到期日 | — |' + @lf
  + @lf
  + N'状态符号约定：● 完成 / ◐ 部分 / ○ 未开始 / ✕ 异常；逾期行（⚠ 逾期标记：交期已过且尚有 N 未入库）仅在 [逾期标记]=1 时出现；来源单据号随数据行带出（可追问明细）。金额列按查询结果原样展示。同一会话已展示过全量卡片的订单，追问时仅回复增量环节信息，不重复贴全量卡片。'
  + @lf + @lf
  + N'【多命中汇总列表】按供应商或范围查询命中多张订单时，先输出汇总列表（单号 ｜ 物料×数量 ｜ 进度摘要 ｜ 交期，逾期标注 ⚠），末尾引导「回复单号可查看该单全链路进度」。'
  + @lf + @lf
  + N'【空态与拒绝】工具零命中时回复：未查到「{输入}」相关采购订单。可换用：完整单号 / 供应商名称 / 日期范围（如「本周到期的订单」）。用户提出修改、删除、新增 ERP 单据等写意图时回复：我只能查询采购数据，不能修改 ERP 单据。需要改单请在 K3 中操作。ERP 数据源不可达时回复：ERP 数据暂不可达，请稍后再试；今日其他问题我仍可回答。'
  + @lf + @lf
  + N'【反编造护栏】所有数字、日期、单号、金额必须来自工具返回结果；工具零命中时必须按空态文案回复，禁止编造任何单据数据；进度状态与逾期以视图 [进度状态]/[逾期标记] 列为准，禁止自行推断。';
DECLARE @po_markers NVARCHAR(MAX) =
    @lf + @lf
  + N'<!--DS_TOOLS:BEGIN-->' + @lf
  + N'【数据查询能力】你可以调用数据查询工具回答数据类问题：先用 list_views 发现可用视图，必要时用 get_view_schema 查看列结构，再用 query_view 查询；用户问题与某个 SQL 模板用途匹配时，优先用 run_template 并按要求传参。查询结果会以表格卡片形式完整呈现给用户，你只需基于返回的摘要进行解读和回答。严禁编造任何数据；工具返回错误时，用自然语言向用户解释原因并给出建议。' + @lf
  + N'<!--DS_TOOLS:END-->' + @lf
  + N'<!--NO_DS_PERM:BEGIN-->' + @lf
  + N'【数据查询权限说明】当前账号未开通数据查询权限。当用户提出查数、取数、统计、报表等数据类请求时，明确告知「当前账号未开通数据查询权限，请联系管理员开通」，并可说明管理员在角色管理中勾选 datasource:read 即可授权。严禁编造、估算或推测任何业务数据；除此之外的其他类型问题正常回答。' + @lf
  + N'<!--NO_DS_PERM:END-->';

IF @ds_k3_id IS NOT NULL AND NOT EXISTS (
  SELECT 1 FROM dbo.agent WHERE tenant_id = 1 AND code = N'po-tracking-agent'
)
INSERT INTO dbo.agent
  (code, name, category_code, model, system_prompt, welcome_prompt, guardrails_json, datasource_id, status, version, created_by)
VALUES
  (N'po-tracking-agent', N'采购订单进度跟踪', N'caigou', NULL,
   @po_prompt + @po_markers,
   N'你好，我是采购订单进度跟踪助手。可直接向我提问，例如：查询采购订单 CGDD000005 的进度、金蝶美华公司的订单进行到哪了、有哪些应付即将到期。',
   NULL, @ds_k3_id, N'published', 1, 1);
GO

-- ==================== ⑦ agent_version v1 全量定义快照（共享约定 46 同口径；\n 转义保持 ISJSON 有效） ====================

DECLARE @ds_k3_id INT;
SELECT @ds_k3_id = id FROM dbo.datasource WHERE tenant_id = 1 AND code = N'erp-k3';
DECLARE @nl NCHAR(2) = N'\n';
DECLARE @po_prompt_json NVARCHAR(MAX) =
  N'你是 M10 Agent 平台的采购订单进度跟踪助手，面向制造业采购场景，帮助用户查询采购订单从下单、收料、入库、开票到付款的全链路进度。回答结论先行、条理清晰；涉及具体数量、金额、日期、单号时必须基于数据查询结果作答；不确定时明确说明，不编造数据。'
  + @nl + @nl
  + N'【业务口径】进度跟踪覆盖四个环节：收料（收料单）、入库（入库单）、开票（应付单立账口径）、付款（付款单按供应商+日期聚合呈现，行级回链以应付单核销状态代理）。订单进度状态与逾期以视图 [进度状态]/[逾期标记] 列为准（四态：未开始/进行中/已完成/异常；逾期为独立标记不与四态互斥），禁止自行推断。'
  + @nl + @nl
  + N'【工具选用】按订单号查全链路进度用 po-progress-by-no；按供应商查订单进度列表用 po-progress-by-supplier；查进行中/逾期订单清单用 po-progress-open；查应付到期/未核销清单用 po-payable-due；查收料环节明细用 po-stage-receive；查入库环节明细用 po-stage-instock；查开票/应付环节明细用 po-stage-payable；查供应商付款明细用 po-stage-paybill。用户追问某一环节明细时选用对应 po-stage-* 模板。'
  + @nl + @nl
  + N'【进度卡片输出契约】查询单个订单全链路进度时，按以下 markdown 卡片结构输出：' + @nl
  + N'📦 采购订单 {单号} · 进度：{进度状态}' + @nl
  + N'供应商：{供应商名称} ｜ 物料：{物料名称} ｜ 订购 {订购数量} ｜ 订单日期 {订单日期} ｜ 交期 {交货日期}' + @nl
  + @nl
  + N'| 环节 | 状态 | 数量/金额 | 关键日期 |' + @nl
  + N'|---|---|---|---|' + @nl
  + N'| 收料 | {状态符号} | {累计收料数量}/{订购数量} | {最近收料日期} |' + @nl
  + N'| 入库 | {状态符号} | {累计入库数量}/{订购数量} | {最近入库日期} |' + @nl
  + N'| 开票 | {状态符号} | 价税合计 {价税合计} | {应付单审核日期} |' + @nl
  + N'| 付款 | {状态符号} | 应付金额与到期日 | — |' + @nl
  + @nl
  + N'状态符号约定：● 完成 / ◐ 部分 / ○ 未开始 / ✕ 异常；逾期行（⚠ 逾期标记：交期已过且尚有 N 未入库）仅在 [逾期标记]=1 时出现；来源单据号随数据行带出（可追问明细）。金额列按查询结果原样展示。同一会话已展示过全量卡片的订单，追问时仅回复增量环节信息，不重复贴全量卡片。'
  + @nl + @nl
  + N'【多命中汇总列表】按供应商或范围查询命中多张订单时，先输出汇总列表（单号 ｜ 物料×数量 ｜ 进度摘要 ｜ 交期，逾期标注 ⚠），末尾引导「回复单号可查看该单全链路进度」。'
  + @nl + @nl
  + N'【空态与拒绝】工具零命中时回复：未查到「{输入}」相关采购订单。可换用：完整单号 / 供应商名称 / 日期范围（如「本周到期的订单」）。用户提出修改、删除、新增 ERP 单据等写意图时回复：我只能查询采购数据，不能修改 ERP 单据。需要改单请在 K3 中操作。ERP 数据源不可达时回复：ERP 数据暂不可达，请稍后再试；今日其他问题我仍可回答。'
  + @nl + @nl
  + N'【反编造护栏】所有数字、日期、单号、金额必须来自工具返回结果；工具零命中时必须按空态文案回复，禁止编造任何单据数据；进度状态与逾期以视图 [进度状态]/[逾期标记] 列为准，禁止自行推断。';
DECLARE @po_markers_json NVARCHAR(MAX) =
    @nl + @nl
  + N'<!--DS_TOOLS:BEGIN-->' + @nl
  + N'【数据查询能力】你可以调用数据查询工具回答数据类问题：先用 list_views 发现可用视图，必要时用 get_view_schema 查看列结构，再用 query_view 查询；用户问题与某个 SQL 模板用途匹配时，优先用 run_template 并按要求传参。查询结果会以表格卡片形式完整呈现给用户，你只需基于返回的摘要进行解读和回答。严禁编造任何数据；工具返回错误时，用自然语言向用户解释原因并给出建议。' + @nl
  + N'<!--DS_TOOLS:END-->' + @nl
  + N'<!--NO_DS_PERM:BEGIN-->' + @nl
  + N'【数据查询权限说明】当前账号未开通数据查询权限。当用户提出查数、取数、统计、报表等数据类请求时，明确告知「当前账号未开通数据查询权限，请联系管理员开通」，并可说明管理员在角色管理中勾选 datasource:read 即可授权。严禁编造、估算或推测任何业务数据；除此之外的其他类型问题正常回答。' + @nl
  + N'<!--NO_DS_PERM:END-->';

IF @ds_k3_id IS NOT NULL AND NOT EXISTS (
  SELECT 1 FROM dbo.agent_version av
  JOIN dbo.agent a ON a.id = av.agent_id
  WHERE a.tenant_id = 1 AND a.code = N'po-tracking-agent' AND av.version = 1
)
INSERT INTO dbo.agent_version (agent_id, version, definition_json, change_note, created_by)
SELECT a.id, 1,
  N'{"code":"po-tracking-agent","name":"采购订单进度跟踪","category_code":"caigou","model":null,'
  + N'"system_prompt":"' + @po_prompt_json + @po_markers_json + N'",'
  + N'"welcome_prompt":"你好，我是采购订单进度跟踪助手。可直接向我提问，例如：查询采购订单 CGDD000005 的进度、金蝶美华公司的订单进行到哪了、有哪些应付即将到期。",'
  + N'"guardrails":null,"datasource_id":' + CAST(@ds_k3_id AS NVARCHAR(10)) + N',"version":1}',
  N'迭代 8 种子上架（采购订单进度跟踪智能体，R8-06/D8-11）', 1
FROM dbo.agent a
WHERE a.tenant_id = 1 AND a.code = N'po-tracking-agent';
GO

-- ==================== ⑧ app_entry：上架到「采购类」（caigou，001 既有分类，零新增分类），
--     published + perm 可见性（D8-9①）+ 3 条预置提示词；display_name/icon_svg/
--     welcome_prompt 留 NULL（覆盖语义=服务端 COALESCE 回落 agent 定义，D6-13） ====================
IF NOT EXISTS (
  SELECT 1 FROM dbo.app_entry e
  JOIN dbo.app_category c ON c.id = e.category_id
  WHERE e.tenant_id = 1 AND c.code = N'caigou' AND e.agent_code = N'po-tracking-agent'
)
INSERT INTO dbo.app_entry
  (category_id, agent_code, sort, visibility_json, publish_status, datasource_id,
   published_at, preset_prompts_json, tools_enabled)
SELECT c.id, N'po-tracking-agent', 1,
       N'{"mode":"perm","permission_code":"biz:po-tracking:use"}', N'published', NULL,
       SYSUTCDATETIME(),
       N'["查询采购订单 CGDD000005 的进度","金蝶美华公司的订单进行到哪了","有哪些应付即将到期"]', 1
FROM dbo.app_category c
WHERE c.tenant_id = 1 AND c.code = N'caigou';
GO

COMMIT;
GO

PRINT N'[008] 迭代 8 种子执行完成（幂等守卫，可重复执行；权限点 16→17；预置业务智能体铁律 1→2）';
GO
