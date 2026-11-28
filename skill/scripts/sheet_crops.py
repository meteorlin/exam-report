"""把一页的精裁块拼成复读拼图：一张图放多个空，模型按编号复读，不逐空调用。

用法：
  python sheet_crops.py --batch 工作区/批次/<卷面标识> --student <姓名> --page 1 [--per-sheet 8]

输出：02-scan/<姓名>/sheets/page1-1.png、page1-2.png… 与 sheets/page1.json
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
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import find_batch_dir  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch")
    ap.add_argument("--student", required=True)
    ap.add_argument("--page", type=int, required=True)
    ap.add_argument("--per-sheet", type=int, default=8)
    args = ap.parse_args()
    run = find_batch_dir(args.batch)
    d = run / "02-scan" / args.student
    ref = d / f"refine-p{args.page}.xml"
    root = etree.parse(str(ref)).getroot()
    blocks = []
    for it in root.findall("items/item"):
        crop = run / (it.get("crop") or "")
        if crop.exists():
            blocks.append((it.get("blank") or it.get("id"), crop))
    out = d / "sheets"
    out.mkdir(parents=True, exist_ok=True)
    mapping = {}
    for si, start in enumerate(range(0, len(blocks), args.per_sheet), start=1):
        group = blocks[start:start + args.per_sheet]
        thumbs = []
        for label, p in group:
            im = Image.open(p).convert("RGB")
            im.thumbnail((720, 220), Image.LANCZOS)
            thumbs.append((label, im))
        w = max(im.width for _, im in thumbs) + 16
        h = sum(im.height + 24 for _, im in thumbs) + 16
        sheet = Image.new("RGB", (w, h), "white")
        draw = ImageDraw.Draw(sheet)
        y = 8
        for label, im in thumbs:
            draw.text((8, y), f"{label}  ({im.width}x{im.height})", fill="black", font=ImageFont.load_default())
            sheet.paste(im, (8, y + 14))
            y += im.height + 24
        name = f"page{args.page}-{si}.png"
        sheet.save(out / name)
        mapping[name] = [label for label, _ in group]
    (out / f"page{args.page}.json").write_text(json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{out}  {len(mapping)} 张拼图，{len(blocks)} 块")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
