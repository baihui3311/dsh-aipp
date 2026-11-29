-- ============================================================
-- 038 企业应用业务分类改版（2026-09-21，附件《企业应用.xls》口径）
-- 1) 旧名改名（条目 category_id 不变即随改名并入新分类）：
--    计划类→计划控制 / 采购类→采购中心 / 生产类→制造中心 /
--    质量类→质量管理 / 仓储物流类→仓储中心 / 设备类→设备工程
-- 2) 按附件序号新增 10 个分类并全量重排 sort（通用类排末位 17）
-- 幂等：改名 UPDATE 天然幂等；新增 IF NOT EXISTS 守卫；sort 无条件重写
-- ============================================================

-- ---- 1. 改名（按 code 定位，保留 id 使条目自动并入） ----
UPDATE dbo.app_category SET name = N'计划控制', updated_at = SYSUTCDATETIME()
WHERE tenant_id = 1 AND code = N'jihua';
GO
UPDATE dbo.app_category SET name = N'采购中心', updated_at = SYSUTCDATETIME()
WHERE tenant_id = 1 AND code = N'caigou';
GO
UPDATE dbo.app_category SET name = N'制造中心', updated_at = SYSUTCDATETIME()
WHERE tenant_id = 1 AND code = N'shengchan';
GO
UPDATE dbo.app_category SET name = N'质量管理', updated_at = SYSUTCDATETIME()
WHERE tenant_id = 1 AND code = N'zhiliang';
GO
UPDATE dbo.app_category SET name = N'仓储中心', updated_at = SYSUTCDATETIME()
WHERE tenant_id = 1 AND code = N'cangchu';
GO
UPDATE dbo.app_category SET name = N'设备工程', updated_at = SYSUTCDATETIME()
WHERE tenant_id = 1 AND code = N'shebei';
GO

-- ---- 2. 新增 10 个分类 ----
IF NOT EXISTS (SELECT 1 FROM dbo.app_category WHERE tenant_id = 1 AND code = N'zongban')
INSERT INTO dbo.app_category (code, name, icon_svg, sort, enabled)
VALUES (N'zongban', N'总经办', N'<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>', 1, 1);
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_category WHERE tenant_id = 1 AND code = N'yanfa')
INSERT INTO dbo.app_category (code, name, icon_svg, sort, enabled)
VALUES (N'yanfa', N'研发中心', N'<path d="M9 3h6M10 3v6l-6 9a2 2 0 0 0 2 3h12a2 2 0 0 0 2-3l-6-9V3"/>', 2, 1);
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_category WHERE tenant_id = 1 AND code = N'caiwu')
INSERT INTO dbo.app_category (code, name, icon_svg, sort, enabled)
VALUES (N'caiwu', N'财务中心', N'<circle cx="12" cy="12" r="9"/><path d="M12 7v10M8.5 9.5L12 13l3.5-3.5M9 15h6"/>', 3, 1);
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_category WHERE tenant_id = 1 AND code = N'yingxiao')
INSERT INTO dbo.app_category (code, name, icon_svg, sort, enabled)
VALUES (N'yingxiao', N'营销中心', N'<path d="M3 10v4h3l8 5V5l-8 5H3z"/><path d="M17.5 9a4.5 4.5 0 0 1 0 6"/>', 4, 1);
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_category WHERE tenant_id = 1 AND code = N'shangwu')
INSERT INTO dbo.app_category (code, name, icon_svg, sort, enabled)
VALUES (N'shangwu', N'商务中心', N'<rect x="3" y="8" width="18" height="12" rx="2"/><path d="M9 8V6a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2v2"/><path d="M8 13h8M8 17h5"/>', 5, 1);
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_category WHERE tenant_id = 1 AND code = N'tixi')
INSERT INTO dbo.app_category (code, name, icon_svg, sort, enabled)
VALUES (N'tixi', N'体系内控', N'<rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 4V3h6v1M9 13l2 2 4-4"/>', 7, 1);
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_category WHERE tenant_id = 1 AND code = N'xingzheng')
INSERT INTO dbo.app_category (code, name, icon_svg, sort, enabled)
VALUES (N'xingzheng', N'行政中心', N'<rect x="5" y="3" width="14" height="18"/><path d="M9 7h2M13 7h2M9 11h2M13 11h2M9 15h2M13 15h2M10 21v-3h4v3"/>', 13, 1);
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_category WHERE tenant_id = 1 AND code = N'renli')
INSERT INTO dbo.app_category (code, name, icon_svg, sort, enabled)
VALUES (N'renli', N'人力中心', N'<circle cx="9" cy="8" r="3"/><path d="M3 20a6 6 0 0 1 12 0"/><circle cx="17" cy="9" r="2.5"/><path d="M15.5 14.5A5 5 0 0 1 21 19"/>', 14, 1);
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_category WHERE tenant_id = 1 AND code = N'pingtai')
INSERT INTO dbo.app_category (code, name, icon_svg, sort, enabled)
VALUES (N'pingtai', N'平台运营', N'<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18M9 9v12"/>', 15, 1);
GO
IF NOT EXISTS (SELECT 1 FROM dbo.app_category WHERE tenant_id = 1 AND code = N'xinxi')
INSERT INTO dbo.app_category (code, name, icon_svg, sort, enabled)
VALUES (N'xinxi', N'信息中心', N'<rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/><path d="M7 7.5h.01M7 16.5h.01"/>', 16, 1);
GO

