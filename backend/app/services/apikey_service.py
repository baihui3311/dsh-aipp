"""API 密钥服务（迭代 10 / R10-14，契约 §7.8，D10-19）。

- 签发：明文 = ``m10ak_`` + secrets.token_urlsafe(32)（43 字符，secrets 标准库）；
  库内仅落 key_hash=SHA-256(明文) hex 与 key_prefix=明文前 12 字符；
  明文仅签发响应返回一次，不落日志、不落审计 detail（密钥材料零回显零留痕）。
- scope 子集语义（双闸）：签发时元素须为存在权限点且 ⊆ 创建人实时权限（越权勾选
  40001）；鉴权装配 permissions = 用户实时权限 ∩ scope——scope 是收缩不是扩大，
  scope 声明了点但用户已被撤点则不持（D10-2「权限点子集」）。
- 鉴权通道（deps.get_current_user X-API-Key 前置分支调 authenticate_api_key）：
  按 key_hash 等值查（UQ 索引 O(1)）→ status/expire_at/属主账号校验（任一不过 40102）
  → 通用桶限流 rl:api:ak:{id}（42901 段位；附录 B 第 4 条「Key 调用以 ak:{id} 为键」，
  阈值复用 settings.api_rate_limit_per_minute，rate_limiter.py 零改动即可满足）
  → 每次调用 audit api.call + call_count+=1 + last_used_at（同事务提交）。
- user_service.py 零改动：build_current_user 复用后 permissions∩scope 交集在本服务内完成。
"""
from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timezone
from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import utcnow
from app.core.errors import BizCode, BizError
from app.models.apikey import ApiKey
from app.models.rbac import SysPermission, SysUser
from app.schemas.apikey import ApiKeyIn
from app.schemas.common import iso_z
from app.services.audit_service import write_audit
from app.services.rate_limiter import sliding_allow
from app.services.user_service import build_current_user

KEY_PREFIX = "m10ak_"


def _hash_key(raw_key: str) -> str:
    """SHA-256(明文) hex（64 字符）。高熵随机 Key 无需慢哈希（D10-19 论证）。"""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def _row_to_out(row: ApiKey) -> dict:
    """行 → 契约 §7.8 输出（key_hash/明文不出现在任何输出面）。"""
    return {
        "id": row.id,
        "name": row.name,
        "key_prefix": row.key_prefix,
        "scope": json.loads(row.scope_json),
        "expire_at": iso_z(row.expire_at),
        "status": row.status,
        "last_used_at": iso_z(row.last_used_at),
        "call_count": row.call_count,
        "created_at": iso_z(row.created_at),
    }


def list_api_keys(db: Session) -> List[dict]:
    """密钥列表（本租户全量，管理面；哈希/明文零回显）。"""
    rows = db.scalars(select(ApiKey).order_by(ApiKey.id)).all()
    return [_row_to_out(row) for row in rows]


def create_api_key(db: Session, payload: ApiKeyIn, user, ip: str) -> dict:
    """签发：scope 双闸校验 → 生成明文 → 仅哈希+前缀落库 → 明文随响应返回唯一一次。"""
    scope = list(dict.fromkeys(payload.scope))  # 去重保序
    if scope:
        existing = set(
            db.scalars(select(SysPermission.code).where(SysPermission.code.in_(scope))).all()
        )
        unknown = [code for code in scope if code not in existing]
        if unknown:
            raise BizError(
                BizCode.PARAM_INVALID, f"scope 含不存在的权限点：{', '.join(unknown)}", 400
            )
        overgrant = [code for code in scope if code not in user.permissions]
        if overgrant:
            raise BizError(
                BizCode.PARAM_INVALID,
                f"scope 超出创建人实时权限：{', '.join(overgrant)}",
                400,
            )
    expire_at = payload.expire_at
    if expire_at is not None and expire_at.tzinfo is not None:
        # 库内 DATETIME2(3) UTC naive 口径（共享约定 2）：aware 输入归一为 naive UTC
        expire_at = expire_at.astimezone(timezone.utc).replace(tzinfo=None)
    plaintext = KEY_PREFIX + secrets.token_urlsafe(32)
    row = ApiKey(
        tenant_id=user.tenant_id,
        name=payload.name,
        key_prefix=plaintext[:12],
        key_hash=_hash_key(plaintext),
        scope_json=json.dumps(scope, ensure_ascii=False),
        expire_at=expire_at,
        status="active",
        created_by=user.id,
    )
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise BizError(BizCode.UNIQUE_CONFLICT, "同名 API 密钥已存在", 409)
    # detail 仅含管理面字段——明文/key_hash 一律不落审计（密钥材料零留痕）
    write_audit(
        db,
        action="apikey.create",
        user_id=user.id,
        target=f"apikey:{row.id}",
        detail={"name": row.name, "scope": scope, "expire_at": iso_z(row.expire_at)},
        ip=ip,
    )
    db.commit()
    return {"id": row.id, "api_key": plaintext}


