"""受控写命令服务（迭代 10 / T07，R10-07/R10-08 框架侧，契约 §7.5）。

两段式状态机：draft → confirmed → executed/failed；或 cancelled（主动取消/超时扫描）。
- confirm_token 一次性确认票据（D10-17）：起草即签发（secrets.token_urlsafe(32)，
  标准库 secrets），随 draft_json 落库，仅经对话侧确认卡片下发发起人（T10），
  列表/详情接口服务端剥离零回显；confirm/cancel 必校验；终态即作废（Bearer 架构
  下 CSRF 语义等价 + 越权确认双防）。
- 幂等双保险（D10-24）：idempotency_key UNIQUE（起草查重，撞键直返既有草稿）
  + 状态机 CAS（UPDATE … WHERE status IN 前置态，影响行数=0 即已被处理→查现态
  返回）；已 executed/failed 的 confirm 直返首次 result_json 不重放。
- expire_stale_drafts：超时扫描（scheduler_service 每 60s 挂载），
  draft/confirmed 且超期 → cancelled + 审计 command.expire；超期判定=
  存储 expire_at<now 或 created_at+当前热读小时数<now（双条件取或——缩短
  超时值即对新策略下已超期行生效「行为即变」，放宽不复活已过存储截止的行）；
  超时小时数热读 sys_config command.confirm_expire_hours（默认 24h，D10-18；
  T04 get_config(key, default) 契约直引，每次调用现取，禁模块级固化）。
- 审计 command.*：command.draft / command.confirm / command.execute /
  command.cancel / command.expire（detail 禁含 confirm_token，共享约定 3）。
"""
from __future__ import annotations

import json
import logging
import secrets
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, Optional

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import SessionLocal, utcnow
from app.core.errors import BizCode, BizError
from app.models.audit import AuditLog
from app.models.command import WriteCommand
from app.schemas.common import iso_z
from app.services import command_executor, command_policy
from app.services.audit_service import write_audit
from app.services.sys_config_service import get_config

logger = logging.getLogger(__name__)

# 超时小时数兜底默认（sys_config command.confirm_expire_hours 种子值=24）
DEFAULT_EXPIRE_HOURS = 24
EXPIRE_HOURS_CONFIG_KEY = "command.confirm_expire_hours"
# 超时扫描挂载点 job id（scheduler_service 注册用，D10-24：每 60s）
EXPIRE_SCAN_JOB_ID = "command.expire_scan"
EXPIRE_SCAN_INTERVAL_SECONDS = 60

_TERMINAL_SUCCESS = ("executed", "failed")   # 幂等重放直返首次结果
_OPEN_STATUSES = ("draft", "confirmed")      # CAS 前置态/超时扫描面


# ---------------------------------------------------------------------------
# 配置热读（D10-18；T04 联动契约 get_config(key, default=None)）
# ---------------------------------------------------------------------------


def _get_expire_hours() -> int:
    """热读待确认超时小时数（D10-18：每次使用经 get_config 现取，禁模块级固化；
    缓存随写即清，同进程改值后下一次调用即得新值——T04 契约直引，签名冻结）。"""
    return max(1, int(get_config(EXPIRE_HOURS_CONFIG_KEY, DEFAULT_EXPIRE_HOURS)))


def _is_stale(cmd: WriteCommand, now: datetime, hours: int) -> bool:
    """超期判定（双条件取或）：
    ① 存储 expire_at<now——起草时按当时策略算出并随确认卡片展示的截止时刻，逾期必取消；
    ② created_at+当前热读 hours<now——策略动态面：缩短超时值后，按新策略已超期的
       存量行即被扫描取消（「改 sys_config→expire 行为即变」联动口径，D10-18/D10-24）；
    放宽方向不复活①已超期的行（已向用户展示的截止时刻不失信，安全方向收口）。
    """
    if cmd.expire_at is not None and cmd.expire_at < now:
        return True
    if cmd.created_at is not None and cmd.created_at + timedelta(hours=hours) < now:
        return True
    return False


# ---------------------------------------------------------------------------
# 内部助手
# ---------------------------------------------------------------------------


def _parse_draft(cmd: WriteCommand) -> Dict[str, Any]:
    return json.loads(cmd.draft_json)


def _stored_token(cmd: WriteCommand) -> Optional[str]:
    try:
        return _parse_draft(cmd).get("confirm_token")
    except (ValueError, AttributeError):
        return None


