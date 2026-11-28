"""从学生答题卡照片检测印刷横线/竖线，作为每页自动版面的候选线，不依赖模板。

用法：
  python detect_layout.py --image <page.jpg> --out 工作区/批次/<卷面标识>/work/layout-p2.json

输出每条线的 y/x、长度、覆盖率；后续把题号/空号吸附到这些线。
"""
from __future__ import annotations
import sys

import argparse
import json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

import numpy as np
from PIL import Image, ImageOps


def groups(idx: np.ndarray, gap: int = 3) -> list[list[int]]:
    out = []
    for v in idx.tolist():
        if out and v - out[-1][-1] <= gap:
            out[-1].append(v)
        else:
            out.append([v])
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    im = ImageOps.exif_transpose(Image.open(args.image)).convert("L")
    a = np.asarray(im)
    thr = int(min(150, float(np.median(a)) - 25))
    dark = a < thr
    h, w = dark.shape
    row_ratio = dark.sum(axis=1) / max(1, w)
    col_ratio = dark.sum(axis=0) / max(1, h)
    hl = groups(np.where(row_ratio > 0.35)[0])
    vl = groups(np.where(col_ratio > 0.45)[0])
    out = {
        "image": str(Path(args.image)),
        "size": [w, h],
        "threshold": thr,
        "horizontal": [{"y": g[0], "y2": g[-1], "ratio": round(float(row_ratio[g].max()), 3)} for g in hl],
        "vertical": [{"x": g[0], "x2": g[-1], "ratio": round(float(col_ratio[g].max()), 3)} for g in vl],
    }
    p = Path(args.out)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{p}  横线 {len(hl)} 组，竖线 {len(vl)} 组")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
