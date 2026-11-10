"""生成区段 subagent 的一页任务书，避免每个子 agent 重新读整套 skill 文档。

用法：
  python make_brief.py --run runs/<ts> --student <姓名> --page <页> --section <choice|题号> \
    --image <原图> --coarse 02-scan/<姓名>/coarse-part-<区段>.xml

输出：runs/<ts>/work/brief-<student>-p<page>-<section>.md
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import find_run_dir  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run")
    ap.add_argument("--student", required=True)
    ap.add_argument("--page", type=int, required=True)
    ap.add_argument("--section", required=True)
    ap.add_argument("--image", required=True)
    ap.add_argument("--coarse")
    ap.add_argument("--roi")
    args = ap.parse_args()
    run = find_run_dir(args.run)
    out = run / "work" / f"brief-{args.student}-p{args.page}-{args.section}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    loc = f'--coarse "{args.coarse}"' if args.coarse else f'--roi "{args.roi}"'
    text = f"""# 区段任务：{args.student} 第 {args.page} 页 {args.section}

只执行这一页这一段，不要读 SKILL.md / workflow 文档，不要读别的区段。

## 输入
- 原图：`{args.image}`
- paper：`{run / '01-paper' / 'paper.xml'}`
- 区段：`{args.section}`
- 页：`{args.page}`

## 命令
```bash
python skill/scripts/section_crop.py \\
  --run "{run}" \\
  --image "{args.image}" \\
  --paper "{run / '01-paper' / 'paper.xml'}" \\
  --student "{args.student}" --page {args.page} --section {args.section} \\
  {loc}
```

## 产出
- `02-scan/{args.student}/coarse-part-{args.section}.xml`
- `02-scan/{args.student}/refine-part-{args.section}.xml`
- `02-scan/{args.student}/blocks/{args.section}/`

## 闸门
1. `validate_xml.py` 通过；
2. `crop.py refine --check` 退出码 0；
3. 每块只含本空，不贴边、不带邻行、不是一格高细条；
4. 只做裁图，不做转录。
"""
    out.write_text(text, encoding="utf-8")
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
