"""轨迹三档比对指标（#126 ADK 对照 trajectory_evaluator.py 设计移植）。

只比对「模型调了哪些工具、什么顺序」——复用 chat_message tool 行留痕
（content_json.tool），零 LLM 成本，最适合回归（prompt 改动后工具轨迹漂移
即报警）。三档语义（对齐 ADK TrajectoryMatcher）：
- exact：实际序列与期望序列完全相等
- in_order：期望序列是实际序列的保序子序列（实际可含期望之外的额外调用）
- any_order：期望工具集合 ⊆ 实际工具集合（顺序不限）
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

ORDERS = ("exact", "in_order", "any_order")


@dataclass
class MatchResult:
    """单条轨迹比对结论（passed + 细节，供断言消息与报告输出）。"""

    passed: bool
    order: str
    actual: List[str]
    expected: List[str]
    detail: str


def extract_round_trajectory(tool_rows: List[dict]) -> List[str]:
    """从一回合的 tool 行（content_json dict，role='tool'/msg_type='tool_call'）
    按时间序提取工具名序列（status 不区分——失败的调用同样是模型轨迹的一部分）。"""
    tools: List[str] = []
    for row in tool_rows:
        tool = row.get("tool")
        if tool:
            tools.append(str(tool))
    return tools


def _is_subsequence(needle: List[str], haystack: List[str]) -> bool:
    it = iter(haystack)
    return all(item in it for item in needle)


def match_trajectory(
    actual: List[str],
    expected: List[str],
    *,
    order: str = "any_order",
    ignore_args: bool = True,
) -> MatchResult:
    """三档轨迹比对（纯函数便于单测）。

    ignore_args=True（本期唯一路径）：只比对工具名序列；False 预留参数级
    比对（ADK args diff），未实现前显式拒绝，避免"配了等于没配"。
    """
    if order not in ORDERS:
        raise ValueError(f"未知轨迹比对档位：{order}（可选 {'/'.join(ORDERS)}）")
    if not ignore_args:
        raise ValueError("args 级轨迹比对暂未实现（本期仅工具名序列，ignore_args=True）")

    if not expected:
        return MatchResult(not actual, order, list(actual), [], "期望轨迹为空：实际也无调用才通过")

    if order == "exact":
        passed = list(actual) == list(expected)
        detail = "序列完全一致" if passed else (
            f"序列不一致：actual={actual} expected={expected}"
        )
    elif order == "in_order":
        passed = _is_subsequence(expected, actual)
        detail = "期望序列为实际序列的保序子序列" if passed else (
            f"保序子序列不成立：actual={actual} expected={expected}"
        )
    else:  # any_order
        missing = sorted(set(expected) - set(actual))
        passed = not missing
        detail = "期望工具全部出现（顺序不限）" if passed else (
            f"缺少工具：{missing}（actual={actual}）"
        )
    return MatchResult(passed, order, list(actual), list(expected), detail)
