INSERT INTO sync_dataperm_scheme (tenant_id, code, name, description, source_type, built_in, enabled) SELECT 1, 'm10cloud', 'M10 CLOUD 数据权限',
          '内置方案：本机 M10 CLOUD 业务账套库（M10CloudBH）授权派生（功能授权页面/取数 SQL → 每用户可查表与输出字段）',
          'm10cloud', 1, 1 WHERE NOT EXISTS (SELECT 1 FROM sync_dataperm_scheme WHERE tenant_id = 1 AND code = 'm10cloud');
