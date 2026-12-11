INSERT INTO admission_rule (tenant_id, kind, name, match_json, mode, priority, enabled) SELECT 1, 'biz_alert', '预警默认观察', NULL, 'observe', 100, 1 WHERE NOT EXISTS (SELECT 1 FROM admission_rule
  WHERE tenant_id = 1 AND kind = 'biz_alert' AND name = '预警默认观察');
