"""知识库管理端点（迭代 7 / T02；052 权限增强增量）。

052 闸拆分：读路径（列表/文档/分块/检索）降为 kb:read / kb:manage 双轨
（require_any_perm），并在服务层经 kb_access 做库级可见性过滤（owner ∪
visibility_json ∪ 点状授权；软删行一律不可见）；管理写路径保持 kb:manage。
access/grants 端点供「知识库详情 · 权限」页签读写库级配置。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request, UploadFile
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_current_user, get_db, require_any_perm, require_perm
from app.core.errors import BizCode, BizError
from app.schemas.app import VisibilityIn
from app.schemas.common import ok
from app.schemas.kb import (
    KbAccessIn,
    KbBaseIn,
    KbBindingIn,
    KbDocAccessIn,
    KbGrantIn,
    KbSearchIn,
    KbToggleIn,
)
from app.services import kb_access, kb_pipeline_service, kb_search_service, kb_service


def _process_doc_sync(doc_id: int) -> None:
    """同步解析直灌（发布台口径：无管道队列，上传/重解析后立即处理单文档）。

    单用户串行无竞争；解析/嵌入异常向上抛出由端点统一 500 语义（不吞错）。
    """
    # 2026-12-02: 原实现取 claim["doc_id"], 但 claim_one_pending 返回键是 "id",
    # 条件恒不成立 -> 文档永不解析; 改为按 id 精确认领
    from app.core.database import SessionLocal as _SessionLocal
    from app.models.kb import KbDoc as _KbDoc
    from sqlalchemy import select as _select

    _db = _SessionLocal()
    try:
        _row = _db.scalar(_select(_KbDoc).where(_KbDoc.id == int(doc_id)))
        if _row is None or _row.parse_status != "pending":
            return
        payload = {
            "id": int(_row.id),
            "base_id": int(_row.base_id),
            "file_name": str(_row.file_name),
            "file_ext": str(_row.file_ext),
            "storage_path": str(_row.storage_path),
        }
    finally:
        _db.close()
    if not kb_pipeline_service.claim_doc_by_id(int(doc_id)):
        return  # 认领失败=已被后台拾取循环接手
    kb_pipeline_service.process_claimed_doc(payload)

router = APIRouter(prefix="/kb", tags=["kb"])

_KbPerm = require_perm("kb:manage")
_KbRead = require_any_perm("kb:read", "kb:manage")


def _ip(request: Request) -> str:
    """客户端 IP（审计用）。"""
    return request.client.host if request.client else "unknown"


# ---------------------------------------------------------------------------
# 库 CRUD / toggle / 删除（§7.2）
# ---------------------------------------------------------------------------

@router.get("/bases", summary="知识库列表（052：可见集过滤 + my_perm；deleted=1 回收站仅 manage）")
def list_bases(
    keyword: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    deleted: bool = Query(default=False),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_KbRead),
) -> dict:
    if deleted:
        if "kb:manage" not in user.permissions:
            raise BizError(BizCode.PERMISSION_DENIED, "无该操作权限", 403)
    return ok(kb_service.list_bases(db, keyword, page, size, user, deleted=deleted))


@router.post("/bases/{base_id}/restore", summary="恢复软删库（P3 回收站；同名冲突 40901；审计落账）")
def restore_base(
    base_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_KbPerm),
) -> dict:
    return ok(kb_service.restore_base(db, base_id, user.id, _ip(request)))


@router.post("/bases", summary="新建知识库（重名 40901；embedding_model 固定 bge-m3）")
def create_base(
    payload: KbBaseIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_KbPerm),
) -> dict:
    return ok(kb_service.create_base(db, payload, user.id, _ip(request)))


@router.put("/bases/{base_id}", summary="编辑知识库（全量替换；重名 40901）")
def update_base(
    base_id: int,
    payload: KbBaseIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_KbPerm),
) -> dict:
    return ok(kb_service.update_base(db, base_id, payload, user.id, _ip(request)))


@router.post("/bases/{base_id}/toggle", summary="启停知识库（disabled 检索/注入跳过、绑定保留）")
def toggle_base(
    base_id: int,
    payload: KbToggleIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_KbPerm),
) -> dict:
    return ok(kb_service.toggle_base(db, base_id, payload.status, user.id, _ip(request)))


@router.delete("/bases/{base_id}", summary="下线知识库（052 软删墓碑；绑定中 40902；purge 另口）")
def delete_base(
    base_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_KbPerm),
) -> dict:
    return ok(kb_service.delete_base(db, base_id, user.id, _ip(request)))


@router.post("/bases/{base_id}/purge", summary="物理清理（052：仅已软删库；删行+授权+磁盘目录）")
def purge_base(
    base_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_KbPerm),
) -> dict:
    return ok(kb_service.purge_base(db, base_id, user.id, _ip(request)))


# ---------------------------------------------------------------------------
# 文档与分块（§7.3）
# ---------------------------------------------------------------------------

@router.get("/bases/{base_id}/docs", summary="文档列表（052：库可见闸 + 存活行）")
def list_docs(
    base_id: int,
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_KbRead),
) -> dict:
    return ok(kb_service.list_docs(db, base_id, page, size, user))


@router.post("/bases/{base_id}/docs", summary="上传文档（白名单/20MB/200 上限；同名=替换；同步解析直灌）")
async def upload_doc(
    base_id: int,
    file: UploadFile,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_KbPerm),
) -> dict:
    data = await file.read()
    out = kb_service.upload_doc(db, base_id, file.filename or "file", data, user.id, _ip(request))
    _process_doc_sync(int(out["id"]))
    return ok(out)


@router.delete("/docs/{doc_id}", summary="删除文档（chunk 级联+磁盘文件删，失败仅 WARN）")
def delete_doc(
    doc_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_KbPerm),
) -> dict:
    return ok(kb_service.delete_doc(db, doc_id, user.id, _ip(request)))


@router.post("/docs/{doc_id}/reparse", summary="重新解析（旧 chunk 全删重置 pending；同步直灌）")
def reparse_doc(
    doc_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_KbPerm),
) -> dict:
    out = kb_pipeline_service.reparse_doc(db, doc_id, user.id, _ip(request))
    _process_doc_sync(doc_id)
    return ok(out)


@router.get("/docs/{doc_id}/chunks", summary="chunk 列表（052：文档可见闸；page=1/size=50≤200）")
def list_chunks(
    doc_id: int,
    page: int = Query(default=1, ge=1),
    size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_KbRead),
) -> dict:
    return ok(kb_service.list_chunks(db, doc_id, page, size, user))


# ---------------------------------------------------------------------------
# 权限配置（052：库级可见性 + 点状授权）
# ---------------------------------------------------------------------------

@router.get("/bases/{base_id}/access", summary="库级权限配置（visibility + 授权清单 + 拥有者）")
def get_base_access(
    base_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_KbRead),
) -> dict:
    kb_access.require_base(db, user, base_id, "read")
    return ok(kb_service.get_base_access(db, base_id))


@router.put("/bases/{base_id}/access", summary="库级权限配置写面（可见性+拥有者转移；审计落账）")
def put_base_access(
    base_id: int,
    payload: KbAccessIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_KbPerm),
) -> dict:
    visibility_json = None
    if payload.visibility is not None:
        from app.services.app_publish_service import _translate_visibility

        visibility_json = _translate_visibility(db, payload.visibility)
    return ok(
        kb_service.put_base_access(
            db, base_id, visibility_json, user.id, _ip(request),
            owner_user_id=payload.owner_user_id,
        )
    )


@router.get("/docs/{doc_id}/access", summary="文档级权限配置（054：visibility + scope=doc 授权）")
def get_doc_access(
    doc_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_KbRead),
) -> dict:
    kb_access.require_doc(db, user, doc_id, "read")
    return ok(kb_service.get_doc_access(db, doc_id))


@router.put("/docs/{doc_id}/access", summary="文档级可见性/拥有者写面（None=继承；空 roles=仅拥有者）")
def put_doc_access(
    doc_id: int,
    payload: KbDocAccessIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_KbPerm),
) -> dict:
    visibility_json = kb_service._translate_doc_visibility(db, payload.visibility)
    return ok(
        kb_service.put_doc_access(
            db, doc_id, visibility_json, user.id, _ip(request),
            owner_user_id=payload.owner_user_id,
        )
    )


@router.post("/grants", summary="新增点状授权（054 扩 scope=doc；UQ 幂等；审计落账）")
def add_grant(
    payload: KbGrantIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_KbPerm),
) -> dict:
    return ok(
        kb_service.add_grant(
            db,
            payload.base_id,
            payload.subject_type,
            payload.subject_id,
            payload.perm,
            expire_at=payload.expire_at,
            operator_id=user.id,
            ip=_ip(request),
            doc_id=payload.doc_id,
        )
    )


@router.delete("/grants/{grant_id}", summary="撤销点状授权（幂等成功；真实撤销落审计）")
def delete_grant(
    grant_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_KbPerm),
) -> dict:
    return ok(kb_service.delete_grant(db, grant_id, user.id, _ip(request)))


# ---------------------------------------------------------------------------
# 检索测试台（§7.4，T04；查询类不落审计、不涉及 llm 计量）
# ---------------------------------------------------------------------------

@router.post("/search", summary="检索测试台（052：可见集闸；基座非全 active 40001）")
def search_chunks(
    payload: KbSearchIn,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_KbRead),
) -> dict:
    return ok(kb_search_service.search_api(db, payload, user))


# ---------------------------------------------------------------------------
# 智能体绑定（§7.5；生效范围=新会话）
# ---------------------------------------------------------------------------

@router.get("/bases/{base_id}/bindings", summary="绑定列表（052：读闸；agent_id/code/name/status/created_at）")
def list_bindings(
    base_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_KbRead),
) -> dict:
    kb_access.require_base(db, user, base_id, "read")
    return ok(kb_service.list_bindings(db, base_id))


@router.post("/bases/{base_id}/bindings", summary="绑定智能体（UQ 幂等：重复绑定 200 bound:false）")
def bind_agent(
    base_id: int,
    payload: KbBindingIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_KbPerm),
) -> dict:
    return ok(kb_service.bind_agent(db, base_id, payload.agent_code, user.id, _ip(request)))


@router.delete("/bases/{base_id}/bindings/{agent_code}", summary="解绑（幂等成功；生效范围=新会话）")
def unbind_agent(
    base_id: int,
    agent_code: str,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_KbPerm),
) -> dict:
    return ok(kb_service.unbind_agent(db, base_id, agent_code, user.id, _ip(request)))


@router.get("/agent-options", summary="绑定候选（D7-22：status IN draft/published 轻量投影）")
def agent_options(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_KbPerm),
) -> dict:
    return ok(kb_service.agent_options(db))
