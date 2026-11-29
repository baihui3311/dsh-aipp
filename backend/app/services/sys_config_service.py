"""系统设置服务（迭代 10 / T04，契约 §7.6，D10-18 热生效）：sys_config KV CRUD。

口径（D10-18 + §7.6）：
- 进程内缓存 dict[cfg_key → (cfg_value, value_type)] + threading.Lock：读路径命中直返，
  未命中查库回填；写路径（PUT/POST/DELETE）同事务落库后立即失效该键缓存（单实例无广播，
  禁 TTL 轮询，禁模块级变量固化——读取方一律经 get_config 取用）
- 类型校验在写路径（A3④）：value_type=int/bool/json 解析失败 → 40001，误值不进库不进缓存
- 种子管控 4 键禁删（40001）：command.confirm_expire_hours / data_scope.enforce /
  skill.upload_max_mb / skill.zip_max_entries
- 审计 config.create / config.update（detail 含旧值→新值）/ config.delete
- get_config(key, default=None, db=None) 为全平台配置读取唯一入口（T07 命令超时热读依赖）：
  同进程改值后读取方立即得新值（缓存随写即清）；db 缺省时自开短会话
"""
from __future__ import annotations

import json
import logging
import threading
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.core.database import SessionLocal, utcnow
from app.core.errors import BizCode, BizError
from app.models.config import SysConfig
from app.schemas.common import iso_z
from app.services.audit_service import write_audit

logger = logging.getLogger(__name__)

_TENANT_ID = 1  # 单租户口径（同 security_service 先例）

# 种子管控键清单（D10-18/§7.6）：禁删（40001）
PROTECTED_KEYS = (
    "command.confirm_expire_hours",
    "data_scope.enforce",
    "skill.upload_max_mb",
    "skill.zip_max_entries",
)

VALUE_TYPES = ("string", "int", "bool", "json")

# 进程内缓存（D10-18）：cfg_key → (cfg_value, value_type)；写路径即时失效
_cache: Dict[str, Tuple[str, str]] = {}
_cache_lock = threading.Lock()

_BOOL_TRUE = ("true", "1", "on", "yes")
_BOOL_FALSE = ("false", "0", "off", "no")


def _parse_value(cfg_value: str, value_type: str) -> Any:
    """按 value_type 解析 cfg_value；失败抛 ValueError（写路径转 40001）。"""
    if value_type == "string":
        return cfg_value
    if value_type == "int":
        return int(cfg_value.strip())
    if value_type == "bool":
        lowered = cfg_value.strip().lower()
        if lowered in _BOOL_TRUE:
            return True
        if lowered in _BOOL_FALSE:
            return False
        raise ValueError(f"非布尔值：{cfg_value!r}")
    if value_type == "json":
        return json.loads(cfg_value)
    raise ValueError(f"未知 value_type：{value_type!r}")


def _validate_value(cfg_value: str, value_type: str) -> None:
    """写路径类型校验（A3④）：解析失败 → 40001，误值不进库不进缓存。"""
    try:
        _parse_value(cfg_value, value_type)
    except (ValueError, TypeError):
        raise BizError(
            BizCode.PARAM_INVALID,
            f"配置值与类型 {value_type} 不匹配：{cfg_value!r}",
            400,
        )


def _invalidate(cfg_key: str) -> None:
    """写后即失效该键缓存（D10-18：改值→生效延迟=即时）。"""
    with _cache_lock:
        _cache.pop(cfg_key, None)


def reset_cache() -> None:
    """清空进程内缓存（测试夹具/SQL 直改后强制读穿，同 security_service.reset_cache 先例）。"""
    with _cache_lock:
        _cache.clear()


def get_config(key: str, default: Any = None, db: Optional[Session] = None) -> Any:
    """配置读取唯一入口（D10-18 热读；T07 依赖契约——签名/语义冻结）。

    读路径：缓存命中直返（按 value_type 解析后的 Python 值）；未命中查库回填。
    键缺失或解析异常 → 返回 default（解析异常记 WARN——写路径已拦截，库内误值属异常态）。
    db 缺省时自开短会话（调用方不持有会话场景，如调度循环热读）。
    """
    with _cache_lock:
        cached = _cache.get(key)
    if cached is None:
        if db is not None:
            cached = _load_from_db(db, key)
        else:
            session = SessionLocal()
            try:
                cached = _load_from_db(session, key)
            finally:
                session.close()
        if cached is None:
            return default
        with _cache_lock:
            _cache[key] = cached
    cfg_value, value_type = cached
    try:
        return _parse_value(cfg_value, value_type)
    except (ValueError, TypeError):
        logger.warning("sys_config 键 %r 值 %r 按 %s 解析失败，返回 default", key, cfg_value, value_type)
        return default


