"""模型通道服务（迭代 10 / T09，契约 §7.11，R10-23，D10-20，约定 62/63/70）。

职责与口径：
- CRUD + set_default（事务内「清旧置新」，is_default 全库唯一行=服务层约束）+
  删除双保护（默认通道禁删 40001；被 agent.channel_code 引用 → 40902）
- resolve_channel(db, agent) -> ChannelCtx：对话链路唯一通道解析入口——
  agent.channel_code 非 NULL → 按 code 解析（不存在/disabled → **不静默换路**：
  记告警日志 + 抛 50301 明确错误，N11）；NULL → 默认通道（is_default=1 行；
  缺失/disabled → 告警日志 + 50301，启动不 crash——启动期挂载点归 T26）
- 状态语义：active/error 均可解析（error=连通测试失败回写的懒心跳信息态，
  不阻断对话——真实故障由网关重试回退链承载）；disabled=管理面硬停用，解析即败
- 解析缓存（D10-20/约定 63）：进程内 60s TTL（热路径避免每轮查库+DPAPI 解密；
  密钥仅内存明文）；写路径（create/update/delete/set_default）即时失效；
  禁模块级变量固化——读取方一律经 resolve_channel 取用
- 密钥红线（约定 62）：api_key → DPAPI CurrentUser 信封落库；序列化白名单
  永不含 key_encrypted，仅 has_key 布尔；明文仅存在于内存与缓存，不落日志
  不落审计 detail
- 连通测试（§7.11）：GET {base_url}/models 轻量探测（10s 护栏），成功/失败
  均回写 status/last_test_at/last_error（disabled 行不回写 status——管理员
  硬停用不被测试副作用翻盘）；失败原因脱敏透出，原始错误仅进服务端日志
- 审计 action：model.create / model.update / model.delete / model.test /
  model.set_default（detail 不含密钥材料）
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import httpx
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.dpapi import DpapiError, protect, unprotect
from app.core.errors import BizCode, BizError
from app.models.agent import Agent
from app.models.channel import ModelChannel
from app.schemas.channel import ChannelCreateIn, ChannelUpdateIn
from app.schemas.common import iso_z
from app.services.audit_service import write_audit

logger = logging.getLogger(__name__)

__all__ = [
    "ChannelCtx",
    "resolve_channel",
    "reset_cache",
    "channel_out",
    "list_channels",
    "create_channel",
    "update_channel",
    "delete_channel",
    "set_default",
    "test_connection",
    "check_default_channel_startup",
    "resolve_default_soft",
    "transport_override",
]

_TENANT_ID = 1  # 单租户口径（同 sys_config_service 先例）

# 测试注入点（mcp_probe 同款）：非 None 时连通探测 httpx.Client 走该 transport，生产恒 None
transport_override: Optional[httpx.BaseTransport] = None

_TEST_TIMEOUT_SECONDS = 10.0  # §7.11：连通测试 10s 护栏


# ---------------------------------------------------------------------------
# 通道解析上下文（D10-20：base_url/model_name/api_key 明文（仅内存）/channel_code）
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ChannelCtx:
    """一次通道解析结果。api_key 为 DPAPI 解密明文——仅存内存/进程缓存，不落日志。

    调优参数（codex 对照 B-2）：NULL=平台口径（流式读超时回退 settings、
    重试链 [主,主,回退]）；仅内存/缓存透传，不落日志不落审计。
    """

    code: str
    base_url: str
    model_name: str
    api_key: str
    stream_idle_timeout_ms: Optional[int] = None
    request_max_retries: Optional[int] = None


# ---------------------------------------------------------------------------
# 解析缓存（60s TTL + 写路径即时失效，D10-20/约定 63）
# ---------------------------------------------------------------------------

_CACHE_TTL_SECONDS = 60.0
_DEFAULT_CACHE_KEY = "__default__"
_cache: Dict[str, Tuple[float, ChannelCtx]] = {}
_cache_lock = threading.Lock()


def _cache_get(key: str) -> Optional[ChannelCtx]:
    with _cache_lock:
        entry = _cache.get(key)
        if entry is None:
            return None
        expires_at, ctx = entry
        if time.monotonic() >= expires_at:
            _cache.pop(key, None)
            return None
        return ctx


def _cache_put(key: str, ctx: ChannelCtx) -> None:
    with _cache_lock:
        _cache[key] = (time.monotonic() + _CACHE_TTL_SECONDS, ctx)


def _invalidate(*codes: str) -> None:
    """写路径即时失效（含默认键——is_default 翻转/默认行内容变更均需读穿）。"""
    with _cache_lock:
        _cache.pop(_DEFAULT_CACHE_KEY, None)
        for code in codes:
            _cache.pop(code, None)


def reset_cache() -> None:
    """清空进程内缓存（测试夹具/SQL 直改后强制读穿，同 sys_config_service 先例）。"""
    with _cache_lock:
        _cache.clear()


# ---------------------------------------------------------------------------
# 密钥加解密（DPAPI 信封，明文仅内存）
# ---------------------------------------------------------------------------


def _encrypt_key(api_key: str) -> str:
    try:
        return protect(api_key.encode("utf-8"))
    except DpapiError as exc:
        logger.error("DPAPI 加密失败（不含密钥材料）：%s", exc)
        raise BizError(BizCode.INTERNAL_ERROR, "密钥加密失败，请联系管理员", 500) from exc


def _decrypt_key(row: ModelChannel) -> str:
    """取回 api_key 明文（仅内存）。解密失败抛 DpapiError（账户上下文失配）。"""
    return unprotect(row.key_encrypted).decode("utf-8")


def _build_ctx(row: ModelChannel) -> ChannelCtx:
    return ChannelCtx(
        code=row.code,
        base_url=row.base_url.rstrip("/"),
        model_name=row.model_name,
        api_key=_decrypt_key(row),
        stream_idle_timeout_ms=row.stream_idle_timeout_ms,
        request_max_retries=row.request_max_retries,
    )


# ---------------------------------------------------------------------------
# 通道解析（对话链路唯一入口，D10-20）
# ---------------------------------------------------------------------------


def resolve_channel(db: Session, agent: Any) -> ChannelCtx:
    """解析当前智能体生效通道。

    - agent.channel_code 非 NULL → 按 code 解析：不存在/disabled → 告警日志 +
      50301（**不静默换路**，N11/约定 70）；error 态仍可解析（懒心跳信息态）
    - NULL → 默认通道（is_default=1 行）：缺失/disabled → 告警日志 + 50301
      （启动不 crash，调用时报错；DPAPI 解密失败同按通道不可用 50301 脱敏）
    成功解析结果进程内缓存 60s（含 DPAPI 明文，仅内存）。
    """
    code = (getattr(agent, "channel_code", None) or "").strip()
    if code:
        return _resolve_by_code(db, code)
    return _resolve_default(db)


def resolve_user_channel(db: Session, code: str) -> ChannelCtx:
    """用户显式选择的通道解析（2026-09-12 会话级通道选择批次）：新建对话
    channel_code 入参的校验+装载入口。

    - 不存在/disabled → 40001（用户手选=请求参数问题，区别于 agent 绑定/默认
      通道的 50301 配置问题语义；前端选择器只给 active 通道，该分支仅防并发
      停用/删除的竞态与直调 API）
    - DPAPI 解密失败仍按通道不可用 50301（服务侧问题，与 agent 绑定同口径脱敏）
    - 解析成功同走 60s 进程缓存；error 态可解析（懒心跳信息态，同 resolve_channel）
    """
    code = (code or "").strip()
    if not code:
        raise BizError(BizCode.PARAM_INVALID, "参数校验失败：channel_code 不能为空", 400)
    cached = _cache_get(code)
    if cached is not None:
        return cached
    row = (
        db.query(ModelChannel)
        .filter(ModelChannel.tenant_id == _TENANT_ID, ModelChannel.code == code)
        .first()
    )
    if row is None:
        raise BizError(BizCode.PARAM_INVALID, "所选模型通道不存在或已被删除", 400)
    if row.status == "disabled":
        raise BizError(BizCode.PARAM_INVALID, "所选模型通道已停用，请重新选择", 400)
    try:
        ctx = _build_ctx(row)
    except DpapiError as exc:
        logger.error("用户所选通道 %s 密钥解密失败（须以服务同账户重置密钥）：%s", code, exc)
        raise BizError(BizCode.LLM_UNAVAILABLE, "所选模型通道不可用，请联系管理员", 503) from exc
    _cache_put(code, ctx)
    return ctx


def resolve_channel_by_model(db: Session, model: str) -> Optional[ChannelCtx]:
    """按模型名解析承载通道（2026-09-12 空转批次：轮内回退链跨通道跟随）。

    回退链推进到与当前通道 model_name 不同的模型时逐次解析：命中 active 通道行
    即用该通道；无承载行（如 llm_fallback_model=deepseek-v4-pro 未建通道）→
    None=网关回退 settings.deepseek_* 平台口径（D2-4 链的原始语义）。DPAPI 解密
    失败降级 None（已入流中，中断损失大于按平台口径降级；与 resolve_user_channel
    的流前 50301 语义区分）。不缓存（回退即换模型的低频路径，每轮至多 2 次查询）。
    """
    if not model:
        return None
    row = (
        db.query(ModelChannel)
        .filter(
            ModelChannel.tenant_id == _TENANT_ID,
            ModelChannel.model_name == model,
            ModelChannel.status == "active",
        )
        .first()
    )
    if row is None:
        return None
    try:
        return _build_ctx(row)
    except DpapiError as exc:
        logger.warning("回退链按模型解析通道 %s 密钥解密失败，降级 settings 口径：%s", row.code, exc)
        return None


def list_channel_options(db: Session) -> List[Dict[str, Any]]:
    """用户级通道选项（2026-09-12 会话级通道选择批次）：新建对话通道选择器数据源。

    仅 active 通道；输出最小白名单（id/code/name/provider/model_name/is_default）
    ——零 base_url、零密钥信封（base_url 属内部端点信息，admin 管理列表之外不回显）；
    默认通道置顶，其余按 id。"""
    rows = (
        db.query(ModelChannel)
        .filter(ModelChannel.tenant_id == _TENANT_ID, ModelChannel.status == "active")
        .order_by(ModelChannel.is_default.desc(), ModelChannel.id)
        .all()
    )
    return [
        {
            "id": row.id,
            "code": row.code,
            "name": row.name,
            "provider": row.provider,
            "model_name": row.model_name,
            "is_default": bool(row.is_default),
        }
        for row in rows
    ]


def _resolve_by_code(db: Session, code: str) -> ChannelCtx:
    cached = _cache_get(code)
    if cached is not None:
        return cached
    row = (
        db.query(ModelChannel)
        .filter(ModelChannel.tenant_id == _TENANT_ID, ModelChannel.code == code)
        .first()
    )
    if row is None:
        logger.warning("模型通道解析失败：指定通道不存在 code=%s（不静默换路）", code)
        raise BizError(BizCode.LLM_UNAVAILABLE, "智能体绑定的模型通道不可用，请联系管理员", 503)
    if row.status == "disabled":
        logger.warning("模型通道解析失败：指定通道已停用 code=%s（不静默换路）", code)
        raise BizError(BizCode.LLM_UNAVAILABLE, "智能体绑定的模型通道已停用，请联系管理员", 503)
    try:
        ctx = _build_ctx(row)
    except DpapiError as exc:
        logger.error("模型通道 %s 密钥解密失败（须以服务同账户重置密钥）：%s", code, exc)
        raise BizError(BizCode.LLM_UNAVAILABLE, "智能体绑定的模型通道不可用，请联系管理员", 503) from exc
    _cache_put(code, ctx)
    return ctx


def _resolve_default(db: Session) -> ChannelCtx:
    cached = _cache_get(_DEFAULT_CACHE_KEY)
    if cached is not None:
        return cached
    row = (
        db.query(ModelChannel)
        .filter(ModelChannel.tenant_id == _TENANT_ID, ModelChannel.is_default == True)  # noqa: E712  MSSQL BIT 列须用 = 1
        .first()
    )
    if row is None:
        logger.warning("默认模型通道缺失（model_channel 无 is_default=1 行），对话调用将 50301")
        raise BizError(BizCode.LLM_UNAVAILABLE, "平台默认模型通道未配置，请联系管理员", 503)
    if row.status == "disabled":
        logger.warning("默认模型通道已停用 code=%s，对话调用将 50301", row.code)
        raise BizError(BizCode.LLM_UNAVAILABLE, "平台默认模型通道已停用，请联系管理员", 503)
    try:
        ctx = _build_ctx(row)
    except DpapiError as exc:
        logger.error("默认模型通道 %s 密钥解密失败（须以服务同账户重置密钥）：%s", row.code, exc)
        raise BizError(BizCode.LLM_UNAVAILABLE, "平台默认模型通道不可用，请联系管理员", 503) from exc
    _cache_put(_DEFAULT_CACHE_KEY, ctx)
    return ctx


def resolve_default_soft(db: Session) -> Optional[ChannelCtx]:
    """默认通道软解析（方案 B 回落，2026-10-07）：缺失/停用/解密失败 → None 不抛
    （回退链末档与起名的回落语义——调用方自行回落 settings 口径），其余同
    _resolve_default（含缓存与 _cache_put）。"""
    try:
        return _resolve_default(db)
    except BizError:
        return None


def check_default_channel_startup(db: Session) -> bool:
    """启动期默认通道巡检（D10-20：告警不 crash；lifespan 挂载点归 T26，本函数仅留备）。

    返回 True=默认通道存在且可解析；否则记 WARNING 并返回 False（不抛出）。
    """
    try:
        _resolve_default(db)
        return True
    except BizError:
        return False


# ---------------------------------------------------------------------------
# 序列化（白名单，密钥零回显）
# ---------------------------------------------------------------------------


def channel_out(row: ModelChannel) -> Dict[str, Any]:
    """通道对象输出（契约 §7.11 列表项口径；永不含 key_encrypted，仅 has_key 布尔）。"""
    return {
        "id": row.id,
        "code": row.code,
        "name": row.name,
        "provider": row.provider,
        "base_url": row.base_url,
        "model_name": row.model_name,
        "is_default": bool(row.is_default),
        "status": row.status,
        "stream_idle_timeout_ms": row.stream_idle_timeout_ms,
        "request_max_retries": row.request_max_retries,
        "last_test_at": iso_z(row.last_test_at),
        "last_error": row.last_error,
        "has_key": bool(row.key_encrypted),
        "created_at": iso_z(row.created_at),
        "updated_at": iso_z(row.updated_at),
    }


def _get_channel_or_404(db: Session, channel_id: int) -> ModelChannel:
    row = db.get(ModelChannel, channel_id)
    if row is None or row.tenant_id != _TENANT_ID:
        raise BizError(BizCode.NOT_FOUND, "模型通道不存在", 404)
    return row


# ---------------------------------------------------------------------------
# 查询 / CRUD
# ---------------------------------------------------------------------------


def list_channels(db: Session) -> List[Dict[str, Any]]:
    """模型通道列表（纯读；密钥零回显）。"""
    rows = (
        db.query(ModelChannel)
        .filter(ModelChannel.tenant_id == _TENANT_ID)
        .order_by(ModelChannel.id)
        .all()
    )
    # 一次 GROUP BY 出「被几个智能体使用」（2026-10-16 能力目录改版补的只读透出）；
    # 未绑定任何智能体的通道不出现在结果里，由下面 get(code, 0) 回落 0——0 是事实
    used = dict(
        db.query(Agent.channel_code, func.count(Agent.id))
        .filter(Agent.tenant_id == _TENANT_ID, Agent.channel_code.isnot(None))
        .group_by(Agent.channel_code)
        .all()
    )
    out = []
    for row in rows:
        item = channel_out(row)
        item["used_by_agents"] = int(used.get(row.code, 0))
        out.append(item)
    return out


def create_channel(
    db: Session, payload: ChannelCreateIn, operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    """新建通道：code 唯一（40901）；api_key → DPAPI 信封落库；status=active。"""
    exists = (
        db.query(ModelChannel)
        .filter(ModelChannel.tenant_id == _TENANT_ID, ModelChannel.code == payload.code)
        .first()
    )
    if exists is not None:
        raise BizError(BizCode.UNIQUE_CONFLICT, "编码已存在", 409)

    row = ModelChannel(
        code=payload.code,
        name=payload.name,
        provider=payload.provider,
        base_url=payload.base_url,
        model_name=payload.model_name,
        key_encrypted=_encrypt_key(payload.api_key),
        is_default=False,
        status="active",
        stream_idle_timeout_ms=payload.stream_idle_timeout_ms,
        request_max_retries=payload.request_max_retries,
    )
    db.add(row)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise BizError(BizCode.UNIQUE_CONFLICT, "编码已存在", 409) from exc
    write_audit(
        db,
        action="model.create",
        user_id=operator_id,
        target=f"model_channel:{row.code}",
        detail={
            "channel_id": row.id,
            "code": row.code,
            "name": row.name,
            "provider": row.provider,
            "base_url": row.base_url,
            "model_name": row.model_name,
            "operator": operator,
        },
        ip=ip,
    )
    db.commit()
    db.refresh(row)
    _invalidate(row.code)
    return channel_out(row)


def update_channel(
    db: Session, channel_id: int, payload: ChannelUpdateIn, operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    """编辑通道：code 不可改；api_key 缺省/null/空串=保持，非空=重置（DPAPI 重加密）。"""
    row = _get_channel_or_404(db, channel_id)
    data = payload.model_dump(exclude_unset=True)

    changed_fields: List[str] = []
    for field_name in ("name", "base_url", "model_name", "status"):
        if field_name not in data or data[field_name] is None:
            continue
        if getattr(row, field_name) != data[field_name]:
            setattr(row, field_name, data[field_name])
            changed_fields.append(field_name)

    # 调优参数（B-2）：键出现=更新（显式 null=重置回平台口径 NULL），缺省=保持
    for field_name in ("stream_idle_timeout_ms", "request_max_retries"):
        if field_name in data and getattr(row, field_name) != data[field_name]:
            setattr(row, field_name, data[field_name])
            changed_fields.append(field_name)

    key_reset = False
    if data.get("api_key"):  # 缺省/null/空串=保持；非空=重置
        row.key_encrypted = _encrypt_key(str(data["api_key"]))
        key_reset = True

    row.updated_at = utcnow()
    write_audit(
        db,
        action="model.update",
        user_id=operator_id,
        target=f"model_channel:{row.code}",
        detail={
            "channel_id": row.id,
            "changed_fields": changed_fields,
            "key_reset": key_reset,
            "operator": operator,
        },
        ip=ip,
    )
    db.commit()
    db.refresh(row)
    _invalidate(row.code)
    return channel_out(row)


def delete_channel(db: Session, channel_id: int, operator_id: int, operator: str, ip: str) -> None:
    """删除通道（物理删除）：默认通道禁删（40001，A3⑤ 防护）；被 agent 引用 → 40902。"""
    row = _get_channel_or_404(db, channel_id)
    if row.is_default == True:  # noqa: E712  MSSQL BIT 列须用 = 1
        raise BizError(BizCode.PARAM_INVALID, "默认通道禁止删除，请先切换默认通道", 400)
    ref_count = int(
        db.query(Agent)
        .filter(Agent.tenant_id == _TENANT_ID, Agent.channel_code == row.code)
        .count()
    )
    if ref_count > 0:
        raise BizError(BizCode.HAS_RELATIONS, f"通道仍被 {ref_count} 个智能体引用，无法删除", 409)
    code = row.code
    db.delete(row)
    write_audit(
        db,
        action="model.delete",
        user_id=operator_id,
        target=f"model_channel:{code}",
        detail={"channel_id": channel_id, "code": code, "operator": operator},
        ip=ip,
    )
    db.commit()
    _invalidate(code)


def set_default(db: Session, channel_id: int, operator_id: int, operator: str, ip: str) -> Dict[str, Any]:
    """设为默认通道：事务内「清旧置新」（is_default 全库唯一行，D10-20）。"""
    row = _get_channel_or_404(db, channel_id)
    previous = (
        db.query(ModelChannel)
        .filter(
            ModelChannel.tenant_id == _TENANT_ID,
            ModelChannel.is_default == True,  # noqa: E712  MSSQL BIT 列须用 = 1
            ModelChannel.id != row.id,
        )
        .all()
    )
    for old in previous:
        old.is_default = False
        old.updated_at = utcnow()
    row.is_default = True
    row.updated_at = utcnow()
    write_audit(
        db,
        action="model.set_default",
        user_id=operator_id,
        target=f"model_channel:{row.code}",
        detail={
            "channel_id": row.id,
            "code": row.code,
            "previous_default": [old.code for old in previous],
            "operator": operator,
        },
        ip=ip,
    )
    db.commit()
    db.refresh(row)
    _invalidate(row.code, *[old.code for old in previous])
    return channel_out(row)


# ---------------------------------------------------------------------------
# 连通测试（§7.11：models 列表轻量探测，10s 护栏 + 懒心跳回写）
# ---------------------------------------------------------------------------


def _probe_models(base_url: str, api_key: str) -> Tuple[bool, Optional[str], Optional[int]]:
    """GET {base_url}/models 轻量探测。返回 (ok, reason, latency_ms)；reason 脱敏。

    原始异常/响应体只进服务端日志（红线同 llm_gateway：密钥材料不外泄）。
    """
    kwargs: Dict[str, Any] = {"timeout": _TEST_TIMEOUT_SECONDS}
    if transport_override is not None:
        kwargs["transport"] = transport_override
    url = f"{base_url.rstrip('/')}/models"
    headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}
    started = time.monotonic()
    try:
        with httpx.Client(**kwargs) as client:
            resp = client.get(url, headers=headers)
        latency_ms = int((time.monotonic() - started) * 1000)
    except httpx.TimeoutException as exc:
        logger.warning("模型通道连通探测超时：url=%s exc=%s", url, type(exc).__name__)
        return False, "连接超时", None
    except httpx.ConnectError as exc:
        logger.warning("模型通道连通探测连接失败：url=%s exc=%s", url, type(exc).__name__)
        return False, "无法连接到通道地址", None
    except Exception as exc:  # noqa: BLE001 —— 兜底脱敏，堆栈只进日志
        logger.exception("模型通道连通探测未知异常：url=%s", url)
        return False, "通道探测异常", None

    if resp.status_code == 200:
        return True, None, latency_ms
    body = resp.text[:300]
    logger.warning("模型通道连通探测上游错误：url=%s status=%s body=%s", url, resp.status_code, body)
    if resp.status_code in (401, 403):
        return False, "密钥无效或已过期", latency_ms
    if resp.status_code == 429:
        return False, "通道限流，请稍后重试", latency_ms
    return False, f"通道返回错误（HTTP {resp.status_code}）", latency_ms


def test_connection(
    db: Session, channel_id: int, operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    """连通测试：成功/失败均回写 status/last_test_at/last_error（懒心跳）。

    disabled 行不回写 status（管理员硬停用不被测试副作用翻盘），仅写测试时间
    与结果；响应体 {ok, latency_ms} / {ok, reason}（§7.11）。
    """
    row = _get_channel_or_404(db, channel_id)
    try:
        api_key = _decrypt_key(row)
    except DpapiError as exc:
        # 账户上下文失配（约定 62 同口径）：按失败兜底不显性崩溃，日志不含密文
        logger.error("模型通道 %s 密钥解密失败（须以服务同账户重置密钥）：%s", row.code, exc)
        ok, reason, latency_ms = False, "密钥不可用，请重新保存密钥", None
    else:
        ok, reason, latency_ms = _probe_models(row.base_url, api_key)

    if row.status != "disabled":
        row.status = "active" if ok else "error"
    row.last_test_at = utcnow()
    row.last_error = None if ok else reason
    row.updated_at = utcnow()
    write_audit(
        db,
        action="model.test",
        user_id=operator_id,
        target=f"model_channel:{row.code}",
        detail={
            "channel_id": row.id,
            "success": ok,
            "latency_ms": latency_ms,
            "operator": operator,
        },
        ip=ip,
    )
    db.commit()
    if ok:
        return {"ok": True, "latency_ms": latency_ms}
    return {"ok": False, "reason": reason}
