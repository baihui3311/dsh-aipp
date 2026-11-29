"""安全策略服务（迭代 5 / D5-1~D5-4，契约 7.4）：策略读取/更新/密码校验单点真值。

口径（共享约定 31/32）：
- 策略单行表 security_policy（tenant_id=1），读写一律经本服务，禁各 service 直连表
- get_policy = 进程内 TTL 读穿缓存（TTL=settings.security_policy_cache_ttl_seconds，
  默认 60s，D5-1）：命中且未过期直接返回瞬态快照；否则单行 SELECT 回填。
  缓存物为「瞬态快照」而非会话内 ORM 对象——跨请求持有无 DetachedInstanceError 风险
  （单进程多线程下的良性竞态=最坏多读穿一次，书面记录可接受）
- update_policy 写库成功后本进程即刻刷新缓存（保存即生效，A1③ 同进程断言路径；
  多 worker 最坏 60s 收敛，D5-1 书面记录）
- 策略行缺失兜底：返回 settings 常量构造的默认瞬态对象（不落库），认证链路永不被
  配置面故障阻断（D5-1/D5-3；settings 常量仅作种子默认与兜底，勿删）
- validate_password(db, pwd) 为密码校验唯一入口（建用户/改密/admin 重置三处统一）；
  违反 → BizError 40001，文案由策略行动态拼句（禁硬编码「8 位」类常量进 message）
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any, Dict, Optional, Tuple

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import utcnow
from app.core.errors import BizCode, BizError
from app.models.security import SecurityPolicy
from app.schemas.common import iso_z
from app.schemas.security import PolicyIn
from app.services.audit_service import write_audit

logger = logging.getLogger(__name__)

_TENANT_ID = 1  # 单行语义：应用层只读写 tenant_id=1 一行（005 DDL §5.1）

# PUT 全字段替换允许写入的字段（purge_last_run_at/updated_by/updated_at 不接受写入，
# schemas.PolicyIn extra='forbid' 已在入口拦截；本清单为服务层第二道口径）
_UPDATE_FIELDS = (
    "pwd_min_length",
    "pwd_require_upper",
    "pwd_require_lower",
    "pwd_require_digit",
    "pwd_history_count",
    "pwd_expire_days",
    "login_fail_threshold",
    "login_lock_seconds",
    "session_retention_days",
)

# 进程内 TTL 读穿缓存（D5-1）：(瞬态快照, 回填时刻 monotonic 秒)
_policy_cache: Optional[Tuple[SecurityPolicy, float]] = None


def _snapshot(row: SecurityPolicy) -> SecurityPolicy:
    """库行 → 瞬态快照（不绑定任何会话，跨请求缓存安全）。"""
    return SecurityPolicy(
        tenant_id=row.tenant_id,
        pwd_min_length=row.pwd_min_length,
        pwd_require_upper=bool(row.pwd_require_upper),
        pwd_require_lower=bool(row.pwd_require_lower),
        pwd_require_digit=bool(row.pwd_require_digit),
        pwd_history_count=row.pwd_history_count,
        pwd_expire_days=row.pwd_expire_days,
        login_fail_threshold=row.login_fail_threshold,
        login_lock_seconds=row.login_lock_seconds,
        session_retention_days=row.session_retention_days,
        purge_last_run_at=row.purge_last_run_at,
        updated_by=row.updated_by,
        updated_at=row.updated_at,
    )


def _fallback_policy() -> SecurityPolicy:
    """策略行缺失兜底（D5-1/D5-3）：settings 常量构造默认瞬态对象，不落库。

    默认值与 005 种子默认行完全一致（8 位/✓✓✓/0/0/5 次/600s/30 天），
    保证认证链路在配置面故障下行为不漂移、永不被阻断。
    """
    return SecurityPolicy(
        tenant_id=_TENANT_ID,
        pwd_min_length=8,
        pwd_require_upper=True,
        pwd_require_lower=True,
        pwd_require_digit=True,
        pwd_history_count=0,
        pwd_expire_days=0,
        login_fail_threshold=settings.login_fail_lock_threshold,  # 【兜底/种子默认】
        login_lock_seconds=settings.login_lock_seconds,           # 【兜底/种子默认】
        session_retention_days=30,
        purge_last_run_at=None,
        updated_by=None,
        updated_at=utcnow(),
    )


def get_policy(db: Session) -> SecurityPolicy:
    """读取策略行（TTL 读穿缓存）。返回瞬态快照，调用方不得直接改库写回。"""
    global _policy_cache
    now = time.monotonic()
    if _policy_cache is not None:
        cached, cached_at = _policy_cache
        if now - cached_at < settings.security_policy_cache_ttl_seconds:
            return cached
    row = db.get(SecurityPolicy, _TENANT_ID)
    snapshot = _snapshot(row) if row is not None else _fallback_policy()
    if row is None:
        logger.error("security_policy 策略行缺失，按 settings 兜底默认值运行（不落库）")
    _policy_cache = (snapshot, now)
    return snapshot


def reset_cache() -> None:
    """清空进程内缓存（测试夹具/清理回写后用：策略行被 SQL 直改后强制读穿）。"""
    global _policy_cache
    _policy_cache = None


def _refresh_cache(row: SecurityPolicy) -> None:
    """写后即刻刷新本进程缓存（D5-1：保存即生效，不等 TTL）。"""
    global _policy_cache
    _policy_cache = (_snapshot(row), time.monotonic())


def policy_out(policy: SecurityPolicy) -> Dict[str, Any]:
    """策略对象输出（契约 7.4 GET/PUT 响应 data；时间字段 ISO 8601 带 Z）。"""
    return {
        "pwd_min_length": policy.pwd_min_length,
        "pwd_require_upper": bool(policy.pwd_require_upper),
        "pwd_require_lower": bool(policy.pwd_require_lower),
        "pwd_require_digit": bool(policy.pwd_require_digit),
        "pwd_history_count": policy.pwd_history_count,
        "pwd_expire_days": policy.pwd_expire_days,
        "login_fail_threshold": policy.login_fail_threshold,
        "login_lock_seconds": policy.login_lock_seconds,
        "session_retention_days": policy.session_retention_days,
        "purge_last_run_at": iso_z(policy.purge_last_run_at),
        "updated_at": iso_z(policy.updated_at),
        "updated_by": policy.updated_by,
    }


def get_policy_out(db: Session) -> Dict[str, Any]:
    """GET /security/policy 响应 data。"""
    return policy_out(get_policy(db))


def update_policy(
    db: Session, payload: PolicyIn, operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    """全字段替换策略（PUT /security/policy）。

    处理序列：行加载（缺失则按默认行补建，稳健口径）→ 逐字段比对生成
    changes={字段:{before,after}}（仅实际变更字段）→ 写库 + policy.update 审计
    （detail 仅前后值摘要，不含任何敏感内容）→ commit → 本进程缓存即刻刷新
    → 返回更新后全量。
    """
    row = db.get(SecurityPolicy, _TENANT_ID)
    if row is None:
        logger.error("security_policy 策略行缺失，PUT 时按默认行补建")
        row = _fallback_policy()
        db.add(row)
        db.flush()

    data = payload.model_dump()
    changes: Dict[str, Dict[str, Any]] = {}
    for field_name in _UPDATE_FIELDS:
        before = getattr(row, field_name)
        after = data[field_name]
        if before != after:
            changes[field_name] = {"before": before, "after": after}
            setattr(row, field_name, after)
    row.updated_by = operator_id
    row.updated_at = utcnow()
    write_audit(
        db,
        action="policy.update",
        user_id=operator_id,
        target=f"security_policy:{_TENANT_ID}",
        detail={"changes": changes, "operator": operator},
        ip=ip,
    )
    db.commit()
    _refresh_cache(row)  # 保存即生效（D5-1，A1③ 同进程断言路径）
    return policy_out(_snapshot(row))


def describe_policy(policy: SecurityPolicy) -> str:
    """按策略行动态拼句（D5-2：文案含当前策略值，禁硬编码长度/复杂度常量）。"""
    requirements = []
    if policy.pwd_require_upper:
        requirements.append("大写字母")
    if policy.pwd_require_lower:
        requirements.append("小写字母")
    if policy.pwd_require_digit:
        requirements.append("数字")
    if requirements:
        return f"密码至少 {policy.pwd_min_length} 位且需包含{'、'.join(requirements)}"
    return f"密码至少 {policy.pwd_min_length} 位"


def validate_password(db: Session, password: str) -> None:
    """密码策略校验唯一入口（D5-2；建用户/改密/admin 重置三处统一）。

    违反当前策略 → BizError 40001，message=describe_policy（含当前策略值）。
    「仅新密码生效不追溯」（D5-4 定稿）：只在密码设定时刻校验，哈希不可逆天然不可追溯。
    """
    policy = get_policy(db)
    valid = len(password) >= policy.pwd_min_length
    if valid and policy.pwd_require_upper:
        valid = re.search(r"[A-Z]", password) is not None
    if valid and policy.pwd_require_lower:
        valid = re.search(r"[a-z]", password) is not None
    if valid and policy.pwd_require_digit:
        valid = re.search(r"\d", password) is not None
    if not valid:
        raise BizError(BizCode.PARAM_INVALID, describe_policy(policy), 400)
