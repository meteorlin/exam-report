"""运行环境快照：schema 版本、原始像素、每阶段耗时、subagent 编号与并发数、峰值内存。

用法：python snapshot.py --batch 工作区/批次/<卷面标识> [--subagents "id1,id2"] [--concurrency 2]
输出：00-run-summary.json，并把摘要追加到 00-run.log（冻结前最后一条）。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import find_batch_dir, log, now_iso, read_json, write_json  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch")
    ap.add_argument("--subagents", default="")
    ap.add_argument("--concurrency", type=int, default=0)
    args = ap.parse_args()
    run_dir = find_batch_dir(args.batch)

    env = read_json(run_dir / "00-env.json")
    inputs = read_json(run_dir / "01-paper" / "inputs.json")
    metrics = read_json(run_dir / "00-metrics.json") if (run_dir / "00-metrics.json").exists() else {"stages": []}
    scores = read_json(run_dir / "03-score" / "scores.json")

    versions = {}
    for p in run_dir.rglob("*.xml"):
        root = etree.parse(str(p)).getroot()
        versions.setdefault(f"{root.get('schema')}.v{root.get('version')}", 0)
        versions[f"{root.get('schema')}.v{root.get('version')}"] += 1

    page_sizes = [{"page": i["path"], "w": i["width"], "h": i["height"]}
                  for i in inputs["paper"]["pages"]]
    scan_sizes = {name: [{"path": i["path"], "w": i["width"], "h": i["height"]}
                         for i in v["images"]] for name, v in inputs["students"].items()}

    lines = [ln for ln in (run_dir / "00-run.log").read_text(encoding="utf-8").splitlines() if ln.strip()]
    first = lines[0][:19] if lines else ""
    last = lines[-1][:19] if lines else ""

    summary = {
        "generated": now_iso(),
        "run": run_dir.name,
        "schema_versions": versions,
        "input_pixels": {"paper": page_sizes, "students": scan_sizes},
        "stages": metrics.get("stages", []),
        "totals": {k: v["total"] for k, v in scores["students"].items()},
        "full": scores["paper"]["full"],
        "subagents": [s.strip() for s in args.subagents.split(",") if s.strip()],
        "concurrency": args.concurrency,
        "parallel_rule": "同页块顺序处理，页与页最多 4 路并行",
        "log_span": {"first": first, "last": last},
    }
    write_json(run_dir / "00-run-summary.json", summary)
    log(run_dir, f"[summary] 学生 {len(scores['students'])} 人，总分 {summary['totals']}，"
                 f"schema {sorted(versions)}，阶段 {len(summary['stages'])}，subagents {summary['subagents']}")
    print(f"快照: {run_dir / '00-run-summary.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
