"""生成区段 subagent 的任务书：只给这一段的图、空号、产出与判定要求。

定位：`02-recognition.md` 第二步派发前跑一次。subagent 不读 SKILL/workflow，
只看这一份任务书，避免每个区段重复读整套文档。

用法：
  python make_brief.py --batch 工作区/批次/<卷面标识> --student <姓名> --page <页> --section <choice|17|18|...>

产出：
  work/brief-<学生>-p<页>-<区段>.md
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import find_batch_dir  # noqa: E402


def blanks_of(run: Path, student: str, page: int, section: str) -> list[str]:
    path = run / "02-scan" / student / f"refine-part-{section}.xml"
    if not path.exists():
        return []
    root = etree.parse(str(path)).getroot()
    out = []
    for it in root.findall("items/item"):
        if int((root.find("meta").get("page")) or 0) != page:
            continue
        if it.get("blank"):
            out.append(it.get("blank"))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch")
    ap.add_argument("--student", required=True)
    ap.add_argument("--page", type=int, required=True)
    ap.add_argument("--section", required=True)
    args = ap.parse_args()
    run = find_batch_dir(args.batch)
    blanks = blanks_of(run, args.student, args.page, args.section)
    sheets = sorted((run / "work" / "sheets").glob(f"{args.student}-p{args.page}-{args.section}-*.png"))
    out = run / "work" / f"brief-{args.student}-p{args.page}-{args.section}.md"
    out.parent.mkdir(parents=True, exist_ok=True)

    sheet_lines = "\n".join(f"- `{p}`" for p in sheets) or "- 缺拼图，回主链路跑 fine_parts.py"
    blank_lines = "\n".join(f"{i}. `{b}`" for i, b in enumerate(blanks, start=1))
    text = f"""# 区段任务：{args.student} 第 {args.page} 页 {args.section}

只做这一段。不要读 SKILL.md / workflow 文档，不要读 `01-paper/paper.xml`（含参考答案），
不要读其他区段的产物。裁图已由主链路锁定，你只做识别与校验，不改格子。

## 输入
- 逐空小图拼图（已带空号，按顺序自上而下）：
{sheet_lines}
- 本段空号（一条不落，按此顺序输出）：
{blank_lines}

## 产出
写 `02-scan/{args.student}/transcribe-section-{args.section}.xml`，符合 transcribe.v1.xsd：

```xml
<?xml version="1.0" encoding="UTF-8"?>
<result schema="transcribe" version="1">
  <meta page="{args.page}" student="{args.student}" pass="1" blocks="{len(blanks)}"/>
  <items>
    <item id="{blanks[0] if blanks else '空号'}" blank="{blanks[0] if blanks else '空号'}"><text>…</text></item>
  </items>
  <notes><note>…</note></notes>
</result>
```

## 规矩
1. 只写图上看得见的；空答写 `<text empty="true"/>`，不写“无”“未作答”。
2. 不确定就写 flag，kind 只取 ambiguous / cut / missing；`span` 标出位置。禁止静默二选一。
3. 每个空除了文本，还要判这块图是否可用：完整 / 上切 / 下切 / 左切 / 右切 / 带进邻行。
   切了或带进邻行就写 `flag kind="cut"`，并在 notes 里写清哪个边切了、邻行是哪一空。
4. 上下标用 `_` `^`；分式写成 `(分子)/(分母)`；箭头 →、← 按图上方向记；划掉的笔迹只进 notes。
5. 写完自检：

```
python skill/scripts/validate_xml.py 02-scan/{args.student}/transcribe-section-{args.section}.xml
```

## 回报
三句话以内：写了几个空、哪些空带 flag（带边切方向）、哪些空是空的。
"""
    out.write_text(text, encoding="utf-8")
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
