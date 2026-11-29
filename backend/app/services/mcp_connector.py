"""腾讯文档扫码连接器（2026-09-18，参考 WorkBuddy 连接器「微信扫码直连」体验）。

链路：MCP 管理页「微信扫码连接」→ POST start 拿授权页 URL → 跳腾讯文档
OAuth2.0 授权页（自带微信扫码登录）→ redirect_uri 回调本平台 → code 换
access_token（10 分钟有效，单次消费）→ 以 bearer 凭证 DPAPI 信封落库
tencent-docs MCP 服务器 → 自动探测 + 拉工具清单 → 对话链路即时生效。

口径：
- 配置三键（sys_config，管理员维护，get_config 热读）：mcp_connector.tencent_docs.{
  client_id, client_secret, redirect_uri}——redirect_uri 须与开放平台应用登记
  回调地址逐字一致；
- state 防 CSRF：secrets 随机 token 入 Redis TTL 300s，单次消费（GETDEL），
  绑定发起用户 id；回调以此定位操作者（回调本身免鉴权，浏览器跳转无 JWT）；
- 凭证信封扩展：auth dict 携带 refresh_token/expires_at（mcp_probe.
  build_auth_headers 只读 type/token，扩展键无害）；过期前自动刷新——
  test_connection / call_tool 的 auth_failed 路径回调 try_refresh 重试一次；
- 端点常量（腾讯文档开放平台 OAuth2.0）：authorize=GET /oauth/v2/authorize
  （scope=all, new_login=1, response_type=code）、token=GET /oauth/v2/token
  （grant_type=authorization_code / refresh_token）；
- 脱敏：授权失败文案零 token/code 内容，原始响应仅进服务端日志；审计
  detail 不含任何凭证材料。

测试注入点：模块级 `http_transport_override`（httpx.MockTransport），生产恒 None。
"""
from __future__ import annotations

import json
import logging
import secrets
import time
from typing import Any, Dict, Optional
from urllib.parse import urlencode

import httpx

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.dpapi import DpapiError, protect
from app.core.errors import BizCode, BizError
from app.core.redis_client import get_redis
from app.models.mcp import McpServer
from app.services import mcp_probe
from app.services.audit_service import write_audit
from app.services.sys_config_service import get_config

logger = logging.getLogger(__name__)

# 腾讯文档开放平台 OAuth2.0 端点（官方文档 docs.qq.com/open/document/app/oauth2）
AUTHORIZE_URL = "https://docs.qq.com/oauth/v2/authorize"
TOKEN_URL = "https://docs.qq.com/oauth/v2/token"

# 连接器落地的 MCP 服务器实体（同官方远程 MCP 接入口径）
SERVER_CODE = "tencent-docs"
SERVER_NAME = "腾讯文档"
SERVER_ENDPOINT = "https://docs.qq.com/openapi/mcp"

CONFIG_PREFIX = "mcp_connector.tencent_docs."
_STATE_TTL_SECONDS = 300          # state 有效期 5 分钟（覆盖扫码+确认全程）
_STATE_KEY_PREFIX = "mcp:connector:state:"
_TOKEN_TIMEOUT = 10.0             # code 换 token / 刷新请求护栏

# 测试注入点：非 None 时 token 交换 httpx.Client 走该 transport
http_transport_override: Optional[httpx.BaseTransport] = None


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------


def _load_config(db: Session) -> Optional[Dict[str, str]]:
    """读三配置键；任一缺失返回 None（连接器视为未配置，手动 Token 通道不受影响）。"""
    cfg = {
        key: str(get_config(f"{CONFIG_PREFIX}{key}", "", db=db) or "").strip()
        for key in ("client_id", "client_secret", "redirect_uri")
    }
    if all(cfg.values()):
        return cfg
    return None


def is_configured(db: Session) -> bool:
    return _load_config(db) is not None


# ---------------------------------------------------------------------------
# state（Redis 单次消费，防 CSRF）
# ---------------------------------------------------------------------------


def _state_key(state: str) -> str:
    return f"{_STATE_KEY_PREFIX}{state}"


def _state_put(state: str, payload: Dict[str, Any]) -> None:
    try:
        get_redis().set(_state_key(state), json.dumps(payload, ensure_ascii=False), ex=_STATE_TTL_SECONDS)
    except Exception as exc:  # noqa: BLE001 —— Redis 不可用 fail-closed（连接器不可发起）
        logger.error("连接器 state 写入 Redis 失败：%s", type(exc).__name__)
        raise BizError(BizCode.INTERNAL_ERROR, "连接服务暂不可用，请稍后再试", 500) from exc


