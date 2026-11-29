-- ============================================================================
-- M10 Agent 迭代 10 种子（对应《任务分解-迭代10》§6 全量，纯数据种子零 DDL）
-- 内容：① 11 新权限点（17→28：10 管理点 + 1 示例技能使用点；
--         ※ §6 标题「10 新点 17→27」与其枚举 5+5+1=11 算术不符——菜单归位/模块闸
--         引用全部 10 管理点不可裁剪，按枚举执行，总数=28，check_seed 断言同口径）
--         P0 档 5 个 org:manage/skill:manage/command:confirm/mcp:manage/config:manage；
--         P1 档 5 个 apikey:manage/plugin:manage/expert:manage/scope:manage/model:manage；
--         使用点 skill:iter10-demo-skill:use；全部六值域内不新增类型）
--       ② r_admin 授权块（同 001 C 节 CROSS JOIN + NOT EXISTS 口径，17→28 自动覆盖）
--       ③ r_user 显式授权 {skill:iter10-demo-skill:use}
--         （2026-10-03 口径：业务用户只持企业应用态权限，command:confirm 收归
--          r_admin——受控写命令属开发态能力，r_user 默认不授予）
--         （演示需要，授予只进种子不进代码，N7；r_app_user 零新点）
--       ④ 菜单归位（D10-23）：6 行 UPDATE permission_code
--         （sys-orgs→org:manage、dev-skills→skill:manage、dev-commands→command:confirm、
--          dev-mcp→mcp:manage、dev-plugins→plugin:manage、dev-apikeys→apikey:manage）
--         + 3 行 INSERT（sys-config 系统设置 sys/sort=5、dev-experts 专家中心 dev/sort=8、
--          dev-models 模型通道 dev/sort=9；icon_svg 复用既有图标库同类项：
--          设置=security 系 / 专家=agents 系 / 通道=datasource 系，禁新造 SVG）
--       ④b 菜单提权（2026-09-05 任务运行记录中心接真页）：dev-tasks menu:dev→task:manage
--         （/dev/tasks 由占位页升级为跨任务运行记录中心，挂 task:manage 对齐 dev-cron 口径：
--          demo 不再可见，r_admin 已持有 task:manage 零授权动作）
--       ⑤ sys_config 首批 4 KV（command.confirm_expire_hours='24' int /
--         data_scope.enforce='off' string（预留本期不消费，D10-4）/
--         skill.upload_max_mb='20' int / skill.zip_max_entries='200' int）
--       ⑥ demo_write_target 示例 2 行（MO-DEMO-001 qty=10 / MO-DEMO-002 qty=20，
--         「沙箱演示数据」备注；场景白名单=代码注册表 D10-24，种子不注册场景）
--       ⑦ 演示组织树 sys_dept 3 行（demo-root 演示公司 leader_user_id=1
--         + demo-cg 采购部 / demo-sc 生产部；仅建树不挂人——demo 挂接走验收脚本非种子）
--       ⑧ 范围列映射登记（D10-15）：dbo.v_agent_po_receive（erp-k3）
--         登记 scope_column_json={"stock":"仓库"}（T01 spike 定案）；
--         dbo.v_agent_po_instock 补登记同值（D10-13b 主理人裁定：po_receive [仓库] 列
--         实测全 NULL，双登记使行级过滤演示有效；T01 报告本列 po_instock 为备选登记）；
--         v_agent_receive_tracking 不登记（check_seed 回归断言）。
--         ※ 定位口径：按 ds.code+dv.view_name 定位（v3 修复，不再硬编码开发库 IDENTITY id）
--       ⑨ demo 数据范围演示绑定（user_data_scope：demo×erp-k3×stock×仓库值集——
--         演示过滤效果，A1② 素材；仅 demo 账号，admin 不绑。
--         ※ 取值说明：登记视图 v_agent_po_receive [仓库] 列 T01/T02 实测全 NULL，
--         值集取同数据源（erp-k3）v_agent_po_instock [仓库] 列实测 7 值全集——
--         同 [仓库] 语义列、同数据源仓库域；2026-09-02 实测留证）
-- 执行：scripts/init_db.py 在 009 DDL 之后执行（pyodbc 按 GO 分批）；
--       全部幂等守卫；不动 001~008 任何语句与既有种子数据；不产生审计行（001~008 同口径）
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
-- 连接级 SET 显式固定（app_menu/datasource_view 等表带筛选索引，UPDATE 要求
-- QUOTED_IDENTIFIER/ANSI_NULLS 正确设置；sqlcmd -f 65001 下默认值实测不满足，错误 1934）
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
PRINT N'[009] 迭代 10 种子开始执行（11 权限点 + 双角色授权 + 菜单归位 6 UPDATE + dev-tasks 提权 1 UPDATE/3 INSERT + sys_config 4 KV + demo_write_target 2 行 + 演示组织树 3 行 + 范围列登记 + demo 演示范围绑定）…';
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

