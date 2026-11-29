"""记忆管理端点（2.1.47，Codex memories 对照①③）。

登录态自助面（owner 强制=self，tenant+user 双条件在 service 层收口）：
- GET    /memory            分页清单（?page=&size=&keyword= LIKE 过滤）
- DELETE /memory/{id}       单条软删（墓碑保留审计）
- POST   /memory/clear      一键清空（全部 active 置墓碑）
- POST   /memory/consolidate 手动触发 LLM 整合（后台任务，立即返回）
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.deps import CurrentUser, get_current_user, get_db
from app.schemas.common import ok
from app.services import chat_memory_service, chat_service

router = APIRouter(prefix="/memory", tags=["memory"])


@router.get("", summary="我的记忆清单（分页 + 关键词）")
def list_memories(
    page: int = 1,
    size: int = 20,
    keyword: str = "",
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    page = max(1, page)
    size = min(max(1, size), 100)
    total, items = chat_memory_service.list_memories(
        db, user.tenant_id, user.id, page=page, size=size, keyword=keyword
    )
    return ok({
        "total": total,
        "page": page,
        "size": size,
        "items": [
            {
                "id": it["id"],
                "content": it["content"],
                "content_tokens": it["content_tokens"],
                "usage_count": it["usage_count"],
                "last_used_at": it["last_used_at"].strftime("%Y-%m-%d %H:%M") if it["last_used_at"] else None,
                "created_at": it["created_at"].strftime("%Y-%m-%d %H:%M") if it["created_at"] else None,
            }
            for it in items
        ],
    })


@router.delete("/{memory_id}", summary="删除单条记忆（软删墓碑）")
def delete_memory(
    memory_id: int,
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    deleted = chat_memory_service.deactivate_memory(user.tenant_id, user.id, memory_id)
    return ok({"deleted": bool(deleted)})


@router.post("/clear", summary="清空我的全部记忆（软删墓碑）")
def clear_memories(user: CurrentUser = Depends(get_current_user)) -> dict:
    removed = chat_memory_service.deactivate_all(user.tenant_id, user.id)
    return ok({"removed": removed})


@router.post("/consolidate", summary="整合我的记忆（LLM 去碎片化，后台执行）")
async def consolidate_memories(user: CurrentUser = Depends(get_current_user)) -> dict:
    # create_task 须在事件循环内：端点 async 化；数量闸同步短查询卸线程池
    count = await run_in_threadpool(chat_memory_service.count_active, user.tenant_id, user.id)
    if count < chat_memory_service.CONSOLIDATE_THRESHOLD:
        return ok({"scheduled": False, "active_count": count,
                   "message": f"记忆不足 {chat_memory_service.CONSOLIDATE_THRESHOLD} 条，暂无需整理"})
    scheduled = await chat_service.schedule_memory_consolidation(user)
    return ok({"scheduled": bool(scheduled), "active_count": count})
