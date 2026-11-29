"""知识库管理服务（迭代 7 / T02，契约 §7.2/§7.3/§7.5；052 权限增强增量）。

口径要点：
- 管理写操作挂 kb:manage（api 层；052 起读路径降为 kb:read/kb:manage 双轨 +
  kb_access 可见性过滤——库级 visibility_json/kb_grant/owner 判定归口
  services/kb_access.py，本服务不重复实现判定）
- 库：重名 40901；删除=**软删**（052：is_active=0 + deleted_at 墓碑，不删盘不删行，
  对齐"仅下线不删除"红线；绑定中仍 40902 强制先解绑）；审计 kb.offline
- 文档删除=**软删**（052：is_active=0，chunk 保留不可达、磁盘文件保留；
  审计 kb.doc_offline）；同名替换判定仅看存活行（is_active=1）
- 文档上传校验链：库存在 40401 → 库 active 40001 → 扩展名白名单 pdf/docx/xlsx/md 40001 →
  ≤20MB 40001 → 库内 <200 40001（仅存活行判定）；同名=替换（R7-13）；
  先写盘 → sha256 → 落库 pending → 即返回不等管道
- storage_path 恒为相对 kb_files 根的正斜杠相对路径（DB 唯一事实源，D7-20①）
- 绑定：agent 存在 40401、status≠'offline' 40001、UQ 幂等重复绑定 200 bound:false；
  解绑幂等成功；生效范围=新会话（进行中会话不热切换，R7-06）
- 审计动作（052 增补 kb.offline/kb.doc_offline/kb.access_update/kb.grant_add/
  kb.grant_revoke；历史八动作保留）：kb.create/kb.update/kb.toggle/kb.base_delete(历史)/
  kb.doc_upload/kb.bind/kb.unbind（幂等重复操作不重复落）
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import REPO_ROOT, settings
from app.core.database import utcnow
from app.core.errors import BizCode, BizError
from app.models.agent import Agent
from app.models.kb import AgentKbBinding, KbBase, KbChunk, KbDoc, KbGrant
from app.models.org import SysDept
from app.models.rbac import SysRole, SysUser
from app.schemas.common import iso_z
from app.schemas.kb import KB_ALLOWED_EXTS, KbBaseIn
from app.services import kb_access
from app.services.audit_service import write_audit

logger = logging.getLogger(__name__)

__all__ = [
    "kb_files_root",
    "sanitize_file_name",
    "list_bases",
    "create_base",
    "update_base",
    "toggle_base",
    "delete_base",
    "restore_base",
    "purge_base",
    "list_docs",
    "upload_doc",
    "save_kb_doc_from_tool",
    "delete_doc",
    "list_chunks",
    "list_bindings",
    "bind_agent",
    "unbind_agent",
    "agent_options",
    "agent_bases",
    "get_base_access",
    "put_base_access",
    "get_doc_access",
    "put_doc_access",
    "add_grant",
    "delete_grant",
]

# 安全化文件名：去路径分隔符/控制字符（D7-20①）
_UNSAFE_CHARS = re.compile(r'[/\\<>:"|?*\x00-\x1f]')
_SAFE_NAME_MAX = 80


def kb_files_root() -> Path:
    """文档存储根（settings.kb_files_dir 空=REPO_ROOT/kb_files，D7-20①）。"""
    configured = (settings.kb_files_dir or "").strip()
    return Path(configured) if configured else REPO_ROOT / "kb_files"


def sanitize_file_name(name: str) -> str:
    """安全化文件名：去路径分隔符/控制字符/首尾点空格，超长截 80 字符（D7-20①）。

    保留中英文与常用符号；全部剥净时回落 'file'（防空名落盘）。
    """
    cleaned = _UNSAFE_CHARS.sub("", name).strip(". ").strip()
    if not cleaned:
        cleaned = "file"
    return cleaned[:_SAFE_NAME_MAX]


def _load_base(db: Session, base_id: int) -> KbBase:
    """按 id 加载存活库（tenant 恒 1；软删/不存在 → 40401，不暴露存在性细节）。"""
    base = db.get(KbBase, base_id)
    if base is None or base.tenant_id != 1 or not base.is_active:
        raise BizError(BizCode.NOT_FOUND, "资源不存在或已被删除", 404)
    return base


def _load_doc(db: Session, doc_id: int) -> KbDoc:
    """按 id 加载存活文档（tenant 恒 1；软删/不存在 → 40401）。"""
    doc = db.get(KbDoc, doc_id)
    if doc is None or doc.tenant_id != 1 or not doc.is_active:
        raise BizError(BizCode.NOT_FOUND, "资源不存在或已被删除", 404)
    return doc


def _require_base_active(base: KbBase) -> None:
    """库已停用下上传/删文档 → 40001（§7.1 场景文案口径）。"""
    if base.status != "active":
        raise BizError(BizCode.PARAM_INVALID, "知识库已停用，请先启用", 400)


def _doc_disk_path(doc: KbDoc) -> Path:
    """文档磁盘绝对路径（storage_path 为相对 kb_files 根的正斜杠相对路径）。"""
    return kb_files_root() / Path(doc.storage_path)


def _base_counts(db: Session, base_ids: List[int]) -> Dict[int, Dict[str, int]]:
    """批量统计各库 doc_count / chunk_count（存活行实时 COUNT，软删不计）。"""
    if not base_ids:
        return {}
    doc_rows = db.execute(
        select(KbDoc.base_id, func.count(KbDoc.id))
        .where(KbDoc.tenant_id == 1, KbDoc.base_id.in_(base_ids), KbDoc.is_active == True)  # noqa: E712
        .group_by(KbDoc.base_id)
    ).all()
    chunk_rows = db.execute(
        select(KbChunk.base_id, func.count(KbChunk.id))
        .where(
            KbChunk.tenant_id == 1,
            KbChunk.base_id.in_(base_ids),
            KbChunk.doc_id.in_(
                select(KbDoc.id).where(
                    KbDoc.tenant_id == 1, KbDoc.base_id.in_(base_ids), KbDoc.is_active == True  # noqa: E712
                )
            ),
        )
        .group_by(KbChunk.base_id)
    ).all()
    counts: Dict[int, Dict[str, int]] = {bid: {"doc_count": 0, "chunk_count": 0} for bid in base_ids}
    for base_id, cnt in doc_rows:
        counts[int(base_id)]["doc_count"] = int(cnt)
    for base_id, cnt in chunk_rows:
        counts[int(base_id)]["chunk_count"] = int(cnt)
    return counts


def _base_out(
    base: KbBase,
    doc_count: int = 0,
    chunk_count: int = 0,
    my_perm: Optional[str] = None,
    deleted_at: Optional[str] = None,
) -> Dict[str, Any]:
    """知识库输出元素（契约 §7.2 items 结构；052 增 my_perm；P3 增 deleted_at 回收站）。"""
    return {
        "id": int(base.id),
        "name": base.name,
        "description": base.description,
        "embedding_model": base.embedding_model,
        "status": base.status,
        "doc_count": doc_count,
        "chunk_count": chunk_count,
        "owner_user_id": int(base.owner_user_id),
        "visibility_json": base.visibility_json,
        "my_perm": my_perm,
        "deleted_at": deleted_at,
        "created_at": iso_z(base.created_at),
        "updated_at": iso_z(base.updated_at),
    }


def _doc_out(doc: KbDoc) -> Dict[str, Any]:
    """文档输出元素（契约 §7.3 items 结构）。"""
    return {
        "id": int(doc.id),
        "file_name": doc.file_name,
        "file_ext": doc.file_ext,
        "file_size_bytes": int(doc.file_size_bytes),
        "parse_status": doc.parse_status,
        "error_summary": doc.error_summary,
        "chunk_count": doc.chunk_count,
        "sha256": doc.sha256,
        "created_at": iso_z(doc.created_at),
        "updated_at": iso_z(doc.updated_at),
    }


def _parse_meta(meta_json: Optional[str]) -> Optional[Dict[str, Any]]:
    """meta_json → 解析后 JSON 对象（NULL→null；坏 JSON 防御回落 None 不抛出）。"""
    if meta_json is None:
        return None
    try:
        parsed = json.loads(meta_json)
    except (json.JSONDecodeError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


# ---------------------------------------------------------------------------
# 库 CRUD / toggle / 删除
# ---------------------------------------------------------------------------

def list_bases(
    db: Session, keyword: Optional[str], page: int, size: int, user,
    deleted: bool = False,
) -> Dict[str, Any]:
    """分页查询（052：kb_access 可见集过滤 + 存活行；my_perm 供前端控按钮）。

    054/P3：deleted=True 为回收站模式（仅 kb:manage，列出软删墓碑行，
    供恢复/彻底删除）；默认只出存活行。
    """
    if deleted:
        stmt = select(KbBase).where(
            KbBase.tenant_id == 1, KbBase.is_active == False  # noqa: E712
        )
        if keyword:
            stmt = stmt.where(KbBase.name.like(f"%{keyword}%"))
        total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
        rows = db.scalars(
            stmt.order_by(KbBase.deleted_at.desc(), KbBase.id)
            .offset((page - 1) * size).limit(size)
        ).all()
        return {
            "items": [
                _base_out(base, 0, 0, my_perm="manage",
                          deleted_at=iso_z(base.deleted_at) if base.deleted_at else None)
                for base in rows
            ],
            "total": total,
            "page": page,
            "size": size,
        }
    visible = kb_access.visible_base_ids(db, user, "read")
    stmt = select(KbBase).where(
        KbBase.tenant_id == 1,
        KbBase.is_active == True,  # noqa: E712
        KbBase.id.in_(visible),
    )
    if keyword:
        stmt = stmt.where(KbBase.name.like(f"%{keyword}%"))
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = db.scalars(
        stmt.order_by(KbBase.updated_at.desc(), KbBase.id).offset((page - 1) * size).limit(size)
    ).all()
    counts = _base_counts(db, [int(base.id) for base in rows])
    return {
        "items": [
            _base_out(
                base,
                counts[int(base.id)]["doc_count"],
                counts[int(base.id)]["chunk_count"],
                my_perm=kb_access.base_my_perm(db, user, base),
            )
            for base in rows
        ],
        "total": total,
        "page": page,
        "size": size,
    }


def _ensure_name_unique(db: Session, name: str, exclude_id: Optional[int] = None) -> None:
    """存活行同租户 name 唯一（40901；052 起软删墓碑不占名——库层过滤唯一索引兜底）。"""
    stmt = select(KbBase).where(
        KbBase.tenant_id == 1, KbBase.name == name, KbBase.is_active == True  # noqa: E712
    )
    if exclude_id is not None:
        stmt = stmt.where(KbBase.id != exclude_id)
    if db.scalar(stmt) is not None:
        raise BizError(BizCode.UNIQUE_CONFLICT, "该名称已被占用，请更换", 409)


def create_base(db: Session, payload: KbBaseIn, operator_id: int, ip: str) -> Dict[str, Any]:
    """新建知识库：name 唯一（40901）；embedding_model 服务端固定 'bge-m3'（只读预留）。"""
    _ensure_name_unique(db, payload.name)
    base = KbBase(
        name=payload.name,
        description=payload.description,
        embedding_model="bge-m3",
        status="active",
        created_by=operator_id,
        owner_user_id=operator_id,  # 052：创建者即拥有者（自动持 manage）
    )
    db.add(base)
    db.flush()
    write_audit(
        db,
        action="kb.create",
        user_id=operator_id,
        target=f"kb_base:{base.id}",
        detail={"name": base.name},
        ip=ip,
    )
    db.commit()
    db.refresh(base)
    return _base_out(base)


def update_base(
    db: Session, base_id: int, payload: KbBaseIn, operator_id: int, ip: str
) -> Dict[str, Any]:
    """全量替换 name/description（重名 40901；disabled 库可改基本信息）。"""
    base = _load_base(db, base_id)
    _ensure_name_unique(db, payload.name, exclude_id=base.id)
    changes: Dict[str, Dict[str, Any]] = {}
    for field_name in ("name", "description"):
        new_value = getattr(payload, field_name)
        old_value = getattr(base, field_name)
        if new_value != old_value:
            changes[field_name] = {"before": old_value, "after": new_value}
            setattr(base, field_name, new_value)
    base.updated_at = utcnow()
    write_audit(
        db,
        action="kb.update",
        user_id=operator_id,
        target=f"kb_base:{base.id}",
        detail={"changes": changes},
        ip=ip,
    )
    db.commit()
    db.refresh(base)
    counts = _base_counts(db, [int(base.id)])[int(base.id)]
    return _base_out(base, counts["doc_count"], counts["chunk_count"])


def toggle_base(
    db: Session, base_id: int, status: str, operator_id: int, ip: str
) -> Dict[str, Any]:
    """启停：disabled 后检索与注入跳过、绑定保留、文档操作禁止（40001）。"""
    base = _load_base(db, base_id)
    base.status = status
    base.updated_at = utcnow()
    write_audit(
        db,
        action="kb.toggle",
        user_id=operator_id,
        target=f"kb_base:{base.id}",
        detail={"status": status},
        ip=ip,
    )
    db.commit()
    db.refresh(base)
    counts = _base_counts(db, [int(base.id)])[int(base.id)]
    return _base_out(base, counts["doc_count"], counts["chunk_count"])


def delete_base(db: Session, base_id: int, operator_id: int, ip: str) -> Dict[str, Any]:
    """下线知识库（052 软删）：绑定中 → 40902；否则 is_active=0 + deleted_at 墓碑。

    不删行不删盘（"仅下线不删除"红线；库/文档/分块/磁盘全部保留，检索、列表、
    RAG 注入经 is_active 过滤即不可见）；物理清理走 purge_base（仅 manage、
    显式二次确认）。审计 kb.offline。
    """
    base = _load_base(db, base_id)
    binding_count = int(
        db.scalar(
            select(func.count(AgentKbBinding.id)).where(
                AgentKbBinding.tenant_id == 1, AgentKbBinding.base_id == base.id
            )
        )
        or 0
    )
    if binding_count > 0:
        raise BizError(
            BizCode.HAS_RELATIONS,
            f"该知识库已绑定 {binding_count} 个智能体，请先解绑",
            409,
        )
    counts = _base_counts(db, [int(base.id)])[int(base.id)]
    base.is_active = False
    base.deleted_at = utcnow()
    base.updated_at = utcnow()
    # 授权行保留（随软删库不可达；purge 时物理清）
    write_audit(
        db,
        action="kb.offline",
        user_id=operator_id,
        target=f"kb_base:{base.id}",
        detail={
            "name": base.name,
            "doc_count": counts["doc_count"],
            "chunk_count": counts["chunk_count"],
        },
        ip=ip,
    )
    db.commit()
    return {"id": int(base.id), "deleted": True}


def restore_base(db: Session, base_id: int, operator_id: int, ip: str) -> Dict[str, Any]:
    """恢复软删库（P3 回收站）：is_active=1 + deleted_at 清空；同名冲突 40901
    （存活行唯一判定）；审计 kb.restore。绑定行软删期间保留，恢复即复效。"""
    base = db.get(KbBase, base_id)
    if base is None or base.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "资源不存在或已被删除", 404)
    if base.is_active:
        raise BizError(BizCode.PARAM_INVALID, "该知识库未在回收站中", 400)
    conflict = db.scalar(
        select(KbBase).where(
            KbBase.tenant_id == 1,
            KbBase.name == base.name,
            KbBase.is_active == True,  # noqa: E712
            KbBase.id != base.id,
        )
    )
    if conflict is not None:
        raise BizError(BizCode.UNIQUE_CONFLICT, "该名称已被占用，请更换", 409)
    base.is_active = True
    base.deleted_at = None
    base.updated_at = utcnow()
    write_audit(
        db,
        action="kb.restore",
        user_id=operator_id,
        target=f"kb_base:{base.id}",
        detail={"name": base.name},
        ip=ip,
    )
    db.commit()
    db.refresh(base)
    counts = _base_counts(db, [int(base.id)])[int(base.id)]
    return _base_out(base, counts["doc_count"], counts["chunk_count"], my_perm="manage")


def purge_base(db: Session, base_id: int, operator_id: int, ip: str) -> Dict[str, Any]:
    """物理清理（052 新增，仅 manage）：仅对已软删（is_active=0）的库生效。

    级联物理删 chunk/doc 行 + kb_grant 授权行 + 磁盘目录（失败仅 WARN）；
    审计 kb.purge。软删位存在与否是 purge 的唯一前置（防误删活跃库）。
    """
    base = db.get(KbBase, base_id)
    if base is None or base.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "资源不存在或已被删除", 404)
    if base.is_active:
        raise BizError(BizCode.PARAM_INVALID, "仅已下线的知识库可物理清理", 400)
    counts = _base_counts(db, [int(base.id)])[int(base.id)]
    docs = db.scalars(
        select(KbDoc).where(KbDoc.tenant_id == 1, KbDoc.base_id == base.id)
    ).all()
    doc_ids = [int(doc.id) for doc in docs]
    if doc_ids:
        db.execute(
            KbChunk.__table__.delete().where(
                KbChunk.tenant_id == 1, KbChunk.doc_id.in_(doc_ids)
            )
        )
        db.execute(
            KbDoc.__table__.delete().where(KbDoc.tenant_id == 1, KbDoc.id.in_(doc_ids))
        )
    db.execute(
        KbGrant.__table__.delete().where(
            KbGrant.tenant_id == 1, KbGrant.scope_type == "base", KbGrant.scope_id == base.id
        )
    )
    write_audit(
        db,
        action="kb.purge",
        user_id=operator_id,
        target=f"kb_base:{base.id}",
        detail={
            "name": base.name,
            "doc_count": counts["doc_count"],
            "chunk_count": counts["chunk_count"],
        },
        ip=ip,
    )
    db.delete(base)
    db.commit()
    # 磁盘目录清理（DB 提交后；失败仅 WARN 不阻断，D7-20②）
    base_dir = kb_files_root() / str(base.id)
    try:
        if base_dir.exists():
            shutil.rmtree(base_dir, ignore_errors=True)
            if base_dir.exists():
                logger.warning("知识库磁盘目录清理不完全（运维清理残留）：%s", base_dir)
    except OSError:
        logger.warning("知识库磁盘目录清理失败（运维清理残留）：%s", base_dir, exc_info=True)
    return {"id": int(base.id), "purged": True}


# ---------------------------------------------------------------------------
# 文档：上传 / 列表 / 删除 / chunk 列表
# ---------------------------------------------------------------------------

def list_docs(db: Session, base_id: int, page: int, size: int, user) -> Dict[str, Any]:
    """文档分页列表（052：库可见性闸；054：L3 文档可见集过滤——收紧文档对
    无权用户整行隐藏；按 id 倒序最新在前）。"""
    base = kb_access.require_base(db, user, base_id, "read")
    visible_docs = kb_access.visible_doc_ids(db, user, [int(base.id)])
    stmt = select(KbDoc).where(
        KbDoc.tenant_id == 1,
        KbDoc.base_id == base.id,
        KbDoc.is_active == True,  # noqa: E712
        KbDoc.id.in_(visible_docs),
    )
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = db.scalars(
        stmt.order_by(KbDoc.id.desc()).offset((page - 1) * size).limit(size)
    ).all()
    items = []
    for doc in rows:
        out = _doc_out(doc)
        # 054：文档级可见性摘要（继承/收紧徽标）+ 本人 perm
        out["visibility_json"] = doc.visibility_json
        out["my_perm"] = "write" if doc.owner_user_id == user.id else "read"
        items.append(out)
    return {"items": items, "total": total, "page": page, "size": size}


def upload_doc(
    db: Session,
    base_id: int,
    file_name: str,
    data: bytes,
    operator_id: int,
    ip: str,
) -> Dict[str, Any]:
    """文档上传（契约 §7.3 校验链；同名=替换；接口即返回不等管道）。

    校验链顺序：库存在 40401 → 库 active 40001 → 扩展名白名单 40001 →
    ≤20MB 40001 → 库内 <200 40001（仅新行判定，同名替换不占新名额）。
    """
    base = _load_base(db, base_id)
    _require_base_active(base)

    original_name = Path(file_name).name  # 剥离任何客户端路径前缀
    ext = original_name.rsplit(".", 1)[-1].lower() if "." in original_name else ""
    if ext not in KB_ALLOWED_EXTS:
        raise BizError(BizCode.PARAM_INVALID, "仅支持 pdf/docx/xlsx/md 文件", 400)
    if len(data) > settings.kb_max_file_bytes:
        raise BizError(BizCode.PARAM_INVALID, "文件超过 20MB 上限，请拆分后上传", 400)

    existing = db.scalar(
        select(KbDoc).where(
            KbDoc.tenant_id == 1,
            KbDoc.base_id == base.id,
            KbDoc.file_name == original_name,
            KbDoc.is_active == True,  # noqa: E712  # 052：同名替换只看存活行（墓碑行让位新行）
        )
    )
    replaced = existing is not None
    if not replaced:
        doc_count = int(
            db.scalar(
                select(func.count(KbDoc.id)).where(
                    KbDoc.tenant_id == 1,
                    KbDoc.base_id == base.id,
                    KbDoc.is_active == True,  # noqa: E712
                )
            )
            or 0
        )
        if doc_count >= settings.kb_max_docs_per_base:
            raise BizError(BizCode.PARAM_INVALID, "单库文档数已达上限 200", 400)

    safe_name = sanitize_file_name(original_name)
    sha256 = hashlib.sha256(data).hexdigest()

    if replaced:
        doc = existing
        # 同名替换顺序约定（R7）：先删旧 chunk → 落盘覆盖 → 更新行
        db.execute(
            KbChunk.__table__.delete().where(KbChunk.tenant_id == 1, KbChunk.doc_id == doc.id)
        )
    else:
        doc = KbDoc(
            base_id=base.id,
            file_name=original_name,
            file_ext=ext,
            file_size_bytes=len(data),
            storage_path="",  # flush 取 id 后回填（NOT NULL 列占位，同事务内更新）
            sha256=sha256,
            parse_status="pending",
            uploaded_by=operator_id,
        )
        db.add(doc)
        db.flush()  # 取 doc.id 供落盘路径（先写盘 → sha256 → 落库，同事务）

    rel_path = f"{base.id}/{doc.id}_{safe_name}"
    disk_path = kb_files_root() / str(base.id) / f"{doc.id}_{safe_name}"
    disk_path.parent.mkdir(parents=True, exist_ok=True)
    disk_path.write_bytes(data)

    doc.storage_path = rel_path
    doc.sha256 = sha256
    doc.file_size_bytes = len(data)
    doc.file_ext = ext
    doc.parse_status = "pending"
    doc.error_summary = None
    if replaced:
        doc.chunk_count = 0
        doc.updated_at = utcnow()
    write_audit(
        db,
        action="kb.doc_upload",
        user_id=operator_id,
        target=f"kb_doc:{doc.id}",
        detail={"file_name": original_name, "file_size_bytes": len(data), "replaced": replaced},
        ip=ip,
    )
    db.commit()
    db.refresh(doc)
    return {
        "id": int(doc.id),
        "file_name": doc.file_name,
        "parse_status": doc.parse_status,
        "replaced": replaced,
    }


def save_kb_doc_from_tool(
    db: Session, base_id: int, file_name: str, content: str, operator_id: int
) -> Dict[str, Any]:
    """save_kb_doc 工具执行链落库入口（2026-09-10）：MD 文本 → upload_doc 全校验链。

    复用 upload_doc 既有校验链与同名替换语义（库存在/active/白名单/20MB/200 份，
    审计 kb.doc_upload 以 ip='tool:save_kb_doc' 区分来源）；文件名无 .md 后缀自动补；
    返回 process_claimed_doc 所需的 doc dict（id/base_id/file_ext/storage_path）
    供工具执行层同步 to_thread 走管道（解析→分块→嵌入→落库，对话内立即可检索）。
    """
    safe_title = file_name.strip().rsplit(".", 1)[0].strip() or "文档"
    md_name = f"{safe_title[:80]}.md"
    result = upload_doc(
        db, base_id, md_name, content.encode("utf-8"), operator_id, ip="tool:save_kb_doc"
    )
    doc = db.scalar(select(KbDoc).where(KbDoc.tenant_id == 1, KbDoc.id == result["id"]))
    return {
        "id": int(doc.id),
        "base_id": int(doc.base_id),
        "file_ext": doc.file_ext,
        "storage_path": doc.storage_path,
    }


def delete_doc(db: Session, doc_id: int, operator_id: int, ip: str) -> Dict[str, Any]:
    """下线文档（052 软删）：is_active=0 + deleted_at；chunk 与磁盘文件保留（不可达）。

    disabled 库下禁止（40001）；审计 kb.doc_offline；物理清理由 purge_base 级联。
    """
    doc = _load_doc(db, doc_id)
    base = _load_base(db, doc.base_id)
    _require_base_active(base)
    doc.is_active = False
    doc.deleted_at = utcnow()
    doc.updated_at = utcnow()
    write_audit(
        db,
        action="kb.doc_offline",
        user_id=operator_id,
        target=f"kb_doc:{doc.id}",
        detail={"file_name": doc.file_name, "base_id": int(base.id)},
        ip=ip,
    )
    db.commit()
    return {"id": doc_id, "deleted": True}


def list_chunks(db: Session, doc_id: int, page: int, size: int, user) -> Dict[str, Any]:
    """chunk 列表（052：文档可见性闸；page=1/size=50≤200，按 seq 正序；meta 解析透传）。"""
    doc = kb_access.require_doc(db, user, doc_id, "read")
    stmt = select(KbChunk).where(KbChunk.tenant_id == 1, KbChunk.doc_id == doc.id)
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = db.scalars(
        stmt.order_by(KbChunk.seq).offset((page - 1) * size).limit(size)
    ).all()
    return {
        "items": [
            {
                "id": int(chunk.id),
                "seq": chunk.seq,
                "content": chunk.content,
                "token_count": chunk.token_count,
                "meta": _parse_meta(chunk.meta_json),
            }
            for chunk in rows
        ],
        "total": total,
        "page": page,
        "size": size,
    }


# ---------------------------------------------------------------------------
# 绑定管理（生效范围=新会话，R7-06）
# ---------------------------------------------------------------------------

def _load_agent_by_code(db: Session, agent_code: str) -> Agent:
    """按 code 加载智能体；不存在 → 40401。"""
    agent = db.scalar(
        select(Agent).where(Agent.tenant_id == 1, Agent.code == agent_code)
    )
    if agent is None:
        raise BizError(BizCode.NOT_FOUND, "资源不存在或已被删除", 404)
    return agent


def list_bindings(db: Session, base_id: int) -> Dict[str, Any]:
    """绑定列表（{agent_id, agent_code, agent_name, agent_status, created_at}）。"""
    _load_base(db, base_id)
    rows = db.execute(
        select(AgentKbBinding, Agent)
        .join(Agent, Agent.id == AgentKbBinding.agent_id)
        .where(AgentKbBinding.tenant_id == 1, AgentKbBinding.base_id == base_id)
        .order_by(AgentKbBinding.id)
    ).all()
    return {
        "items": [
            {
                "agent_id": int(agent.id),
                "agent_code": agent.code,
                "agent_name": agent.name,
                "agent_status": agent.status,
                "created_at": iso_z(binding.created_at),
            }
            for binding, agent in rows
        ]
    }


def bind_agent(
    db: Session, base_id: int, agent_code: str, operator_id: int, ip: str
) -> Dict[str, Any]:
    """绑定：agent 存在 40401、offline 40001；UQ 幂等——重复绑定 200 bound:false。"""
    base = _load_base(db, base_id)
    agent = _load_agent_by_code(db, agent_code)
    if agent.status == "offline":
        raise BizError(BizCode.PARAM_INVALID, "该智能体已下线，不可绑定", 400)
    existing = db.scalar(
        select(AgentKbBinding).where(
            AgentKbBinding.tenant_id == 1,
            AgentKbBinding.base_id == base.id,
            AgentKbBinding.agent_id == agent.id,
        )
    )
    if existing is not None:
        # UQ 幂等：重复绑定 200 不报错（bound:false 表示已存在；不重复落审计）
        return {
            "bound": False,
            "agent_id": int(agent.id),
            "agent_code": agent.code,
            "agent_name": agent.name,
            "agent_status": agent.status,
            "created_at": iso_z(existing.created_at),
        }
    binding = AgentKbBinding(agent_id=agent.id, base_id=base.id, created_by=operator_id)
    db.add(binding)
    db.flush()
    write_audit(
        db,
        action="kb.bind",
        user_id=operator_id,
        target=f"kb_base:{base.id}",
        detail={"agent_code": agent.code, "base_name": base.name},
        ip=ip,
    )
    db.commit()
    db.refresh(binding)
    return {
        "bound": True,
        "agent_id": int(agent.id),
        "agent_code": agent.code,
        "agent_name": agent.name,
        "agent_status": agent.status,
        "created_at": iso_z(binding.created_at),
    }


def unbind_agent(
    db: Session, base_id: int, agent_code: str, operator_id: int, ip: str
) -> Dict[str, Any]:
    """解绑：不存在按幂等成功；真实解绑落审计 kb.unbind。生效范围=新会话。"""
    base = _load_base(db, base_id)
    agent = db.scalar(
        select(Agent).where(Agent.tenant_id == 1, Agent.code == agent_code)
    )
    if agent is None:
        # 幂等成功（不暴露存在性细节；无绑定对象可解）
        return {"unbound": True}
    binding = db.scalar(
        select(AgentKbBinding).where(
            AgentKbBinding.tenant_id == 1,
            AgentKbBinding.base_id == base.id,
            AgentKbBinding.agent_id == agent.id,
        )
    )
    if binding is None:
        return {"unbound": True}  # 幂等成功
    db.delete(binding)
    write_audit(
        db,
        action="kb.unbind",
        user_id=operator_id,
        target=f"kb_base:{base.id}",
        detail={"agent_code": agent.code, "base_name": base.name},
        ip=ip,
    )
    db.commit()
    return {"unbound": True}


def agent_options(db: Session) -> Dict[str, Any]:
    """绑定候选（D7-22）：status IN draft/published 轻量投影 [{code,name,status}] 按 name 排序。"""
    rows = db.scalars(
        select(Agent)
        .where(Agent.tenant_id == 1, Agent.status.in_(("draft", "published")))
        .order_by(Agent.name, Agent.id)
    ).all()
    return {
        "items": [{"code": agent.code, "name": agent.name, "status": agent.status} for agent in rows]
    }


def agent_bases(db: Session, agent_code: str) -> Dict[str, Any]:
    """智能体视角只读绑定库列表（{base_id, name, status, doc_count, chunk_count}；存活行）。"""
    agent = _load_agent_by_code(db, agent_code)
    rows = db.execute(
        select(KbBase)
        .join(AgentKbBinding, AgentKbBinding.base_id == KbBase.id)
        .where(
            AgentKbBinding.tenant_id == 1,
            AgentKbBinding.agent_id == agent.id,
            KbBase.is_active == True,  # noqa: E712  # 052：软删库不出现
        )
        .order_by(KbBase.name, KbBase.id)
    ).scalars().all()
    counts = _base_counts(db, [int(base.id) for base in rows])
    return {
        "items": [
            {
                "base_id": int(base.id),
                "name": base.name,
                "status": base.status,
                "doc_count": counts[int(base.id)]["doc_count"],
                "chunk_count": counts[int(base.id)]["chunk_count"],
            }
            for base in rows
        ]
    }


# ---------------------------------------------------------------------------
# 权限配置（052：库级可见性 + 点状授权；054 文档级 ACL 接入）
# ---------------------------------------------------------------------------

def get_base_access(db: Session, base_id: int) -> Dict[str, Any]:
    """库级权限配置读面（visibility_json + 点状授权清单 + 拥有者）。"""
    base = _load_base(db, base_id)
    return {
        "base_id": int(base.id),
        "owner_user_id": int(base.owner_user_id),
        "visibility_json": base.visibility_json,
        "grants": _grants_out(db, "base", base.id),
    }


def _grants_out(db: Session, scope_type: str, scope_id: int) -> List[Dict[str, Any]]:
    """授权清单出参（subject_label 按 subject_type 回填显示名）。"""
    grants = db.execute(
        select(KbGrant, SysRole.code, SysRole.name, SysUser.username, SysUser.name)
        .join(SysRole, (SysRole.id == KbGrant.subject_id) & (KbGrant.subject_type == "role"), isouter=True)
        .join(SysUser, (SysUser.id == KbGrant.subject_id) & (KbGrant.subject_type == "user"), isouter=True)
        .where(
            KbGrant.tenant_id == 1,
            KbGrant.scope_type == scope_type,
            KbGrant.scope_id == scope_id,
        )
        .order_by(KbGrant.id)
    ).all()
    now = utcnow()
    items = []
    for grant, role_code, role_name, username, user_name in grants:
        expired = grant.expire_at is not None and grant.expire_at <= now
        if grant.subject_type == "role":
            subject_label = f"{role_name or ''}（{role_code or ''}）".strip("（）()")
        elif grant.subject_type == "user":
            subject_label = f"{user_name or ''}（{username or ''}）".strip("（）()")
        else:
            subject_label = f"org:{grant.subject_id}"  # P3 启用
        items.append(
            {
                "id": int(grant.id),
                "subject_type": grant.subject_type,
                "subject_id": int(grant.subject_id),
                "subject_label": subject_label,
                "perm": grant.perm,
                "granted_by": int(grant.granted_by),
                "granted_at": iso_z(grant.granted_at),
                "expire_at": iso_z(grant.expire_at),
                "expired": expired,
            }
        )
    return items


def put_base_access(
    db: Session,
    base_id: int,
    visibility_json: Optional[str],
    operator_id: int,
    ip: str,
    owner_user_id: Optional[int] = None,
) -> Dict[str, Any]:
    """库级权限配置写面（visibility_json 由 api 层经 VisibilityIn 翻译；
    owner_user_id 非空=转移拥有者（须存在，审计含 owner before/after））。"""
    base = _load_base(db, base_id)
    before_vis = base.visibility_json
    before_owner = int(base.owner_user_id)
    changes: Dict[str, Any] = {}
    if visibility_json != before_vis:
        base.visibility_json = visibility_json
        changes["visibility_json"] = {"before": before_vis, "after": visibility_json}
    if owner_user_id is not None and int(owner_user_id) != before_owner:
        exists = db.scalar(
            select(func.count(SysUser.id)).where(
                SysUser.tenant_id == 1, SysUser.id == owner_user_id
            )
        )
        if not exists:
            raise BizError(BizCode.PARAM_INVALID, "新拥有者不存在", 400)
        base.owner_user_id = int(owner_user_id)
        changes["owner_user_id"] = {"before": before_owner, "after": int(owner_user_id)}
    base.updated_at = utcnow()
    write_audit(
        db,
        action="kb.access_update",
        user_id=operator_id,
        target=f"kb_base:{base.id}",
        detail={"changes": changes},
        ip=ip,
    )
    db.commit()
    db.refresh(base)
    return get_base_access(db, base_id)


def get_doc_access(db: Session, doc_id: int) -> Dict[str, Any]:
    """文档级权限配置读面（visibility_json + scope=doc 授权清单 + 拥有者）。"""
    doc = _load_doc(db, doc_id)
    return {
        "doc_id": int(doc.id),
        "base_id": int(doc.base_id),
        "owner_user_id": int(doc.owner_user_id),
        "visibility_json": doc.visibility_json,
        "grants": _grants_out(db, "doc", doc.id),
    }


def put_doc_access(
    db: Session,
    doc_id: int,
    visibility_json: Optional[str],
    operator_id: int,
    ip: str,
    owner_user_id: Optional[int] = None,
) -> Dict[str, Any]:
    """文档级可见性写面（None=继承库级；空 roles=仅拥有者+授权——设计稿 §5.2）；
    owner_user_id 非空=转移文档拥有者；审计 kb.doc_access_update 含差异项。"""
    doc = _load_doc(db, doc_id)
    changes: Dict[str, Any] = {}
    if visibility_json != doc.visibility_json:
        changes["visibility_json"] = {"before": doc.visibility_json, "after": visibility_json}
        doc.visibility_json = visibility_json
    if owner_user_id is not None and int(owner_user_id) != int(doc.owner_user_id):
        exists = db.scalar(
            select(func.count(SysUser.id)).where(
                SysUser.tenant_id == 1, SysUser.id == owner_user_id
            )
        )
        if not exists:
            raise BizError(BizCode.PARAM_INVALID, "新拥有者不存在", 400)
        changes["owner_user_id"] = {"before": int(doc.owner_user_id), "after": int(owner_user_id)}
        doc.owner_user_id = int(owner_user_id)
    doc.updated_at = utcnow()
    write_audit(
        db,
        action="kb.doc_access_update",
        user_id=operator_id,
        target=f"kb_doc:{doc.id}",
        detail={"changes": changes},
        ip=ip,
    )
    db.commit()
    db.refresh(doc)
    return get_doc_access(db, doc_id)


def _translate_doc_visibility(db: Session, visibility: Any) -> Optional[str]:
    """文档级可见性翻译（与库级 _translate_visibility 差异：**允许空 roles 列表**
    ——空 roles=仅拥有者+点状授权可见，设计稿 §5.2「仅拥有者」徽标语义；
    mode=all → None 不合法（文档级 None 专指继承库级），all 显式下发也接受为
    {"mode":"all"}）。"""
    import json as _json

    if visibility is None:
        return None
    if visibility.mode == "all":
        return _json.dumps({"mode": "all"}, ensure_ascii=False, separators=(",", ":"))
    role_ids = sorted(set(visibility.role_ids or []))
    roles = db.scalars(
        select(SysRole).where(SysRole.tenant_id == 1, SysRole.id.in_(role_ids or [0]))
    ).all()
    code_by_id = {int(role.id): role.code for role in roles}
    missing = [rid for rid in role_ids if rid not in code_by_id]
    if missing:
        raise BizError(BizCode.PARAM_INVALID, "存在无效的角色", 400)
    return _json.dumps(
        {"mode": "roles", "role_codes": [code_by_id[rid] for rid in role_ids]},
        ensure_ascii=False,
        separators=(",", ":"),
    )


def add_grant(
    db: Session,
    base_id: int,
    subject_type: str,
    subject_id: int,
    perm: str,
    expire_at=None,
    operator_id: int = 0,
    ip: str = "",
    doc_id: Optional[int] = None,
) -> Dict[str, Any]:
    """新增点状授权（054 扩 scope=doc：传 doc_id 即文档级授权；UQ 幂等重复
    200 added:false；主体合法性校验 40001；审计 kb.grant_add）。
    base_id 在 scope=doc 时仍须传（归属库，供校验与审计上下文）。"""
    scope_type = "doc" if doc_id is not None else "base"
    if subject_type not in ("user", "role", "org"):
        raise BizError(BizCode.PARAM_INVALID, "主体类型仅支持 user/role/org", 400)
    if perm not in ("read", "write", "manage"):
        raise BizError(BizCode.PARAM_INVALID, "权限仅支持 read/write/manage", 400)
    if subject_type == "role":
        exists = db.scalar(
            select(func.count(SysRole.id)).where(SysRole.tenant_id == 1, SysRole.id == subject_id)
        )
    elif subject_type == "org":
        # P3：org 主体即 042 组织 id（company/group 层），存在性校验 sys_dept
        exists = db.scalar(
            select(func.count()).select_from(SysDept).where(SysDept.id == subject_id)
        )
    else:
        exists = db.scalar(
            select(func.count(SysUser.id)).where(SysUser.tenant_id == 1, SysUser.id == subject_id)
        )
    if not exists:
        raise BizError(BizCode.PARAM_INVALID, "授权主体不存在", 400)
    if scope_type == "doc":
        doc = _load_doc(db, doc_id)  # 存在性 + 存活校验
        scope_id = int(doc.id)
        target_label = f"kb_doc:{doc.id}"
    else:
        base = _load_base(db, base_id)
        scope_id = int(base.id)
        target_label = f"kb_base:{base.id}"
    existing = db.scalar(
        select(KbGrant).where(
            KbGrant.tenant_id == 1,
            KbGrant.scope_type == scope_type,
            KbGrant.scope_id == scope_id,
            KbGrant.subject_type == subject_type,
            KbGrant.subject_id == subject_id,
            KbGrant.perm == perm,
        )
    )
    if existing is not None:
        return {"added": False, "id": int(existing.id)}
    grant = KbGrant(
        scope_type=scope_type,
        scope_id=scope_id,
        subject_type=subject_type,
        subject_id=subject_id,
        perm=perm,
        granted_by=operator_id,
        expire_at=expire_at,
    )
    db.add(grant)
    db.flush()
    write_audit(
        db,
        action="kb.grant_add",
        user_id=operator_id,
        target=f"kb_grant:{grant.id}",
        detail={
            "scope": scope_type,
            "base_id": int(base_id),
            "doc_id": doc_id,
            "subject_type": subject_type,
            "subject_id": subject_id,
            "perm": perm,
        },
        ip=ip,
    )
    db.commit()
    return {"added": True, "id": int(grant.id)}


def delete_grant(db: Session, grant_id: int, operator_id: int, ip: str) -> Dict[str, Any]:
    """撤销点状授权（幂等成功；审计 kb.grant_revoke 仅真实撤销落）。"""
    grant = db.get(KbGrant, grant_id)
    if grant is None or grant.tenant_id != 1:
        return {"deleted": False}
    write_audit(
        db,
        action="kb.grant_revoke",
        user_id=operator_id,
        target=f"kb_grant:{grant.id}",
        detail={
            "scope": grant.scope_type,
            "scope_id": int(grant.scope_id),
            "subject_type": grant.subject_type,
            "subject_id": int(grant.subject_id),
            "perm": grant.perm,
        },
        ip=ip,
    )
    db.delete(grant)
    db.commit()
    return {"deleted": True}