-- ==================== ① 11 新权限点（六值域内不新增类型，§6 ①②③） ====================

-- ---- P0 档 5 个 ----
IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'org:manage')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'org:manage', N'组织架构-管理', N'menu', NULL,
        N'迭代 10：组织架构模块管理点（R10-01；部门树增删改/移动/停用/删除保护全挂本点）');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'skill:manage')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'skill:manage', N'技能-管理', N'skill', NULL,
        N'迭代 10：技能包模块管理点（R10-03；上传/审查/启停/删除全挂本点）');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'command:confirm')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'command:confirm', N'受控命令-确认', N'write', NULL,
        N'迭代 10：受控写命令确认点（R10-07；确认卡片执行写操作的闸门）');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'mcp:manage')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'mcp:manage', N'MCP 服务器-管理', N'datasource', NULL,
        N'迭代 10：MCP 服务器模块管理点（R10-10；族归位 datasource，PRD §5）');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'config:manage')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'config:manage', N'系统设置-管理', N'menu', NULL,
        N'迭代 10：系统设置模块管理点（R10-09；sys_config KV 读写全挂本点）');
GO

-- ---- P1 档 5 个 ----
IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'apikey:manage')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'apikey:manage', N'API 密钥-管理', N'menu', NULL,
        N'迭代 10：API 密钥模块管理点（R10-14 P1；签发/吊销/scope 配置全挂本点）');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'plugin:manage')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'plugin:manage', N'插件-管理', N'skill', NULL,
        N'迭代 10：插件模块管理点（R10-15 P1；安装/启停/卸载全挂本点）');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'expert:manage')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'expert:manage', N'专家中心-管理', N'agent', NULL,
        N'迭代 10：专家中心模块管理点（R10-16 P1；SOUL 卡/技能挂载/通道指定全挂本点）');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'scope:manage')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'scope:manage', N'数据范围-管理', N'menu', NULL,
        N'迭代 10：数据范围模块管理点（R10-22 P1；用户范围绑定/范围列登记全挂本点）');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'model:manage')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'model:manage', N'模型通道-管理', N'menu', NULL,
        N'迭代 10：模型通道模块管理点（R10-23 P1；通道增删改/默认指定/连通测试全挂本点）');
GO

-- ---- 示例技能使用点（技能粒度使用点传统，PRD §5） ----
IF NOT EXISTS (SELECT 1 FROM dbo.sys_permission WHERE code = N'skill:iter10-demo-skill:use')
INSERT INTO dbo.sys_permission (code, name, type, parent_id, description)
VALUES (N'skill:iter10-demo-skill:use', N'演示报工助手-使用', N'skill', NULL,
        N'迭代 10：示例技能「演示报工助手」使用点（技能粒度使用点传统；对话 @唤起/技能注入闸）');
GO

-- ==================== ② r_admin 授权块（同 001 C 节口径，新点自动覆盖 17→28） ====================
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

-- ==================== ③ r_user 显式授权（演示需要，N7；r_app_user 零新点） ====================
-- 2026-10-03：command:confirm 从 r_user 收回（业务用户只持企业应用态权限）

INSERT INTO dbo.sys_role_permission (role_id, permission_id)
SELECT r.id, p.id
FROM dbo.sys_role r
JOIN dbo.sys_permission p ON p.code IN (N'skill:iter10-demo-skill:use')
WHERE r.tenant_id = 1 AND r.code = N'r_user'
  AND NOT EXISTS (
    SELECT 1 FROM dbo.sys_role_permission rp
    WHERE rp.role_id = r.id AND rp.permission_id = p.id
  );
GO

-- ==================== ④ 菜单归位（D10-23）：6 行 UPDATE + 3 行 INSERT ====================