def _state_pop(state: str) -> Optional[Dict[str, Any]]:
    """单次消费 state（GETDEL，旧版 redis-py 回退 get+delete）；不存在/已过期 → None。"""
    key = _state_key(state)
    try:
        r = get_redis()
        raw = r.getdel(key) if hasattr(r, "getdel") else None
        if raw is None:
            raw = r.get(key)
            if raw is not None:
                r.delete(key)
    except Exception as exc:  # noqa: BLE001
        logger.error("连接器 state 读取 Redis 失败：%s", type(exc).__name__)
        raise BizError(BizCode.INTERNAL_ERROR, "连接服务暂不可用，请稍后再试", 500) from exc
    if not raw:
        return None
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# token 交换（code / refresh_token → access_token）
# ---------------------------------------------------------------------------


def _exchange_token(cfg: Dict[str, str], **extra: str) -> Dict[str, Any]:
    """GET {TOKEN_URL} 换取凭证；成功返回响应 JSON，失败抛 BizError（脱敏文案）。"""
    params = {
        "client_id": cfg["client_id"],
        "client_secret": cfg["client_secret"],
        "redirect_uri": cfg["redirect_uri"],
        **extra,
    }
    try:
        client_kwargs: Dict[str, Any] = {"timeout": _TOKEN_TIMEOUT}
        if http_transport_override is not None:
            client_kwargs["transport"] = http_transport_override
        with httpx.Client(**client_kwargs) as client:
            resp = client.get(TOKEN_URL, params=params)
    except httpx.TimeoutException as exc:
        logger.warning("连接器 token 交换超时：%s", type(exc).__name__)
        raise BizError(BizCode.PARAM_INVALID, "腾讯文档授权超时，请重试", 400) from exc
    except httpx.TransportError as exc:
        logger.warning("连接器 token 交换网络失败：%s", type(exc).__name__)
        raise BizError(BizCode.PARAM_INVALID, "腾讯文档授权网络异常，请重试", 400) from exc

    try:
        data = resp.json()
    except ValueError:
        data = None
    if resp.status_code != 200 or not isinstance(data, dict) or not data.get("access_token"):
        # 原始响应仅进服务端日志（截断）；透出文案零敏感内容
        logger.warning(
            "连接器 token 交换失败：HTTP %s（响应前 200 字符：%s）",
            resp.status_code, resp.text[:200],
        )
        raise BizError(
            BizCode.PARAM_INVALID,
            "腾讯文档授权失败：授权码无效或已过期，请重新扫码",
            400,
        )
    return data


def _build_auth(data: Dict[str, Any]) -> Dict[str, Any]:
    """token 响应 → 凭证信封 dict（bearer + 扩展键 refresh_token/expires_at）。"""
    auth: Dict[str, Any] = {"type": "bearer", "token": str(data["access_token"])}
    refresh = str(data.get("refresh_token") or "").strip()
    if refresh:
        auth["refresh_token"] = refresh
    try:
        expires_in = int(data.get("expires_in") or 0)
    except (TypeError, ValueError):
        expires_in = 0
    if expires_in > 0:
        auth["expires_at"] = int(time.time()) + expires_in
    return auth


def try_refresh(db: Session, srv: McpServer) -> bool:
    """凭证过期自动刷新（grant_type=refresh_token）；成功更新信封并 commit。

    仅在信封含 refresh_token 且（无 expires_at 或临期 60s 内/已过期）时尝试；
    无 refresh_token / 刷新失败 → False（调用方保持原路径报 auth_failed）。
    """
    from app.services.mcp_service import _decrypt_auth  # 凭证解密单点复用

    try:
        auth = _decrypt_auth(srv)
    except DpapiError:
        return False
    if not isinstance(auth, dict) or not auth.get("refresh_token"):
        return False
    expires_at = auth.get("expires_at")
    try:
        near_expiry = not expires_at or int(time.time()) >= int(expires_at) - 60
    except (TypeError, ValueError):
        near_expiry = False
    if not near_expiry:
        return False

    cfg = _load_config(db)
    if cfg is None:
        return False
    try:
        data = _exchange_token(
            cfg,
            grant_type="refresh_token",
            refresh_token=str(auth["refresh_token"]),
        )
    except BizError:
        logger.warning("连接器 %s refresh_token 刷新失败（脱敏透出，不重试）", srv.code)
        return False
    auth["token"] = str(data["access_token"])
    try:
        expires_in = int(data.get("expires_in") or 0)
    except (TypeError, ValueError):
        expires_in = 0
    if expires_in > 0:
        auth["expires_at"] = int(time.time()) + expires_in
    new_refresh = str(data.get("refresh_token") or "").strip()
    if new_refresh:
        auth["refresh_token"] = new_refresh  # 旋转签发：换新留新
    srv.auth_json_encrypted = protect(json.dumps(auth, ensure_ascii=False).encode("utf-8"))
    srv.updated_at = utcnow()
    db.commit()
    logger.info("连接器 %s access_token 已自动刷新", srv.code)
    return True


