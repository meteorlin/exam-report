"""把 detect_layout 的横线画成候选作答带，供主模型整页一次性确认。

用法：
  python candidate_boxes.py --image <page.jpg> --layout work/layout-p2.json --out work/candidates-p2.png
"""
from __future__ import annotations
import sys

import argparse
import json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from PIL import Image, ImageDraw, ImageFont, ImageOps


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--layout", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--json", help="候选框 JSON 输出路径")
    args = ap.parse_args()
    lay = json.loads(Path(args.layout).read_text(encoding="utf-8"))
    im = ImageOps.exif_transpose(Image.open(args.image)).convert("RGB")
    draw = ImageDraw.Draw(im)
    font = ImageFont.load_default()
    ys = [h["y"] for h in lay.get("horizontal", [])]
    n = 0
    boxes = []
    for i in range(len(ys) - 1):
        top, bottom = ys[i], ys[i + 1]
        if bottom - top < 14:
            continue
        n += 1
        boxes.append({"id": f"C{n}", "bbox": [20, top, im.width - 40, bottom - top],
                      "top_line": top, "bottom_line": bottom})
        draw.rectangle((20, top, im.width - 20, bottom), outline="#e6194b", width=3)
        draw.text((24, max(0, top - 13)), f"C{n}", fill="#e6194b", font=font)
    im.thumbnail((1600, 1600), Image.LANCZOS)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    im.save(args.out)
    if args.json:
        Path(args.json).write_text(__import__("json").dumps(
            {"image": args.image, "size": [im.width, im.height], "candidates": boxes},
            ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"{args.out}  {n} 个候选带 -> {args.json}")
    else:
        print(f"{args.out}  {n} 个候选带")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
