# -*- coding: utf-8 -*-
"""把并发记录写成统一格式，追加到 00-run.log。

用法：
  python skill/scripts/log_parallel.py --batch 工作区/批次/<卷面标识> --stage 02 --units 4 --agents 8 \
      --note "每生每页 pass1/pass2 各一个空上下文"
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import find_batch_dir, now_iso  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch", default="", help="批次目录或批次名；不给就用工作区里唯一的批次")
    ap.add_argument("--stage", required=True, help="阶段号：01b / 02 / 04 / 05")
    ap.add_argument("--units", type=int, required=True, help="可并行的独立单元数")
    ap.add_argument("--agents", type=int, required=True, help="实际发出的 subagent 数")
    ap.add_argument("--note", default="", help="怎么切的单元，例如「每生每页 pass1/pass2」")
    ap.add_argument("--log", default="00-run.log")
    args = ap.parse_args()

    run_dir = find_batch_dir(args.batch)
    log_path = run_dir / args.log
    log_path.parent.mkdir(parents=True, exist_ok=True)
    line = (f"{now_iso()} [并发] stage={args.stage} units={args.units} "
            f"agents={args.agents} {args.note}".rstrip())
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    print(line)
    if args.agents < args.units:
        print(f"  [提示] 只发出 {args.agents} 个，独立单元有 {args.units} 个——没发满会让这段串行等待",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