# ---------------------------------------------------------------------------
# 发起 / 回调
# ---------------------------------------------------------------------------


def start_connect(db: Session, user_id: int, operator: str) -> Dict[str, Any]:
    """发起扫码连接：校验配置 → state 入 Redis → 返回授权页 URL（前端 window.open）。"""
    cfg = _load_config(db)
    if cfg is None:
        raise BizError(
            BizCode.PARAM_INVALID,
            "腾讯文档连接器未配置：请先在系统配置中填写 "
            f"{CONFIG_PREFIX}client_id / client_secret / redirect_uri",
            400,
        )
    state = secrets.token_urlsafe(24)
    _state_put(state, {"user_id": int(user_id), "ts": int(time.time())})
    authorize_url = AUTHORIZE_URL + "?" + urlencode({
        "client_id": cfg["client_id"],
        "redirect_uri": cfg["redirect_uri"],
        "new_login": "1",
        "response_type": "code",
        "scope": "all",
        "state": state,
    })
    logger.info("连接器发起扫码连接：user=%s state=%s…", operator, state[:6])
    return {"authorize_url": authorize_url}


def handle_callback(db: Session, code: str, state: str, ip: str) -> Dict[str, Any]:
    """OAuth 回调（免鉴权，浏览器跳转）：state 单次消费 → code 换 token →
    凭证落库 tencent-docs MCP 服务器 → 自动探测 + 拉工具清单。

    返回 {"ok", "op", "tool_count"?, "reason"?}（结果页渲染用；ok=凭证落库成功，
    连通结果单独透出）。
    """
    if not code or not state:
        raise BizError(BizCode.PARAM_INVALID, "回调参数缺失，请重新发起扫码连接", 400)
    payload = _state_pop(state)
    if payload is None:
        raise BizError(BizCode.PARAM_INVALID, "连接状态已过期，请重新发起扫码连接", 400)
    user_id = int(payload.get("user_id") or 0)

    cfg = _load_config(db)
    if cfg is None:
        raise BizError(
            BizCode.PARAM_INVALID,
            f"腾讯文档连接器未配置：请先填写 {CONFIG_PREFIX}client_id / client_secret / redirect_uri",
            400,
        )

    data = _exchange_token(cfg, grant_type="authorization_code", code=code)
    auth = _build_auth(data)

    # ---- 操作者（state 绑定的发起用户；审计归属用） ----
    from app.models.rbac import SysUser

    user = db.get(SysUser, user_id)
    operator = user.username if user is not None else str(user_id)

    # ---- upsert tencent-docs MCP 服务器（凭证信封整体重置，status 复位） ----
    encrypted = protect(json.dumps(auth, ensure_ascii=False).encode("utf-8"))
    srv = db.scalar(
        select(McpServer).where(McpServer.tenant_id == 1, McpServer.code == SERVER_CODE)
    )
    op = "update"
    if srv is None:
        op = "create"
        srv = McpServer(
            code=SERVER_CODE,
            name=SERVER_NAME,
            endpoint=SERVER_ENDPOINT,
            status="unconfigured",
        )
        db.add(srv)
        db.flush()
    srv.name = SERVER_NAME
    srv.endpoint = SERVER_ENDPOINT
    srv.auth_json_encrypted = encrypted
    srv.status = "unconfigured"
    srv.last_test_at = None
    srv.last_error = None
    srv.tools_json = None
    srv.updated_at = utcnow()

    write_audit(
        db,
        action="mcp.connector_connect",
        user_id=user_id,
        target=f"mcp_server:{SERVER_CODE}",
        detail={"server_code": SERVER_CODE, "op": op, "has_refresh": "refresh_token" in auth, "operator": operator},
        ip=ip,
    )
    db.commit()

    # ---- 自动探测 + 拉工具清单（失败不回滚凭证落库，结果页单独透出） ----
    from app.services import mcp_service

    result: Dict[str, Any] = {"ok": True, "op": op, "tool_count": 0}
    try:
        test = mcp_service.test_connection(db, srv.id, user_id, operator, ip)
        if not test.get("ok"):
            result["reason"] = str(test.get("reason") or "连通测试未通过")
            return result
        tools = mcp_service.list_tools(db, srv.id)
        result["tool_count"] = len(tools.get("tools") or [])
    except BizError as exc:
        result["reason"] = exc.message
    except Exception:  # noqa: BLE001 —— 探测/清单环节意外失败不阻断结果页
        logger.exception("连接器自动探测异常（凭证已落库）：%s", SERVER_CODE)
        result["reason"] = "凭证已保存，连通验证异常，请稍后在列表页重试连通测试"
    return result
