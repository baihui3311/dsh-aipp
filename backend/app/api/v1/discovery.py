"""网站连接配置（「发现」菜单）：单网址 + 可选备注，存 sys_config，先探后嵌。

口径（设计稿 界面设计稿-发现-网站连接配置-20261206.html）：
- 存储：sys_config(group=discovery, key=discovery.url / discovery.note)，不建新表；
- PUT 校验：仅 http/https、≤500 字符、无空白；不带协议自动补 https://；危险 scheme 拒绝；
- probe：服务端 10s 看响应头 X-Frame-Options / CSP frame-ancestors —— 先探后嵌；
  网络失败不拦 iframe（有的站只拦探测 UA），reason=probe_failed 由前端保留新标签兜底；
- 单用户本机平台：只挂 get_current_user，无权限点闸（与发布面同口径）。
"""
from __future__ import annotations

import re
from typing import Optional

import httpx
from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_current_user, get_db
from app.core.errors import BizCode, BizError
from app.models.config import SysConfig
from app.schemas.common import ok
from app.services import sys_config_service as scs

router = APIRouter(prefix="/discovery", tags=["discovery"])

_GROUP = "discovery"
_KEY_URL = "discovery.url"
_KEY_NOTE = "discovery.note"
MAX_URL = 500
PROBE_TIMEOUT = 10.0

_URL_RE = re.compile(r"^https?://[^\s]+$")
_SCHEME_RE = re.compile(r"^([a-zA-Z][a-zA-Z0-9+.\-]*)://")


class DiscoveryConfigIn(BaseModel):
    """PUT /discovery/config 请求体。"""

    url: str = Field(min_length=1, max_length=MAX_URL)
    note: Optional[str] = Field(default=None, max_length=64)


def normalize_url(url: str) -> str:
    """补协议 + 白名单校验；任何不合法 → 40001（原值由前端保留）。"""
    u = (url or "").strip()
    if not u:
        raise BizError(BizCode.PARAM_INVALID, "网址不能为空", 400)
    m = _SCHEME_RE.match(u)
    if m:
        scheme = m.group(1).lower()
        if scheme not in ("http", "https"):
            # javascript: / data: / ftp: 等一律拒绝（单用户本机也不放危险协议）
            raise BizError(BizCode.PARAM_INVALID, "仅支持 http/https 网址", 400)
    elif re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*:", u):
        # 单冒号伪协议形态（javascript:alert(1) 这类没有 //）同样拒绝，不得静默补 https://
        raise BizError(BizCode.PARAM_INVALID, "仅支持 http/https 网址", 400)
    else:
        u = "https://" + u
    if len(u) > MAX_URL:
        raise BizError(BizCode.PARAM_INVALID, f"网址最长 {MAX_URL} 字符", 400)
    if not _URL_RE.fullmatch(u):
        raise BizError(BizCode.PARAM_INVALID, "网址格式不合法（不得含空白）", 400)
    return u


def _upsert(db: Session, key: str, value: str, user_id: int, ip: str, description: str) -> None:
    try:
        scs.update_config(db, _GROUP, key, value, user_id, ip)
    except BizError as exc:
        if exc.code != BizCode.NOT_FOUND:
            raise
        scs.create_config(db, group_code=_GROUP, cfg_key=key, cfg_value=value,
                          value_type="string", description=description, user_id=user_id, ip=ip)


def _clear_note(db: Session, user_id: int, ip: str) -> None:
    """备注清空：行存在且非空则置空串（不删键，避免反复建删）。"""
    row = (
        db.query(SysConfig)
        .filter(SysConfig.tenant_id == scs._TENANT_ID, SysConfig.cfg_key == _KEY_NOTE)
        .first()
    )
    if row is not None and row.cfg_value:
        scs.update_config(db, _GROUP, _KEY_NOTE, "", user_id, ip)


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.get("/config", summary="网站连接配置（未配置时 url 为 null）")
def get_config(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok({"url": scs.get_config(_KEY_URL), "note": scs.get_config(_KEY_NOTE)})


@router.put("/config", summary="保存网站连接配置（upsert；仅 http/https）")
def put_config(payload: DiscoveryConfigIn, request: Request, db: Session = Depends(get_db),
               user: CurrentUser = Depends(get_current_user)) -> dict:
    url = normalize_url(payload.url)
    note = (payload.note or "").strip() or None
    ip = _ip(request)
    _upsert(db, _KEY_URL, url, user.id, ip, "发现页网站地址")
    if note is not None:
        _upsert(db, _KEY_NOTE, note, user.id, ip, "发现页网站备注")
    else:
        _clear_note(db, user.id, ip)
    return ok({"url": url, "note": note})


@router.get("/probe", summary="内嵌探活（X-Frame-Options / CSP frame-ancestors；先探后嵌）")
def probe(url: str = Query(min_length=1, max_length=MAX_URL)) -> dict:
    target = normalize_url(url)
    try:
        resp = httpx.get(target, timeout=PROBE_TIMEOUT, follow_redirects=True,
                         headers={"User-Agent": "M10Publisher-Discovery/1.0"})
    except httpx.HTTPError:
        # 网络失败不拦 iframe（有的站只拦探测 UA），前端保留「在新标签打开」兜底
        return ok({"embeddable": True, "http_status": None, "reason": "probe_failed"})
    headers = {k.lower(): str(v) for k, v in resp.headers.items()}
    xfo = headers.get("x-frame-options", "").strip().lower()
    if xfo in ("deny", "sameorigin"):
        return ok({"embeddable": False, "http_status": resp.status_code,
                   "reason": f"x-frame-options: {xfo}"})
    csp = headers.get("content-security-policy", "")
    for directive in csp.split(";"):
        parts = directive.strip().split()
        if parts and parts[0].lower() == "frame-ancestors":
            allowed = parts[1:]
            # 显式列出来源且不含 * → 我们不在名单里，视为禁止；'*' 或空指令集 = 放行
            if allowed and "*" not in allowed:
                return ok({"embeddable": False, "http_status": resp.status_code,
                           "reason": "csp frame-ancestors: " + " ".join(allowed)[:80]})
            break
    return ok({"embeddable": True, "http_status": resp.status_code, "reason": "allowed"})
