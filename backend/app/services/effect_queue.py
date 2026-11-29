"""持久效果队与 Passes 循环（2.1.73，dsh-superagent 对照 P0）。

对照来源：dsh-superagent-prototype `src/app/effects.ts` + `src/app/passes.ts`
（取证见 docs/架构对照-dsh-superagent-vs-M10Agent-20261102.md）。移植三条核心机制：

1. **按 (tenant_id, kind, dedup_key) 活跃行合并**——UQ_sys_effect_active 过滤唯一
   索引保证同一工作至多一份活跃（pending/running/later）；running 行在跑时新入队
   被忽略（不重置在跑载荷，语义同 dsh 的 (kind,key) 合并）；
2. **「暂时不能做」（later）与「失败」（fail）分离**——later 不计入 attempts，
   next_run_at 到期后照常被 Passes 拾取；fail 计入 attempts，超 max_attempts 落
   failed 终态；
3. **崩溃可恢复**——running 行带 RUN_TOKEN；leader 上任时 fail_orphan_running 把
   上一进程遗留的 running 行诚实落 failed（不补跑，对齐 D6-4「missed 不补跑」
   既有产品口径）。

调度闸：与 kb 管道拾取同口径——仅 scheduler_service.is_leader 实例认领执行
（多进程部署不重复执行；单进程部署恒为 leader）。

边界（P0 明确不做）：无 seq/generation 载荷版本匹配（P1 随工作项引入）；
无 effect 级观测端点（跟随管理面改造）。
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import timedelta
from typing import Any, Awaitable, Callable, Dict, List, Optional

from sqlalchemy import bindparam, text, update

from app.core.config import settings
from app.core.database import SessionLocal, utcnow
from app.models.runtime import SysEffect
from app.services.runtime_state import RUN_TOKEN

logger = logging.getLogger(__name__)

__all__ = [
    "enqueue",
    "claim_batch",
    "complete",
    "fail",
    "fail_orphan_running",
    "register_handler",
    "run_once",
    "effects_main",
]

# handler 注册表：kind -> async (payload: dict) -> None（抛异常=失败）
_HANDLERS: Dict[str, Callable[[Dict[str, Any]], Awaitable[None]]] = {}


def register_handler(kind: str) -> Callable:
    """效果处理器注册装饰器（模块导入期执行；handler 抛异常=fail 走重试）。"""

    def deco(fn: Callable[[Dict[str, Any]], Awaitable[None]]) -> Callable:
        _HANDLERS[kind] = fn
        return fn

    return deco


_ACTIVE_STATUSES = ("pending", "running", "later")


def enqueue(
    kind: str,
    dedup_key: str,
    payload: Optional[Dict[str, Any]] = None,
    *,
    max_attempts: Optional[int] = None,
    later_seconds: int = 0,
) -> str:
    """入队（合并语义，独立短会话自提交——调用方无需持有事务）。

    - 无活跃行 → 插入 pending（max_attempts 缺省取 settings.effect_max_attempts）；
    - 活跃行 pending/later → 更新 payload 与 next_run_at（later 入参重新定时）、
      状态归 pending；
    - 活跃行 running → 忽略本次入队（在跑载荷不重置；需要重跑由下次调度自然再入队）。
    返回最终状态字符串。任何异常仅落日志返回 "error"（入队失败不得阻断调用方，
    调度触发下一周期自然再入队）。
    """
    db = SessionLocal()
    try:
        now = utcnow()
        row = (
            db.query(SysEffect)
            .filter(
                SysEffect.tenant_id == 1,
                SysEffect.kind == kind,
                SysEffect.dedup_key == dedup_key,
                SysEffect.status.in_(_ACTIVE_STATUSES),
            )
            .first()
        )
        if row is not None:
            if row.status == "running":
                logger.info("效果入队忽略（running 在跑）：kind=%s key=%s", kind, dedup_key)
                return "running"
            row.payload_json = json.dumps(payload or {}, ensure_ascii=False)
            row.status = "pending"
            row.next_run_at = now + timedelta(seconds=max(0, int(later_seconds)))
            row.updated_at = now
            db.commit()
            return "pending"
        db.add(SysEffect(
            kind=kind,
            dedup_key=dedup_key,
            payload_json=json.dumps(payload or {}, ensure_ascii=False),
            max_attempts=int(max_attempts if max_attempts is not None else settings.effect_max_attempts),
            next_run_at=now + timedelta(seconds=max(0, int(later_seconds))),
        ))
        db.commit()
        return "pending"
    except Exception:  # noqa: BLE001
        db.rollback()
        logger.exception("效果入队失败：kind=%s key=%s", kind, dedup_key)
        return "error"
    finally:
        db.close()


def claim_batch(limit: int, kinds: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """认领到期效果（原子：UPDLOCK+READPAST 跳行锁，多实例不重复认领）。

    kinds 非空时仅认领指定 kind（测试隔离用；生产恒 None=全量）。
    认领 = status pending/later → running（attempts 在 fail 时才累计，later 不计）。
    返回 [{id, kind, payload, attempts, max_attempts}]。
    """
    kind_clause = ""
    params: Dict[str, Any] = {"tok": RUN_TOKEN, "lim": int(limit)}
    if kinds:
        kind_clause = " AND kind IN :kinds"
        params["kinds"] = tuple(kinds)
    if settings.is_sqlite:
        # SQLite：UPDATE…IN(子查询 LIMIT)…RETURNING 等价（单写者下原子性一致）
        stmt = text(
            f"""
            UPDATE dbo.sys_effect
            SET status = 'running',
                run_token = :tok,
                updated_at = CURRENT_TIMESTAMP
            WHERE id IN (
                SELECT id FROM dbo.sys_effect
                WHERE tenant_id = 1
                  AND status IN ('pending', 'later')
                  AND next_run_at <= CURRENT_TIMESTAMP{kind_clause}
                ORDER BY next_run_at, id
                LIMIT :lim
            )
            RETURNING id, kind, payload_json, attempts, max_attempts
            """
        )
    else:
        stmt = text(
            f"""
            UPDATE e SET
                status = N'running',
                run_token = :tok,
                updated_at = SYSUTCDATETIME()
            OUTPUT inserted.id, inserted.kind, inserted.payload_json,
                   inserted.attempts, inserted.max_attempts
            FROM (
                SELECT TOP (:lim) *
                FROM dbo.sys_effect WITH (UPDLOCK, ROWLOCK, READPAST)
                WHERE tenant_id = 1
                  AND status IN (N'pending', N'later')
                  AND next_run_at <= SYSUTCDATETIME(){kind_clause}
                ORDER BY next_run_at, id
            ) AS e;
            """
        )
    rows: List[Dict[str, Any]] = []
    db = SessionLocal()
    try:
        bound = stmt.bindparams(bindparam("kinds", expanding=True)) if kinds else stmt
        result = db.execute(bound, params)
        for r in result.mappings():
            try:
                payload = json.loads(r["payload_json"]) if r["payload_json"] else {}
            except (json.JSONDecodeError, TypeError):
                payload = {}
            rows.append({
                "id": int(r["id"]),
                "kind": str(r["kind"]),
                "payload": payload if isinstance(payload, dict) else {},
                "attempts": int(r["attempts"] or 0),
                "max_attempts": int(r["max_attempts"] or settings.effect_max_attempts),
            })
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
        logger.exception("效果认领失败（本轮空转）")
    finally:
        db.close()
    return rows


def complete(effect_id: int) -> None:
    """执行成功终态（幂等）。"""
    db = SessionLocal()
    try:
        db.execute(
            update(SysEffect)
            .where(SysEffect.id == int(effect_id))
            .values(status="done", processed_at=utcnow(), updated_at=utcnow(), last_error=None)
        )
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
        logger.exception("效果完结失败：id=%s", effect_id)
    finally:
        db.close()


def fail(effect_id: int, error: str, *, later_seconds: int = 0) -> str:
    """执行失败处理：later_seconds>0 → 「暂缓」（不计 attempts，到期再拾取）；
    否则计一次失败，未超 max_attempts → pending + 退避重试，超限 → failed 终态。
    """
    db = SessionLocal()
    try:
        now = utcnow()
        row = db.get(SysEffect, int(effect_id))
        if row is None:
            return "missing"
        if later_seconds > 0:
            row.status = "later"
            row.next_run_at = now + timedelta(seconds=int(later_seconds))
            row.last_error = error[:2000]
            row.updated_at = now
            db.commit()
            return "later"
        row.attempts = int(row.attempts or 0) + 1
        if row.attempts >= int(row.max_attempts or settings.effect_max_attempts):
            row.status = "failed"
            row.processed_at = now
        else:
            row.status = "pending"
            row.next_run_at = now + timedelta(seconds=settings.effect_fail_backoff_seconds)
        row.last_error = error[:2000]
        row.updated_at = now
        db.commit()
        return str(row.status)
    except Exception:  # noqa: BLE001
        db.rollback()
        logger.exception("效果失败处理异常：id=%s", effect_id)
        return "error"
    finally:
        db.close()


def fail_orphan_running(current_run_token: str) -> int:
    """上一进程遗留的 running 行诚实落 failed（不补跑，对齐 D6-4 口径）。

    仅清理 run_token != 当前 的行——本进程在跑的行绝不动。
    返回改写条数。幂等可重复调用。
    """
    db = SessionLocal()
    try:
        result = db.execute(
            update(SysEffect)
            .where(
                SysEffect.tenant_id == 1,
                SysEffect.status == "running",
                SysEffect.run_token.isnot(None),
                SysEffect.run_token != current_run_token,
            )
            .values(
                status="failed",
                last_error="进程重启，效果中断（不补跑）",
                processed_at=utcnow(),
                updated_at=utcnow(),
            )
        )
        db.commit()
        return int(result.rowcount or 0)
    except Exception:  # noqa: BLE001
        db.rollback()
        logger.exception("遗留 running 效果改写失败（下轮再试）")
        return 0
    finally:
        db.close()


async def run_once(
    limit: Optional[int] = None, kinds: Optional[List[str]] = None
) -> Dict[str, int]:
    """单轮 Passes：认领 → 并发 dispatch → 各自终态（测试与主循环共用）。

    kinds 透传 claim_batch（测试隔离；生产恒 None）。未注册 handler 的 kind
    直接落 failed（配置漂移的诚实暴露，不入重试）。
    返回 {"claimed": n, "done": n, "failed": n}。
    """
    rows = claim_batch(limit or settings.effect_batch_size, kinds=kinds)
    done = 0
    failed = 0
    if not rows:
        return {"claimed": 0, "done": 0, "failed": 0}

    async def _run_one(row: Dict[str, Any]) -> None:
        nonlocal done, failed
        handler = _HANDLERS.get(row["kind"])
        if handler is None:
            fail(row["id"], f"未注册处理器：{row['kind']}")
            failed += 1
            return
        try:
            await handler(row["payload"])
            complete(row["id"])
            done += 1
        except Exception as exc:  # noqa: BLE001 —— handler 异常=fail 走重试/later
            logger.exception("效果执行失败：id=%s kind=%s", row["id"], row["kind"])
            fail(row["id"], f"{type(exc).__name__}: {exc}")
            failed += 1

    await asyncio.gather(*(_run_one(r) for r in rows))
    return {"claimed": len(rows), "done": done, "failed": failed}


async def effects_main() -> None:
    """Passes 主循环（lifespan fire-and-forget 挂载，共享约定 39：异常不阻断应用）。

    仅 leader 实例认领（与 kb 管道拾取同闸）；leader 上任首轮先做遗留 running
    改写（fail_orphan_running）与续读位过期清理，此后每轮低频清理（约每 5 分钟）。
    M10_EFFECTS_DISABLED=1 直接返回（pytest 与显式停用）。
    """
    import os

    if os.environ.get("M10_EFFECTS_DISABLED") == "1":
        logger.info("效果队已停用（M10_EFFECTS_DISABLED=1）")
        return
    from app.services.runtime_state import batch_resume_store
    from app.services.scheduler_service import scheduler_service as scheduler_singleton

    orphan_cleaned = False
    last_purge = 0.0
    loop = asyncio.get_event_loop()
    logger.info(
        "效果队 Passes 循环启动（poll=%.1fs batch=%d，仅 leader 认领）",
        settings.effect_poll_seconds, settings.effect_batch_size,
    )
    while True:
        try:
            await asyncio.sleep(settings.effect_poll_seconds)
            if not scheduler_singleton.is_leader:
                orphan_cleaned = False
                continue
            if not orphan_cleaned:
                orphans = await asyncio.to_thread(fail_orphan_running, RUN_TOKEN)
                if orphans:
                    logger.warning("遗留 running 效果改写 %d 条（进程重启，不补跑）", orphans)
                orphan_cleaned = True
            now = loop.time()
            if now - last_purge >= 300:
                purged = await asyncio.to_thread(batch_resume_store.purge_expired)
                if purged:
                    logger.info("续读位过期清理 %d 条", purged)
                last_purge = now
            await run_once()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("效果队 Passes 轮异常（继续循环）")
