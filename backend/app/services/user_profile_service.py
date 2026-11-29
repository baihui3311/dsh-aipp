"""用户级状态（ADK 对照 get_user_state / 024 DDL）：跨会话用户域偏好存储。

三消费方：
- 装配步 _asm_user_profile：读全部键拼「用户偏好」system 段（每轮注入，>0 行才注入）
- 工具 save_user_pref（agent.user_pref_enabled 闸）：对话内固化偏好
- REST GET/PUT /users/me/preferences：本人读写（merge 语义，未提及键保留）

key 白名单 `^[a-z][a-z0-9_]{0,63}$`（小写字母开头的 a-z0-9_）；value 以 JSON 落
value_json（CK_user_profile_json 保证 ISJSON），序列化上限 4000 字符（DDL 4KB 口径）。
存储信封口径：value_json 恒为 `{"v": <值>}` 对象——SQL Server 2016 的 ISJSON 只认
object/array 根（标量字符串根返回 0，2022 才支持），信封使 CK 严格有效；信封仅在
本服务内解包（_upsert 落 / list_preferences 读），外部一律只见明文 value。
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List

from sqlalchemy.orm import Session

from app.core.errors import BizCode, BizError
from app.models.user_profile import UserProfile

PROFILE_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")

_PROFILE_VALUE_MAX_CHARS = 4000
_PROFILE_KEY_MESSAGE = "偏好键格式错误：须为小写字母开头的 a-z0-9_ 组合，1~64 字符"
_PROFILE_VALUE_MESSAGE = f"偏好值过长（>{_PROFILE_VALUE_MAX_CHARS} 字符）"


def list_preferences(db: Session, tenant_id: int, user_id: int) -> List[Dict[str, Any]]:
    """本人全部偏好（按 key 升序；value_json 解析失败回退原文，不炸接口）。"""
    rows = (
        db.query(UserProfile)
        .filter(UserProfile.tenant_id == tenant_id, UserProfile.user_id == user_id)
        .order_by(UserProfile.profile_key.asc())
        .all()
    )
    items: List[Dict[str, Any]] = []
    for row in rows:
        try:
            parsed = json.loads(row.value_json)
        except (json.JSONDecodeError, TypeError):
            parsed = None
        value = parsed.get("v") if isinstance(parsed, dict) and "v" in parsed else parsed
        items.append({
            "key": row.profile_key,
            "value": value if value is not None else row.value_json,
            "updated_at": row.updated_at.isoformat() + "Z" if row.updated_at else None,
        })
    return items


def merge_preferences(
    db: Session, tenant_id: int, user_id: int, prefs: Dict[str, str]
) -> List[Dict[str, Any]]:
    """合并更新（upsert 逐键覆盖，未提及键保留）；先全量校验再落库（原子语义）。"""
    if len(prefs) > 50:
        raise BizError(BizCode.PARAM_INVALID, "偏好键数量过多（>50）", 400)
    for key, value in prefs.items():
        _validate_key(key)
        _validate_value(value)
    for key, value in prefs.items():
        _upsert(db, tenant_id, user_id, key, value)
    db.commit()
    return list_preferences(db, tenant_id, user_id)


def upsert_preference(
    db: Session, tenant_id: int, user_id: int, key: str, value: str
) -> None:
    """单键 upsert（save_user_pref 工具消费；不 commit——execute 统一提交）。"""
    _validate_key(key)
    _validate_value(value)
    _upsert(db, tenant_id, user_id, key, value)


def _upsert(db: Session, tenant_id: int, user_id: int, key: str, value: str) -> None:
    row = (
        db.query(UserProfile)
        .filter(
            UserProfile.tenant_id == tenant_id,
            UserProfile.user_id == user_id,
            UserProfile.profile_key == key,
        )
        .first()
    )
    value_json = json.dumps({"v": value}, ensure_ascii=False)
    if row is None:
        db.add(UserProfile(
            tenant_id=tenant_id, user_id=user_id, profile_key=key, value_json=value_json,
        ))
    else:
        row.value_json = value_json


def _validate_key(key: str) -> None:
    if not isinstance(key, str) or not PROFILE_KEY_RE.fullmatch(key):
        raise BizError(BizCode.PARAM_INVALID, _PROFILE_KEY_MESSAGE, 400)


def _validate_value(value: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise BizError(BizCode.PARAM_INVALID, "偏好值不能为空", 400)
    if len(value) > _PROFILE_VALUE_MAX_CHARS:
        raise BizError(BizCode.PARAM_INVALID, _PROFILE_VALUE_MESSAGE, 400)