def _check_token(cmd: WriteCommand, token: Optional[str]) -> None:
    """confirm_token 校验（D10-17）：缺失/不匹配 → 40001「确认令牌缺失或已失效」。"""
    stored = _stored_token(cmd)
    if not token or not stored or not secrets.compare_digest(str(token), str(stored)):
        raise BizError(BizCode.PARAM_INVALID, "确认令牌缺失或已失效", 400)


def _list_item(cmd: WriteCommand) -> Dict[str, Any]:
    """列表项（§7.5：draft_json 不回显，confirm_token 防护）。"""
    return {
        "id": int(cmd.id),
        "command_id": cmd.command_id,
        "scene_code": cmd.scene_code,
        "status": cmd.status,
        "agent_code": cmd.agent_code,
        "created_by": int(cmd.created_by),
        "confirm_by": int(cmd.confirm_by) if cmd.confirm_by is not None else None,
        "created_at": iso_z(cmd.created_at),
        "expire_at": iso_z(cmd.expire_at),
    }


def _get_or_404(db: Session, pk: int) -> WriteCommand:
    cmd = db.get(WriteCommand, int(pk))
    if cmd is None:
        raise BizError(BizCode.NOT_FOUND, "命令不存在", 404)
    return cmd


# ---------------------------------------------------------------------------
# 起草（内部入口：无公开 draft API——T10 内置工具 submit_write_command 调用）
# ---------------------------------------------------------------------------


def create_draft(
    db: Session,
    *,
    scene_code: str,
    params: Dict[str, Any],
    created_by: int,
    agent_code: Optional[str] = None,
    session_id: Optional[int] = None,
    idempotency_key: Optional[str] = None,
    ip: Optional[str] = None,
    permission_mode: str = "auto",
) -> Dict[str, Any]:
    """起草受控命令：白名单校验 → 参数清洗+影响预览 → 分档判定 → 落 write_command(draft)。

    分档判定（codex 对照 C-3）：confirm_policy.decide 取最严（forbidden > prompt >
    allow），无命中默认 prompt（fail-closed）；forbidden → 40301 拒绝起草（命令
    面安全闸，tool_service 侧 BizError 结构化回填兜底，对话不中断）。
    幂等查重：idempotency_key 撞 UNIQUE → 直返既有草稿（不产生新行，调用方重试安全）。
    返回含 confirm_token 与 expire_at（仅此路径下发，供 T10 确认卡片；API 零回显）
    及 policy 判定档位。审计 command.draft。
    """
    handler = command_executor.get_handler(scene_code)  # 白名单外 → 40001（D10-24）
    cleaned = handler.validate(params or {})
    preview = handler.preview(cleaned)

    decision = command_policy.decide(
        db, scene_code=scene_code, preview=preview, session_id=session_id,
        mode=permission_mode)
    if decision == "forbidden":
        raise BizError(BizCode.PERMISSION_DENIED, "该类命令已被确认策略禁止执行", 403)

    now = utcnow()
    expire_at = now + timedelta(hours=_get_expire_hours())
    command_id = f"cmd-{uuid.uuid4().hex}"
    idem_key = idempotency_key or f"idem-{uuid.uuid4().hex}"
    confirm_token = secrets.token_urlsafe(32)

    cmd = WriteCommand(
        tenant_id=1,
        command_id=command_id,
        scene_code=scene_code,
        agent_code=agent_code,
        session_id=session_id,
        draft_json=json.dumps(
            {"params": cleaned, "preview": preview, "confirm_token": confirm_token},
            ensure_ascii=False,
        ),
        status="draft",
        idempotency_key=idem_key,
        created_by=int(created_by),
        expire_at=expire_at,
        created_at=now,
        updated_at=now,
    )
    db.add(cmd)
    write_audit(
        db,
        action="command.draft",
        user_id=int(created_by),
        target=command_id,
        detail={"scene_code": scene_code, "agent_code": agent_code,
                "expire_at": iso_z(expire_at)},
        ip=ip,
    )
    try:
        db.commit()
    except IntegrityError:
        # idempotency_key UNIQUE 撞键（调用方重试）→ 幂等查重直返既有草稿
        db.rollback()
        existing = db.scalar(
            select(WriteCommand).where(WriteCommand.idempotency_key == idem_key)
        )
        if existing is None:
            raise
        draft = _parse_draft(existing)
        logger.info("命令起草幂等查重命中（idempotency_key=%s → %s）",
                    idem_key, existing.command_id)
        return {
            "id": int(existing.id),
            "command_id": existing.command_id,
            "scene_code": existing.scene_code,
            "status": existing.status,
            "confirm_token": draft.get("confirm_token"),
            "params": draft.get("params"),
            "preview": draft.get("preview"),
            "expire_at": iso_z(existing.expire_at),
            "policy": command_policy.decide(
                db, scene_code=existing.scene_code, preview=draft.get("preview"),
                session_id=existing.session_id),
            "deduplicated": True,
        }
    return {
        "id": int(cmd.id),
        "command_id": command_id,
        "scene_code": scene_code,
        "status": "draft",
        "confirm_token": confirm_token,
        "params": cleaned,
        "preview": preview,
        "expire_at": iso_z(expire_at),
        "policy": decision,
        "deduplicated": False,
    }


