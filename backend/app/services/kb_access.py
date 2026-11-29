"""知识库访问判定（052 权限增强唯一入口，设计稿 §四 4.1）。

三层收口（设计稿 §二）：
  L1 功能权限点：kb:manage 管理面（全库全权短路）/ kb:read 只读检索面 /
     kb:use 对话消费面（chat_service 装配闸）
  L2 库级授权：kb_base.visibility_json（四模式，NULL=all 存量零漂移）∪
     kb_grant(scope='base') 点状授权 ∪ owner（自动持 manage）
  L3 文档级 ACL：kb_doc.visibility_json（NULL=继承库级）∪ kb_grant(scope='doc') ∪
     doc owner（自动持 write）

判定顺序（设计稿 §二，写死一处全链路复用）：
  kb:manage 全可见 → owner → 库级可见性/授权 → 文档级收紧/授权。
  解析失败 / 未知 mode → 按不可见（fail-safe，沿用 app_publish_service 口径）。
  perm 梯度 read<write<manage：visibility_json 命中只给 read；write/manage 须
  owner 或点状授权同梯度；高梯度授权满足低梯度请求。

不泄露存在性原则：无权对象一律 40401（同 kb_service._load_base 口径），
require_base / require_doc 统一走此语义；不区分"不存在"与"无权"。
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import List, Optional, Set

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.deps import CurrentUser
from app.core.errors import BizCode, BizError
from app.models.kb import KbBase, KbDoc, KbGrant
from app.models.rbac import SysRole

logger = logging.getLogger(__name__)

__all__ = [
    "PERM_RANK",
    "parse_visibility",
    "visibility_hit",
    "visible_base_ids",
    "visible_doc_ids",
    "can_base",
    "can_doc",
    "base_my_perm",
    "require_base",
    "require_doc",
    "require_base_manage",
    "SubjectSet",
]

# 权限梯度：高梯度授权满足低梯度请求
PERM_RANK = {"read": 0, "write": 1, "manage": 2}


@dataclass
class SubjectSet:
    """当前用户的授权主体集（user_id + 角色 id + 组织 id）。

    org 主体（052 表预留，P3 消费）：user.company_id / user.group_id（042 组织
    冗余列）命中 subject_type='org' 的授权行；两者皆 None → 组织维度不参与。
    """

    user_id: int
    role_ids: List[int] = field(default_factory=list)
    org_ids: List[int] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 可见性 JSON 解析（语义同 app_publish_service.visibility_hit，判定对象为 CurrentUser）
# ---------------------------------------------------------------------------



def _user_perms(user) -> set:
    """用户权限点集（防御式：测试 SimpleNamespace mock 可能缺属性 → 视为空集）。"""
    return getattr(user, "permissions", None) or set()


def _user_roles(user) -> list:
    """用户角色 code 列表（防御式同上）。"""
    return getattr(user, "roles", None) or []


def parse_visibility(raw: Optional[str]) -> Optional[dict]:
    """visibility_json → 规则 dict；None → None（继承/all）；坏 JSON/形态非法 → None。

    注意与"继承"语义的约定：调用方用 `raw is None` 区分"继承库级"，parse 仅负责
    防御性解析——坏 JSON 返回 None 会被误判为"继承"，故 parse 后须由
    visibility_hit 内部以哨兵处理（见 visibility_hit：raw 非 None 而解析失败 → 不可见）。
    """
    if raw is None:
        return None
    try:
        rule = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    return rule if isinstance(rule, dict) else None


def visibility_hit(raw: Optional[str], user: CurrentUser, subjects: SubjectSet) -> bool:
    """四模式可见性判定（all/roles/all_except/perm）。

    - raw None → 命中（继承/全员，存量零漂移口径）
    - 解析失败 / 未知 mode → 不命中（宁可少发不可错发，app_publish_service 同口径）
    - roles / all_except：与 user.roles（角色 code 集）直接比较，与 app_entry
      visibility_json 存 role_codes 的存储约定一致（无需查库换 id）
    - perm 模式：permission_code in _user_perms(user)
    """
    if raw is None:
        return True
    try:
        rule = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        logger.warning("kb visibility_json 解析失败，按不可见处理: %r", raw)
        return False
    if not isinstance(rule, dict):
        logger.warning("kb visibility_json 非对象，按不可见处理: %r", raw)
        return False
    mode = rule.get("mode", "all")
    if mode == "all":
        return True
    if mode == "roles":
        return bool(set(rule.get("role_codes") or []) & set(_user_roles(user)))
    if mode == "all_except":
        return not (set(rule.get("exclude_role_codes") or []) & set(_user_roles(user)))
    if mode == "perm":
        code = rule.get("permission_code")
        return bool(code) and code in _user_perms(user)
    logger.warning("kb visibility_json 未知 mode %r，按不可见处理", mode)
    return False


# ---------------------------------------------------------------------------
# 主体集
# ---------------------------------------------------------------------------

def resolve_subjects(db: Session, user: CurrentUser) -> SubjectSet:
    """user_id + 角色 id + 组织 id 一次取全（grant 表主体侧用 id）。

    org 主体语义（P3）：subject_id 命中用户 company_id 或 group_id（042 三级组织的
    公司/集团两层；部门级暂不参与，避免层级递归判定）。
    """
    role_ids: List[int] = []
    if _user_roles(user):
        rows = db.execute(
            select(SysRole.id).where(SysRole.tenant_id == 1, SysRole.code.in_(list(_user_roles(user))))
        ).all()
        role_ids = [int(r[0]) for r in rows]
    org_ids = [
        int(x) for x in (getattr(user, "company_id", None), getattr(user, "group_id", None))
        if x is not None
    ]
    return SubjectSet(user_id=user.id, role_ids=role_ids, org_ids=org_ids)


# ---------------------------------------------------------------------------
# 授权命中（kb_grant）
# ---------------------------------------------------------------------------

def _grant_hit_scope_ids(
    db: Session,
    subjects: SubjectSet,
    scope_type: str,
    scope_ids: List[int],
    perm: str,
) -> Set[int]:
    """点状授权命中的 scope_id 集合：主体命中 + 梯度满足 + 未过期。

    并集生效、只放不收；perm 请求按梯度判定（manage 授权满足 read 请求）；
    任一 scope 存在任一未过期的高梯度授权即放行（过期行按缺席处理）。
    """
    if not scope_ids:
        return set()
    needed = PERM_RANK[perm]
    now = utcnow()
    rows = db.execute(
        select(KbGrant.scope_id, KbGrant.perm, KbGrant.expire_at).where(
            KbGrant.tenant_id == 1,
            KbGrant.scope_type == scope_type,
            KbGrant.scope_id.in_(scope_ids),
            (
                ((KbGrant.subject_type == "user") & (KbGrant.subject_id == subjects.user_id))
                | ((KbGrant.subject_type == "role") & (KbGrant.subject_id.in_(subjects.role_ids or [0])))
                | ((KbGrant.subject_type == "org") & (KbGrant.subject_id.in_(subjects.org_ids or [0])))
            ),
        )
    ).all()
    hit: Set[int] = set()
    for scope_id, granted_perm, expire_at in rows:
        if granted_perm not in PERM_RANK or PERM_RANK[granted_perm] < needed:
            continue
        if expire_at is not None and expire_at <= now:
            continue  # 已过期授权按缺席处理（P3 看板可观测）
        hit.add(int(scope_id))
    return hit


# ---------------------------------------------------------------------------
# 库级（L2）
# ---------------------------------------------------------------------------

def visible_base_ids(db: Session, user: CurrentUser, perm: str = "read") -> Set[int]:
    """当前用户可见（perm 梯度以上）的存活库 id 集：manage 短路全集。"""
    stmt = select(KbBase.id).where(KbBase.tenant_id == 1, KbBase.is_active == True)  # noqa: E712
    if "kb:manage" in _user_perms(user):
        return {int(bid) for bid, in db.execute(stmt).all()}
    subjects = resolve_subjects(db, user)
    rows = db.execute(
        select(KbBase.id, KbBase.owner_user_id, KbBase.visibility_json).where(
            KbBase.tenant_id == 1, KbBase.is_active == True  # noqa: E712
        )
    ).all()
    result: Set[int] = set()
    candidates: List[int] = []
    for base_id, owner_id, visibility_json in rows:
        if owner_id == user.id:
            result.add(int(base_id))  # owner 恒 manage ≥ 任意 perm
            continue
        if visibility_hit(visibility_json, user, subjects):
            result.add(int(base_id))
        candidates.append(int(base_id))
    # 点状授权补集（visibility 未命中的库仍可被 grant 放行）
    pending = [bid for bid in candidates if bid not in result]
    if pending:
        result |= _grant_hit_scope_ids(db, subjects, "base", pending, perm)
    return result


def can_base(db: Session, user: CurrentUser, base_id: int, perm: str = "read") -> bool:
    """单库判定（不存在/软删/无权 → False；调用方按需转 40401/40301）。"""
    base = db.get(KbBase, base_id)
    if base is None or base.tenant_id != 1 or not base.is_active:
        return False
    if "kb:manage" in _user_perms(user):
        return True
    if base.owner_user_id == user.id:
        return True  # owner 自动持 manage ≥ 任意 perm
    subjects = resolve_subjects(db, user)
    if perm == "read" and visibility_hit(base.visibility_json, user, subjects):
        return True
    return base_id in _grant_hit_scope_ids(db, subjects, "base", [int(base.id)], perm)


def base_my_perm(db: Session, user: CurrentUser, base: KbBase) -> Optional[str]:
    """当前用户对该库的最高 perm（None=不可见）；列表出参 my_perm 供前端控按钮。"""
    if "kb:manage" in _user_perms(user):
        return "manage"
    if base.owner_user_id == user.id:
        return "manage"
    subjects = resolve_subjects(db, user)
    best: Optional[str] = None
    if visibility_hit(base.visibility_json, user, subjects):
        best = "read"
    granted = _grant_hit_scope_ids(db, subjects, "base", [int(base.id)], "read")
    write_hit = base.id in _grant_hit_scope_ids(db, subjects, "base", [int(base.id)], "write")
    manage_hit = base.id in _grant_hit_scope_ids(db, subjects, "base", [int(base.id)], "manage")
    if manage_hit:
        return "manage"
    if write_hit:
        return "write"
    return best


# ---------------------------------------------------------------------------
# 文档级（L3）
# ---------------------------------------------------------------------------

def visible_doc_ids(db: Session, user: CurrentUser, base_ids: List[int]) -> Set[int]:
    """当前用户在给定库集内可见的存活文档 id 集（L3 谓词，检索/注入候选阶段过滤）。

    判定：owner → 放行；visibility_json NULL → 继承库级（库可见即放行）；
    非空 → 独立判定；grant(scope='doc') 命中 → 放行。
    base_ids 先经 L2 收口（传入前调用方应已取交集，此处防御再过滤一次）。
    """
    allowed_bases = visible_base_ids(db, user, "read") & {int(b) for b in base_ids}
    if not allowed_bases:
        return set()
    subjects = resolve_subjects(db, user)
    rows = db.execute(
        select(KbDoc.id, KbDoc.base_id, KbDoc.owner_user_id, KbDoc.visibility_json).where(
            KbDoc.tenant_id == 1,
            KbDoc.is_active == True,  # noqa: E712
            KbDoc.base_id.in_(list(allowed_bases)),
        )
    ).all()
    result: Set[int] = set()
    pending: List[int] = []
    for doc_id, base_id, owner_id, visibility_json in rows:
        if owner_id == user.id:
            result.add(int(doc_id))
            continue
        if visibility_json is None:
            result.add(int(doc_id))  # 继承库级（库已过 L2）
            continue
        if visibility_hit(visibility_json, user, subjects):
            result.add(int(doc_id))
        else:
            pending.append(int(doc_id))
    if pending:
        result |= _grant_hit_scope_ids(db, subjects, "doc", pending, "read")
    return result


def can_doc(db: Session, user: CurrentUser, doc_id: int, perm: str = "read") -> bool:
    """单文档判定：先 L2 库 read，再 L3 文档（write/manage 须 doc owner 或点状授权）。"""
    doc = db.get(KbDoc, doc_id)
    if doc is None or doc.tenant_id != 1 or not doc.is_active:
        return False
    if not can_base(db, user, int(doc.base_id), "read"):
        return False
    if "kb:manage" in _user_perms(user):
        return True
    if doc.owner_user_id == user.id:
        return True  # 上传者自动持 write ≥ read
    if perm == "read" and doc.visibility_json is None:
        return True  # 继承库级
    subjects = resolve_subjects(db, user)
    if perm == "read" and visibility_hit(doc.visibility_json, user, subjects):
        return True
    return doc_id in _grant_hit_scope_ids(db, subjects, "doc", [int(doc.id)], perm)


# ---------------------------------------------------------------------------
# require 系（40401 不泄露存在性；写操作梯度不足 → 40301）
# ---------------------------------------------------------------------------


def _audit_denial(action: str, user, target: str, detail: dict) -> None:
    """越权探测审计（P3）：独立短会话落库——判定失败路径上调用方事务即将随
    BizError 回滚，write_audit 只 add 不 commit，故此处自管会话；失败仅 WARN
    不影响 40401 主语义。"""
    try:
        from app.core.database import SessionLocal
        from app.services.audit_service import write_audit

        db2 = SessionLocal()
        try:
            write_audit(
                db2,
                action=action,
                user_id=int(getattr(user, "id", 0) or 0),
                target=target,
                detail=detail,
                ip="-",
            )
            db2.commit()
        finally:
            db2.close()
    except Exception:  # noqa: BLE001 —— 审计失败不改变拒绝语义
        logger.warning("越权审计落库失败：%s %s", action, target, exc_info=True)


def require_base(db: Session, user: CurrentUser, base_id: int, perm: str = "read") -> KbBase:
    """加载库并判定（read/write/manage）；不存在/软删/无权 → 40401（不泄露存在性）。"""
    base = db.get(KbBase, base_id)
    if base is None or base.tenant_id != 1 or not base.is_active:
        raise BizError(BizCode.NOT_FOUND, "资源不存在或已被删除", 404)
    if can_base(db, user, base_id, perm):
        return base
    # 存在但梯度不足：manage 诉求给 40301，read 不可见给 40401（不泄露）
    if "kb:manage" not in user.permissions and base.owner_user_id != user.id:
        subjects = resolve_subjects(db, user)
        if not visibility_hit(base.visibility_json, user, subjects) and not _grant_hit_scope_ids(
            db, subjects, "base", [int(base.id)], "read"
        ):
            raise BizError(BizCode.NOT_FOUND, "资源不存在或已被删除", 404)
    raise BizError(BizCode.PERMISSION_DENIED, "无该操作权限", 403)


def require_doc(db: Session, user: CurrentUser, doc_id: int, perm: str = "read") -> KbDoc:
    """加载文档并判定（L2 库 read → L3 文档 perm）；无权 → 40401（不泄露存在性：
    库可见但文档收紧时，list_docs 已按可见集过滤，用户不知晓该文档存在）。"""
    doc = db.get(KbDoc, doc_id)
    if doc is None or doc.tenant_id != 1 or not doc.is_active:
        raise BizError(BizCode.NOT_FOUND, "资源不存在或已被删除", 404)
    if can_doc(db, user, doc_id, perm):
        return doc
    _audit_denial(
        "kb.access_denied", user, f"kb_doc:{doc_id}", {"perm": perm, "scope": "doc"}
    )
    raise BizError(BizCode.NOT_FOUND, "资源不存在或已被删除", 404)


def require_base_manage(db: Session, user: CurrentUser, base_id: int) -> KbBase:
    """写操作闸（改设置/上传/删除/授权）：kb:manage 或库拥有者（梯度 manage）。"""
    return require_base(db, user, base_id, "manage")
