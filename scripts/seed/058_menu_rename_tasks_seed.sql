-- ============================================================================
-- M10 Agent 菜单改名种子（2.1.75 批次）
-- 背景：dev-tasks（/dev/tasks）实为「跨任务运行记录流水」只读页（009 接真页后
--       名未改），与构建组 dev-cron「定时任务」（真正的任务定义管理页）语义混淆。
--       用户拍板「只改名，不换组」。
-- 内容：app_menu.name + sys_i18n（menu/dev-tasks）zh-CN/en-US 三处同步；
--       补 dev-workitems 英文名（057 新菜单，_MENU_EN 同步收录）。
-- 口径：幂等（值已是目标则跳过）；本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
PRINT N'[058-SEED] 菜单改名开始执行…';
GO

IF EXISTS (SELECT 1 FROM dbo.app_menu WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-tasks' AND name <> N'任务运行记录')
BEGIN
  UPDATE dbo.app_menu SET name = N'任务运行记录', updated_at = SYSUTCDATETIME()
  WHERE tenant_id = 1 AND panel = N'dev' AND code = N'dev-tasks';
  PRINT N'[058-SEED] app_menu dev-tasks 改名：任务管理 → 任务运行记录';
END
ELSE
  PRINT N'[058-SEED] app_menu dev-tasks 已是目标名，跳过';
GO

IF EXISTS (SELECT 1 FROM dbo.sys_i18n WHERE tenant_id = 1 AND ns = N'menu' AND i18n_key = N'dev-tasks' AND locale = N'zh-CN' AND text <> N'任务运行记录')
BEGIN
  UPDATE dbo.sys_i18n SET text = N'任务运行记录', source = N'seed', updated_at = SYSUTCDATETIME()
  WHERE tenant_id = 1 AND ns = N'menu' AND i18n_key = N'dev-tasks' AND locale = N'zh-CN';
  PRINT N'[058-SEED] sys_i18n dev-tasks zh-CN 已更新';
END
GO

IF EXISTS (SELECT 1 FROM dbo.sys_i18n WHERE tenant_id = 1 AND ns = N'menu' AND i18n_key = N'dev-tasks' AND locale = N'en-US' AND text <> N'Task Run Records')
BEGIN
  UPDATE dbo.sys_i18n SET text = N'Task Run Records', source = N'seed', updated_at = SYSUTCDATETIME()
  WHERE tenant_id = 1 AND ns = N'menu' AND i18n_key = N'dev-tasks' AND locale = N'en-US';
  PRINT N'[058-SEED] sys_i18n dev-tasks en-US 已更新';
END
GO

IF NOT EXISTS (SELECT 1 FROM dbo.sys_i18n WHERE tenant_id = 1 AND ns = N'menu' AND i18n_key = N'dev-workitems' AND locale = N'en-US')
BEGIN
  INSERT INTO dbo.sys_i18n (tenant_id, ns, i18n_key, locale, text, source, updated_at)
  VALUES (1, N'menu', N'dev-workitems', N'en-US', N'Work Items & Admission', N'seed', SYSUTCDATETIME());
  PRINT N'[058-SEED] dev-workitems 英文名已补';
END
GO

-- dev-cron（构建组「定时任务」）英文名此前缺失，EN 界面露中文——一并补齐
IF NOT EXISTS (SELECT 1 FROM dbo.sys_i18n WHERE tenant_id = 1 AND ns = N'menu' AND i18n_key = N'dev-cron' AND locale = N'en-US')
BEGIN
  INSERT INTO dbo.sys_i18n (tenant_id, ns, i18n_key, locale, text, source, updated_at)
  VALUES (1, N'menu', N'dev-cron', N'en-US', N'Scheduled Tasks', N'seed', SYSUTCDATETIME());
  PRINT N'[058-SEED] dev-cron 英文名已补';
END
GO

PRINT N'[058-SEED] 完成。';
GO