# ---------------------------------------------------------------------------
# 列表 / 详情（§7.5；挂 command:confirm，API 层闸）
# ---------------------------------------------------------------------------


def list_commands(
    db: Session,
    *,
    status: Optional[str],
    scene_code: Optional[str],
    page: int,
    size: int,
) -> Dict[str, Any]:
    """命令中心分页列表（draft_json 不回显；created_at 倒序）。"""
    stmt = select(WriteCommand).where(WriteCommand.tenant_id == 1)
    if status:
        stmt = stmt.where(WriteCommand.status == status)
    if scene_code:
        stmt = stmt.where(WriteCommand.scene_code == scene_code)
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = db.scalars(
        stmt.order_by(WriteCommand.created_at.desc(), WriteCommand.id.desc())
        .offset((page - 1) * size)
        .limit(size)
    ).all()
    return {
        "items": [_list_item(r) for r in rows],
        "total": total,
        "page": page,
        "size": size,
    }


def get_command_detail(db: Session, pk: int) -> Dict[str, Any]:
    """命令详情：draft {params, preview}（confirm_token 服务端剥离）+ result + audit_trail。"""
    cmd = _get_or_404(db, pk)
    draft = _parse_draft(cmd)
    result = json.loads(cmd.result_json) if cmd.result_json else None
    trail_rows = db.scalars(
        select(AuditLog)
        .where(AuditLog.target == cmd.command_id, AuditLog.action.like("command.%"))
        .order_by(AuditLog.id)
    ).all()
    return {
        "id": int(cmd.id),
        "command_id": cmd.command_id,
        "scene_code": cmd.scene_code,
        "status": cmd.status,
        "agent_code": cmd.agent_code,
        "session_id": int(cmd.session_id) if cmd.session_id is not None else None,
        "created_by": int(cmd.created_by),
        "confirm_by": int(cmd.confirm_by) if cmd.confirm_by is not None else None,
        "confirm_at": iso_z(cmd.confirm_at),
        "executed_at": iso_z(cmd.executed_at),
        "created_at": iso_z(cmd.created_at),
        "expire_at": iso_z(cmd.expire_at),
        "draft": {
            "params": draft.get("params"),
            "preview": draft.get("preview"),
        },
        "result": result,
        "audit_trail": [
            {
                "action": t.action,
                "user_id": int(t.user_id) if t.user_id is not None else None,
                "detail": json.loads(t.detail_json) if t.detail_json else None,
                "created_at": iso_z(t.created_at),
            }
            for t in trail_rows
        ],
    }


# ---------------------------------------------------------------------------
# 确认 / 取消（§7.5 + D10-17/D10-24）
# ---------------------------------------------------------------------------