-- ---- 4-1 UPDATE 归位 6 行（按 code 定位幂等，仅改 permission_code） ----
UPDATE dbo.app_menu SET permission_code = N'org:manage'
WHERE tenant_id = 1 AND panel = N'sys' AND code = N'sys-orgs' AND permission_code <> N'org:manage';
GO
UPDATE dbo.app_menu SET permission_code = N'skill:manage'
WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-skills' AND permission_code <> N'skill:manage';
GO
UPDATE dbo.app_menu SET permission_code = N'command:confirm'
WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-commands' AND permission_code <> N'command:confirm';
GO
UPDATE dbo.app_menu SET permission_code = N'mcp:manage'
WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-mcp' AND permission_code <> N'mcp:manage';
GO
UPDATE dbo.app_menu SET permission_code = N'plugin:manage'
WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-plugins' AND permission_code <> N'plugin:manage';
GO
UPDATE dbo.app_menu SET permission_code = N'apikey:manage'
WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-apikeys' AND permission_code <> N'apikey:manage';
GO
-- ④b dev-tasks：permission_code menu:dev → task:manage（任务运行记录中心接真页，
--     对齐 dev-cron 口径：数据范围=本人，demo 无 task:manage 自然不可见）
UPDATE dbo.app_menu SET permission_code = N'task:manage'
WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-tasks' AND permission_code <> N'task:manage';
GO

-- ---- 4-2 INSERT 3 行（icon_svg 复用既有图标库同类项：设置=security 系 / 专家=agents 系 / 通道=datasource 系） ----
IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'sys' AND code = N'sys-config')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'sys', N'sys-config', N'系统设置',
  N'<path d="M12 2l8 4v6c0 5-3.5 8-8 10-4.5-2-8-5-8-10V6l8-4z"/>',
  N'/sys/config', 1, 5, NULL, N'config:manage');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-experts')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'dev', N'dev-experts', N'专家中心',
  N'<circle cx="12" cy="8" r="4"/><path d="M4 20c0-4 4-6 8-6s8 2 8 6"/>',
  N'/dev/experts', 1, 8, NULL, N'expert:manage');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-models')
INSERT INTO dbo.app_menu (panel, code, name, icon_svg, route, section, sort, badge_source, permission_code)
VALUES (N'dev', N'dev-models', N'模型通道',
  N'<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>',
  N'/dev/models', 1, 9, NULL, N'model:manage');
GO

-- ==================== ⑤ sys_config 首批 4 KV（R10-09；消费方见描述） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.sys_config WHERE tenant_id = 1 AND group_code = N'command' AND cfg_key = N'command.confirm_expire_hours')
INSERT INTO dbo.sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by)
VALUES (N'command', N'command.confirm_expire_hours', N'24', N'int',
        N'待确认命令超时小时数（消费方=command_service.expire_stale_drafts）', 1);
GO
IF NOT EXISTS (SELECT 1 FROM dbo.sys_config WHERE tenant_id = 1 AND group_code = N'scope' AND cfg_key = N'data_scope.enforce')
INSERT INTO dbo.sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by)
VALUES (N'scope', N'data_scope.enforce', N'off', N'string',
        N'行级过滤总开关（预留，本期不消费——行为=绑定即过滤，D10-4）', 1);
GO
IF NOT EXISTS (SELECT 1 FROM dbo.sys_config WHERE tenant_id = 1 AND group_code = N'skill' AND cfg_key = N'skill.upload_max_mb')
INSERT INTO dbo.sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by)
VALUES (N'skill', N'skill.upload_max_mb', N'20', N'int',
        N'技能包上传大小上限 MB（消费方=skill_package）', 1);
GO
IF NOT EXISTS (SELECT 1 FROM dbo.sys_config WHERE tenant_id = 1 AND group_code = N'skill' AND cfg_key = N'skill.zip_max_entries')
INSERT INTO dbo.sys_config (group_code, cfg_key, cfg_value, value_type, description, updated_by)
VALUES (N'skill', N'skill.zip_max_entries', N'200', N'int',
        N'技能包条目数上限（消费方=skill_package）', 1);
GO

-- ==================== ⑥ demo_write_target 示例 2 行（沙箱演示写目标，R10-08） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.demo_write_target WHERE tenant_id = 1 AND work_order_no = N'MO-DEMO-001')
INSERT INTO dbo.demo_write_target (work_order_no, qty, remark, created_by)
VALUES (N'MO-DEMO-001', 10, N'沙箱演示数据（迭代 10 受控写命令演示场景 demo.report_write 目标行）', 1);
GO
IF NOT EXISTS (SELECT 1 FROM dbo.demo_write_target WHERE tenant_id = 1 AND work_order_no = N'MO-DEMO-002')
INSERT INTO dbo.demo_write_target (work_order_no, qty, remark, created_by)
VALUES (N'MO-DEMO-002', 20, N'沙箱演示数据（迭代 10 受控写命令演示场景 demo.report_write 目标行）', 1);
GO

-- ==================== ⑦ 演示组织树 sys_dept 3 行（仅建树不挂人，§6 演示组织树） ====================

