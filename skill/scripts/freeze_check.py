"""定稿冻结：窗口内每 5 秒采样文件修改时间与 SHA256，全部不变才算冻结。

用法：
  python freeze_check.py --batch 工作区/批次/<卷面标识> [--window 60] [--interval 5] [--out 06-review/freeze.json]

规则：
- 窗口覆盖产物文件（01-06 目录）；只排除评审记录 `06-review/`、运行日志 `00-run.log`
  与审计报告 `00-watchdog.md`，其余文件都在清单里。
- `00-run.log` 在调用前必须停写；`00-watchdog.md` 允许审计在冻结后重写，不影响定稿。
- 任何一次变化重新计时；超时未稳定即失败。
"""
from __future__ import annotations

import argparse
import hashlib
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import find_batch_dir, now_iso, write_json  # noqa: E402


def snapshot(root: Path, exclude: set[str]) -> dict[str, tuple[float, str]]:
    out = {}
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        if rel in exclude or any(rel.startswith(e) for e in exclude):
            continue
        h = hashlib.sha256(p.read_bytes()).hexdigest()
        out[rel] = (p.stat().st_mtime, h)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch")
    ap.add_argument("--window", type=float, default=60)
    ap.add_argument("--interval", type=float, default=5)
    ap.add_argument("--out", default="06-review/freeze.json")
    ap.add_argument("--exclude", action="append", default=[])
    args = ap.parse_args()

    run_dir = find_batch_dir(args.batch)
    excludes = {"06-review", "00-run.log", "00-watchdog.md"} | set(args.exclude)

    started = now_iso()
    attempts = 0
    result = {"verdict": "fail", "window_s": args.window, "interval_s": args.interval,
              "started": started, "samples": []}
    while attempts < 3:
        attempts += 1
        base = snapshot(run_dir, excludes)
        stable_since = time.monotonic()
        restarts = 0
        sample_count = 0
        while True:
            time.sleep(args.interval)
            sample_count += 1
            cur = snapshot(run_dir, excludes)
            changed = sorted(k for k in set(base) | set(cur) if base.get(k) != cur.get(k))
            if changed:
                result["samples"].append({"at": now_iso(), "changed": changed[:20]})
                base = cur
                stable_since = time.monotonic()
                restarts += 1
                if restarts > 5:
                    break
                continue
            elapsed = time.monotonic() - stable_since
            if elapsed >= args.window:
                result.update({
                    "verdict": "frozen",
                    "files": len(base),
                    "bytes": sum((run_dir / k).stat().st_size for k in base),
                    "stable_s": round(elapsed, 1),
                    "samples_taken": sample_count,
                    "restarts": restarts,
                    "finished": now_iso(),
                    "manifest": {k: v[1] for k, v in base.items()},
                })
                out = run_dir / args.out
                out.parent.mkdir(parents=True, exist_ok=True)
                write_json(out, result)
                print(f"[冻结通过] {len(base)} 个文件，{elapsed:.0f}s 内修改时间与 SHA256 未变")
                return 0
        if restarts > 5:
            print("[冻结失败] 窗口内改动超过 5 次，重新开始", file=sys.stderr)
        if attempts >= 3:
            break
    out = run_dir / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    write_json(out, result)
    print("[冻结失败] 3 次尝试内未稳定", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
