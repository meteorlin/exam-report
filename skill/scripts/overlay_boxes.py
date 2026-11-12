"""把一页所有精裁框一次性画回原图，供主模型一次检查全部框。

用法：
  python overlay_boxes.py --run runs/<ts> --student <姓名> --page 1

输出：02-scan/<姓名>/overlay-p1.png
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree  # noqa: E402
from PIL import Image, ImageDraw, ImageFont, ImageOps  # noqa: E402

from common import PROJECT_ROOT, find_run_dir  # noqa: E402


def bbox_of(item) -> tuple[int, int, int, int] | None:
    grid = item.get("grid")
    if grid:
        c0, r0, c1, r1 = [int(v) for v in grid.replace(",", " ").split()]
        step = max(1, int(item.get("grid_step") or 25))
        return c0 * step, r0 * step, (c1 - c0 + 1) * step, (r1 - r0 + 1) * step
    quad = item.get("quad")
    if quad:
        nums = [float(v) for v in quad.replace(",", " ").split()]
        xs, ys = nums[0::2], nums[1::2]
        return int(min(xs)), int(min(ys)), int(max(xs) - min(xs)), int(max(ys) - min(ys))
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run")
    ap.add_argument("--student", required=True)
    ap.add_argument("--page", type=int, required=True)
    args = ap.parse_args()
    run_dir = find_run_dir(args.run)
    xml = run_dir / "02-scan" / args.student / f"refine-p{args.page}.xml"
    root = etree.parse(str(xml)).getroot()
    meta = root.find("meta")
    src = Path(meta.get("source"))
    if not src.is_absolute():
        src = PROJECT_ROOT / src
    im = ImageOps.exif_transpose(Image.open(src)).convert("RGB")
    draw = ImageDraw.Draw(im)
    font = ImageFont.load_default()
    colors = ["#e6194b", "#3cb44b", "#4363d8", "#f58231", "#911eb4", "#008080"]
    for idx, it in enumerate(root.findall("items/item"), start=1):
        box = bbox_of(it)
        if not box:
            continue
        x, y, w, h = box
        color = colors[(idx - 1) % len(colors)]
        draw.rectangle((x, y, x + w, y + h), outline=color, width=3)
        label = f"{idx}:{it.get('blank') or it.get('id')}"
        draw.rectangle((x, max(0, y - 14), x + 7 * len(label), y), fill=color)
        draw.text((x + 2, max(0, y - 13)), label, fill="white", font=font)
    out = run_dir / "02-scan" / args.student / f"overlay-p{args.page}.png"
    im.thumbnail((1800, 1800), Image.LANCZOS)
    im.save(out)
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
