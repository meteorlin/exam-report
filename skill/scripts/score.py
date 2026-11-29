"""判分汇总：从逐空 score XML 现算总分、热力图、考点聚合，并检查分数同源与合计。

用法：
  python score.py --batch 工作区/批次/<卷面标识> [--report]
  python score.py --template --batch 工作区/批次/<卷面标识> --student <姓名>   # 生成待填骨架
检查（任一失败退出码 2）：
  1. 每题分值合计 = 卷面满分；每空采分点 max 合计 = 该空分值。
  2. 每个空的 got 之和 = 该空得分；got <= max；空答 got=0。
  3. score XML 覆盖 paper 中全部空，不出现未知空。
输出：03-score/scores.json、03-score/heatmap.csv、03-score/topics.csv
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (find_batch_dir, load_topic_table, log,  # noqa: E402
                    resolve_topics, write_json)

TOPIC_NAMES: dict[str, str] = {}


def load_topics(run_dir=None, explicit: str | None = None) -> dict[str, str]:
    """考点名：显式参数 > EXAM_TOPICS > 学科目录 > run 内 00-topics.json > 旧版目录/项目根唯一 CSV。

    用户给的考点枚举表放哪都行，默认在 工作区/学科/<学科>/；找不到时只显示编号，不报错。
    """
    if TOPIC_NAMES:
        return TOPIC_NAMES
    path = resolve_topics(explicit, run_dir)
    if path is None:
        print("[提示] 未提供考点枚举表：只显示考点编号（T01…），名称留空。"
              "用 --topics <csv> 或环境变量 EXAM_TOPICS 指定。", file=sys.stderr)
        return TOPIC_NAMES
    if run_dir is not None:
        log(run_dir, f"[score] 考点表：{path}")
    for key, row in load_topic_table(path).items():
        TOPIC_NAMES[key] = row.get("name") or ""
    return TOPIC_NAMES


def read_paper(path: Path):
    root = etree.parse(str(path)).getroot()
    full = float(root.find("meta").get("full"))
    questions = {}
    blanks = {}
    for q in root.findall("items/question"):
        no = q.get("no")
        q_points = float(q.get("points"))
        q_blanks = {}
        for b in q.findall("blank"):
            bid = b.get("id")
            pts = float(b.get("points"))
            blanks[bid] = {
                "blank": bid, "question": no, "points": pts,
                "topic": b.get("topic"), "answer": b.findtext("answer") or "",
                "kind": b.get("kind") or ("choice" if q.get("type") == "choice" else "subjective"),
            }
            q_blanks[bid] = blanks[bid]
        questions[no] = {"no": no, "points": q_points, "blanks": list(q_blanks),
                         "type": q.get("type"), "page": int(q.get("page"))}
    return full, questions, blanks


def read_scores(path: Path):
    root = etree.parse(str(path)).getroot()
    student = root.find("meta").get("student")
    items = []
    for it in root.findall("items/item"):
        items.append({
            "blank": it.get("blank"), "topic": it.get("topic"),
            "rule": it.get("rule"), "max": float(it.get("max")),
            "got": float(it.get("got")), "basis": it.get("basis"),
            "empty": it.get("empty") == "true",
            "reason": it.findtext("reason") or "",
        })
    return student, items


def build_template(paper_path: Path, student: str, out: Path):
    full, questions, blanks = read_paper(paper_path)
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             f'<result schema="score" version="1">',
             f'  <meta student="{student}"/>',
             '  <items>']
    for bid, b in blanks.items():
        if b["kind"] == "choice":
            basis = "与参考答案比对"
        else:
            basis = "按采分点核对作答"
        lines.append(f'    <item topic="{b["topic"]}" blank="{bid}" rule="{b["question"]}题采分点" '
                     f'max="{b["points"]:g}" got="0" basis="{basis}"/>')
    lines += ['  </items>', '  <notes/>', '</result>']
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"骨架: {out}（{len(blanks)} 个空）")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch")
    ap.add_argument("--paper", default="01-paper/paper.xml")
    ap.add_argument("--student")
    ap.add_argument("--topics", default="", help="考点枚举表 CSV；不给则按 EXAM_TOPICS > run 内登记 > 项目根唯一 CSV 找")
    ap.add_argument("--template", action="store_true")
    ap.add_argument("--check-paper", action="store_true")
    ap.add_argument("--report", action="store_true")
    args = ap.parse_args()

    run_dir = find_batch_dir(args.batch)
    paper_path = run_dir / args.paper
    if args.template:
        if not args.student:
            raise SystemExit("--template 需要 --student")
        build_template(paper_path, args.student, run_dir / "03-score" / args.student / "score.xml")
        return 0

    topics = load_topics(run_dir, args.topics or None)
    full, questions, blanks = read_paper(paper_path)
    errors: list[str] = []

    q_sum = sum(q["points"] for q in questions.values())
    if abs(q_sum - full) > 1e-6:
        errors.append(f"题分合计 {q_sum} != 卷面满分 {full}")
    for no, q in questions.items():
        bsum = sum(blanks[b]["points"] for b in q["blanks"])
        if abs(bsum - q["points"]) > 1e-6:
            errors.append(f"第{no}题 空分合计 {bsum} != 题分 {q['points']}")

    if args.check_paper:
        log(run_dir, f"[score] 仅检查试卷结构：满分 {full}，题分合计 {q_sum}，空 {len(blanks)} 个，错误 {len(errors)} 条")
        print(f"满分 {full:g}，题分合计 {q_sum:g}，空 {len(blanks)} 个，错误 {len(errors)} 条")
        for e in errors:
            print("[检查失败]", e, file=sys.stderr)
        return 2 if errors else 0

    score_files = sorted((run_dir / "03-score").glob("*/score.xml"))
    if not score_files:
        raise SystemExit("03-score 下没有 score.xml")

    # 识别闸门：每一页都要有复核记录，且必须是两遍独立读数比出来的
    scan = run_dir / "02-scan"
    pages_of: dict[str, set[int]] = {}
    for rp in scan.glob("*/refine-p*.xml"):
        try:
            pages_of.setdefault(rp.parent.name, set()).add(int(rp.stem.replace("refine-p", "")))
        except ValueError:
            continue
    for rp in scan.glob("*/read-p*.json"):
        try:
            pages_of.setdefault(rp.parent.name, set()).add(int(rp.stem.replace("read-p", "")))
        except ValueError:
            continue
    for stu, pgs in sorted(pages_of.items()):
        for pg in sorted(pgs):
            vp = scan / stu / "verify" / f"page{pg}.xml"
            if not vp.is_file():
                errors.append(f"{stu} 第{pg}页缺复核记录，先跑 pack_verify.py")
                continue
            try:
                vroot = etree.parse(str(vp)).getroot()
                compared = vroot.find("meta").get("compared") or ""
            except Exception:  # noqa: BLE001
                errors.append(f"{stu} 第{pg}页复核记录无法解析")
                continue
            if compared != "pass1-vs-pass2":
                errors.append(
                    f"{stu} 第{pg}页只做了一遍读数（compared={compared}）；"
                    f"补第二遍独立读数并重跑 sheet_structure/pack_verify 后再判分")

    students = {}
    heat = []
    topic_rows = {}
    for sf in score_files:
        student, items = read_scores(sf)
        per_blank: dict[str, dict] = {}
        for it in items:
            if it["blank"] not in blanks:
                errors.append(f"{student}: 未知空 {it['blank']}")
                continue
            per_blank.setdefault(it["blank"], []).append(it)
        total = 0.0
        lost = 0.0
        q_scores = {}
        for bid, b in blanks.items():
            got_items = per_blank.get(bid, [])
            if not got_items:
                errors.append(f"{student}: 缺 {bid} 的判分")
                continue
            if sum(i["max"] for i in got_items) > b["points"] + 1e-6:
                errors.append(f"{student} {bid}: 采分点 max 合计 {sum(i['max'] for i in got_items)} > 空分 {b['points']}")
            got = sum(i["got"] for i in got_items)
            if got > b["points"] + 1e-6:
                errors.append(f"{student} {bid}: got {got} > 空分 {b['points']}")
            if any(i["empty"] for i in got_items) and got != 0:
                errors.append(f"{student} {bid}: 空答必须 0 分，实际 {got}")
            total += got
            lost += b["points"] - got
            q = b["question"]
            q_scores.setdefault(q, {"got": 0.0, "max": 0.0})
            q_scores[q]["got"] += got
            q_scores[q]["max"] += b["points"]
            t = b["topic"] or "T??"
            topic_rows.setdefault(t, {"max": 0.0, "got": 0.0, "lost": 0.0})
            topic_rows[t]["max"] += b["points"]
            topic_rows[t]["got"] += got
            topic_rows[t]["lost"] += b["points"] - got
        total = round(total, 2)
        lost = round(full - total, 2)
        students[student] = {
            "total": total, "lost": lost,
            "questions": {q: {"got": round(v["got"], 2), "max": v["max"],
                              "topic": next(blanks[b]["topic"] for b in questions[q]["blanks"])}
                          for q, v in q_scores.items()},
            "blanks": {bid: {"got": round(sum(i["got"] for i in per_blank.get(bid, [])), 2),
                             "max": b["points"], "topic": b["topic"],
                             "empty": any(i["empty"] for i in per_blank.get(bid, [])),
                             "kind": b["kind"], "question": b["question"]}
                       for bid, b in blanks.items()},
            "topics": {},
            "wrong": sorted([bid for bid, b in blanks.items()
                             if sum(i["got"] for i in per_blank.get(bid, [])) < b["points"] - 1e-6]),
        }
        # 每生按考点聚合
        tmap: dict[str, dict] = {}
        for bid, b in blanks.items():
            got = sum(i["got"] for i in per_blank.get(bid, []))
            t = b["topic"]
            tmap.setdefault(t, {"max": 0.0, "got": 0.0, "lost": 0.0})
            tmap[t]["max"] += b["points"]
            tmap[t]["got"] += got
            tmap[t]["lost"] += b["points"] - got
        students[student]["topics"] = {t: {k: round(v, 2) for k, v in d.items()} for t, d in tmap.items()}
        heat.append({"student": student, "total": total,
                     "cells": {q: {"got": round(v["got"], 2), "max": v["max"],
                                   "rate": round(v["got"] / v["max"], 3)}
                               for q, v in q_scores.items()}})

    data = {
        "paper": {"full": full, "questions": questions,
                  "topics": {t: topics.get(t, t) for t in {b["topic"] for b in blanks.values()}}},
        "students": students,
        "class": {"avg": round(sum(s["total"] for s in students.values()) / len(students), 2) if students else 0,
                  "max": max(s["total"] for s in students.values()) if students else 0,
                  "min": min(s["total"] for s in students.values()) if students else 0,
                  "n": len(students)},
        "checks": {"errors": errors, "ok": not errors},
    }
    write_json(run_dir / "03-score" / "scores.json", data)

    # heatmap.csv
    qs = sorted(questions, key=lambda s: int(s) if s.isdigit() else 99)
    with open(run_dir / "03-score" / "heatmap.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["学生", "总分"] + [f"Q{q}" for q in qs] + ["失分"])
        for h in heat:
            w.writerow([h["student"], h["total"]] + [h["cells"].get(q, {}).get("got", "") for q in qs] + [round(full - h["total"], 2)])

    with open(run_dir / "03-score" / "topics.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["考点", "名称", "满分", "得分", "失分", "得分率"])
        for t, d in sorted(topic_rows.items()):
            w.writerow([t, topics.get(t, ""), d["max"], round(d["got"], 2), round(d["lost"], 2),
                        f"{d['got'] / d['max']:.1%}" if d["max"] else ""])

    log(run_dir, f"[score] {len(students)} 名学生, 满分 {full}, 错误 {len(errors)} 条")
    if args.report or errors:
        for s, d in students.items():
            print(f"{s}: {d['total']}/{full} 失分 {d['lost']}")
        print("按题:", {q: (v["got"], v["max"]) for q, v in next(iter(students.values()))["questions"].items()})
    for e in errors:
        print("[检查失败]", e, file=sys.stderr)
    return 2 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