def _load_from_db(db: Session, key: str) -> Optional[Tuple[str, str]]:
    """按 cfg_key 查库（cfg_key 内含组前缀，种子口径唯一；跨组同键取首行）。"""
    row = (
        db.query(SysConfig)
        .filter(SysConfig.tenant_id == _TENANT_ID, SysConfig.cfg_key == key)
        .order_by(SysConfig.id)
        .first()
    )
    if row is None:
        return None
    return (row.cfg_value, row.value_type)


def _get_row(db: Session, group_code: str, cfg_key: str) -> SysConfig:
    """按 (group, key) 定位行，不存在 → 40401。"""
    row = (
        db.query(SysConfig)
        .filter(
            SysConfig.tenant_id == _TENANT_ID,
            SysConfig.group_code == group_code,
            SysConfig.cfg_key == cfg_key,
        )
        .first()
    )
    if row is None:
        raise BizError(BizCode.NOT_FOUND, "配置项不存在", 404)
    return row


def _config_out(row: SysConfig) -> Dict[str, Any]:
    """配置行输出（契约 §7.6 items 元素；时间 ISO 8601 带 Z）。"""
    return {
        "cfg_key": row.cfg_key,
        "cfg_value": row.cfg_value,
        "value_type": row.value_type,
        "description": row.description,
        "updated_by": row.updated_by,
        "updated_at": iso_z(row.updated_at),
    }


def list_configs(db: Session) -> List[Dict[str, Any]]:
    """GET /configs 响应 data：按 group_code 分组，组内按 cfg_key 排序。"""
    rows = (
        db.query(SysConfig)
        .filter(SysConfig.tenant_id == _TENANT_ID)
        .order_by(SysConfig.group_code, SysConfig.cfg_key)
        .all()
    )
    groups: List[Dict[str, Any]] = []
    current_group: Optional[str] = None
    for row in rows:
        if row.group_code != current_group:
            groups.append({"group_code": row.group_code, "items": []})
            current_group = row.group_code
        groups[-1]["items"].append(_config_out(row))
    return groups


def update_config(
    db: Session, group_code: str, cfg_key: str, cfg_value: str, user_id: int, ip: str
) -> Dict[str, Any]:
    """PUT /configs/{group}/{key}：类型校验 → 写库+审计（旧值→新值）→ 缓存失效。"""
    row = _get_row(db, group_code, cfg_key)
    _validate_value(cfg_value, row.value_type)  # 误值不进库不进缓存（A3④）
    old_value = row.cfg_value
    row.cfg_value = cfg_value
    row.updated_by = user_id
    row.updated_at = utcnow()
    write_audit(
        db,
        action="config.update",
        user_id=user_id,
        target=f"{group_code}:{cfg_key}",
        detail={"old_value": old_value, "new_value": cfg_value},
        ip=ip,
    )
    db.commit()
    _invalidate(cfg_key)  # 写后即失效（D10-18 热生效）
    return _config_out(row)


def create_config(
    db: Session,
    group_code: str,
    cfg_key: str,
    cfg_value: str,
    value_type: str,
    description: Optional[str],
    user_id: int,
    ip: str,
) -> Dict[str, Any]:
    """POST /configs：新键创建；UQ(tenant, group, key) 冲突 → 40901；审计 config.create。"""
    if value_type not in VALUE_TYPES:
        raise BizError(
            BizCode.PARAM_INVALID,
            f"value_type 必须为 {'/'.join(VALUE_TYPES)} 之一",
            400,
        )
    _validate_value(cfg_value, value_type)
    exists = (
        db.query(SysConfig)
        .filter(
            SysConfig.tenant_id == _TENANT_ID,
            SysConfig.group_code == group_code,
            SysConfig.cfg_key == cfg_key,
        )
        .first()
    )
    if exists is not None:
        raise BizError(BizCode.UNIQUE_CONFLICT, "同组下配置键已存在", 409)
    row = SysConfig(
        group_code=group_code,
        cfg_key=cfg_key,
        cfg_value=cfg_value,
        value_type=value_type,
        description=description,
        updated_by=user_id,
    )
    db.add(row)
    write_audit(
        db,
        action="config.create",
        user_id=user_id,
        target=f"{group_code}:{cfg_key}",
        detail={"new_value": cfg_value, "value_type": value_type},
        ip=ip,
    )
    db.commit()
    db.refresh(row)
    _invalidate(cfg_key)
    return _config_out(row)


def delete_config(db: Session, group_code: str, cfg_key: str, user_id: int, ip: str) -> Dict[str, Any]:
    """DELETE /configs/{group}/{key}：种子管控 4 键禁删（40001）；审计 config.delete。"""
    if cfg_key in PROTECTED_KEYS:
        raise BizError(BizCode.PARAM_INVALID, f"种子管控键 {cfg_key} 禁止删除", 400)
    row = _get_row(db, group_code, cfg_key)
    old_value = row.cfg_value
    db.delete(row)
    write_audit(
        db,
        action="config.delete",
        user_id=user_id,
        target=f"{group_code}:{cfg_key}",
        detail={"old_value": old_value},
        ip=ip,
    )
    db.commit()
    _invalidate(cfg_key)
    return {"deleted": True}
