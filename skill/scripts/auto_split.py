"""按墨迹投影把一块粗分区自动切成行带，辅助精裁定 bbox。

用法：
  python auto_split.py --image <page.jpg> --bbox "120 720 900 420" --out 工作区/批次/<卷面标识>/work/bands.json [--debug 工作区/批次/<卷面标识>/work/bands.png]

输出每个行带的 y0/y1（原图坐标）与墨迹 x 范围。行带仍需人工按小问归并。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import parse_bbox  # noqa: E402


def bands_of(im: Image.Image, thresh: int, min_ink: int, gap: int, min_h: int):
    g = im.convert("L")
    w, h = g.size
    px = g.load()
    rows = []
    for y in range(h):
        n = 0
        for x in range(0, w, 2):
            if px[x, y] < thresh:
                n += 1
        rows.append(n)
    active = [i for i, n in enumerate(rows) if n >= min_ink]
    if not active:
        return []
    groups = []
    start = prev = active[0]
    for y in active[1:]:
        if y - prev <= gap:
            prev = y
        else:
            groups.append((start, prev))
            start = prev = y
    groups.append((start, prev))
    out = []
    for y0, y1 in groups:
        if y1 - y0 + 1 < min_h:
            continue
        # 墨迹 x 范围
        x0, x1 = w, 0
        for yy in range(y0, y1 + 1):
            for x in range(w):
                if px[x, yy] < thresh:
                    x0 = min(x0, x)
                    x1 = max(x1, x)
        if x1 <= x0:
            continue
        out.append({"y0": y0, "y1": y1, "x0": x0, "x1": x1, "height": y1 - y0 + 1})
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--bbox", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--debug")
    ap.add_argument("--thresh", type=int, default=200)
    ap.add_argument("--min-ink", type=int, default=3)
    ap.add_argument("--gap", type=int, default=6)
    ap.add_argument("--min-h", type=int, default=8)
    args = ap.parse_args()

    im = Image.open(args.image).convert("RGB")
    x, y, w, h = parse_bbox(args.bbox)
    region = im.crop((x, y, x + w, y + h))
    bands = bands_of(region, args.thresh, args.min_ink, args.gap, args.min_h)
    for b in bands:
        b["abs"] = {"x0": x + b["x0"], "x1": x + b["x1"],
                    "y0": y + b["y0"], "y1": y + b["y1"]}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"image": args.image, "bbox": args.bbox, "bands": bands},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{len(bands)} 个行带 -> {out}")
    for i, b in enumerate(bands):
        print(f"  #{i:02d} y={y + b['y0']}..{y + b['y1']} x={x + b['x0']}..{x + b['x1']}")

    if args.debug:
        dbg = region.resize((region.width * 2, region.height * 2), Image.LANCZOS)
        d = ImageDraw.Draw(dbg)
        for i, b in enumerate(bands):
            y0, y1 = b["y0"] * 2, b["y1"] * 2
            d.rectangle([0, y0, dbg.width - 1, y1], outline=(255, 0, 0))
            d.text((4, y0 + 1), f"#{i} y{y + b['y0']}", fill=(200, 0, 0))
        dbg.save(args.debug)
        print(f"调试图: {args.debug}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
