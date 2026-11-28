# -*- coding: utf-8 -*-
"""把「答案只以公式对象给出」的空，链接到该对象渲染出的图片。

分工：
- 模型只处理文本：文本里没有的符号不猜，对应位置留空；
- 代码负责链接：这些空位的答案本来就是那张对象图，直接把它挂到空上。

做法：用 `answer_region.parse_answers()` 按段落顺序解析答案区（题号/小问/条目一一对应），
把带图条目的预览图渲染到 `<题库>/<年份>/figures/answers/`，再按 (题号, 小问, 条目序号)
把它挂到仍为「【待补】」的空上，写 `<answerImage>` 并把 `answerKind` 标成 `image`。

用法：
  python skill/scripts/link_answer_images.py --bank 工作区/题库 --source-dir data/真题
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
from answer_region import parse_answers, render_answers  # noqa: E402

PLACEHOLDER = "【待补】"
# 空号约定：多选题是 12，主观题是 17(3)（该小问只有一个空）或 17(3)-2（第 2 个空）
ID_RE = re.compile(r"^(\d+)\((\d+)\)(?:-(\d+))?$")


def find_source(src: Path, year: str) -> Path | None:
    for pat in (f"*{year}*.docx", f"*{year}*.doc", f"*{year}*.pdf"):
        for p in sorted(src.glob(pat)):
            return p
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bank", default="题库")
    ap.add_argument("--source-dir", required=True)
    ap.add_argument("--years", default="")
    args = ap.parse_args()
    bank = Path(args.bank)
    src = Path(args.source_dir)
    years = ([y.strip() for y in args.years.split(",") if y.strip()] if args.years
             else sorted(p.name for p in bank.iterdir() if p.is_dir() and p.name[:4].isdigit()))
    total_linked = total_open = 0
    for year in years:
        paper = bank / year / "paper.xml"
        if not paper.is_file():
            continue
        source = find_source(src, year)
        if source is None or source.suffix.lower() == ".pdf":
            print(f"[跳过] {year}: 没有可解析的 DOCX 源")
            continue
        ans = parse_answers(source)
        fig_dir = bank / year / "figures" / "answers"
        paths = render_answers(ans, fig_dir)
        tree = etree.parse(str(paper))
        root = tree.getroot()
        linked = open_left = 0
        for q in root.findall("items/question"):
            qno = q.get("no")
            for b in q.findall("blank"):
                cur_ans = (b.findtext("answer") or "").strip()
                # 只补「还没有答案图」的空：答案为空、占位、或写了「见答案图」但没挂图
                if b.find("answerImage") is not None:
                    continue
                if cur_ans and PLACEHOLDER not in cur_ans and "见答案图" not in cur_ans:
                    continue
                bid = b.get("id") or ""
                m = ID_RE.match(bid)
                if m:
                    sub, idx = m.group(2), int(m.group(3) or 1)
                else:
                    sub, idx = "1", 1
                row = (paths.get(qno) or {}).get(sub) or []
                img = row[idx - 1] if idx - 1 < len(row) else None
                # 已存在的同名答案图不覆盖（可能是人工核对过的）
                if not img or not Path(img).is_file():
                    open_left += 1
                    continue
                rel = Path(img).relative_to(bank / year).as_posix()
                b.set("answerKind", "image")
                b.find("answer").text = "（答案见答案图）"
                el = b.find("answerImage")
                if el is None:
                    el = etree.SubElement(b, "answerImage")
                    rule = b.find("rule")
                    rule.addprevious(el)
                el.text = rel
                linked += 1
        if linked:
            paper.write_bytes(etree.tostring(root, pretty_print=True, encoding="UTF-8",
                                             xml_declaration=True))
        print(f"{year}: 链接 {linked}，仍无图 {open_left}")
        total_linked += linked
        total_open += open_left
    print(f"合计链接 {total_linked}，剩余待定 {total_open}")
    return 0 if total_open == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
