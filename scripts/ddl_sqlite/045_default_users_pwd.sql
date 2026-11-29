UPDATE sys_user
SET must_change_pwd = 0,
    pwd_changed_at = CURRENT_TIMESTAMP
WHERE tenant_id = 1
  AND username IN ('admin', 'demo')
  AND (must_change_pwd <> 0 OR pwd_changed_at IS NULL);
