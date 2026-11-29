-- ============================================================================
-- M10 Agent 系统默认用户免首登改密种子（045）
-- 需求：admin / demo 为系统默认用户，首次登录强制改密对这两个用户不生效
-- 动作：
--   ① admin/demo must_change_pwd 置 0（已有库修正；appuser 业务模板用户保持强改密不变）
--   ② pwd_changed_at 置 now——防止密码有效期策略（D5-4③ 动态推导）把旗重新置位
-- 口径：按 username 定位幂等；仅覆盖系统默认两账号，其余用户不受影响
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================

UPDATE dbo.sys_user
SET must_change_pwd = 0,
    pwd_changed_at = SYSUTCDATETIME()
WHERE tenant_id = 1
  AND username IN (N'admin', N'demo')
  AND (must_change_pwd <> 0 OR pwd_changed_at IS NULL);

IF @@ROWCOUNT > 0
  PRINT N'[045] admin/demo 已免首登强改密（must_change_pwd=0，pwd_changed_at=now）';
ELSE
  PRINT N'[045] 跳过：admin/demo 已是免改密状态（幂等）';

PRINT N'[045] 系统默认用户免首登改密种子执行完毕（幂等，可重复执行）';
GO
