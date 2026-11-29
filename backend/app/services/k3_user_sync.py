"""K3 星空用户同步服务（迭代 15 / 029 DDL）：本机金蝶云星空 SEC_User → sys_user 单向 upsert。

红线：
- 新建用户密码随机生成（bcrypt 哈希入库），明文不落库、不进日志、不进审计、不回显——
  登录前须管理员在用户管理中重置（重置走既有 user.reset_password 闸）；
- 星空凭据复用 api_mgmt 接入程序（DPAPI CurrentUser 解密），本服务零凭据接触；
- 平台内置 admin（username='admin'）永不改写；非同步来源用户的密码/角色永不动。

口径：
- upsert 按 username（tenant 1）匹配：新建 status 随 FForbidStatus（A=active/B=disabled）；
  已存在仅同步 status（B→disabled 联动停用），不改姓名/密码/角色（本地编辑不被冲掉）；
- FForbidStatus：星空口径 A=可用、B=禁用；未知值按 A 容错；
- 内置账号跳过：Administrator / Guest（星空系统内设，无业务意义）；
- source='k3cloud' + ext_id=FUserID 标记来源；本地用户不在星空不回删（单向）。
"""
from __future__ import annotations

import logging
import secrets
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import BizError, BizCode
from app.core.security import hash_password
from app.models.api_mgmt import ApiConnector
from app.models.rbac import SysUser
from app.services.audit_service import write_audit

logger = logging.getLogger(__name__)

# SEC_User 查询字段（029 探针实证：FNumber/FMobile 等字段不存在，勿扩）
_SEC_USER_FORM_ID = "SEC_User"
_SEC_USER_FIELD_KEYS = "FUserID,FName,FForbidStatus,FDescription,FCreateDate"
_PAGE_SIZE = 500
_MAX_PAGES = 20  # 单次同步护栏：最多 10000 用户
# 星空内设账号跳过（无业务意义，也不应进平台用户列表）
_BUILTIN_SKIP = {"Administrator", "Guest"}
# 平台保护账号：即使星空同名也绝不改写
_PROTECTED_USERNAMES = {"admin"}
# FFOrbidStatus 星空口径：A=可用 B=禁用；未知值按可用容错
_FORBIDDEN_FLAG = "B"

# 测试注入点：替换星空拉取函数（生产恒 None）
fetch_users_override: Optional[Callable[[Session], List[Dict[str, Any]]]] = None


def _load_connector(db: Session) -> ApiConnector:
    """取启用的星空接入程序（code=k3cloud 优先，否则首个启用且有账套凭据的）。"""
    c = db.scalar(
        select(ApiConnector).where(ApiConnector.code == "k3cloud", ApiConnector.enabled == True)  # noqa: E712
    )
    if c is None:
        rows = db.scalars(
            select(ApiConnector)
            .where(ApiConnector.enabled == True)  # noqa: E712
            .order_by(ApiConnector.id)
        ).all()
        c = next((r for r in rows if r.acct_id and r.username and r.password_enc), None)
    if c is None:
        raise BizError(
            BizCode.PARAM_INVALID,
            "未找到启用的星空接入程序，请先在 API 管理中配置账套与集成账号",
            400,
        )
    if not c.acct_id or not c.username or not c.password_enc:
        raise BizError(
            BizCode.PARAM_INVALID, "星空接入程序缺少账套/集成账号/密码，请先在 API 管理中补全", 400
        )
    return c


def fetch_k3_users(db: Session) -> List[Dict[str, Any]]:
    """拉取星空 SEC_User 全量（分页 StartRow/Limit；服务端会话缓存复用 api_mgmt）。"""
    from app.services import api_mgmt_service  # 惰性导入防环

    c = _load_connector(db)
    cookies = api_mgmt_service._ensure_k3_session(db, c)
    out: List[Dict[str, Any]] = []
    start = 0
    for _page in range(_MAX_PAGES):
        body = {
            "FormId": _SEC_USER_FORM_ID,
            "FieldKeys": _SEC_USER_FIELD_KEYS,
            "StartRow": start,
            "Limit": _PAGE_SIZE,
        }
        import json as _json

        resp = api_mgmt_service._kd_post(
            c.base_url,
            "/k3cloud/Kingdee.BOS.WebApi.ServicesStub.DynamicFormService.ExecuteBillQuery.common.kdsvc",
            [_json.dumps(body, ensure_ascii=False)],
            cookies=cookies,
        )
        if resp.status_code != 200:
            raise BizError(BizCode.DS_UNREACHABLE, f"星空用户查询失败（HTTP {resp.status_code}）", 502)
        rows = resp.json()
        if not isinstance(rows, list):
            # 星空业务错误回包（如字段不存在）是 dict：取 Errors 首条脱敏透出
            msg = "星空用户查询响应异常"
            try:
                err = ((rows or {}).get("Result") or {}).get("ResponseStatus", {}).get("Errors") or []
                if err:
                    msg = str(err[0].get("Message", msg))
            except Exception:  # noqa: BLE001
                pass
            raise BizError(BizCode.DS_UNREACHABLE, msg, 502)
        if not rows:
            break
        for row in rows:
            if not isinstance(row, list) or len(row) < 3:
                continue
            out.append(
                {
                    "ext_id": row[0],
                    "username": (row[1] or "").strip(),
                    "forbid": row[2],
                    "description": row[3],
                    "created_at": row[4],
                }
            )
        if len(rows) < _PAGE_SIZE:
            break
        start += _PAGE_SIZE
    return out


