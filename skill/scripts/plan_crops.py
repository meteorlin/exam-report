"""从 coarse 产物自动生成答题卡裁图任务清单。

用法：
  python plan_crops.py --run runs/<ts>

输出：02-scan/crop-plan.json
每个任务是一页上的一个区段，主链路按清单直接派 subagent，不需要人工指定题目。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import find_run_dir, write_json  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run")
    args = ap.parse_args()
    run_dir = find_run_dir(args.run)
    paper_path = run_dir / "01-paper" / "paper.xml"
    if not paper_path.exists():
        raise SystemExit("缺 01-paper/paper.xml，无法建任务清单")
    paper = etree.parse(str(paper_path)).getroot()
    q_blanks: dict[str, list[str]] = {}
    q_points: dict[str, str] = {}
    for q in paper.findall("items/question"):
        no = q.get("no") or ""
        q_blanks[no] = [b.get("id") for b in q.findall("blank")]
        q_points[no] = q.get("points") or ""

    tasks = []
    for student_dir in sorted((run_dir / "02-scan").glob("*")):
        if not student_dir.is_dir():
            continue
        for coarse in sorted(student_dir.glob("coarse-p*.xml")):
            root = etree.parse(str(coarse)).getroot()
            meta = root.find("meta")
            page = meta.get("page") or coarse.stem.split("-p")[-1]
            source = meta.get("source") or ""
            groups: dict[str, list[str]] = {}
            for it in root.findall("items/item"):
                topic = it.get("topic") or ""
                if not topic:
                    continue
                section = "choice" if topic.isdigit() and 1 <= int(topic) <= 16 else f"Q{topic}"
                groups.setdefault(section, []).append(it.get("id"))
            for section, ids in groups.items():
                qno = "1-16" if section == "choice" else section[1:]
                blanks = []
                for q in q_blanks:
                    if section == "choice" and q.isdigit() and 1 <= int(q) <= 16:
                        blanks += q_blanks[q]
                    elif section != "choice" and q == qno:
                        blanks += q_blanks[q]
                tasks.append({
                    "id": f"{student_dir.name}-p{page}-{section}",
                    "student": student_dir.name,
                    "page": int(page),
                    "section": section,
                    "source": source,
                    "coarse_ids": ids,
                    "blanks": blanks,
                    "points": q_points.get(qno, "") if section != "choice" else "44",
                })
    out = run_dir / "02-scan" / "crop-plan.json"
    write_json(out, {"version": 1, "tasks": tasks})
    print(f"{out}  {len(tasks)} 个任务")
    for t in tasks:
        print(f"  {t['student']} p{t['page']} {t['section']} blanks={len(t['blanks'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
