"""准出：按学生汇总审阅历史，写 recheck 清单，并归档上一版报告。

用法：
  python release.py --batch 工作区/批次/<卷面标识> --check
  python release.py --batch 工作区/批次/<卷面标识> --write [--students 学生甲,学生乙]

审阅页是逐字段编辑，落盘即生效，因此这里不再有“未解决评论”的阻断；
清单列出这一轮改过哪些空、改前改后是什么，作为准出与日后 recheck 的凭证。
退出码：0 通过；2 没有可准出的内容或写盘失败。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

import review_store as rs  # noqa: E402
from common import find_batch_dir, now_iso, sha256_file, stamp, write_json  # noqa: E402

FIELD_CN = {"text": "学生作答", "got": "得分", "cause": "错因"}


def collect(run_dir: Path, students: list[str]) -> list[dict]:
    hist = rs.load_history(run_dir)
    rows = []
    for s in hist.get("sessions") or []:
        for e in s.get("edits") or []:
            if students and e.get("student") not in students:
                continue
            rows.append({
                "session": s.get("session_id"), "applied": s.get("applied"),
                "student": e.get("student"), "blank": e.get("blank"),
                "field": e.get("field"), "field_cn": FIELD_CN.get(e.get("field"), e.get("field")),
                "old": e.get("old"), "new": e.get("new"),
            })
    return rows


def render_md(rows: list[dict], run_name: str, students: list[str]) -> str:
    lines = [f"# 准出 recheck · {run_name}", "", f"生成：{now_iso()}", ""]
    lines += ["## 范围", "", "学生：" + ("、".join(students) if students else "全部"), ""]
    lines += ["## 改动清单", "", "| 会话 | 学生 | 空 | 字段 | 改前 | 改后 |",
              "| --- | --- | --- | --- | --- | --- |"]
    for r in rows:
        lines.append(f"| {r['session']} | {r['student']} | {r['blank']} | {r['field_cn']} | "
                     f"{str(r['old'])[:40]} | {str(r['new'])[:40]} |")
    lines += ["", "## 说明", "", "这份清单来自 `_ui/review-history.json`，是留给后续 recheck 的凭证。",
              "准出后仍需跑 `freeze_check.py` 重新冻结，报告才算定稿。", ""]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch")
    ap.add_argument("--students", default="")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    if bool(args.check) == bool(args.write):
        print("必须且只能指定 --check 或 --write", file=sys.stderr)
        return 2

    run_dir = find_batch_dir(args.batch)
    hist = rs.load_history(run_dir)
    wanted = [s.strip() for s in args.students.split(",") if s.strip()]
    rows = collect(run_dir, wanted)
    rnd = max(1, len(hist.get("sessions") or []))

    if args.check:
        if not rows:
            print("[说明] 还没有任何审阅改动记录")
            return 0
        print(f"[通过] {len(rows)} 处改动，{rnd} 轮")
        return 0

    base = run_dir / "_ui" / "release"
    base.mkdir(parents=True, exist_ok=True)

    # 上一版报告归档：准出轮次变了就复制一份旧的
    archived = ""
    prev_path = base / "release.json"
    if prev_path.is_file() and (run_dir / "05-report").is_dir():
        try:
            prev = json.loads(prev_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            prev = {}
        prev_round = int(prev.get("round") or 0)
        if prev_round and prev_round != rnd:
            dst = run_dir / "_ui" / "archive" / f"report-r{prev_round}-{stamp()}"
            shutil.copytree(run_dir / "05-report", dst)
            archived = dst.relative_to(run_dir).as_posix()

    students = wanted or sorted({r["student"] for r in rows if r["student"]})
    json_path = base / f"recheck-r{rnd}.json"
    md_path = base / f"recheck-r{rnd}.md"
    write_json(json_path, {"run": run_dir.name, "round": rnd, "generated": now_iso(),
                           "students": students, "changes": rows,
                           "total": len(rows)})
    md_path.write_text(render_md(rows, run_dir.name, students), encoding="utf-8")

    reports = {}
    for s in students:
        p = run_dir / "05-report" / s / "report.html"
        if p.is_file():
            reports[s] = sha256_file(p)
    write_json(base / "release.json", {
        "run": run_dir.name, "round": rnd, "released": now_iso(),
        "students": students, "reports": reports,
        "recheck": json_path.name, "archived_previous": archived,
    })

    print(f"[完成] 准出清单 → {json_path.relative_to(run_dir).as_posix()}")
    print(f"       {len(rows)} 处改动，{len(students)} 名学生")
    if archived:
        print(f"       旧版报告已归档 → {archived}")
    print("       还需要跑 freeze_check.py 重新冻结，报告才算定稿")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
