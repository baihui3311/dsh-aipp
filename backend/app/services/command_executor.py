"""命令执行器（迭代 10 / T07，D10-24 白名单注册制）。

SCENE_HANDLERS=代码内显式注册表，执行入口单点 `get_handler`：
scene_code ∉ 注册表 → 40001「场景未注册」拒执——ERP 写意图场景技术上不可注册
（readonly 铁律零突破，R10-d/N3）；场景 handler 的单测与审计为注册前置。

本期唯一注册场景 demo.report_write：INSERT demo_write_target 一行 + 回执
{id, work_order_no, qty, remark}。demo_write_target 为平台库内沙箱对象，无权限面。

注册新场景的前置（共享约定 64）：handler 三函数齐备（validate/preview/execute）
+ 对应单测 + 审计口径评审——缺一不得入表。
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Dict

from sqlalchemy.orm import Session

from app.core.errors import BizCode, BizError
from app.models.command import DemoWriteTarget, WriteCommand


@dataclass(frozen=True)
class SceneHandler:
    """场景 handler 三函数契约：

    - validate(params) → 清洗后 params（非法 → 40001 字段级原因；起草期调用）
    - preview(params)  → 影响预览（确认卡片素材，随 draft_json 落库）
    - execute(db, command, params) → 回执 dict（仅 add/flush，commit 由调用方
      随状态机同事务完成）；执行异常由 command_service 落 failed + result.error
    """

    validate: Callable[[Dict[str, Any]], Dict[str, Any]]
    preview: Callable[[Dict[str, Any]], Dict[str, Any]]
    execute: Callable[[Session, WriteCommand, Dict[str, Any]], Dict[str, Any]]


# ---------------------------------------------------------------------------
# demo.report_write：沙箱演示写（R10-08）
# ---------------------------------------------------------------------------


def _demo_validate(params: Dict[str, Any]) -> Dict[str, Any]:
    """demo.report_write 参数清洗：work_order_no 1~50 / qty >0 / remark ≤200。"""
    if not isinstance(params, dict):
        raise BizError(BizCode.PARAM_INVALID, "参数校验失败：params 必须为对象", 400)
    work_order_no = str(params.get("work_order_no") or "").strip()
    if not (1 <= len(work_order_no) <= 50):
        raise BizError(BizCode.PARAM_INVALID, "参数校验失败：work_order_no 须为 1~50 字符", 400)
    try:
        qty = Decimal(str(params.get("qty")))
    except (InvalidOperation, TypeError, ValueError):
        raise BizError(BizCode.PARAM_INVALID, "参数校验失败：qty 须为数字", 400) from None
    if qty <= 0:
        raise BizError(BizCode.PARAM_INVALID, "参数校验失败：qty 须大于 0", 400)
    remark = params.get("remark")
    if remark is not None:
        remark = str(remark).strip()
        if len(remark) > 200:
            raise BizError(BizCode.PARAM_INVALID, "参数校验失败：remark 须不超过 200 字符", 400)
        if not remark:
            remark = None
    return {"work_order_no": work_order_no, "qty": str(qty), "remark": remark}


def _demo_preview(params: Dict[str, Any]) -> Dict[str, Any]:
    """影响预览（确认卡片素材）：目标表 + 拟写入行。"""
    return {
        "action": "INSERT",
        "table": "demo_write_target",
        "rows": [
            {
                "work_order_no": params["work_order_no"],
                "qty": params["qty"],
                "remark": params.get("remark"),
            }
        ],
    }


def _demo_execute(db: Session, command: WriteCommand, params: Dict[str, Any]) -> Dict[str, Any]:
    """执行：INSERT demo_write_target 一行（沙箱表无权限面），返回回执。"""
    row = DemoWriteTarget(
        tenant_id=command.tenant_id,
        work_order_no=params["work_order_no"],
        qty=Decimal(params["qty"]),
        remark=params.get("remark"),
        created_by=command.created_by,
    )
    db.add(row)
    db.flush()  # 取自增 id；commit 由 command_service 随状态机同事务完成
    return {
        "id": int(row.id),
        "work_order_no": row.work_order_no,
        "qty": params["qty"],
        "remark": row.remark,
    }


# 白名单注册表（D10-24）：本期唯一 demo.report_write；ERP 写意图场景不可注册
SCENE_HANDLERS: Dict[str, SceneHandler] = {
    "demo.report_write": SceneHandler(
        validate=_demo_validate,
        preview=_demo_preview,
        execute=_demo_execute,
    ),
}


def get_handler(scene_code: str) -> SceneHandler:
    """执行入口单点（D10-24）：白名单外 scene_code 一律 40001 拒执。"""
    handler = SCENE_HANDLERS.get(scene_code)
    if handler is None:
        raise BizError(BizCode.PARAM_INVALID, f"场景未注册：{scene_code}", 400)
    return handler
