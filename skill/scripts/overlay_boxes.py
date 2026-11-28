"""把一页的所有题块框画回原图，供主模型一次检查全部框。

优先用现行链路的 `blocks-p<页>/blocks.json`（题块带与选择题带）；没有时退回旧的
`refine-p<页>.xml`（精裁框）。两条都没有就报错，不静默画空图。

用法：
  python overlay_boxes.py --batch 工作区/批次/<卷面标识> --student <姓名> --page 1 [--image <页图>]

输出：02-scan/<姓名>/overlay-p1.png
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree  # noqa: E402
from PIL import Image, ImageDraw, ImageFont, ImageOps  # noqa: E402

from common import DATA_DIR, PROJECT_ROOT, find_batch_dir, read_json  # noqa: E402

COLORS = ["#e6194b", "#3cb44b", "#4363d8", "#f58231", "#911eb4", "#008080"]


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


def resolve_page_image(run_dir: Path, student: str, page: int, explicit: str) -> Path:
    """页图：显式 --image > 批次 inputs.json 登记的该生该页。"""
    if explicit:
        p = Path(explicit)
        return p if p.is_absolute() else (Path.cwd() / p).resolve()
    inputs = run_dir / "01-paper" / "inputs.json"
    if not inputs.is_file():
        raise SystemExit(f"缺 01-paper/inputs.json，无法定位页图；用 --image 指定")
    data = read_json(inputs)
    entry = ((data.get("students") or {}).get(student) or {})
    for item in entry.get("pages") or []:
        if int(item.get("page") or 0) == page:
            rel = item.get("path") or ""
            for base in (DATA_DIR, run_dir, PROJECT_ROOT):
                cand = base / rel
                if cand.is_file():
                    return cand
    raise SystemExit(f"inputs.json 里没有 {student} 第{page}页的登记；用 --image 指定")


def draw_band(draw, box, color, label, font) -> None:
    x, y, w, h = box
    draw.rectangle((x, y, x + w, y + h), outline=color, width=3)
    draw.rectangle((x, max(0, y - 14), x + 7 * len(label), y), fill=color)
    draw.text((x + 2, max(0, y - 13)), label, fill="white", font=font)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch", default="")
    ap.add_argument("--student", required=True)
    ap.add_argument("--page", type=int, required=True)
    ap.add_argument("--image", default="", help="页图；不给就用 inputs.json 里登记的那张")
    args = ap.parse_args()
    run_dir = find_batch_dir(args.batch)
    stu_dir = run_dir / "02-scan" / args.student
    blocks_json = stu_dir / f"blocks-p{args.page}" / "blocks.json"
    refine_xml = stu_dir / f"refine-p{args.page}.xml"

    src = resolve_page_image(run_dir, args.student, args.page, args.image)
    im = ImageOps.exif_transpose(Image.open(src)).convert("RGB")
    draw = ImageDraw.Draw(im)
    font = ImageFont.load_default()
    width, height = im.size
    n = 0

    if blocks_json.is_file():
        data = json.loads(blocks_json.read_text(encoding="utf-8"))
        cb = data.get("choice_block") or {}
        if cb:
            draw_band(draw, (0, int(cb["y0"]), width, int(cb["y1"]) - int(cb["y0"])),
                      COLORS[n % len(COLORS)], "选择", font)
            n += 1
        for b in data.get("blocks") or []:
            draw_band(draw, (0, int(b["y0"]), width, int(b["y1"]) - int(b["y0"])),
                      COLORS[n % len(COLORS)], f"Q{b['no']}", font)
            n += 1
    elif refine_xml.is_file():
        root = etree.parse(str(refine_xml)).getroot()
        for idx, it in enumerate(root.findall("items/item"), start=1):
            box = bbox_of(it)
            if not box:
                continue
            draw_band(draw, box, COLORS[(idx - 1) % len(COLORS)],
                      f"{idx}:{it.get('blank') or it.get('id')}", font)
            n += 1
    else:
        raise SystemExit(
            f"两条链路都没有可画的框：缺 {blocks_json}（现行）与 {refine_xml}（旧精裁）；"
            "先跑 page_blocks.py")

    out = stu_dir / f"overlay-p{args.page}.png"
    im.thumbnail((1800, 1800), Image.LANCZOS)
    im.save(out)
    print(f"{out}（{n} 个框）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
