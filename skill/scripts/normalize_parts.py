"""把区段 part 的 blank 规范到 paper.xml 的空 id；重复 blank 只留第一块。

用法：
  python normalize_parts.py --batch 工作区/批次/<卷面标识> --student <姓名> --page 1
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import find_batch_dir  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch")
    ap.add_argument("--student", required=True)
    ap.add_argument("--page", type=int, required=True)
    args = ap.parse_args()
    run = find_batch_dir(args.batch)
    paper = etree.parse(str(run / "01-paper" / "paper.xml")).getroot()
    valid = {b.get("id") for q in paper.findall("items/question") for b in q.findall("blank")}
    d = run / "02-scan" / args.student
    changed = 0
    seen = set()
    for p in sorted(d.glob("refine-part-*.xml")):
        root = etree.parse(str(p)).getroot()
        meta = root.find("meta")
        if int(meta.get("page") or 0) != args.page:
            continue
        local = 0
        for it in list(root.findall("items/item")):
            b = it.get("blank") or ""
            m = re.match(r"^(17\(4\)①)([ab])$", b)
            if m:
                b = m.group(1) + ("-1" if m.group(2) == "a" else "-2")
                it.set("blank", b)
                local += 1
            if b not in valid or b in seen:
                root.find("items").remove(it)
                local += 1
                continue
            seen.add(b)
        if local:
            shutil.copy2(p, p.with_suffix(".bak.xml"))
            p.write_bytes(etree.tostring(root, pretty_print=True, encoding="UTF-8",
                                         xml_declaration=True))
            changed += local
    print(f"{args.student} p{args.page}: 规范化 {changed} 处")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
