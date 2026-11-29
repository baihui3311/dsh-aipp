"""API 管理服务（迭代 13 / 020 DDL）：接入程序/接口定义/用户授权/星空 kdsvc 执行代理。

红线：
- password_enc 仅存在内存中解密使用，任何 Out 序列化/审计 detail 均不含明文与密文；
- 星空集成账号密码走 DPAPI(CurrentUser)（同 datasource D3-2）；
- 执行走星空官方 kdsvc HTTP 协议，不绕库。

执行双层闸（契约）：第一道=require_perm("api:invoke") 权限点（路由层）；
第二道=api_endpoint_grant 接口级授权行（本服务 _ensure_invoke_allowed），
持 api:manage 的用户（管理员）豁免第二道。
"""
from __future__ import annotations

import base64
import json
import logging
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import requests
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.database import utcnow
from app.core.dpapi import protect, unprotect
from app.core.errors import BizError, BizCode
from app.models.api_mgmt import ApiConnector, ApiDataLog, ApiEndpoint, ApiEndpointGrant
from app.models.rbac import SysUser
from app.services.audit_service import write_audit
from app.services.sys_config_service import get_config

logger = logging.getLogger(__name__)

CODE_PATTERN = re.compile(r"^[a-z0-9-]{2,64}$")
PLACEHOLDER_PATTERN = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
KD_PATH_PATTERN = re.compile(r"^/[A-Za-z0-9_./-]+\.common\.kdsvc$")

# 星空 Cookie 会话进程内缓存：connector_id → (cookies, expire_ts)；TTL 30 分钟（服务端 apioauth2validity=60min，留余量）
_SESSION_TTL_SECONDS = 30 * 60
_session_cache: Dict[int, Tuple[requests.cookies.RequestsCookieJar, float]] = {}
_session_lock = threading.Lock()

_INVOKE_TIMEOUT = 15  # 星空调用超时（秒）


# ---------------------------------------------------------------------------
# 序列化（白名单，红线字段不出）
# ---------------------------------------------------------------------------


def _connector_out(db: Session, c: ApiConnector) -> Dict[str, Any]:
    ep_count = db.scalar(
        select(func.count()).select_from(ApiEndpoint).where(ApiEndpoint.connector_id == c.id)
    )
    return {
        "id": c.id,
        "name": c.name,
        "code": c.code,
        "base_url": c.base_url,
        "auth_mode": c.auth_mode or "k3cloud",
        "acct_id": c.acct_id,
        "username": c.username,
        "has_password": bool(c.password_enc),
        "description": c.description,
        "enabled": c.enabled == True,  # noqa: E712（MSSQL BIT 惯例）
        "endpoint_count": int(ep_count or 0),
        "created_at": c.created_at.isoformat() if c.created_at else None,
        "updated_at": c.updated_at.isoformat() if c.updated_at else None,
    }


def _endpoint_out(db: Session, e: ApiEndpoint) -> Dict[str, Any]:
    grant_count = db.scalar(
        select(func.count()).select_from(ApiEndpointGrant).where(ApiEndpointGrant.endpoint_id == e.id)
    )
    return {
        "id": e.id,
        "connector_id": e.connector_id,
        "connector_name": e.connector.name if e.connector else None,
        "name": e.name,
        "path": e.path,
        "params_json": e.params_json,
        "description": e.description,
        "enabled": e.enabled == True,  # noqa: E712
        "grant_count": int(grant_count or 0),
        "created_at": e.created_at.isoformat() if e.created_at else None,
        "updated_at": e.updated_at.isoformat() if e.updated_at else None,
    }


# ---------------------------------------------------------------------------
# 接入程序 CRUD
# ---------------------------------------------------------------------------


def list_connectors(db: Session) -> Dict[str, Any]:
    rows = db.scalars(select(ApiConnector).order_by(ApiConnector.id)).all()
    return {"items": [_connector_out(db, c) for c in rows]}


def _get_connector_or_404(db: Session, connector_id: int) -> ApiConnector:
    c = db.get(ApiConnector, connector_id)
    if c is None:
        raise BizError(BizCode.NOT_FOUND, "接入程序不存在", 404)
    return c