def revoke_api_key(db: Session, key_id: int, user, ip: str) -> dict:
    """吊销：即失效（此后 Key 调用 40102）。幂等——已吊销行直返现态，不重复审计。"""
    row = db.get(ApiKey, key_id)
    if row is None:
        raise BizError(BizCode.NOT_FOUND, "API 密钥不存在", 404)
    if row.status != "revoked":
        row.status = "revoked"
        row.revoked_at = utcnow()
        row.revoked_by = user.id
        write_audit(
            db,
            action="apikey.revoke",
            user_id=user.id,
            target=f"apikey:{row.id}",
            detail={"name": row.name},
            ip=ip,
        )
        db.commit()
    return _row_to_out(row)


def authenticate_api_key(db: Session, raw_key: str, path: str, ip: str):
    """X-API-Key 通道鉴权（deps.get_current_user 前置分支调用，D10-19）。

    任一校验不过 → 40102（与令牌无效同码，不泄露 Key 存在性）；
    scope 外接口由下游 require_perm 判 40301。返回装配完成的 CurrentUser。
    """
    row = db.scalars(select(ApiKey).where(ApiKey.key_hash == _hash_key(raw_key))).first()
    if row is None:
        raise BizError(BizCode.TOKEN_INVALID, "API 密钥无效", 401)
    if row.status != "active":
        raise BizError(BizCode.TOKEN_INVALID, "API 密钥无效", 401)
    if row.expire_at is not None and row.expire_at <= utcnow():
        raise BizError(BizCode.TOKEN_INVALID, "API 密钥无效", 401)
    owner = db.get(SysUser, row.created_by)
    if owner is None or owner.status != "active":
        # 属主被删/停用 → Key 一并失效（口径同 40102，不区分原因防探测）
        raise BizError(BizCode.TOKEN_INVALID, "API 密钥无效", 401)
    # 通用限流桶（附录 B 第 4 条：Key 调用以 ak:{id} 为键，42901 段位，阈值=通用桶）
    allowed, _retry_after = sliding_allow(
        f"rl:api:ak:{row.id}", settings.api_rate_limit_per_minute
    )
    if not allowed:
        raise BizError(BizCode.RATE_LIMITED, "请求过于频繁，请稍后再试", 429)
    # 装配 CurrentUser：build_current_user 复用后 permissions∩scope（收缩语义）
    current = build_current_user(db, owner, jti=f"ak:{row.id}")
    current.permissions = current.permissions & set(json.loads(row.scope_json))
    # 计量：每次调用 audit api.call（target=path，detail 含 apikey id）+
    # call_count+=1 / last_used_at（同事务，PRD 允许 audit_log+行级计数）
    row.call_count = (row.call_count or 0) + 1
    row.last_used_at = utcnow()
    write_audit(
        db,
        action="api.call",
        user_id=owner.id,
        target=path,
        detail={"apikey_id": row.id, "apikey_name": row.name},
        ip=ip,
    )
    db.commit()
    return current