IF NOT EXISTS (SELECT 1 FROM dbo.sys_dept WHERE tenant_id = 1 AND code = N'demo-root')
INSERT INTO dbo.sys_dept (parent_id, code, name, sort, leader_user_id, status)
VALUES (NULL, N'demo-root', N'演示公司', 0, 1, N'active');
GO
IF NOT EXISTS (SELECT 1 FROM dbo.sys_dept WHERE tenant_id = 1 AND code = N'demo-cg')
INSERT INTO dbo.sys_dept (parent_id, code, name, sort, leader_user_id, status)
SELECT d.id, N'demo-cg', N'采购部', 1, NULL, N'active'
FROM dbo.sys_dept d
WHERE d.tenant_id = 1 AND d.code = N'demo-root';
GO
IF NOT EXISTS (SELECT 1 FROM dbo.sys_dept WHERE tenant_id = 1 AND code = N'demo-sc')
INSERT INTO dbo.sys_dept (parent_id, code, name, sort, leader_user_id, status)
SELECT d.id, N'demo-sc', N'生产部', 2, NULL, N'active'
FROM dbo.sys_dept d
WHERE d.tenant_id = 1 AND d.code = N'demo-root';
GO

-- ==================== ⑧ 范围列映射登记（D10-15；T01 spike 定案：po_receive 登记 {"stock":"仓库"}） ====================
-- v_agent_receive_tracking（erp-main）不登记——check_seed 回归断言；
-- v_agent_po_instock 补登记（D10-13b 主理人裁定：po_receive [仓库] 列实测全 NULL，行级过滤演示
-- 注入必零行无效；po_instock 有 7 非空仓库值但未登记则零改写也无效 → 双登记，T01 报告本列其为备选）
-- ※ 定位口径（v3 修复）：按 ds.code + dv.view_name 定位，不再硬编码 IDENTITY id——
--   开发库历史 id（1319/1320）在全新部署库从 1 起算，硬编码会导致 UPDATE 静默 0 行、自检必 FAIL。
UPDATE dv SET scope_column_json = N'{"stock":"仓库"}'
FROM dbo.datasource_view dv
JOIN dbo.datasource ds ON ds.id = dv.datasource_id
WHERE ds.tenant_id = 1 AND ds.code = N'erp-k3'
  AND dv.view_name = N'dbo.v_agent_po_receive'
  AND (dv.scope_column_json IS NULL OR dv.scope_column_json <> N'{"stock":"仓库"}');
GO

-- ⑧+ D10-13b：po_instock 补登记（幂等写法同 po_receive）
UPDATE dv SET scope_column_json = N'{"stock":"仓库"}'
FROM dbo.datasource_view dv
JOIN dbo.datasource ds ON ds.id = dv.datasource_id
WHERE ds.tenant_id = 1 AND ds.code = N'erp-k3'
  AND dv.view_name = N'dbo.v_agent_po_instock'
  AND (dv.scope_column_json IS NULL OR dv.scope_column_json <> N'{"stock":"仓库"}');
GO

-- ==================== ⑨ demo 数据范围演示绑定（user_data_scope：demo×erp-k3×stock；仅 demo，admin 不绑） ====================
-- 值集=erp-k3 数据源仓库域实测 7 值（v_agent_po_instock [仓库] 列 2026-09-02 实测；
-- 登记视图 v_agent_po_receive [仓库] 列实测全 NULL，见文件头 ※ 取值说明）
DECLARE @ds_k3_id INT;
SELECT @ds_k3_id = id FROM dbo.datasource WHERE tenant_id = 1 AND code = N'erp-k3';
DECLARE @demo_uid INT;
SELECT @demo_uid = id FROM dbo.sys_user WHERE tenant_id = 1 AND username = N'demo';
IF @ds_k3_id IS NULL OR @demo_uid IS NULL
  PRINT N'[009] 警告：erp-k3 数据源或 demo 用户不存在（init_db 编排顺序异常？），⑨ 跳过';
IF @ds_k3_id IS NOT NULL AND @demo_uid IS NOT NULL AND NOT EXISTS (
  SELECT 1 FROM dbo.user_data_scope
  WHERE tenant_id = 1 AND user_id = @demo_uid AND datasource_id = @ds_k3_id AND scope_type = N'stock'
)
INSERT INTO dbo.user_data_scope (user_id, datasource_id, scope_type, scope_json, created_by)
VALUES (@demo_uid, @ds_k3_id, N'stock',
        N'["平板成品仓","平板原料仓","手机半成品仓","手机车间仓","手机成品仓","手机原料仓","销售总仓"]', 1);
GO

COMMIT;
GO

PRINT N'[009] 迭代 10 种子执行完成（幂等守卫，可重复执行；权限点 17→28；菜单 sys 4→5 / dev 15→17）';
GO
