-- sys_i18n 仅存在于 Python 迁移库：Node 纯建库链路补存根（真表已存在时本句为空操作），
-- 否则下方 UPDATE 因表缺失令整个文件失败（0.1.33 修复「no such table: sys_i18n」）
CREATE TABLE IF NOT EXISTS sys_i18n (
  id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INTEGER NOT NULL DEFAULT 1,
  ns TEXT NOT NULL, i18n_key TEXT NOT NULL, locale TEXT NOT NULL,
  text TEXT, source TEXT, updated_at TEXT
);
UPDATE app_menu SET name = '任务运行记录', updated_at = CURRENT_TIMESTAMP
  WHERE tenant_id = 1 AND panel = 'dev' AND code = 'dev-tasks';
UPDATE sys_i18n SET text = '任务运行记录', source = 'seed', updated_at = CURRENT_TIMESTAMP
  WHERE tenant_id = 1 AND ns = 'menu' AND i18n_key = 'dev-tasks' AND locale = 'zh-CN';
UPDATE sys_i18n SET text = 'Task Run Records', source = 'seed', updated_at = CURRENT_TIMESTAMP
  WHERE tenant_id = 1 AND ns = 'menu' AND i18n_key = 'dev-tasks' AND locale = 'en-US';
INSERT INTO sys_i18n (tenant_id, ns, i18n_key, locale, text, source, updated_at) SELECT 1, 'menu', 'dev-workitems', 'en-US', 'Work Items & Admission', 'seed', CURRENT_TIMESTAMP WHERE NOT EXISTS (SELECT 1 FROM sys_i18n WHERE tenant_id = 1 AND ns = 'menu' AND i18n_key = 'dev-workitems' AND locale = 'en-US');
INSERT INTO sys_i18n (tenant_id, ns, i18n_key, locale, text, source, updated_at) SELECT 1, 'menu', 'dev-cron', 'en-US', 'Scheduled Tasks', 'seed', CURRENT_TIMESTAMP WHERE NOT EXISTS (SELECT 1 FROM sys_i18n WHERE tenant_id = 1 AND ns = 'menu' AND i18n_key = 'dev-cron' AND locale = 'en-US');
