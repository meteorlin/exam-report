"""按四点透视裁块：把倾斜/透视的作答区拉正成水平矩形。

用法：
  python quad_crop.py --image <page.jpg> --quad "x1 y1 x2 y2 x3 y3 x4 y4" \
    --out 工作区/批次/<卷面标识>/work/block.png [--width W --height H]

quad 顺序：左上、右上、右下、左下，原图像素。输出矩形默认取四边形最长边。
"""
from __future__ import annotations
import sys

import argparse
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

import numpy as np
from PIL import Image


def perspective_coeffs(quad: list[tuple[float, float]], w: int, h: int) -> list[float]:
    """求 PIL PERSPECTIVE 系数：输出矩形 (0,0)-(w,h) 映射到输入四边形。"""
    dst = [(0, 0), (w, 0), (w, h), (0, h)]
    A, b = [], []
    for (x, y), (u, v) in zip(dst, quad):
        A.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        b.append(u)
        A.append([0, 0, 0, x, y, 1, -v * x, -v * y])
        b.append(v)
    sol = np.linalg.solve(np.array(A, float), np.array(b, float))
    return sol.tolist()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--quad", required=True, help="x1 y1 x2 y2 x3 y3 x4 y4，TL/TR/BR/BL")
    ap.add_argument("--out", required=True)
    ap.add_argument("--width", type=int)
    ap.add_argument("--height", type=int)
    args = ap.parse_args()

    nums = [float(v) for v in args.quad.replace(",", " ").split()]
    if len(nums) != 8:
        raise SystemExit("--quad 必须是 8 个数")
    quad = [(nums[i], nums[i + 1]) for i in range(0, 8, 2)]
    im = Image.open(args.image).convert("RGB")
    w = args.width or int(max(
        ((quad[1][0] - quad[0][0]) ** 2 + (quad[1][1] - quad[0][1]) ** 2) ** 0.5,
        ((quad[2][0] - quad[3][0]) ** 2 + (quad[2][1] - quad[3][1]) ** 2) ** 0.5))
    h = args.height or int(max(
        ((quad[3][0] - quad[0][0]) ** 2 + (quad[3][1] - quad[0][1]) ** 2) ** 0.5,
        ((quad[2][0] - quad[1][0]) ** 2 + (quad[2][1] - quad[1][1]) ** 2) ** 0.5))
    coeffs = perspective_coeffs(quad, w, h)
    out = im.transform((w, h), Image.PERSPECTIVE, coeffs, Image.BICUBIC)
    path = Path(args.out)
    path.parent.mkdir(parents=True, exist_ok=True)
    out.save(path)
    print(f"{path} {w}x{h}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
