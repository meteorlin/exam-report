"""把 analysis.xml 里的变式抽成同学目录下的 practice.json。

重配题与重渲染只改这一份文件：`build_report.py` 发现它就把同名空的变式覆盖过去，
analysis.xml 本身不动，cause 与判分不会被顺手改掉。

用法：
  python split_practice.py --batch 工作区/批次/<卷面标识> [--student 学生甲] [--force]

输出：04-analysis/<姓名>/practice.json
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree  # noqa: E402

from common import find_batch_dir, now_iso, write_json  # noqa: E402

FIELDS = ("variant", "gap", "stem", "answer", "solution", "figure")


def blanks(text: str) -> list[str]:
    raw = (text or "").replace("、", ";").replace(",", ";").replace("，", ";")
    return [x.strip() for x in raw.split(";") if x.strip()]


def extract(analysis: Path) -> list[dict]:
    root = etree.parse(str(analysis)).getroot()
    items = []
    for it in root.findall("items/item"):
        p = it.find("practice")
        row = {
            "variant": it.get("variant") or "",
            "gap": it.get("gap") or "",
            "stem": p.findtext("stem") if p is not None else "",
            "answer": p.findtext("answer") if p is not None else "",
            "solution": p.findtext("solution") if p is not None else "",
            "figure": p.findtext("figure") if p is not None else "",
        }
        for b in blanks(it.get("blank")):
            items.append({"blank": b, **row})
    return items


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch")
    ap.add_argument("--student", default="", help="只处理这个学生，逗号分隔")
    ap.add_argument("--force", action="store_true", help="覆盖已存在的 practice.json")
    args = ap.parse_args()

    run_dir = find_batch_dir(args.batch)
    base = run_dir / "04-analysis"
    if not base.is_dir():
        print(f"[失败] 没有 04-analysis：{base}", file=sys.stderr)
        return 2

    wanted = {s.strip() for s in args.student.split(",") if s.strip()}
    writes = 0
    for student_dir in sorted(p for p in base.iterdir() if p.is_dir()):
        name = student_dir.name
        if wanted and name not in wanted:
            continue
        analysis = student_dir / "analysis.xml"
        if not analysis.is_file():
            continue
        out = student_dir / "practice.json"
        if out.exists() and not args.force:
            print(f"  跳过 {name}：practice.json 已存在（--force 覆盖）")
            continue
        items = extract(analysis)
        write_json(out, {
            "kind": "practice", "version": 1, "student": name,
            "source": "analysis.xml", "generated": now_iso(), "items": items,
        })
        writes += 1
        print(f"  {name}: {len(items)} 条变式 → {out.relative_to(run_dir).as_posix()}")

    if not writes:
        print("[完成] 没有写入（可能都已存在）")
        return 0
    print(f"[完成] {writes} 个学生，变式已抽成 practice.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
