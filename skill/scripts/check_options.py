# -*- coding: utf-8 -*-
"""题库/试卷闸门：小问在问「下列说法/叙述/推断……正确」时，题目必须写出 A–D 选项。

为什么需要它：试卷的「下列说法正确的有」既可能出现在选择题里，也可能作为非选择题的
一个小问（2025 广东卷 18(4)、20(3) 就是这样）。写 paper.xml 时只抄设问、漏抄四个说法，
报告里就只剩「下列说法正确的有____」，学生和老师都看不出问的是什么。
schema 允许 question 带 option，但不会强制；所以这里单独做一道闸门。

用法：
  python check_options.py --paper 题库/2025/paper.xml
  python check_options.py --bank 工作区/题库            # 逐册查
退出码：0 通过；2 有小问缺选项。
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree

# 只在「这道小问本身列举了若干说法」时才要求选项：问句里出现这些词，说明后面应跟 A–D。
ASK = re.compile(r"下列说法|下列叙述|下列推断|下列结论|下列有关说法|以下说法|下列描述|原因有|理由有")

# 题干/小问里已把说法内联（表格｜… 或 A．…B．…）时，不再按缺选项处理。
INLINE = re.compile(r"[A-D][．.、]\s*\S|表格｜")


def check_paper(path: Path) -> list[str]:
    root = etree.parse(str(path)).getroot()
    errs: list[str] = []
    for q in root.findall("items/question"):
        no = q.get("no")
        opts = q.findall("option")
        subs = q.findall("sub")
        text = (q.findtext("stem") or "") + " " + " ".join((s.text or "") for s in subs)
        if INLINE.search(text):
            continue
        wants = ASK.search(text)
        # 答案本身是两字母以上的组合（AB、AD…）时，说明这道小问是 A–D 多选，必须有选项。
        # 单字母答案可能只是「操作编号 / 仪器编号」，没有 A–D 说法，不据此判缺选项。
        letters = [b for b in q.findall("blank")
                   if re.fullmatch(r"[A-D]{2,4}", (b.findtext("answer") or "").strip())]
        if not wants and not letters:
            continue
        why = f"小问在问「{wants.group(0)}…」" if wants else "该空答案是字母组合"
        if not opts:
            errs.append(f"第{no}题：{why}，但没有写出 A–D 选项")
            continue
        # 多小问的题必须把选项挂到小问上，否则报告里分不清是哪一问的说法
        if len(subs) >= 2 and any(not o.get("sub") for o in opts):
            errs.append(f"第{no}题：{why}，选项没有写 sub（多小问时必须用 option@sub 指到小问）")
        valid = {s.get("no") for s in subs}
        bad = [o.get("sub") for o in opts if o.get("sub") and o.get("sub") not in valid]
        if bad:
            errs.append(f"第{no}题：option@sub={bad[0]} 指向不存在的小问")
        # 选项写在小问正文里（(A．…；B．…；C．…；D．…)）同样不合格：渲染端只能猜，容易错位
        inline = re.compile(r"[（(]?\s*A\s*[．.].{0,80}?B\s*[．.].{0,80}?C\s*[．.]", re.S)
        for s in subs:
            if inline.search(s.text or ""):
                errs.append(f"第{no}题（{s.get('no')}）：选项写成了小问正文，"
                            f"应拆成 <option sub=\"{s.get('no')}\">")
    return errs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--paper", default="")
    ap.add_argument("--bank", default="")
    args = ap.parse_args()
    targets: list[Path] = []
    if args.paper:
        targets.append(Path(args.paper))
    if args.bank:
        targets += sorted(Path(args.bank).glob("*/paper.xml"))
    if not targets:
        raise SystemExit("给 --paper 或 --bank")

    bad = 0
    for p in targets:
        if not p.is_file():
            print(f"[缺文件] {p}", file=sys.stderr)
            bad += 1
            continue
        errs = check_paper(p)
        if errs:
            bad += 1
            print(f"[阻断] {p}")
            for e in errs:
                print(f"    {e}")
        else:
            print(f"[通过] {p}")
    print("结论：" + ("未通过" if bad else "通过"))
    return 2 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