def confirm_command(
    db: Session,
    pk: int,
    *,
    token: Optional[str],
    user_id: int,
    ip: Optional[str] = None,
    auto: bool = False,
    remember_session: bool = False,
) -> Dict[str, Any]:
    """确认并执行：token 40001 → 非发起人 40301 → 幂等重放直返 → 已取消/超时 40901
    → 白名单 40001 → CAS draft→confirmed → 执行 → executed/failed + 回执。

    幂等双保险：已 executed/failed 直返首次 result_json（不重放，目标表零变更）；
    并发双 confirm 靠状态机 CAS（影响行数=0 即已被处理→查现态返回）。
    auto=True（codex 对照 C-3）：确认策略 allow 档经对话链自动确认——复用本函数
    全链（token/CAS/审计/执行），审计 command.confirm 标注 auto。
    remember_session=True：人工确认后批准固化（scope=session allow 规则，幂等），
    在执行收尾后、最终 commit 前落行（防 D10-34 执行异常 rollback 连带撤销固化）。
    审计 command.confirm + command.execute。
    """
    cmd = _get_or_404(db, pk)
    _check_token(cmd, token)
    if int(cmd.created_by) != int(user_id):
        raise BizError(BizCode.PERMISSION_DENIED, "仅命令发起人可确认", 403)
    if cmd.status in _TERMINAL_SUCCESS:
        # 幂等重放：直返首次结果（不重放执行，D10-24/PRD §7）
        return {"status": cmd.status,
                "result": json.loads(cmd.result_json) if cmd.result_json else None,
                "remembered": False}
    if cmd.status == "cancelled":
        raise BizError(BizCode.UNIQUE_CONFLICT, "命令已取消或已超时", 409)
    now = utcnow()
    if _is_stale(cmd, now, _get_expire_hours()):
        _mark_cancelled_cas(db, cmd, now)
        write_audit(db, action="command.expire", user_id=int(user_id),
                    target=cmd.command_id,
                    detail={"scene_code": cmd.scene_code, "expire_at": iso_z(cmd.expire_at),
                            "detected": "on_confirm"},
                    ip=ip)
        db.commit()
        raise BizError(BizCode.UNIQUE_CONFLICT, "命令已取消或已超时", 409)
    handler = command_executor.get_handler(cmd.scene_code)  # 白名单外 → 40001 拒执

    # CAS：draft → confirmed（并发双 confirm 时仅一者影响行数=1）
    result = db.execute(
        update(WriteCommand)
        .where(WriteCommand.id == cmd.id, WriteCommand.status == "draft")
        .values(status="confirmed", confirm_by=int(user_id), confirm_at=now, updated_at=now)
    )
    if int(result.rowcount or 0) == 0:
        db.rollback()
        current = _get_or_404(db, pk)
        if current.status in _TERMINAL_SUCCESS:
            return {"status": current.status,
                    "result": json.loads(current.result_json) if current.result_json else None,
                    "remembered": False}
        raise BizError(BizCode.UNIQUE_CONFLICT, "命令已取消或已超时", 409)
    write_audit(db, action="command.confirm", user_id=int(user_id),
                target=cmd.command_id,
                detail={"scene_code": cmd.scene_code, "auto": bool(auto)}, ip=ip)

    # 执行（白名单 handler；业务失败=failed+回执 error，非 HTTP 错误，契约 §7.5）
    draft_data = _parse_draft(cmd)
    exec_status = "executed"
    try:
        receipt = handler.execute(db, cmd, draft_data.get("params") or {})
    except BizError:
        db.rollback()
        raise
    except Exception as exc:  # noqa: BLE001 —— 堆栈不透出（共享约定 5），落 failed 回执
        db.rollback()  # D10-34：毒化会话先回滚，否则下方属性重载/更新抛 PendingRollbackError → 50000
        logger.exception("命令执行失败（command_id=%s）", cmd.command_id)
        exec_status = "failed"
        receipt = {"error": f"执行失败：{type(exc).__name__}"}
        # D10-34 补回：rollback 连带撤销了上方 draft→confirmed CAS 与 command.confirm
        # 审计，按原语义同事务重放（行仍处 draft 态前提），再走下方公共收尾落 failed
        db.execute(
            update(WriteCommand)
            .where(WriteCommand.id == cmd.id, WriteCommand.status == "draft")
            .values(status="confirmed", confirm_by=int(user_id), confirm_at=now,
                    updated_at=now)
        )
        write_audit(db, action="command.confirm", user_id=int(user_id),
                    target=cmd.command_id, detail={"scene_code": cmd.scene_code}, ip=ip)
    finished = utcnow()
    db.execute(
        update(WriteCommand)
        .where(WriteCommand.id == cmd.id, WriteCommand.status == "confirmed")
        .values(status=exec_status, result_json=json.dumps(receipt, ensure_ascii=False),
                executed_at=finished, updated_at=finished)
    )
    write_audit(db, action="command.execute", user_id=int(user_id),
                target=cmd.command_id,
                detail={"scene_code": cmd.scene_code, "status": exec_status},
                ip=ip)
    # 批准固化（C-3）：执行收尾后、最终 commit 前落行——若在执行前落行，
    # D10-34 异常 rollback 会连带撤销固化。仅人工路径（auto 不重复固化）。
    remembered = False
    if remember_session and not auto and cmd.session_id is not None:
        remembered = command_policy.remember_approval(
            db, scene_code=cmd.scene_code, preview=draft_data.get("preview"),
            session_id=int(cmd.session_id), created_by=int(user_id), ip=ip)
    db.commit()
    return {"status": exec_status, "result": receipt, "remembered": remembered}


