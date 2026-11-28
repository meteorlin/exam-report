"""合并前校验：每页每个空只能一块，crop 必须存在且唯一，空号必须在 paper 里。

用法：
  python validate_parts.py --batch 工作区/批次/<卷面标识> --student <姓名> --page 1

退出码 0 通过；2 有阻断。
"""
from __future__ import annotations

import argparse
import hashlib
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree  # noqa: E402

from common import find_batch_dir  # noqa: E402


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch")
    ap.add_argument("--student", required=True)
    ap.add_argument("--page", type=int, required=True)
    args = ap.parse_args()
    run = find_batch_dir(args.batch)
    paper = etree.parse(str(run / "01-paper" / "paper.xml")).getroot()
    d = run / "02-scan" / args.student
    # 本页应有哪些题，以本页粗分的 topic 为准；paper 的 question@page 常是卷面页，不是答题卡页。
    qnos = set()
    for cp in d.glob("coarse-part-*.xml"):
        root = etree.parse(str(cp)).getroot()
        meta = root.find("meta")
        if int(meta.get("page") or 0) != args.page:
            continue
        for it in root.findall("items/item"):
            topic = (it.get("topic") or "").strip()
            if topic:
                qnos.add("1" if topic == "choice" else topic)
    expected = set()
    for q in paper.findall("items/question"):
        no = q.get("no") or ""
        if no in qnos:
            expected |= {b.get("id") for b in q.findall("blank")}
        elif "1" in qnos and no.isdigit() and 1 <= int(no) <= 16:
            expected |= {b.get("id") for b in q.findall("blank")}
    items = []
    for p in sorted(d.glob("refine-part-*.xml")):
        root = etree.parse(str(p)).getroot()
        meta = root.find("meta")
        if int(meta.get("page") or 0) != args.page:
            continue
        for it in root.findall("items/item"):
            items.append((p.name, it))
    blanks = [it.get("blank") for _, it in items]
    dup = {k: v for k, v in Counter(blanks).items() if v > 1}
    unknown = sorted({b for b in blanks if b not in expected})
    missing = sorted(expected - set(blanks))
    bad_crop, same_hash = [], []
    hashes = {}
    for name, it in items:
        crop = run / (it.get("crop") or "")
        if not crop.exists():
            bad_crop.append(f"{name}:{it.get('blank')}")
            continue
        h = sha(crop)
        if h in hashes and hashes[h] != it.get("blank"):
            same_hash.append(f"{hashes[h]}={it.get('blank')}")
        hashes[h] = it.get("blank")
    problems = []
    if dup:
        problems.append(f"重复空: {dup}")
    if unknown:
        problems.append(f"paper 外空号: {unknown}")
    if missing:
        problems.append(f"缺空: {missing}")
    if bad_crop:
        problems.append(f"缺图: {bad_crop}")
    if same_hash:
        problems.append(f"不同空共用同一图: {same_hash}")
    print(f"{args.student} p{args.page}: 期望 {len(expected)}，实得 {len(blanks)}，"
          f"去重 {len(set(blanks))}")
    for p in problems:
        print(f"[FAIL] {p}")
    if problems:
        print("结论：未通过")
        return 2
    print("结论：通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
