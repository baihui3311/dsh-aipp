INSERT INTO sync_scheme (tenant_id, code, name, description, source_type, built_in, enabled) SELECT 1, 'm10cloud', '本地 M10 CLOUD 用户',
          '内置方案：本机 M10 CLOUD 业务账套库（M10CloudBH）T_SEC_USER → 平台用户（须与本平台同 SQL Server 实例）',
          'm10cloud', 1, 1 WHERE NOT EXISTS (SELECT 1 FROM sync_scheme WHERE tenant_id = 1 AND code = 'm10cloud');
