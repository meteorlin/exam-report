"""watchdog：常驻监控产物缺失与定稿后改动，保证任务不会在未交付时结束。

用法（后台常驻）：
  python watchdog.py --run runs/<ts> [--interval 5] [--freeze 06-review/freeze.json]

行为：
- 每 interval 秒检查必需产物是否存在；冻结文件存在时，复核冻结清单里的哈希。
- 缺失或改动写 ALERT 并继续报警；进程保持运行，不自行退出。
- 收到 Ctrl+C / 被 kill 时写 STOP。
"""
from __future__ import annotations

import argparse
import hashlib
import sys
import time
from pathlib import Path

from common import find_run_dir, now_iso, read_json  # noqa: E402

REQUIRED = [
    "00-run.log",
    "01-paper/paper.xml",
    "03-score/scores.json",
    "05-report/report.xml",
    "05-report/report.html",
]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run")
    ap.add_argument("--interval", type=float, default=5)
    ap.add_argument("--freeze", default="06-review/freeze.json")
    ap.add_argument("--log", default="06-review/watchdog.log")
    args = ap.parse_args()

    run_dir = find_run_dir(args.run)
    log_path = run_dir / args.log
    log_path.parent.mkdir(parents=True, exist_ok=True)
    aliases = []

    def say(msg: str, alert: bool = False):
        line = f"{now_iso()} {'ALERT ' if alert else ''}{msg}"
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
        print(line, flush=True)
        aliases.append(line)

    say(f"WATCHDOG START run={run_dir} pid={__import__('os').getpid()}")
    frozen = None
    while True:
        problems = []
        for rel in REQUIRED:
            p = run_dir / rel
            if not p.exists():
                problems.append(f"缺失 {rel}")
        if frozen is None:
            fp = run_dir / args.freeze
            if fp.exists():
                frozen = read_json(fp)
                if frozen.get("verdict") != "frozen":
                    problems.append("冻结未通过")
                    frozen = {}
                else:
                    say(f"FROZEN {len(frozen.get('manifest', {}))} files")
        if frozen:
            for rel, h in frozen.get("manifest", {}).items():
                p = run_dir / rel
                if not p.exists():
                    problems.append(f"定稿后被删除 {rel}")
                elif sha(p) != h:
                    problems.append(f"定稿后被改动 {rel}")
        if problems:
            for pr in problems:
                say(pr, alert=True)
        else:
            say("OK 产物齐全" + ("，冻结未变" if frozen else "（未冻结）"))
        try:
            time.sleep(args.interval)
        except KeyboardInterrupt:
            say("WATCHDOG STOP (interrupt)")
            return 0


if __name__ == "__main__":
    raise SystemExit(main())
