# -*- coding: utf-8 -*-
"""把 paper v1 迁到 v2：题干里的小问拆成 sub，每个空挂 sub。

用法：
  python migrate_paper_v2.py --in 工作区/批次/<卷面标识>/01-paper/paper.xml [--out 同路径]

规则：
1. 题干里每个「（n）」起一条 sub，文本取该标记到下一标记之间的内容；
   标记之前的文字是整题共用材料，留在 stem。
2. 空挂到小问：空号形如 17(3)① / 18(2)-1 取括号里的序号；选择题（纯数字空号）挂 sub="1"。
3. 题干里没有「（n）」标记的题（多数选择题）只建一条 sub，文本留空，渲染时不印设问行。
"""
from __future__ import annotations
import sys

import argparse
import re
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree

MARK = re.compile(r"（([1-9])）")
SUB_OF_BLANK = re.compile(r"^\d+[（(](\d{1,2})[)）]")


def migrate(root):
    for q in root.findall("items/question"):
        stem_el = q.find("stem")
        stem = stem_el.text or ""
        for old in q.findall("sub"):
            q.remove(old)
        marks = list(MARK.finditer(stem))
        subs = []
        if marks:
            prefix = stem[:marks[0].start()].rstrip()
            for i, m in enumerate(marks):
                end = marks[i + 1].start() if i + 1 < len(marks) else len(stem)
                subs.append((m.group(1), stem[m.start():end].strip()))
            stem_el.text = prefix
        else:
            subs.append(("1", ""))
        # sub 必须排在 option 之后、blank 之前
        anchor = q.find("blank")
        for no, text in subs:
            el = etree.Element("sub", no=no)
            el.text = text
            anchor.addprevious(el)
        valid = {no for no, _ in subs}
        for b in q.findall("blank"):
            bid = b.get("id") or ""
            m = SUB_OF_BLANK.match(bid)
            sno = m.group(1) if m else "1"
            if sno not in valid:
                sno = "1"
            b.set("sub", sno)
    root.set("version", "2")
    return root


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", required=True)
    ap.add_argument("--out", dest="dst")
    args = ap.parse_args()
    src = Path(args.src)
    dst = Path(args.dst) if args.dst else src
    root = migrate(etree.parse(str(src)).getroot())
    dst.write_bytes(etree.tostring(root, pretty_print=True, encoding="UTF-8",
                                   xml_declaration=True))
    print(f"{src} -> {dst}（v2）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
