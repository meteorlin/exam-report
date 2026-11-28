# -*- coding: utf-8 -*-
"""把模型给出的结构化答案合并进 paper.xml。

模型只看文本（`answer_region.to_prompt_text()` 的输出），不看渲染图。
本脚本只做校验与写入，不做任何语义推断：

1. 题号、小问、条目数必须与 `paper.xml` 的 `<blank>` 数一致；
2. `ambiguous` 条目不写，单独列出交人裁决；
3. 任何一处校验失败，整批不写（避免一册里一半新一半旧）。

用法：
```bash
python skill/scripts/merge_answers.py --paper 题库/2022/paper.xml --answers answers.json
```
`answers.json` 结构见 `prompts/01b-answers.md`。
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--paper", required=True)
    ap.add_argument("--answers", required=True)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    paper = Path(args.paper)
    tree = etree.parse(str(paper))
    root = tree.getroot()
    data = json.loads(Path(args.answers).read_text(encoding="utf-8"))
    answers = data.get("answers") or {}
    if not answers:
        raise SystemExit("answers.json 里没有 answers")

    blanks: dict[tuple[str, str], list] = defaultdict(list)
    for q in root.findall("items/question"):
        for b in q.findall("blank"):
            blanks[(q.get("no"), b.get("sub") or "1")].append(b)

    errors: list[str] = []
    ambiguous: list[dict] = []
    planned: list[tuple[object, str]] = []
    for qno, subs in answers.items():
        for sub, payload in subs.items():
            items = payload.get("items") or []
            cells = blanks.get((qno, sub), [])
            if not cells:
                errors.append(f"题库里没有 Q{qno}({sub}) 的空")
                continue
            if len(items) != len(cells):
                errors.append(f"Q{qno}({sub}) 条目数 {len(items)} != 空数 {len(cells)}")
                continue
            for bel, item in zip(cells, items):
                if isinstance(item, dict):
                    if item.get("action") == "ambiguous":
                        ambiguous.append({"blank": bel.get("id"),
                                          "why": item.get("why", "")})
                        continue
                    text = (item.get("text") or "").strip()
                else:
                    text = str(item).strip()
                if not text:
                    errors.append(f"{bel.get('id')}: 空字符串")
                    continue
                planned.append((bel, text))

    for a in ambiguous:
        print(f"[歧义] {a['blank']}: {a['why']}")
    for e in errors:
        print(f"[阻断] {e}", file=sys.stderr)
    if errors:
        print("结论：未写入（先修上面的阻断项）")
        return 2
    if not planned:
        print("结论：没有可写的条目")
        return 0
    for bel, text in planned:
        bel.find("answer").text = text
    if args.dry_run:
        print(f"[dry-run] 可写 {len(planned)} 条，未落盘")
        return 0
    paper.write_bytes(etree.tostring(root, pretty_print=True, encoding="UTF-8",
                                     xml_declaration=True))
    print(f"写入 {len(planned)} 条" + (f"，歧义 {len(ambiguous)} 条待裁决" if ambiguous else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
