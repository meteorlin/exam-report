"""从整页 coarse 生成区段派发清单，供主链路按清单起 subagent。

定位：`02-recognition.md` 第二步。任务单位是「学生 × 页 × 区段」，subagent 拿到的是
主链路已经裁好的逐空小图，只转录与判块，不自己裁图。

用法：
  python plan_crops.py --batch 工作区/批次/<卷面标识>

输出：02-scan/crop-plan.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import find_batch_dir, write_json  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch")
    args = ap.parse_args()
    run_dir = find_batch_dir(args.batch)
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
                topic = (it.get("topic") or "").strip()
                if not topic:
                    continue
                if topic == "choice" or (topic.isdigit() and 1 <= int(topic) <= 16):
                    section = "choice"
                else:
                    section = topic
                groups.setdefault(section, []).append(it.get("id"))
            for section, ids in groups.items():
                blanks = []
                for q in q_blanks:
                    if section == "choice" and q.isdigit() and 1 <= int(q) <= 16:
                        blanks += q_blanks[q]
                    elif section != "choice" and q == section:
                        blanks += q_blanks[q]
                tasks.append({
                    "id": f"{student_dir.name}-p{page}-{section}",
                    "student": student_dir.name,
                    "page": int(page),
                    "section": section,
                    "source": source,
                    "coarse_ids": ids,
                    "blanks": blanks,
                    "points": "44" if section == "choice" else q_points.get(section, ""),
                })
    out = run_dir / "02-scan" / "crop-plan.json"
    write_json(out, {"version": 1, "tasks": tasks})
    print(f"{out}  {len(tasks)} 个任务")
    for t in tasks:
        print(f"  {t['student']} p{t['page']} {t['section']} blanks={len(t['blanks'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
