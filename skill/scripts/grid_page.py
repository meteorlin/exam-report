"""生成一页的网格图：模型只看这一张图，一次读出每个空的格子范围。

定位：`02-recognition.md` 第一步的输入。整页叠好标尺和坐标标签后交给主模型，
主模型不再调用任何裁剪或测量工具，直接按格子报坐标。

用法：
  python grid_page.py --batch 工作区/批次/<卷面标识> --image data/答题情况/2025/某生/1.jpg \
      --out work/grid-某生-p1.png [--step 25] [--major 100]

产出：一张 PNG。细线为 `--step`（默认 25px），粗线带数字为 `--major`（默认 100px），
左上角为原图原点，标签写在图内上缘与左缘，数值即原图像素坐标。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from PIL import Image, ImageDraw, ImageFont, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import find_batch_dir, log  # noqa: E402


def load_font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # 旧版 Pillow 不支持 size
        return ImageFont.load_default()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch")
    ap.add_argument("--image", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--step", type=int, default=25)
    ap.add_argument("--major", type=int, default=100)
    ap.add_argument("--tile", default="600,860",
                    help="分块尺寸 WxH（原图像素，逗号或空格分隔），默认 620,860；写 none 关闭")
    ap.add_argument("--overlap", type=int, default=30, help="分块重叠边距，默认 30px")
    ap.add_argument("--scale", type=float, default=1.6, help="分块图的放大倍数，默认 1.6")
    args = ap.parse_args()

    src = Path(args.image)
    if not src.is_absolute():
        src = Path.cwd() / src
    base = ImageOps.exif_transpose(Image.open(src)).convert("RGB")
    w, h = base.size

    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    font = load_font(13)

    for x in range(0, w, args.step):
        major = x % args.major == 0
        d.line([(x, 0), (x, h)], fill=(220, 40, 40, 140) if major else (150, 150, 220, 90),
               width=1)
    for y in range(0, h, args.step):
        major = y % args.major == 0
        d.line([(0, y), (w, y)], fill=(220, 40, 40, 140) if major else (150, 150, 220, 90),
               width=1)

    for x in range(0, w, args.major):
        d.text((x + 2, 2), str(x), fill=(170, 0, 0, 255), font=font)
    for y in range(args.major, h, args.major):
        d.text((2, y + 1), str(y), fill=(0, 0, 170, 255), font=font)

    out = Image.alpha_composite(base.convert("RGBA"), overlay).convert("RGB")
    target = Path(args.out)
    if not target.is_absolute():
        target = Path.cwd() / target
    target.parent.mkdir(parents=True, exist_ok=True)
    out.save(target)
    if args.step < 15:
        print(f"[提示] 格距 {args.step}px 已很密，线可能压住笔画；优先用 25 或 20，"
              f"行距不足一格时按 02-recognition 的读数纪律处理", file=sys.stderr)

    tiles: list[Path] = []
    if args.tile and args.tile.strip().lower() not in ("none", "0", ""):
        tw, th = [int(v) for v in args.tile.replace(",", " ").split()]
        ox = args.overlap
        # 均分，避免最后一行/列只剩一条几十像素的窄条
        cols = max(1, -(-w // tw))
        rows = max(1, -(-h // th))
        if cols > 1 and w - (cols - 1) * tw < tw * 0.6:
            cols -= 1
        if rows > 1 and h - (rows - 1) * th < th * 0.6:
            rows -= 1
        tw = -(-w // cols)
        th = -(-h // rows)
        for r in range(rows):
            for c in range(cols):
                x0 = max(0, c * tw - ox)
                y0 = max(0, r * th - ox)
                x1 = min(w, (c + 1) * tw + ox)
                y1 = min(h, (r + 1) * th + ox)
                piece = out.crop((x0, y0, x1, y1))
                if args.scale != 1:
                    piece = piece.resize((int(piece.width * args.scale),
                                          int(piece.height * args.scale)), Image.LANCZOS)
                # 分块图自带坐标尺：左侧留 34px、顶部留 18px，按原图坐标标数字，
                # 这样每一块都能直接读数，不必回看整页图或自己切图放大。
                pad_l, pad_t = 34, 18
                canvas = Image.new("RGB", (piece.width + pad_l, piece.height + pad_t), "white")
                canvas.paste(piece, (pad_l, pad_t))
                cd = ImageDraw.Draw(canvas)
                f = load_font(max(13, int(13 * args.scale)))
                for xv in range(0, w, args.major):
                    if x0 <= xv <= x1:
                        cd.text((pad_l + int((xv - x0) * args.scale) + 1, 2), str(xv),
                                fill=(170, 0, 0), font=f)
                for yv in range(0, h, args.major):
                    if y0 <= yv <= y1:
                        cd.text((2, pad_t + int((yv - y0) * args.scale) + 1), str(yv),
                                fill=(0, 0, 170), font=f)
                tp = target.with_name(f"{target.stem}-t{r + 1}{c + 1}.png")
                canvas.save(tp)
                tiles.append(tp)

    if args.batch:
        try:
            log(find_batch_dir(args.batch), f"[grid] {src.name} -> {target.name} "
                                        f"step={args.step} major={args.major} size={w}x{h} "
                                        f"tiles={len(tiles)}")
        except SystemExit:
            pass
    print(f"{target} {w}x{h} step={args.step} major={args.major}")
    for tp in tiles:
        print(f"{tp} {Image.open(tp).size[0]}x{Image.open(tp).size[1]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
