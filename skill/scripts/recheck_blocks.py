"""把错题块单独放大拼成核对图，供第二遍独立复读。

用法：
  python skill/scripts/recheck_blocks.py --batch 工作区/批次/<卷面标识> [--student <学生>] [--scale 3]

为什么要这一步：
  识别只做一遍，整页叠框与 pack_verify 只能查出「裁到邻行、漏空、串行」，查不出
  「字读错了」。判分完成后把每个错空的小图单独放大再看一遍，与转录文本逐条比对，
  不一致的必须回原图裁决、改转录后重判。这一步只看自己的错题块，不看整页，
  也不看参考答案，避免被答案带偏。

产出：
  work/recheck-<学生>-<序号>.png   每条一行或几行，左侧是空号，按高度自动分段
  终端打印每一段含哪些空号，便于逐段核对

退出码：0 正常产出；2 有学生缺 parts.json（没跑过 sheet_structure）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from common import find_batch_dir, read_json  # noqa: E402

MAX_H = 1500          # 单张核对图的最大高度（像素）
LABEL_W = 250         # 左侧空号栏宽度
MARGIN = 44           # 每块上下的留白


def cjk_font(size: int = 26):
    for p in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf",
              "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
              "/System/Library/Fonts/PingFang.ttc"):
        if Path(p).is_file():
            try:
                return ImageFont.truetype(p, size)
            except Exception:  # noqa: BLE001
                pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def build(run_dir: Path, student: str, wrong: list[str], scale: float) -> list[Path]:
    parts_path = run_dir / "02-scan" / student / "parts.json"
    if not parts_path.is_file():
        return []
    parts = read_json(parts_path)
    font = cjk_font(26)
    rows, cur, cur_h = [], [], 0
    for bid in wrong:
        rel = parts.get(bid)
        if not rel or not (run_dir / rel).is_file():
            continue
        im = Image.open(run_dir / rel).convert("RGB")
        im = im.resize((int(im.width * scale), int(im.height * scale)), Image.LANCZOS)
        h = im.height + MARGIN
        if cur and cur_h + h > MAX_H:
            rows.append(cur)
            cur, cur_h = [], 0
        cur.append((bid, im))
        cur_h += h
    if cur:
        rows.append(cur)

    out_paths = []
    out_dir = run_dir / "work"
    out_dir.mkdir(parents=True, exist_ok=True)
    for i, chunk in enumerate(rows, 1):
        w = max(im.width for _b, im in chunk) + LABEL_W
        h = sum(im.height + MARGIN for _b, im in chunk) + 10
        canvas = Image.new("RGB", (w, h), "white")
        draw = ImageDraw.Draw(canvas)
        y = 6
        for bid, im in chunk:
            draw.text((6, y + 6), bid, fill=(190, 0, 0), font=font)
            canvas.paste(im, (LABEL_W, y))
            draw.line((0, y + im.height + MARGIN - 6, w, y + im.height + MARGIN - 6),
                      fill=(210, 210, 210))
            y += im.height + MARGIN
        out = out_dir / f"recheck-{student}-{i}.png"
        canvas.save(out)
        out_paths.append(out)
        print(f"{out}  {canvas.size[0]}x{canvas.size[1]}  {'、'.join(b for b, _ in chunk)}")
    return out_paths


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch")
    ap.add_argument("--student", help="只出该学生的核对图；不给则出全部学生")
    ap.add_argument("--scale", type=float, default=3.0, help="放大倍数，默认 3")
    args = ap.parse_args()
    run_dir = find_batch_dir(args.batch)

    scores_path = run_dir / "03-score" / "scores.json"
    if not scores_path.is_file():
        raise SystemExit(f"缺 {scores_path}；先跑 score.py")
    scores = read_json(scores_path)
    students = [args.student] if args.student else list(scores["students"])
    missing = []
    for stu in students:
        data = scores["students"].get(stu)
        if not data:
            raise SystemExit(f"{stu} 不在 scores.json 里")
        wrong = data["wrong"]
        if not wrong:
            print(f"{stu}: 没有错空")
            continue
        if not build(run_dir, stu, wrong, args.scale):
            missing.append(stu)
            print(f"[阻断] {stu}: 缺 02-scan/{stu}/parts.json 或块文件；先跑 sheet_structure")
    print(f"共 {len(students)} 名学生，错空合计 "
          f"{sum(len(scores['students'][s]['wrong']) for s in students)} 个")
    return 2 if missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