-- ---- 3. 全量重排 sort（附件序号 1~17；ai-brain 组独立渲染不参与） ----
UPDATE dbo.app_category SET sort = 1,  updated_at = SYSUTCDATETIME() WHERE tenant_id = 1 AND code = N'zongban';
GO
UPDATE dbo.app_category SET sort = 2,  updated_at = SYSUTCDATETIME() WHERE tenant_id = 1 AND code = N'yanfa';
GO
UPDATE dbo.app_category SET sort = 3,  updated_at = SYSUTCDATETIME() WHERE tenant_id = 1 AND code = N'caiwu';
GO
UPDATE dbo.app_category SET sort = 4,  updated_at = SYSUTCDATETIME() WHERE tenant_id = 1 AND code = N'yingxiao';
GO
UPDATE dbo.app_category SET sort = 5,  updated_at = SYSUTCDATETIME() WHERE tenant_id = 1 AND code = N'shangwu';
GO
UPDATE dbo.app_category SET sort = 6,  updated_at = SYSUTCDATETIME() WHERE tenant_id = 1 AND code = N'jihua';
GO
UPDATE dbo.app_category SET sort = 7,  updated_at = SYSUTCDATETIME() WHERE tenant_id = 1 AND code = N'tixi';
GO
UPDATE dbo.app_category SET sort = 8,  updated_at = SYSUTCDATETIME() WHERE tenant_id = 1 AND code = N'caigou';
GO
UPDATE dbo.app_category SET sort = 9,  updated_at = SYSUTCDATETIME() WHERE tenant_id = 1 AND code = N'shengchan';
GO
UPDATE dbo.app_category SET sort = 10, updated_at = SYSUTCDATETIME() WHERE tenant_id = 1 AND code = N'zhiliang';
GO
UPDATE dbo.app_category SET sort = 11, updated_at = SYSUTCDATETIME() WHERE tenant_id = 1 AND code = N'cangchu';
GO
UPDATE dbo.app_category SET sort = 12, updated_at = SYSUTCDATETIME() WHERE tenant_id = 1 AND code = N'shebei';
GO
UPDATE dbo.app_category SET sort = 13, updated_at = SYSUTCDATETIME() WHERE tenant_id = 1 AND code = N'xingzheng';
GO
UPDATE dbo.app_category SET sort = 14, updated_at = SYSUTCDATETIME() WHERE tenant_id = 1 AND code = N'renli';
GO
UPDATE dbo.app_category SET sort = 15, updated_at = SYSUTCDATETIME() WHERE tenant_id = 1 AND code = N'pingtai';
GO
UPDATE dbo.app_category SET sort = 16, updated_at = SYSUTCDATETIME() WHERE tenant_id = 1 AND code = N'xinxi';
GO
UPDATE dbo.app_category SET sort = 17, updated_at = SYSUTCDATETIME() WHERE tenant_id = 1 AND code = N'general';
GO
