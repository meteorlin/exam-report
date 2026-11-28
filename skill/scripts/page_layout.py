"""答题卡/卷面的一页版面预处理：先跑版面检测，再切成可读的横带。

定位：02 识别与 01 试卷结构化的“初步抽题与裁剪”。模型不再看网格图报坐标，
而是看本脚本产出的横带拼图（每条带带 B 编号），只报“哪个 B 属于哪个空、写了什么”；
像素坐标全部由脚本算。

用法：

```bash
# 答题卡：版面区域 + 横带 + 拼图 + 图形块
python skill/scripts/page_layout.py answer \
  --image data/答题情况/<年份>/<学生>/2.jpg --out 工作区/批次/<卷面标识>/02-scan/<学生>/layout-p2 \
  --student <学生> --page 2

# 卷面：版面区域 + 题目区 + 图表候选
python skill/scripts/page_layout.py paper \
  --image data/试题/<年份>/2.jpg --out 工作区/批次/<卷面标识>/01-paper/layout-p2 --page 2

# 只跑版面检测
python skill/scripts/page_layout.py detect --image <img> --out <dir>
```

产出（`--out` 目录）：

```text
regions.json       MinerU Layout 原始区域（label/score/bbox）
layout.png         版面区域画框图
bands.json         横带清单：B1..Bn 的像素四至与图形块 F1..Fm
page-bands.png     整页横带编号图
bands-sheet.png    横带拼图：每条一行，带 B 编号，给模型读数
figures/F1.png     图形块（装置图、画图区、表格）
zones.json         （paper 模式）题目区与图表候选
```

横带是一条视觉行（印刷题号 + 手写 + 作答横线）；一条带可能包含同一行的两个小问，
读数时用 `span` 在带内再切。空答也一定成带：印刷题号或作答线本身就是墨迹。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]


def _ensure_deps() -> None:
    """主环境没有 numpy/PIL 时，换部署目录里的 venv 解释器重跑自己。"""
    try:
        import numpy  # noqa: F401
        import PIL  # noqa: F401
    except Exception:  # noqa: BLE001
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import layout_paths as lp
        py = lp.venv_python()
        if not py.is_file():
            raise SystemExit("缺少 numpy/Pillow，且版面引擎未部署；先运行 layout_setup.py")
        raise SystemExit(subprocess.run([str(py), str(Path(__file__).resolve()), *sys.argv[1:]]) .returncode)


_ensure_deps()

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

import numpy as np  # noqa: E402
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import layout_paths as lp  # noqa: E402

INK_THRESHOLD = 18
BASE_WINDOW = 81
BASE_PERCENTILE = 15
BAND_SCORE = 16
MERGE_GAP = 10
MIN_BAND_HEIGHT = 2
FIGURE_MIN_AREA = 2500


def log(msg: str) -> None:
    print(f"[page_layout] {msg}", flush=True)


def font(size: int = 13):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def resolve(path: str | Path) -> Path:
    p = Path(path)
    return p if p.is_absolute() else (Path.cwd() / p).resolve()


# ---------------------------------------------------------------- 版面检测
def run_detect(image: Path, out_dir: Path, threads: int) -> dict:
    st = lp.require_ready()
    out_dir.mkdir(parents=True, exist_ok=True)
    regions = out_dir / "regions.json"
    overlay = out_dir / "layout-raw.png"
    # 引擎与自己在同一目录（部署目录/other_scripts/ 或 skill/scripts/）；
    # 老布局下才回退到 SKILL_DIR/scripts。
    engine = Path(__file__).resolve().parent / "page_layout_engine.py"
    if not engine.is_file():
        engine = SKILL_DIR / "scripts" / "page_layout_engine.py"
    cmd = [st["venv_python"], str(engine),
           "--model", st["model"], "--image", str(image), "--out", str(regions),
           "--overlay-dir", str(out_dir), "--threads", str(threads)]
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace")
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout).strip().splitlines()[-6:]
        raise SystemExit("版面检测失败：\n" + "\n".join(tail))
    payload = json.loads(regions.read_text(encoding="utf-8"))
    payload["wall_seconds"] = round(time.perf_counter() - t0, 3)
    # 统一画框名
    produced = out_dir / f"{image.stem}-layout.png"
    if produced.exists():
        produced.replace(overlay)
    return payload


# ---------------------------------------------------------------- 墨迹与横带
def ink_mask(rgb: Image.Image) -> np.ndarray:
    g = rgb.convert("L")
    a = np.asarray(g).astype(np.float32)
    bg = np.asarray(g.filter(ImageFilter.GaussianBlur(25))).astype(np.float32)
    ink = (bg - a) > INK_THRESHOLD
    ink = (ink * 255).astype(np.uint8)
    ink = np.asarray(Image.fromarray(ink).filter(ImageFilter.MedianFilter(3))) > 127
    return ink


def content_box(ink: np.ndarray) -> tuple[int, int, list[list[int]]]:
    """找答题卡内容框的左右边界（印刷竖框线），避开纸边与阴影。

    返回 (左边界, 右边界, 竖框列组)，竖框列组供调用方从墨迹里剔掉，免得每条带都伸到页框。
    """
    h, w = ink.shape
    col = ink.mean(axis=0)
    idx = np.where(col > 0.2)[0]
    groups: list[list[int]] = []
    for x in idx.tolist():
        if groups and x - groups[-1][-1] <= 3:
            groups[-1].append(x)
        else:
            groups.append([x])
    groups = [g for g in groups if len(g) >= 2]
    if len(groups) >= 2 and groups[0][0] < 0.2 * w and groups[-1][0] > 0.8 * w:
        return groups[0][-1] + 4, groups[-1][0] - 4, groups
    return int(0.09 * w), int(0.955 * w), []


def _rolling_percentile(values: np.ndarray, window: int, pct: float) -> np.ndarray:
    pad = window // 2
    padded = np.pad(values, (pad, pad), mode="edge")
    win = np.lib.stride_tricks.sliding_window_view(padded, window)
    return np.percentile(win, pct, axis=1)


def label_column_top(ink: np.ndarray, x0: int, y0: int) -> int:
    """带顶上方若紧挨着一枚印刷题号（窄而矮的墨迹块），裁图从题号顶部起。"""
    top = max(0, y0 - 40)
    strip = ink[top:y0, x0 + 12:x0 + 82]
    rows = np.where(strip.any(axis=1))[0]
    if len(rows) == 0:
        return y0
    # 取最靠近带顶的一组
    end = int(rows[-1])
    if y0 - (top + end) > 8:
        return y0
    start = end
    for r in rows[::-1]:
        if end - r > 20:
            break
        start = int(r)
    width = int(strip[start:end + 1].any(axis=0).sum())
    if width <= 90:
        return max(0, top + start - 2)
    return y0


def detect_bands(ink: np.ndarray, x0: int, x1: int,
                 merge_gap: int = MERGE_GAP, band_score: float = BAND_SCORE,
                 min_height: int = MIN_BAND_HEIGHT) -> list[dict]:
    h, w = ink.shape
    rows = ink[:, x0:x1].sum(axis=1).astype(np.float32)
    base = _rolling_percentile(rows, BASE_WINDOW, BASE_PERCENTILE)
    score = rows - base
    on = score > band_score
    raw: list[list[int]] = []
    start = None
    for i, v in enumerate(on.tolist() + [False]):
        if v and start is None:
            start = i
        elif not v and start is not None:
            raw.append([start, i - 1])
            start = None
    merged: list[list[int]] = []
    for b in raw:
        if merged and b[0] - merged[-1][1] <= merge_gap:
            merged[-1][1] = b[1]
        else:
            merged.append(b)
    bands = []
    for y0, y1 in merged:
        if y1 - y0 + 1 < min_height or y1 < 30 or y0 > h - 30:
            continue
        cols = np.where(ink[y0:y1 + 1, x0:x1].any(axis=0))[0]
        if len(cols) == 0:
            continue
        bx0, bx1 = int(cols.min()) + x0, int(cols.max()) + x0
        hh = y1 - y0 + 1
        width_ratio = (bx1 - bx0) / max(1, x1 - x0)
        if hh <= 12 and width_ratio >= 0.97:
            kind = "border"
        elif hh <= 8 and width_ratio >= 0.45:
            kind = "rule"
        else:
            kind = "line"
        bands.append({"y0": y0, "y1": y1, "x0": bx0, "x1": bx1, "kind": kind})
    for b in bands:
        hh = b["y1"] - b["y0"] + 1
        ct = label_column_top(ink, x0, b["y0"])
        if ct >= b["y0"]:
            ct = max(0, b["y0"] - (34 if hh <= 10 else 10))
        b["crop_top"] = ct
    for i, b in enumerate(bands, 1):
        b["id"] = f"B{i}"
    return bands


def band_crop_box(band: dict, prev_bottom: int, image_h: int) -> tuple[int, int]:
    """一条带在拼图/裁图里的上下边界：题号与作答线都要包进来。"""
    top = int(band.get("crop_top", band["y0"]))
    if prev_bottom is not None:
        top = max(top, prev_bottom + 2)
    bottom = min(image_h, band["y1"] + 10)
    return top, bottom


def build_band_sheet(img: Image.Image, bands: list[dict], cx0: int, cx1: int,
                     out_path: Path, scale: float = 1.4) -> None:
    f = font(16)
    rows = []
    prev = None
    for b in bands:
        top, bottom = band_crop_box(b, prev, img.height)
        rows.append((b, top, bottom))
        prev = bottom
    width = int((cx1 - cx0) * scale) + 78
    height = sum(int((bot - top) * scale) + 28 for _b, top, bot in rows) + 12
    sheet = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(sheet)
    y = 6
    for b, top, bottom in rows:
        crop = img.crop((cx0, top, cx1, bottom))
        if scale != 1:
            crop = crop.resize((int(crop.width * scale), int(crop.height * scale)),
                               Image.LANCZOS)
        draw.text((6, y + 2), b["id"], fill=(0, 0, 190), font=f)
        draw.text((6, y + 20), f'{b["y0"]}-{b["y1"]}', fill=(120, 120, 120), font=font(11))
        sheet.paste(crop, (76, y))
        # 带内 1/4、1/2、3/4 辅助线：读数时用 span 在带内切分两个小问
        if crop.height >= 44:
            for frac in (0.25, 0.5, 0.75):
                gy = y + int(crop.height * frac)
                for gx in range(76, 76 + crop.width, 12):
                    draw.line((gx, gy, min(76 + crop.width, gx + 6), gy),
                              fill=(0, 190, 230), width=1)
                draw.text((78, max(y, gy - 12)), {0.25: "1/4", 0.5: "1/2",
                                                  0.75: "3/4"}[frac],
                          fill=(0, 160, 200), font=font(11))
        draw.line((0, y - 3, width, y - 3), fill=(225, 225, 225))
        y += crop.height + 28
    sheet.save(out_path)


def draw_coords(img: "Image.Image", regions: list[dict], out_path: Path,
                step: int = 50) -> None:
    """整页画坐标网格与区域编号：读数据此给每个空的 grid（绝对像素框）。"""
    vis = img.copy()
    d = ImageDraw.Draw(vis)
    w, h = vis.size
    for x in range(0, w, step):
        d.line((x, 0, x, h), fill=(120, 200, 255), width=1)
        d.text((x + 1, 2), str(x), fill=(0, 110, 190), font=font(11))
    for y in range(0, h, step):
        d.line((0, y, w, y), fill=(120, 200, 255), width=1)
        d.text((2, y + 1), str(y), fill=(0, 110, 190), font=font(11))
    for i, r in enumerate(regions, 1):
        x0, y0, x1, y1 = r["bbox"]
        d.rectangle((x0, y0, x1, y1), outline=(210, 0, 0), width=2)
        d.text((x0 + 2, max(0, y0 - 14)), f"R{i}", fill=(180, 0, 0), font=font(13))
    vis.save(out_path)


def draw_page_bands(img: Image.Image, bands: list[dict], cx0: int, cx1: int,
                    out_path: Path) -> None:
    vis = img.copy()
    d = ImageDraw.Draw(vis)
    f = font(14)
    d.rectangle((cx0, 0, cx1, img.height - 1), outline=(0, 150, 0), width=2)
    for b in bands:
        color = (210, 0, 0) if b["kind"] != "border" else (120, 120, 120)
        d.rectangle((cx0, b["y0"], cx1, b["y1"]), outline=color, width=2)
        d.text((cx0 + 3, max(0, b["y0"] - 13)), b["id"], fill=color, font=f)
    vis.save(out_path)


# ---------------------------------------------------------------- 图形块
def figure_regions(regions: list[dict], w: int, h: int,
                   allowed: set[str] | None = None) -> list[dict]:
    allowed = allowed or {"image", "chart", "table"}
    out = []
    for r in regions:
        if r.get("label") not in allowed:
            continue
        x0, y0, x1, y1 = r["bbox"]
        if (x1 - x0) * (y1 - y0) < FIGURE_MIN_AREA:
            continue
        if y1 < 0.05 * h or y0 > 0.97 * h:
            continue
        out.append(r)
    out.sort(key=lambda r: (r["bbox"][1], r["bbox"][0]))
    for i, r in enumerate(out, 1):
        r["fid"] = f"F{i}"
        r["pad_bbox"] = [max(0, r["bbox"][0] - 10), max(0, r["bbox"][1] - 10),
                         min(w, r["bbox"][2] + 10), min(h, r["bbox"][3] + 10)]
    return out


def save_figures(img: Image.Image, figures: list[dict], out_dir: Path) -> None:
    if not figures:
        return
    d = out_dir / "figures"
    d.mkdir(parents=True, exist_ok=True)
    for r in figures:
        x0, y0, x1, y1 = r["pad_bbox"]
        img.crop((x0, y0, x1, y1)).save(d / f'{r["fid"]}.png')


def paper_zones(regions: list[dict], w: int, h: int, gap: int = 40) -> list[dict]:
    """按纵向大间隔把版面区域并成题目区，供 01 阶段定位用。"""
    body = [r for r in regions
            if r["label"] not in ("header", "footer", "number") and r["bbox"][1] > 0.03 * h]
    body.sort(key=lambda r: (r["bbox"][1], r["bbox"][0]))
    zones: list[dict] = []
    for r in body:
        y0 = r["bbox"][1]
        if zones and y0 - zones[-1]["y1"] <= gap:
            z = zones[-1]
            z["y1"] = max(z["y1"], r["bbox"][3])
            z["x0"] = min(z["x0"], r["bbox"][0])
            z["x1"] = max(z["x1"], r["bbox"][2])
            z["regions"].append(r["index"])
        else:
            zones.append({"y0": y0, "y1": r["bbox"][3], "x0": r["bbox"][0],
                          "x1": r["bbox"][2], "regions": [r["index"]]})
    for i, z in enumerate(zones, 1):
        z["id"] = f"Z{i}"
        z["bbox"] = [max(0, z["x0"] - 6), max(0, z["y0"] - 6),
                     min(w, z["x1"] + 6), min(h, z["y1"] + 6)]
        z.pop("y0"), z.pop("y1"), z.pop("x0"), z.pop("x1")
    return zones


# ---------------------------------------------------------------- 子命令
def cmd_detect(args) -> int:
    image = resolve(args.image)
    out = resolve(args.out)
    payload = run_detect(image, out, args.threads)
    log(f"区域 {payload['images'][0]['region_count']} 个，"
        f"推理 {payload['images'][0]['inference_seconds']}s -> {out}")
    return 0


def _common(args):
    image = resolve(args.image)
    out = resolve(args.out)
    out.mkdir(parents=True, exist_ok=True)
    payload = run_detect(image, out, args.threads)
    info = payload["images"][0]
    return image, out, payload, info


def cmd_answer(args) -> int:
    image, out, payload, info = _common(args)
    img = ImageOps.exif_transpose(Image.open(image)).convert("RGB")
    w, h = img.size
    t0 = time.perf_counter()
    ink = ink_mask(img)
    cx0, cx1, frames = content_box(ink)
    ink[:, :cx0 + 8] = False
    ink[:, cx1 - 8:] = False
    for g in frames:  # 剔掉印刷竖框，避免每条带都伸到页框
        ink[:, g[0]:g[-1] + 1] = False
    bands = detect_bands(ink, cx0, cx1, merge_gap=args.merge_gap,
                         band_score=args.band_score, min_height=args.min_band)
    figures = figure_regions(info["regions"], w, h, {"image", "chart", "table"})
    save_figures(img, figures, out)
    draw_page_bands(img, bands, cx0, cx1, out / "page-bands.png")
    draw_coords(img, info["regions"], out / "coords.png")
    build_band_sheet(img, bands, cx0, cx1, out / "bands-sheet.png")
    data = {
        "version": 1,
        "mode": "answer",
        "source": str(image),
        "student": args.student or "",
        "page": args.page,
        "image_size": [w, h],
        "content_box": [cx0, 0, cx1, h],
        "layout": {
            "model": payload.get("model_name"),
            "inference_seconds": info["inference_seconds"],
            "regions": len(info["regions"]),
        },
        "bands": bands,
        "regions": [
            {"id": f"R{i}", "label": r["label"], "score": r["score"],
             "bbox": r["bbox"],
             "pad_bbox": [max(0, r["bbox"][0] - 10), max(0, r["bbox"][1] - 10),
                          min(w, r["bbox"][2] + 10), min(h, r["bbox"][3] + 10)]}
            for i, r in enumerate(info["regions"], 1)
        ],
        "figures": [
            {"id": r["fid"], "label": r["label"], "score": r["score"],
             "bbox": r["pad_bbox"], "crop": f'figures/{r["fid"]}.png'}
            for r in figures
        ],
    }
    (out / "bands.json").write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                    encoding="utf-8")
    log(f"{image.name} {w}x{h}: 区域 {len(info['regions'])}，横带 {len(bands)}，"
        f"图形块 {len(figures)}，切带 {time.perf_counter() - t0:.2f}s")
    log(f"拼图 {out / 'bands-sheet.png'}；坐标图 {out / 'coords.png'}")
    return 0


def cmd_paper(args) -> int:
    image, out, payload, info = _common(args)
    img = ImageOps.exif_transpose(Image.open(image)).convert("RGB")
    w, h = img.size
    figures = figure_regions(info["regions"], w, h, {"image", "chart", "table"})
    save_figures(img, figures, out)
    zones = paper_zones(info["regions"], w, h)
    vis = img.copy()
    d = ImageDraw.Draw(vis)
    f = font(14)
    for z in zones:
        x0, y0, x1, y1 = z["bbox"]
        d.rectangle((x0, y0, x1, y1), outline=(0, 120, 220), width=3)
        d.text((x0 + 4, max(0, y0 + 2)), z["id"], fill=(0, 90, 200), font=f)
    for r in figures:
        x0, y0, x1, y1 = r["pad_bbox"]
        d.rectangle((x0, y0, x1, y1), outline=(220, 0, 0), width=3)
        d.text((x0 + 4, max(0, y0 - 16)), r["fid"], fill=(190, 0, 0), font=f)
    vis.save(out / "page-zones.png")
    data = {
        "version": 1,
        "mode": "paper",
        "source": str(image),
        "page": args.page,
        "image_size": [w, h],
        "layout": {"model": payload.get("model_name"),
                   "inference_seconds": info["inference_seconds"],
                   "regions": len(info["regions"])},
        "zones": zones,
        "figures": [
            {"id": r["fid"], "label": r["label"], "score": r["score"],
             "bbox": r["pad_bbox"], "crop": f'figures/{r["fid"]}.png'}
            for r in figures
        ],
    }
    (out / "zones.json").write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                    encoding="utf-8")
    log(f"{image.name} {w}x{h}: 题目区 {len(zones)}，图表候选 {len(figures)}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="一页的版面检测与横带切分")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in (("detect", cmd_detect), ("answer", cmd_answer), ("paper", cmd_paper)):
        p = sub.add_parser(name)
        p.add_argument("--image", required=True)
        p.add_argument("--out", required=True)
        p.add_argument("--threads", type=int, default=min(8, os.cpu_count() or 8))
        p.add_argument("--page", type=int, default=0)
        if name == "answer":
            p.add_argument("--student", default="")
            p.add_argument("--merge-gap", type=int, default=MERGE_GAP,
                           help="相邻带合并的最大行距；密集小问排得紧时调小到 4")
            p.add_argument("--band-score", type=float, default=BAND_SCORE,
                           help="行墨迹高于局部基线的判定阈值；噪声大时调大到 20")
            p.add_argument("--min-band", type=int, default=MIN_BAND_HEIGHT,
                           help="最小带高（行）")
        p.set_defaults(func=fn)
    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