def cancel_command(
    db: Session,
    pk: int,
    *,
    token: Optional[str],
    user_id: int,
    ip: Optional[str] = None,
) -> Dict[str, Any]:
    """取消：token 40001 → 非发起人 40301 → 已取消幂等直返 → 终态 40901 → CAS cancelled。

    已超时未扫到的 draft 同路径取消（语义等价）。审计 command.cancel。
    """
    cmd = _get_or_404(db, pk)
    _check_token(cmd, token)
    if int(cmd.created_by) != int(user_id):
        raise BizError(BizCode.PERMISSION_DENIED, "仅命令发起人可取消", 403)
    if cmd.status == "cancelled":
        return {"status": "cancelled"}  # 幂等
    if cmd.status in _TERMINAL_SUCCESS:
        raise BizError(BizCode.UNIQUE_CONFLICT, "命令已执行，不可取消", 409)
    now = utcnow()
    result = db.execute(
        update(WriteCommand)
        .where(WriteCommand.id == cmd.id, WriteCommand.status.in_(_OPEN_STATUSES))
        .values(status="cancelled", updated_at=now)
    )
    if int(result.rowcount or 0) == 0:
        db.rollback()
        current = _get_or_404(db, pk)
        if current.status == "cancelled":
            return {"status": "cancelled"}
        raise BizError(BizCode.UNIQUE_CONFLICT, "命令已执行，不可取消", 409)
    write_audit(db, action="command.cancel", user_id=int(user_id),
                target=cmd.command_id, detail={"scene_code": cmd.scene_code}, ip=ip)
    db.commit()
    return {"status": "cancelled"}


# ---------------------------------------------------------------------------
# 超时扫描（D10-24：scheduler_service 每 60s 挂载触发）
# ---------------------------------------------------------------------------


def _mark_cancelled_cas(db: Session, cmd: WriteCommand, now: datetime) -> int:
    """CAS 置 cancelled（仅 draft/confirmed 前置态），返回影响行数。"""
    result = db.execute(
        update(WriteCommand)
        .where(WriteCommand.id == cmd.id, WriteCommand.status.in_(_OPEN_STATUSES))
        .values(status="cancelled", updated_at=now)
    )
    return int(result.rowcount or 0)


def expire_stale_drafts(db: Session, *, now: Optional[datetime] = None) -> int:
    """超时扫描：draft/confirmed 且超期 → cancelled + 审计 command.expire。

    超期判定=_is_stale（存储 expire_at<now 或 created_at+热读 hours<now）；
    超时小时数每次调用经 get_config 现取（D10-18 热读，缓存随写即清——
    改 sys_config 超时值后下一轮扫描行为即变，两模块联动实证入 A1①）。
    返回本轮取消行数。逐行 CAS（并发 confirm 在飞时不误伤）；扫描本身幂等，
    双实例/重复触发零副作用（已 cancelled 不再命中）。
    """
    now = now or utcnow()
    hours = _get_expire_hours()  # D10-18：每次调用现取，禁固化
    rows = db.scalars(
        select(WriteCommand).where(
            WriteCommand.tenant_id == 1,
            WriteCommand.status.in_(_OPEN_STATUSES),
            WriteCommand.expire_at.isnot(None),
        )
    ).all()
    rows = [cmd for cmd in rows if _is_stale(cmd, now, hours)]
    cancelled = 0
    for cmd in rows:
        if _mark_cancelled_cas(db, cmd, now) == 0:
            continue  # 并发已被处理（confirm/取消在飞），跳过
        write_audit(db, action="command.expire", user_id=None,
                    target=cmd.command_id,
                    detail={"scene_code": cmd.scene_code,
                            "expire_at": iso_z(cmd.expire_at), "detected": "scan"})
        cancelled += 1
    if cancelled:
        db.commit()
        logger.info("命令超时扫描：%d 条 draft/confirmed 已置 cancelled", cancelled)
    return cancelled


def run_expire_scan() -> None:
    """APScheduler job 入口（模块级可导入，JobStore pickle 前提，D6-2 同口径）。

    独立会话；任何异常仅落日志（共享约定 39：调度异常永不阻断应用）。
    """
    db = SessionLocal()
    try:
        expire_stale_drafts(db)
    except Exception:  # noqa: BLE001
        logger.exception("命令超时扫描异常（下轮再试）")
        db.rollback()
    finally:
        db.close()
