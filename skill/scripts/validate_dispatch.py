"""检查并行调度记录：每个区段 task 必须有独立 subagent，不能一个 agent 串行跑多个区段。

用法：
  python validate_dispatch.py --batch 工作区/批次/<卷面标识> --student <姓名> --page 1
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import find_batch_dir  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch")
    ap.add_argument("--student", required=True)
    ap.add_argument("--page", type=int, required=True)
    args = ap.parse_args()
    run = find_batch_dir(args.batch)
    plan = json.loads((run / "02-scan" / "crop-plan.json").read_text(encoding="utf-8"))
    tasks = [t for t in plan["tasks"] if t["student"] == args.student and int(t["page"]) == args.page]
    dp = run / "02-scan" / "dispatch.json"
    if not dp.exists():
        print("[FAIL] 缺 02-scan/dispatch.json")
        return 2
    records = json.loads(dp.read_text(encoding="utf-8"))
    records = records if isinstance(records, list) else records.get("tasks", [])
    by_id = {r.get("task"): r for r in records}
    missing = [t["id"] for t in tasks if t["id"] not in by_id or not by_id[t["id"]].get("subagent")]
    subs = [by_id[t["id"]]["subagent"] for t in tasks if t["id"] in by_id and by_id[t["id"]].get("subagent")]
    print(f"{args.student} p{args.page}: task {len(tasks)}，dispatch {len(subs)}，subagent 去重 {len(set(subs))}")
    if missing:
        print(f"[FAIL] 未派发: {missing}")
    if len(tasks) > 1 and len(set(subs)) == 1:
        print("[FAIL] 多个区段共用同一个 subagent，属于串行回退")
        return 2
    return 2 if missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