def _status_of(forbid: Any) -> str:
    return "disabled" if forbid == _FORBIDDEN_FLAG else "active"


def run_k3_user_sync(db: Session, operator_id: int, operator: str, ip: str) -> Dict[str, Any]:
    """执行同步：星空 SEC_User → sys_user 单向 upsert（口径见模块 docstring）。

    返回 {total, created, updated, skipped, items:[{username, name, status, action, ext_id}]}。
    """
    k3_rows = fetch_users_override(db) if fetch_users_override is not None else fetch_k3_users(db)
    result = upsert_synced_users(db, "k3cloud", normalize_k3_rows(k3_rows))
    write_audit(
        db,
        action="k3user.sync",
        user_id=operator_id,
        target="k3user:sync",
        detail={"total": result["total"], "created": result["created"],
                "updated": result["updated"], "skipped": result["skipped"], "operator": operator},
        ip=ip,
    )
    db.commit()
    return result


def normalize_k3_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """星空原始行 → 通用同步行（username/name/status/ext_id；status 已按 A/B 口径归一）。"""
    return [
        {
            "username": (r.get("username") or "").strip(),
            "name": (r.get("username") or "").strip(),
            "status": _status_of(r.get("forbid")),
            "ext_id": r.get("ext_id"),
        }
        for r in rows
    ]


def upsert_synced_users(
    db: Session,
    source: str,
    rows: List[Dict[str, Any]],
    only_usernames: Optional[List[str]] = None,
    skip_builtins: bool = True,
) -> Dict[str, Any]:
    """通用同步核心（迭代 15 改版抽屉）：归一行 → sys_user 单向 upsert（source=方案 code）。

    rows 口径：[{username, name, status('active'|'disabled'), ext_id}]，username 必非空。
    only_usernames：只同步所选账号（方案两步流的第二步）；None=全量（029 兼容）。
    返回 {total, created, updated, skipped, items}；不 commit（调用方审计后提交）。
    用户名匹配按 casefold 归一（SQL Server 排序规则不区分大小写：k3cloud 同步的
    'demo' 与 m10cloud 的 'Demo' 是同一平台账号，区分大小写匹配会 INSERT 撞
    UQ_sys_user_tenant_username 2627）。
    """
    selected = {u for u in (only_usernames or []) if u} if only_usernames is not None else None

    existing = {
        u.username.casefold(): u
        for u in db.scalars(select(SysUser).where(SysUser.tenant_id == 1)).all()
    }
    created = updated = skipped = 0
    items: List[Dict[str, Any]] = []
    seen: set = set()
    counted: set = set()  # 已计入 skipped 的账号（勾选模式下避免末尾重复计数）

    for row in rows:
        username = row["username"]
        if not username or (skip_builtins and username in _BUILTIN_SKIP):
            if selected is not None and username not in selected:
                continue
            skipped += 1
            counted.add(username.casefold())
            items.append({"username": username or "-", "name": username or "-",
                          "status": None, "action": "skipped", "ext_id": row.get("ext_id")})
            continue
        if selected is not None and username not in selected:
            continue
        if username.casefold() in seen:
            continue  # 同批次重复账号只落一次（casefold 归一）
        seen.add(username.casefold())
        status = row.get("status") or "active"

        u = existing.get(username.casefold())
        if u is None:
            # 新建：随机密码 bcrypt 入库（明文零落地），须管理员重置后才可登录
            random_pwd = secrets.token_urlsafe(24)
            u = SysUser(
                tenant_id=1,
                username=username,
                name=row.get("name") or username,
                pwd_hash=hash_password(random_pwd),
                status=status,
                must_change_pwd=False,
                token_version=0,
                pwd_changed_at=None,
                source=source,
                ext_id=row.get("ext_id"),
            )
            db.add(u)
            db.flush()
            created += 1
            action = "created"
        elif username in _PROTECTED_USERNAMES or u.id == 1:
            skipped += 1
            items.append({"username": username, "name": u.name, "status": u.status,
                          "action": "skipped", "ext_id": row.get("ext_id")})
            continue
        else:
            if u.status != status:
                u.status = status  # 单向联动：源禁用→平台停用 / 源启用→平台启用
                updated += 1
                action = "updated"
            else:
                action = "unchanged"
            u.source = source
            u.ext_id = row.get("ext_id")
        items.append({"username": username, "name": u.name, "status": u.status,
                      "action": action, "ext_id": row.get("ext_id")})

    if selected is not None:
        # 勾选了但源里已不存在（或被内设规则跳过前被过滤）的账号记 skipped
        # seen/counted 已 casefold，selected 也按 casefold 对账（避免 Demo/demo 误计）
        for username in {u for u in selected if u.casefold() not in seen | counted}:
            skipped += 1
            items.append({"username": username, "name": username, "status": None,
                          "action": "skipped", "ext_id": None})
        total = len(selected)
    else:
        total = len(rows)
    return {"total": total, "created": created, "updated": updated,
            "skipped": skipped, "items": items}


def list_synced_users(db: Session, source: str = "k3cloud") -> Dict[str, Any]:
    """同步名单（source=方案 code，含 ext_id/状态；username 升序）。"""
    rows = db.scalars(
        select(SysUser)
        .where(SysUser.tenant_id == 1, SysUser.source == source)
        .order_by(SysUser.username)
    ).all()
    return {
        "items": [
            {
                "id": u.id,
                "username": u.username,
                "name": u.name,
                "status": u.status,
                "ext_id": u.ext_id,
                "updated_at": u.updated_at.isoformat() if u.updated_at else None,
            }
            for u in rows
        ],
        "total": len(rows),
    }
