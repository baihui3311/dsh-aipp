"""从历史会话批量生成轨迹回归用例（ADK 对照收口 #126 CLI 壳）。

用法（backend venv）：
  python scripts/generate_eval_cases.py --min-tools 1 --limit 50 \
      [--session-id 123] [--out ../backend/eval_cases] [--dry-run]

数据源为 chat_message 工具行留痕（零 LLM 成本）；产出
backend/eval_cases/session{sid}-r{seq}.json（case_id 幂等，重复执行覆盖）。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
BACKEND_DIR = SCRIPT_DIR.parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))

from app.core.database import SessionLocal  # noqa: E402
from app.evaluation.case_model import dump_case  # noqa: E402
from app.evaluation.generator import collect_cases  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="从历史会话生成轨迹回归用例")
    parser.add_argument("--session-id", type=int, default=None, help="仅生成指定会话")
    parser.add_argument("--min-tools", type=int, default=1, help="回合工具调用数下限（默认 1）")
    parser.add_argument("--limit", type=int, default=None, help="最多产出用例数")
    parser.add_argument("--out", default=str(BACKEND_DIR / "eval_cases"), help="输出目录")
    parser.add_argument("--dry-run", action="store_true", help="只统计不落盘")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        cases = collect_cases(
            db, session_id=args.session_id, min_tools=args.min_tools, limit=args.limit
        )
    finally:
        db.close()

    if args.dry_run:
        for case in cases:
            print(f"[dry-run] {case.case_id}: tools={case.expected_trajectory.tools}")
        print(f"共 {len(cases)} 条用例（未落盘）")
        return 0

    out_dir = Path(args.out)
    for case in cases:
        path = dump_case(case, out_dir)
        print(f"写入 {path}")
    print(f"共 {len(cases)} 条用例 → {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
