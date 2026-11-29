"""评估一期（ADK 对照收口 #126，evaluation/ 全套设计移植·不引依赖）。

当前落地：轨迹三档比对指标 + eval_case 结构（conversation XOR scenario）+
历史会话批量生成（generator.py，scripts/generate_eval_cases.py 为 CLI 壳）。
真模型回归通道（需 M10PytestWindow 同款 SYSTEM 窗口解 DPAPI）与 LLM-as-judge /
用户模拟器后续迭代接入。
"""
from app.evaluation.case_model import EvalCase, dump_case, load_cases
from app.evaluation.trajectory import MatchResult, extract_round_trajectory, match_trajectory

__all__ = [
    "EvalCase",
    "MatchResult",
    "dump_case",
    "extract_round_trajectory",
    "load_cases",
    "match_trajectory",
]
