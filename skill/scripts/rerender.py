"""重渲染：从 03-score 与 04-analysis 重建 report.xml，再出每生一份 HTML。

改了判分（score.xml）、错因（analysis.xml）或变式（practice.json）之后跑它，
不重跑识别与判分，分数与叙述都从现有产物现算。

用法：
  python rerender.py --batch 工作区/批次/<卷面标识>
  python rerender.py --batch 工作区/批次/<卷面标识> --student 学生甲,学生乙
  python rerender.py --batch 工作区/批次/<卷面标识> --lint

退出码：0 通过；2 任一步失败或一致性检查不过。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from common import find_batch_dir  # noqa: E402

SCRIPTS = Path(__file__).resolve().parent


def run_step(args: list[str]) -> tuple[int, str]:
    proc = subprocess.run([sys.executable, "-X", "utf8", *args],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = ((proc.stdout or "") + (proc.stderr or "")).strip()
    return proc.returncode, out


def students_of(run_dir: Path) -> list[str]:
    base = run_dir / "04-analysis"
    if not base.is_dir():
        return []
    return sorted(p.name for p in base.iterdir() if p.is_dir() and (p / "analysis.xml").is_file())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch")
    ap.add_argument("--student", default="", help="只重出这些学生，逗号分隔")
    ap.add_argument("--lint", action="store_true", help="之后跑一次 report_lint.py")
    ap.add_argument("--skip-build", action="store_true", help="只重出 HTML，不重建 report.xml")
    args = ap.parse_args()

    run_dir = find_batch_dir(args.batch)
    all_students = students_of(run_dir)
    if not all_students:
        print(f"[失败] 04-analysis 下没有学生：{run_dir}", file=sys.stderr)
        return 2
    wanted = [s.strip() for s in args.student.split(",") if s.strip()] or all_students
    unknown = [s for s in wanted if s not in all_students]
    if unknown:
        print(f"[失败] 不认识的学生：{', '.join(unknown)}；可选：{', '.join(all_students)}",
              file=sys.stderr)
        return 2

    if not args.skip_build:
        code, out = run_step([str(SCRIPTS / "build_report.py"), "--batch", str(run_dir)])
        print(f"[1/2] build_report 退出 {code}")
        if code != 0:
            print(out, file=sys.stderr)
            return 2
        if out:
            print("      " + out.splitlines()[-1])

    fails = 0
    for i, name in enumerate(wanted, 1):
        out_path = run_dir / "05-report" / name / "report.html"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        code, out = run_step([str(SCRIPTS / "render_report.py"), "--batch", str(run_dir),
                              "--student", name, "--out", str(out_path)])
        size = out_path.stat().st_size / 1024 if out_path.exists() else 0
        print(f"[2/2] {name} 退出 {code}，{size:.0f} KB")
        if code != 0:
            fails += 1
            print(out[-800:], file=sys.stderr)

    if fails:
        print(f"[失败] {fails} 个学生渲染失败", file=sys.stderr)
        return 2

    if args.lint:
        code, out = run_step([str(SCRIPTS / "report_lint.py"), "--batch", str(run_dir)])
        print(f"[lint] 退出 {code}")
        if code != 0:
            print(out[-1500:], file=sys.stderr)
            return 2

    print(f"[完成] {len(wanted)} 个学生的报告已重出")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
