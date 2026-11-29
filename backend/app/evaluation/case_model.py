"""eval_case 结构与读写（#126 ADK 对照 evaluation/ EvalCase 设计移植）。

conversation XOR scenario 互斥：
- conversation：回放形态——逐轮 user 输入（assistant 回复不回放，由被测系统生成）
- scenario：任务描述形态——供用户模拟器按场景自动扮演（后续迭代接入）
expected_trajectory：工具轨迹期望（tools + order + ignore_args），由
trajectory.match_trajectory 消费；tools 为空 = 纯对话用例（只比回复非空）。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from app.evaluation.trajectory import ORDERS


class ConversationTurn(BaseModel):
    role: str
    content: str

    @field_validator("role")
    @classmethod
    def _role_domain(cls, v: str) -> str:
        if v != "user":
            raise ValueError("conversation 仅承载 user 轮（assistant 回复由被测系统生成）")
        return v


class ExpectedTrajectory(BaseModel):
    tools: List[str] = Field(default_factory=list)
    order: str = "any_order"
    ignore_args: bool = True

    @field_validator("order")
    @classmethod
    def _order_domain(cls, v: str) -> str:
        if v not in ORDERS:
            raise ValueError(f"order 须为 {'/'.join(ORDERS)}，得到 {v!r}")
        return v


class EvalCase(BaseModel):
    """单条回归用例。case_id 建议携带来源会话与回合（session{id}-r{seq}）保证幂等。"""

    case_id: str
    name: str
    conversation: Optional[List[ConversationTurn]] = None
    scenario: Optional[str] = None
    expected_trajectory: ExpectedTrajectory = Field(default_factory=ExpectedTrajectory)
    source: Optional[dict] = None

    @model_validator(mode="after")
    def _conversation_xor_scenario(self) -> "EvalCase":
        if bool(self.conversation) == bool(self.scenario):
            raise ValueError("conversation 与 scenario 互斥且必居其一（XOR）")
        if self.conversation is not None and not self.conversation:
            raise ValueError("conversation 非空列表（至少 1 条 user 轮）")
        return self


def load_cases(case_dir: Path) -> List[EvalCase]:
    """加载目录下全部 *.json 用例；任一文件解析/校验失败即抛错（带文件名定位）。"""
    cases: List[EvalCase] = []
    for path in sorted(case_dir.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            cases.append(EvalCase.model_validate(payload))
        except Exception as exc:  # noqa: BLE001 —— 统一转为带文件名的校验错误
            raise ValueError(f"eval_case 文件无效：{path.name} → {exc}") from exc
    return cases


def dump_case(case: EvalCase, case_dir: Path) -> Path:
    """落盘单条用例（生成脚本输出；文件名=case_id 保证幂等覆盖）。"""
    case_dir.mkdir(parents=True, exist_ok=True)
    path = case_dir / f"{case.case_id}.json"
    path.write_text(
        json.dumps(case.model_dump(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path