def create_connector(
    db: Session, payload, operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    if not CODE_PATTERN.match(payload.code):
        raise BizError(BizCode.PARAM_INVALID, "编码仅允许小写字母/数字/短横线（2~64 位）")
    exists = db.scalar(select(ApiConnector).where(ApiConnector.code == payload.code))
    if exists is not None:
        raise BizError(BizCode.UNIQUE_CONFLICT, "编码已存在", 409)
    c = ApiConnector(
        name=payload.name,
        code=payload.code,
        base_url=payload.base_url,
        auth_mode=payload.auth_mode or "k3cloud",
        acct_id=payload.acct_id,
        username=payload.username,
        password_enc=protect(payload.password.encode("utf-8")) if payload.password else None,
        description=payload.description,
        enabled=payload.enabled,
        created_by=operator_id,
    )
    db.add(c)
    db.flush()
    write_audit(
        db,
        action="api_connector.create",
        user_id=operator_id,
        target=f"api_connector:{c.code}",
        detail={"connector_id": c.id, "code": c.code, "name": c.name, "operator": operator},
        ip=ip,
    )
    db.commit()
    return _connector_out(db, c)


def update_connector(
    db: Session, connector_id: int, payload, operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    c = _get_connector_or_404(db, connector_id)
    data = payload.model_dump(exclude_unset=True)
    new_password = data.pop("password", None)
    password_reset = bool(new_password)
    changed: List[str] = []
    for field in ("name", "base_url", "auth_mode", "acct_id", "username", "description", "enabled"):
        if field not in data:
            continue
        if getattr(c, field) != data[field]:
            setattr(c, field, data[field])
            changed.append(field)
    if password_reset:
        c.password_enc = protect(str(new_password).encode("utf-8"))
        changed.append("password")
        _invalidate_session(c.id)
    if changed:
        c.updated_at = utcnow()
        write_audit(
            db,
            action="api_connector.update",
            user_id=operator_id,
            target=f"api_connector:{c.code}",
            detail={"connector_id": c.id, "changed": changed, "operator": operator},
            ip=ip,
        )
        db.commit()
    return _connector_out(db, c)


def delete_connector(
    db: Session, connector_id: int, operator_id: int, operator: str, ip: str
) -> None:
    c = _get_connector_or_404(db, connector_id)
    code = c.code
    _invalidate_session(connector_id)
    db.delete(c)
    write_audit(
        db,
        action="api_connector.delete",
        user_id=operator_id,
        target=f"api_connector:{code}",
        detail={"connector_id": connector_id, "code": code, "operator": operator},
        ip=ip,
    )
    db.commit()


def test_connector(db: Session, connector_id: int) -> Dict[str, Any]:
    """连接测试（管理面）：按 auth_mode 走真实登录探针，结果如实回报（不吞授权闸文案）。"""
    c = _get_connector_or_404(db, connector_id)
    is_m10 = (c.auth_mode or "k3cloud") == "m10cloud"
    if is_m10:
        if not c.username or not c.password_enc:
            return {"ok": False, "message": "缺少账号/密码，请先在编辑中录入凭据（M10 CLOUD 账套留空=2052 简体中文）"}
    else:
        if not c.acct_id or not c.username or not c.password_enc:
            return {"ok": False, "message": "缺少账套/集成账号/密码，请先在编辑中录入凭据"}
    _invalidate_session(c.id)
    try:
        _ensure_m10_session(db, c) if is_m10 else _ensure_k3_session(db, c)
    except BizError as exc:
        return {"ok": False, "message": exc.message}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"连接测试异常：{exc}"}
    mode_label = "M10 CLOUD Open API" if is_m10 else "星空 ValidateUser"
    return {"ok": True, "message": f"连接成功（{mode_label} 登录通过）"}


# ---------------------------------------------------------------------------
# 接口定义 CRUD
# ---------------------------------------------------------------------------


def list_endpoints(db: Session, connector_id: Optional[int] = None) -> Dict[str, Any]:
    stmt = (
        select(ApiEndpoint)
        .options(selectinload(ApiEndpoint.connector))
        .order_by(ApiEndpoint.connector_id, ApiEndpoint.id)
    )
    if connector_id is not None:
        stmt = stmt.where(ApiEndpoint.connector_id == connector_id)
    rows = db.scalars(stmt).all()
    return {"items": [_endpoint_out(db, e) for e in rows]}


def _get_endpoint_or_404(db: Session, endpoint_id: int) -> ApiEndpoint:
    e = db.get(ApiEndpoint, endpoint_id)
    if e is None:
        raise BizError(BizCode.NOT_FOUND, "接口不存在", 404)
    return e


def _validate_endpoint_shape(connector: ApiConnector, path: str, params_json: Optional[str]) -> None:
    """接口 path/params_json 与接入程序协议一致性校验（auth_mode 分档）。"""
    is_m10 = (connector.auth_mode or "k3cloud") == "m10cloud"
    if is_m10:
        if not path.startswith("/Open/"):
            raise BizError(BizCode.PARAM_INVALID, "m10cloud 接口 path 必须是 /Open/ 服务路径（如 /Open/auth/order/view）")
        if params_json:
            try:
                parsed = json.loads(params_json)
            except Exception as exc:
                raise BizError(BizCode.PARAM_INVALID, "params_json 不是合法 JSON") from exc
            if not isinstance(parsed, dict):
                raise BizError(BizCode.PARAM_INVALID, "m10cloud 接口 params_json 必须是 JSON 对象模板（如 {\"number\",\"json\"}）")
    else:
        if not KD_PATH_PATTERN.match(path):
            raise BizError(BizCode.PARAM_INVALID, "path 必须是 kdsvc 服务路径（/^/…\\.common\\.kdsvc$/）")
        if params_json:
            try:
                parsed = json.loads(params_json)
            except Exception as exc:
                raise BizError(BizCode.PARAM_INVALID, "params_json 不是合法 JSON") from exc
            if not isinstance(parsed, list):
                raise BizError(BizCode.PARAM_INVALID, "kdsvc 接口 params_json 必须是位置参数数组（JSON 数组）")


def create_endpoint(
    db: Session, payload, operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    connector = _get_connector_or_404(db, payload.connector_id)
    _validate_endpoint_shape(connector, payload.path, payload.params_json)
    e = ApiEndpoint(
        connector_id=payload.connector_id,
        name=payload.name,
        path=payload.path,
        params_json=payload.params_json,
        description=payload.description,
        enabled=payload.enabled,
        created_by=operator_id,
    )
    db.add(e)
    db.flush()
    write_audit(
        db,
        action="api_endpoint.create",
        user_id=operator_id,
        target=f"api_endpoint:{e.id}",
        detail={"endpoint_id": e.id, "name": e.name, "path": e.path, "operator": operator},
        ip=ip,
    )
    db.commit()
    return _endpoint_out(db, e)


def update_endpoint(
    db: Session, endpoint_id: int, payload, operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    e = _get_endpoint_or_404(db, endpoint_id)
    data = payload.model_dump(exclude_unset=True)
    if "path" in data or "params_json" in data:
        _validate_endpoint_shape(e.connector, data.get("path", e.path), data.get("params_json", e.params_json))
    changed: List[str] = []
    for field in ("name", "path", "params_json", "description", "enabled"):
        if field not in data:
            continue
        if getattr(e, field) != data[field]:
            setattr(e, field, data[field])
            changed.append(field)
    if changed:
        e.updated_at = utcnow()
        write_audit(
            db,
            action="api_endpoint.update",
            user_id=operator_id,
            target=f"api_endpoint:{e.id}",
            detail={"endpoint_id": e.id, "changed": changed, "operator": operator},
            ip=ip,
        )
        db.commit()
    return _endpoint_out(db, e)


def delete_endpoint(
    db: Session, endpoint_id: int, operator_id: int, operator: str, ip: str
) -> None:
    e = _get_endpoint_or_404(db, endpoint_id)
    name = e.name
    db.delete(e)
    write_audit(
        db,
        action="api_endpoint.delete",
        user_id=operator_id,
        target=f"api_endpoint:{endpoint_id}",
        detail={"endpoint_id": endpoint_id, "name": name, "operator": operator},
        ip=ip,
    )
    db.commit()


# ---------------------------------------------------------------------------
# 用户-接口授权
# ---------------------------------------------------------------------------


def list_grants(db: Session, endpoint_id: int) -> List[Dict[str, Any]]:
    _get_endpoint_or_404(db, endpoint_id)
    rows = db.execute(
        select(ApiEndpointGrant, SysUser.username)
        .join(SysUser, SysUser.id == ApiEndpointGrant.user_id)
        .where(ApiEndpointGrant.endpoint_id == endpoint_id)
        .order_by(ApiEndpointGrant.id)
    ).all()
    return [
        {
            "id": g.id,
            "user_id": g.user_id,
            "username": username,
            "endpoint_id": g.endpoint_id,
            "endpoint_name": g.endpoint.name if g.endpoint else None,
            "created_at": g.created_at.isoformat() if g.created_at else None,
        }
        for g, username in rows
    ]


def bind_grant(
    db: Session, payload, operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    ep = _get_endpoint_or_404(db, payload.endpoint_id)
    user = db.get(SysUser, payload.user_id)
    if user is None:
        raise BizError(BizCode.NOT_FOUND, "用户不存在", 404)
    exists = db.scalar(
        select(ApiEndpointGrant).where(
            ApiEndpointGrant.user_id == payload.user_id,
            ApiEndpointGrant.endpoint_id == payload.endpoint_id,
        )
    )
    if exists is not None:
        raise BizError(BizCode.UNIQUE_CONFLICT, "该用户已授权此接口", 409)
    g = ApiEndpointGrant(user_id=payload.user_id, endpoint_id=payload.endpoint_id, created_by=operator_id)
    db.add(g)
    db.flush()
    write_audit(
        db,
        action="api_grant.bind",
        user_id=operator_id,
        target=f"api_endpoint:{ep.id}",
        detail={"grant_id": g.id, "user_id": payload.user_id, "username": user.username,
                "endpoint_id": ep.id, "operator": operator},
        ip=ip,
    )
    db.commit()
    return {
        "id": g.id,
        "user_id": g.user_id,
        "username": user.username,
        "endpoint_id": g.endpoint_id,
        "endpoint_name": ep.name,
        "created_at": g.created_at.isoformat() if g.created_at else None,
    }


def unbind_grant(
    db: Session, grant_id: int, operator_id: int, operator: str, ip: str
) -> None:
    g = db.get(ApiEndpointGrant, grant_id)
    if g is None:
        raise BizError(BizCode.NOT_FOUND, "授权记录不存在", 404)
    user_id, endpoint_id = g.user_id, g.endpoint_id
    db.delete(g)
    write_audit(
        db,
        action="api_grant.unbind",
        user_id=operator_id,
        target=f"api_endpoint:{endpoint_id}",
        detail={"grant_id": grant_id, "user_id": user_id, "endpoint_id": endpoint_id, "operator": operator},
        ip=ip,
    )
    db.commit()


def list_grant_users(db: Session) -> List[Dict[str, Any]]:
    """授权候选用户清单（启用状态），供授权面板下拉。"""
    rows = db.execute(
        select(SysUser.id, SysUser.username, SysUser.name)
        .where(SysUser.status == "active")
        .order_by(SysUser.id)
    ).all()
    return [{"id": r[0], "username": r[1], "display_name": r[2]} for r in rows]


# ---------------------------------------------------------------------------
# 执行代理（星空 kdsvc）
# ---------------------------------------------------------------------------


def _ensure_invoke_allowed(db: Session, endpoint_id: int, user) -> None:
    """第二道闸：持 api:manage 的用户豁免；否则必须有接口级授权行。"""
    if "api:manage" in (user.permissions or []):
        return
    row = db.scalar(
        select(ApiEndpointGrant.id).where(
            ApiEndpointGrant.user_id == user.id, ApiEndpointGrant.endpoint_id == endpoint_id
        )
    )
    if row is None:
        raise BizError(BizCode.PERMISSION_DENIED, "未授权使用该 API 接口，请联系管理员在 API 管理中授权", 403)


def _invalidate_session(connector_id: int) -> None:
    with _session_lock:
        _session_cache.pop(connector_id, None)
        _m10_ot_cache.pop(connector_id, None)


def _render_params(params_json: Optional[str], overrides: Optional[Dict[str, str]]) -> List[str]:
    """参数模板 → 位置参数字符串数组：dict 元素字符串化 + {{var}} 占位符替换。"""
    if not params_json:
        return []
    arr = json.loads(params_json)
    if not isinstance(arr, list):
        raise BizError(BizCode.PARAM_INVALID, "params_json 必须是位置参数数组")
    ov = {k: ("" if v is None else str(v)) for k, v in (overrides or {}).items()}

    def render(text: str) -> str:
        out = PLACEHOLDER_PATTERN.sub(lambda m: ov.get(m.group(1), m.group(0)), text)
        miss = PLACEHOLDER_PATTERN.search(out)
        if miss:
            # fail-closed：占位符缺值原样发给业务系统（如星空 Save FNumber="{{number}}"）会造出脏数据
            raise BizError(BizCode.PARAM_INVALID, f"参数模板占位符 {{{{{miss.group(1)}}}}} 缺少对应的覆盖值，请在执行参数中提供")
        return out

    out: List[str] = []
    for el in arr:
        if isinstance(el, dict):
            el = json.dumps(el, ensure_ascii=False)
        elif not isinstance(el, str):
            el = json.dumps(el, ensure_ascii=False)
        out.append(render(el))
    return out


def _kd_post(base_url: str, path: str, parameters: List[Any], cookies=None, timeout: int = _INVOKE_TIMEOUT):
    """星空 kdsvc 统一 POST：body={"parameters":[...]}。base_url 与 path 的 /k3cloud 前缀去重
    （接入程序地址惯例带 /k3cloud 结尾，而接口 path 种子数据也带 /k3cloud 前缀，直接拼接会双前缀 404）。"""
    b = base_url.rstrip("/")
    p = path if path.startswith("/") else "/" + path
    if b.endswith("/k3cloud") and p.startswith("/k3cloud/"):
        p = p[len("/k3cloud"):]
    return requests.post(b + p, json={"parameters": parameters}, cookies=cookies, timeout=timeout)


def _ensure_k3_session(db: Session, c: ApiConnector) -> requests.cookies.RequestsCookieJar:
    """星空登录（ValidateUser）+ 进程内 Cookie 会话缓存（过期/缺失自动重登）。"""
    now = time.time()
    with _session_lock:
        cached = _session_cache.get(c.id)
        if cached and cached[1] > now:
            return cached[0]
    if not c.acct_id or not c.username or not c.password_enc:
        raise BizError(BizCode.PARAM_INVALID, "接入程序缺少账套/集成账号/密码，请先在 API 管理中补全凭据")
    try:
        password = unprotect(c.password_enc).decode("utf-8")
    except Exception as exc:
        raise BizError(BizCode.INTERNAL_ERROR, "集成账号凭据解密失败，请重新录入密码", 500) from exc
    try:
        resp = _kd_post(
            c.base_url,
            "/k3cloud/Kingdee.BOS.WebApi.ServicesStub.AuthService.ValidateUser.common.kdsvc",
            [c.acct_id, c.username, password, 2052],
        )
    except requests.Timeout as exc:
        raise BizError(BizCode.PREVIEW_TIMEOUT, "星空登录超时，请稍后重试", 504) from exc
    except requests.RequestException as exc:
        raise BizError(BizCode.DS_UNREACHABLE, "星空服务不可达，请检查接入程序地址", 502) from exc
    finally:
        password = ""
    if resp.status_code != 200:
        raise BizError(BizCode.DS_UNREACHABLE, f"星空登录失败（HTTP {resp.status_code}）", 502)
    try:
        body = resp.json()
    except Exception as exc:
        raise BizError(BizCode.DS_UNREACHABLE, "星空登录响应不是 JSON", 502) from exc
    if body.get("LoginResultType") != 1:
        msg = (body.get("Message") or body.get("MessageCode") or "账号或密码错误")
        raise BizError(BizCode.DS_UNREACHABLE, f"星空登录失败：{msg}", 502)
    with _session_lock:
        _session_cache[c.id] = (resp.cookies, time.time() + _SESSION_TTL_SECONDS)
    return resp.cookies


# ---------------------------------------------------------------------------
# M10 CLOUD Open API 执行代理（auth_mode=m10cloud，033；协议据本机 9904 反编译核定）
# ---------------------------------------------------------------------------

_M10_VERSION_B64 = base64.b64encode(b"opendll1.0").decode()
_M10_PREFIX_CONFIG_KEY = "m10cloud_openapi_prefix"  # sys_config 键：WebApi OpenAPITokenPrefix（管理员录入，不入库）
_M10_LOCALID_DEFAULT = "2052"  # acct_id 留空时的语言 ID（2052=简体中文）
_m10_ot_cache: Dict[int, str] = {}  # connector_id → OT cookie 明值（v-operate 签名要用，CookieJar 取值受 domain/path 限制）


def _m10_des_b64(data: str) -> str:
    """MEncode 复刻：DES-CBC（key=IV=b'12345678'）+ PKCS7 + base64（同 BMSController.MEncode）。

    .NET CreateEncryptor(key, iv) 默认 CBC——已用厂商库管理员 FPWD 密文反解实证（ECB 反解不成文）。"""
    from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
    from cryptography.hazmat.primitives.ciphers import Cipher, modes
    from cryptography.hazmat.primitives.padding import PKCS7

    enc = Cipher(TripleDES(b"12345678"), modes.CBC(b"12345678")).encryptor()
    padder = PKCS7(64).padder()
    padded = padder.update(data.encode("utf-8")) + padder.finalize()
    return base64.b64encode(enc.update(padded) + enc.finalize()).decode()


def _b64_text(s: str) -> str:
    return base64.b64encode(s.encode("utf-8")).decode()


def _m10_localid(c: ApiConnector) -> str:
    return (c.acct_id or "").strip() or _M10_LOCALID_DEFAULT


def _m10_parse_login_error(resp: requests.Response) -> str:
    try:
        body = resp.json()
        msg = body.get("LoginResultMessage") if isinstance(body, dict) else None
    except Exception:  # noqa: BLE001
        msg = resp.text[:200]
    if not isinstance(msg, str) or not msg.strip():
        return f"HTTP {resp.status_code}"
    return msg


def _ensure_m10_session(db: Session, c: ApiConnector) -> requests.cookies.RequestsCookieJar:
    """M10 CLOUD 登录（/Open/ValidateLogin）+ 进程内会话缓存。

    厂商硬件授权闸（HDID.CheckSN）未激活时登录在库层抛「请先更新授权码！」，
    响应 LoginResultMessage 携带该文案 → 如实转换为授权未激活错误（不绕过）。
    """
    now = time.time()
    with _session_lock:
        cached = _session_cache.get(c.id)
        if cached and cached[1] > now and _m10_ot_cache.get(c.id):
            return cached[0]
    if not c.username or not c.password_enc:
        raise BizError(BizCode.PARAM_INVALID, "接入程序缺少账号/密码，请先在 API 管理中补全凭据")
    try:
        password = unprotect(c.password_enc).decode("utf-8")
    except Exception as exc:
        raise BizError(BizCode.INTERNAL_ERROR, "集成账号凭据解密失败，请重新录入密码", 500) from exc
    localid = _m10_localid(c)
    headers = {
        "v-version": _M10_VERSION_B64,
        "v-timestamp": _b64_text(str(int(time.time() * 1000))),
        "X-Option-User-LOCALID": _b64_text(localid),
    }
    try:
        resp = requests.post(
            c.base_url.rstrip("/") + "/Open/ValidateLogin",
            json={"username": c.username, "password": password, "localid": localid},
            headers=headers,
            timeout=_INVOKE_TIMEOUT,
        )
    except requests.Timeout as exc:
        raise BizError(BizCode.PREVIEW_TIMEOUT, "M10 CLOUD 登录超时，请稍后重试", 504) from exc
    except requests.RequestException as exc:
        raise BizError(BizCode.DS_UNREACHABLE, "M10 CLOUD 服务不可达，请检查接入程序地址", 502) from exc
    finally:
        password = ""
    if resp.status_code != 200:
        body_text = ""
        try:
            body_text = resp.text[:2000]
        except Exception:  # noqa: BLE001
            pass
        if "500.30" in body_text or "ANCM In-Process Start Failure" in body_text:
            raise BizError(
                BizCode.DS_UNREACHABLE,
                "M10 CLOUD WebApi 服务未能启动（HTTP 500.30，通常为授权未激活，请先在授权工具中更新授权码）",
                502,
            )
        raise BizError(BizCode.DS_UNREACHABLE, f"M10 CLOUD 登录失败（HTTP {resp.status_code}）", 502)
    msg = _m10_parse_login_error(resp)
    if "授权码" in msg:
        raise BizError(BizCode.DS_UNREACHABLE, "M10 CLOUD WebApi 授权未激活（请先更新授权码）", 502)
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001
        body = {}
    if not (isinstance(body, dict) and body.get("LoginResultType") == 1):
        raise BizError(BizCode.DS_UNREACHABLE, f"M10 CLOUD 登录失败：{msg}", 502)
    ot = next((ck.value for ck in resp.cookies if ck.name == "OT"), None)
    if not ot:
        raise BizError(BizCode.DS_UNREACHABLE, "M10 CLOUD 登录响应缺少会话 Cookie（OT）", 502)
    with _session_lock:
        _session_cache[c.id] = (resp.cookies, time.time() + _SESSION_TTL_SECONDS)
        _m10_ot_cache[c.id] = ot
    return resp.cookies


def _m10_auth_headers(db: Session, c: ApiConnector, path: str) -> Tuple[requests.cookies.RequestsCookieJar, Dict[str, str]]:
    """/Open/auth/* 签名头（OPAuthFilter 链）+ 会话 Cookie。

    v-operate = base64( MEncode(OT.v-operatename.path小写) + "." + base64(permcode) )；
    permcode 取 OpenAPITokenPrefix 本身（prefix.Contains(permcode) 恒真）。
    """
    prefix = get_config(_M10_PREFIX_CONFIG_KEY, default=None)
    if not prefix or not str(prefix).strip():
        raise BizError(
            BizCode.PARAM_INVALID,
            "系统配置缺少 m10cloud_openapi_prefix（M10 CLOUD WebApi 的 OpenAPITokenPrefix），请联系管理员在系统配置中录入",
        )
    cookies = _ensure_m10_session(db, c)
    ot = _m10_ot_cache.get(c.id)
    if not ot:
        cookies = _ensure_m10_session(db, c)
        ot = _m10_ot_cache.get(c.id) or ""
    operatename = path.strip("/").replace("/", ".").lower()
    signature = _m10_des_b64(f"{ot}.{operatename}.{path.lower()}")
    usernumber = None
    try:
        usernumber = cookies.get("USERNUMBER")
    except Exception:  # noqa: BLE001
        usernumber = None
    headers = {
        "v-version": _M10_VERSION_B64,
        "v-timestamp": _b64_text(str(int(time.time() * 1000))),
        "v-operate": _b64_text(f"{signature}.{_b64_text(str(prefix))}"),
        "v-operatename": _b64_text(operatename),
        "X-Option-User-USER": _b64_text(usernumber or c.username or ""),
        "X-Option-User-LOCALID": _b64_text(_m10_localid(c)),
    }
    return cookies, headers


def _m10_post(base_url: str, path: str, body: Dict[str, Any], cookies=None, headers=None, timeout: int = _INVOKE_TIMEOUT):
    """M10 CLOUD Open API 统一 POST：body 原样为 JSON 对象（如 {"number","json"}）。"""
    b = base_url.rstrip("/")
    p = path if path.startswith("/") else "/" + path
    return requests.post(b + p, json=body, cookies=cookies, headers=headers or {}, timeout=timeout)


def _render_m10_params(params_json: Optional[str], overrides: Optional[Dict[str, str]]) -> Dict[str, str]:
    """m10cloud 参数模板 → JSON 对象：值为字符串做 {{var}} 占位符替换（fail-closed 同 kdsvc 口径）。"""
    obj: Dict[str, Any] = {}
    if params_json:
        parsed = json.loads(params_json)
        if not isinstance(parsed, dict):
            raise BizError(BizCode.PARAM_INVALID, "m10cloud 接口 params_json 必须是 JSON 对象模板（如 {\"number\",\"json\"}）")
        obj = parsed
    ov = {k: ("" if v is None else str(v)) for k, v in (overrides or {}).items()}
    out: Dict[str, str] = {}
    for key, val in obj.items():
        text = val if isinstance(val, str) else json.dumps(val, ensure_ascii=False)
        text = PLACEHOLDER_PATTERN.sub(lambda m: ov.get(m.group(1), m.group(0)), text)
        miss = PLACEHOLDER_PATTERN.search(text)
        if miss:
            raise BizError(BizCode.PARAM_INVALID, f"参数模板占位符 {{{{{miss.group(1)}}}}} 缺少对应的覆盖值，请在执行参数中提供")
        out[str(key)] = text
    return out


def _extract_record_id(result: Any) -> Optional[str]:
    """星空成功响应 → 新增记录的表序号 ID（Save → Result.Id）；查询类响应无 Id 返回 None。"""
    if not isinstance(result, dict):
        return None
    rid = result.get("Id")
    if rid is None or rid == "" or isinstance(rid, (dict, list)):
        return None
    return str(rid)


_KD_OP_RE = re.compile(r"\.([A-Za-z]+)\.common\.kdsvc")


def _extract_write_detail(parameters: List[Any], path: str, body: Any) -> Optional[Dict[str, Any]]:
    """写入业务数据内容快照（business_data，越详细越好）：操作名/FormId/渲染后 Model 实值/星空完整 Result。

    泛化 best-effort：Save 形如 [FormId, {"Model":{…}}]（第二参亦可为 JSON 字符串，
    位置参数中的 FormId 字符串或同层 FormId 键均可识别）；查询类无 Model → 仅留 result。
    """
    detail: Dict[str, Any] = {}
    op = _KD_OP_RE.search(path or "")
    if op:
        detail["operation"] = op.group(1)
    for el in parameters or []:
        if "form_id" in detail and "model" in detail:
            break
        d = el if isinstance(el, dict) else None
        if d is None and isinstance(el, str):
            s = el.strip()
            if s[:1] in ("{", "["):
                try:
                    parsed = json.loads(s)
                    d = parsed if isinstance(parsed, dict) else None
                except Exception:  # noqa: BLE001
                    d = None
        if d is None:
            if "form_id" not in detail and isinstance(el, str) and el.strip() and el.strip()[:1] not in ("{", "["):
                detail["form_id"] = el.strip()
            continue
        if "model" not in detail and isinstance(d.get("Model"), (dict, list)):
            detail["model"] = d["Model"]
        if "form_id" not in detail and isinstance(d.get("FormId"), str):
            detail["form_id"] = d["FormId"]
    if isinstance(body, dict):
        detail["result"] = body.get("Result", body)
    detail = {k: v for k, v in detail.items() if v is not None}
    return detail or None


def _data_log_out(r: ApiDataLog) -> Dict[str, Any]:
    return {
        "id": r.id,
        "endpoint_id": r.endpoint_id,
        "endpoint_name": r.endpoint_name,
        "connector_name": r.connector_name,
        "username": r.username,
        "parameters": r.parameters,
        "status": r.status,
        "http_status": r.http_status,
        "latency_ms": r.latency_ms,
        "record_id": r.record_id,
        "business_data": r.business_data,
        "response_excerpt": r.response_excerpt,
        "error_message": r.error_message,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


def list_data_records(
    db: Session,
    page: int,
    size: int,
    endpoint_id: Optional[int] = None,
    status: Optional[str] = None,
    order: str = "id_desc",
) -> Dict[str, Any]:
    """API 数据记录分页列表（028；id 倒序=最新在前）。

    2026-10-16 流水页目录改版 B3：order 支持正/倒序、counts 给页签全局计数。
    counts 与列表同 WHERE 但去掉 status 维度（页签本身）。本表不按用户隔离，
    鉴权闸在路由层 api:manage（越权 40301），故此处不加 user 过滤。
    """
    page = max(1, page)
    size = min(max(1, size), 100)
    where = []
    count_where = []
    if endpoint_id is not None:
        ep_filter = ApiDataLog.endpoint_id == endpoint_id
        where.append(ep_filter)
        count_where.append(ep_filter)
    if status in ("ok", "error"):
        where.append(ApiDataLog.status == status)
    base = select(ApiDataLog).where(*where) if where else select(ApiDataLog)
    total = db.scalar(
        select(func.count()).select_from(ApiDataLog).where(*count_where) if count_where
        else select(func.count()).select_from(ApiDataLog)
    )
    order_by = ApiDataLog.id.asc() if order == "id_asc" else ApiDataLog.id.desc()
    rows = db.scalars(
        base.order_by(order_by).offset((page - 1) * size).limit(size)
    ).all()
    counts = {"ok": 0, "error": 0}
    status_stmt = (select(ApiDataLog.status, func.count())
                   .where(*count_where) if count_where else select(ApiDataLog.status, func.count()))
    for st, n in db.execute(status_stmt.group_by(ApiDataLog.status)).all():
        if st in counts:
            counts[str(st)] = int(n)
    return {"items": [_data_log_out(r) for r in rows], "total": int(total or 0),
            "page": page, "size": size, "counts": counts}


def get_data_record(db: Session, record_id: int) -> Dict[str, Any]:
    """单条调用留痕详情（B5）：详情页要能被刷新/深链打开，不能假设那一行还在当前页。"""
    row = db.get(ApiDataLog, record_id)
    if row is None:
        raise BizError(BizCode.NOT_FOUND, "资源不存在或已被删除", 404)
    return _data_log_out(row)


def execute_endpoint(
    db: Session, endpoint_id: int, payload, user, operator: str, ip: str
) -> Dict[str, Any]:
    """执行接口：授权双闸 → 登录（缓存会话）→ 按协议调用（k3cloud kdsvc / m10cloud Open API）→ Result 透出。

    028 起：通过双闸后的每次调用落一行 api_data_log（成功/失败都落）；
    成功行 record_id=对方系统回写的表序号 ID（星空 Save → Result.Id），
    失败行 error_message 承接 BizError 文案。审计 api_endpoint.execute 不变。
    """
    _ensure_invoke_allowed(db, endpoint_id, user)
    e = _get_endpoint_or_404(db, endpoint_id)
    if e.enabled != True:  # noqa: E712
        raise BizError(BizCode.PARAM_INVALID, "该接口已停用")
    c = _get_connector_or_404(db, e.connector_id)
    if c.enabled != True:  # noqa: E712
        raise BizError(BizCode.PARAM_INVALID, "所属接入程序已停用")

    is_m10 = (c.auth_mode or "k3cloud") == "m10cloud"
    label = "M10 CLOUD" if is_m10 else "星空"
    overrides = payload.overrides if payload else None
    parameters = _render_m10_params(e.params_json, overrides) if is_m10 else _render_params(e.params_json, overrides)
    if is_m10:
        cookies, extra_headers = _m10_auth_headers(db, c, e.path)
    else:
        cookies, extra_headers = _ensure_k3_session(db, c), {}

    started = time.time()
    http_status: Optional[int] = None
    error_message: Optional[str] = None
    body: Any = None
    fail: Optional[BizError] = None

    try:
        if is_m10:
            resp = _m10_post(c.base_url, e.path, parameters, cookies=cookies, headers=extra_headers)
        else:
            resp = _kd_post(c.base_url, e.path, parameters, cookies=cookies)
        http_status = resp.status_code
        if resp.status_code == 401 or (
            resp.headers.get("Content-Type", "").startswith("text/html") and resp.status_code >= 400
        ):
            _invalidate_session(c.id)
            fail = BizError(BizCode.DS_UNREACHABLE, f"{label}会话失效且重登失败，请稍后重试", 502)
        elif resp.status_code != 200:
            _invalidate_session(c.id)
            fail = BizError(BizCode.DS_UNREACHABLE, f"{label}接口调用失败（HTTP {resp.status_code}）", 502)
        else:
            try:
                body = resp.json()
            except Exception as exc:  # noqa: BLE001
                fail = BizError(BizCode.DS_UNREACHABLE, f"{label}接口响应不是 JSON", 502)
    except requests.Timeout:
        _invalidate_session(c.id)
        error_message = f"{label}接口调用超时"
        fail = BizError(BizCode.PREVIEW_TIMEOUT, f"{label}接口调用超时，请稍后重试", 504)
    except requests.RequestException:
        _invalidate_session(c.id)
        error_message = f"{label}服务不可达"
        fail = BizError(BizCode.DS_UNREACHABLE, f"{label}服务不可达，请检查接入程序地址", 502)

    latency_ms = int((time.time() - started) * 1000)

    success = False
    message: Optional[str] = None
    record_id: Optional[str] = None
    result: Optional[Dict[str, Any]] = None
    if fail is not None:
        message = fail.message
        error_message = error_message or fail.message
    elif isinstance(body, list):
        # 查询类接口（ExecuteBillQuery）真实回包是裸二维数组（行数组），无 Result 包装——实测星空 9.0 形状
        success = True
        result = {"table": body}
    else:
        result = body.get("Result") if isinstance(body, dict) else None
        status = (result or {}).get("ResponseStatus") if isinstance(result, dict) else None
        success = bool(status and status.get("IsSuccess"))
        if success:
            record_id = _extract_record_id(result)
        else:
            errors = (status or {}).get("Errors") or []
            message = "; ".join(str(x.get("Message", x)) if isinstance(x, dict) else str(x) for x in errors[:3]) or f"{label}接口返回失败"
            if not status:
                message = f"{label}接口响应缺少 Result.ResponseStatus（检查 path 与参数是否匹配）"
            error_message = message

    # 028：api_data_log 落行（成功/失败都落；成功行带对方系统回写的表序号 ID）
    # business_data：写入业务数据内容快照（操作名/请求实值/对方完整 Result）
    if is_m10:
        write_detail: Dict[str, Any] = {"operation": e.path.strip("/").replace("/", "."), "request": parameters}
        if isinstance(body, dict) and "Result" in body:
            write_detail["result"] = body.get("Result")
        write_detail = {k: v for k, v in write_detail.items() if v is not None} or None
    else:
        write_detail = _extract_write_detail(parameters, e.path, body)
    db.add(ApiDataLog(
        tenant_id=e.tenant_id,
        endpoint_id=e.id,
        endpoint_name=e.name,
        connector_id=c.id,
        connector_name=c.name,
        user_id=user.id,
        username=operator,
        parameters=json.dumps(parameters, ensure_ascii=False)[:4000],
        status="ok" if success else "error",
        http_status=http_status,
        latency_ms=latency_ms,
        record_id=record_id,
        business_data=json.dumps(write_detail, ensure_ascii=False)[:50000] if write_detail else None,
        response_excerpt=json.dumps(body, ensure_ascii=False)[:2000] if body is not None else None,
        error_message=error_message,
    ))
    write_audit(
        db,
        action="api_endpoint.execute",
        user_id=user.id,
        target=f"api_endpoint:{endpoint_id}",
        detail={"endpoint_id": endpoint_id, "name": e.name, "success": success,
                "latency_ms": latency_ms, "record_id": record_id, "operator": operator},
        ip=ip,
    )
    db.commit()

    if fail is not None:
        raise fail

    return {
        "success": success,
        "latency_ms": latency_ms,
        "message": message,
        "record_id": record_id,
        "data": result if success else None,
    }
