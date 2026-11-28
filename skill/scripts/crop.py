"""裁剪工具：按格子/四边形从原图裁块、摆正、收紧空白、检查块尺寸上限。

用法：
  python crop.py refine --batch 工作区/批次/<卷面标识> --xml 02-scan/<姓名>/refine-p1.xml [--check]
  python crop.py parts --batch 工作区/批次/<卷面标识> --xml 02-scan/<姓名>/refine-p1.xml
  python crop.py grid --image <page.jpg> --out 工作区/批次/<卷面标识>/work/grid-3.png --step 100
  python crop.py preview --image <img> --bbox "x y w h" --out 工作区/批次/<卷面标识>/work/preview.png [--scale 2]
  python crop.py sheet --dir 02-scan/<姓名>/blocks --out 工作区/批次/<卷面标识>/work/sheet.png

规矩：
- 坐标按未旋转的原图量，原图裁、裁完再摆正；不在旋转后的画布上裁。
- 只做机械事：按坐标裁、按角度转、收紧空白。收紧后必须回看编号与笔画。
- 不缩放、不降分辨率；超限只报错，让精裁重做。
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
from PIL import Image, ImageDraw, ImageOps
from quad_crop import perspective_coeffs

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import PROJECT_ROOT, find_batch_dir, log, parse_bbox  # noqa: E402

SHORT_MAX = 400
LONG_MAX = 1200
SHORT_MIN = 18
PAGE_BLOCK_MAX = 60


def resolve_source(src: str, run_dir: Path) -> Path:
    p = Path(src)
    if p.is_absolute():
        return p
    for base in (run_dir, PROJECT_ROOT, PROJECT_ROOT / "data"):
        cand = base / src
        if cand.exists():
            return cand
    raise SystemExit(f"找不到源图: {src}")


def trim_white(im: Image.Image, thresh: int = 215, pad: int = 8) -> Image.Image:
    """按墨迹收紧空白；墨迹面积过小或贴边风险时保持原样。"""
    import numpy as np
    g = im.convert("L")
    if thresh == 215:
        thresh = int(max(80, min(215, float(np.median(np.asarray(g))) - 30)))
    mask = g.point(lambda v: 255 if v < thresh else 0)
    bbox = mask.getbbox()
    if not bbox:
        return im
    x0, y0, x1, y1 = bbox
    area = (x1 - x0) * (y1 - y0)
    if area < 400 or area < 0.002 * im.width * im.height:
        return im
    x0 = max(0, x0 - pad)
    y0 = max(0, y0 - pad)
    x1 = min(im.width, x1 + pad)
    y1 = min(im.height, y1 + pad)
    return im.crop((x0, y0, x1, y1))


def ink_bands(im: Image.Image, thresh: int | None = None, merge: int = 3) -> list[tuple[int, int]]:
    """按行统计墨迹，返回合并后的行带；用来发现块里混进了邻行。"""
    import numpy as np

    a = np.asarray(im.convert("L"))
    h, w = a.shape
    if thresh is None:
        thresh = int(min(160, float(np.median(a)) - 25))
    rows = (a < thresh).sum(axis=1) >= max(4, w // 100)
    bands = []
    start = None
    for y, on in enumerate(rows.tolist() + [False]):
        if on and start is None:
            start = y
        elif not on and start is not None:
            bands.append((start, y - 1))
            start = None
    merged = []
    for b in bands:
        if merged and b[0] - merged[-1][1] <= merge:
            merged[-1] = (merged[-1][0], b[1])
        else:
            merged.append(b)
    return [b for b in merged if b[1] - b[0] >= 2]


def ink_geometry(im: Image.Image, thresh: int | None = None):
    """返回墨迹四边与占比；没有墨迹返回 None。"""
    import numpy as np

    a = np.asarray(im.convert("L"))
    if thresh is None:
        thresh = int(min(160, float(np.median(a)) - 25))
    mask = a < thresh
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max()), float(len(xs)) / mask.size


def cmd_refine(args) -> int:
    run_dir = find_batch_dir(args.batch)
    xml_path = Path(args.xml)
    if not xml_path.is_absolute():
        xml_path = run_dir / xml_path
    doc = etree.parse(str(xml_path))
    root = doc.getroot()
    meta = root.find("meta")
    source = resolve_source(meta.get("source"), run_dir)
    base = Image.open(source)
    base = ImageOps.exif_transpose(base)
    out_dir = run_dir / "02-scan" / (meta.get("student") or "_paper") / "blocks"
    out_dir.mkdir(parents=True, exist_ok=True)

    items = root.findall("items/item")
    if len(items) > PAGE_BLOCK_MAX:
        print(f"[超限] 单页块数 {len(items)} > {PAGE_BLOCK_MAX}", file=sys.stderr)

    violations = []
    written = []
    for item in items:
        grid = item.get("grid")
        if grid:
            try:
                c0, r0, c1, r1 = [int(v) for v in grid.replace(",", " ").split()]
                step = max(1, int(item.get("grid_step") or 25))
            except Exception:  # noqa: BLE001
                violations.append(f"{item.get('id')}: grid 必须是 4 个整数格子坐标")
                continue
            x, y = c0 * step, r0 * step
            w, h = (c1 - c0 + 1) * step, (r1 - r0 + 1) * step
        else:
            violations.append(f"{item.get('id')}: 缺 grid/quad/angle；refine 不接受像素 bbox")
            continue
        if x < 0 or y < 0 or x + w > base.width or y + h > base.height:
            violations.append(f"{item.get('id')}: 坐标超出原图 {base.size}")
            continue
        quad = item.get("quad")
        angle = item.get("angle")
        if quad:
            nums = [float(v) for v in quad.replace(",", " ").split()]
            if len(nums) != 8:
                violations.append(f"{item.get('id')}: quad 必须是 8 个数")
                continue
            pts = [(nums[i], nums[i + 1]) for i in range(0, 8, 2)]
            coeffs = perspective_coeffs(pts, w, h)
            crop = base.transform((w, h), Image.PERSPECTIVE, coeffs, Image.BICUBIC)
        elif angle:
            crop = base.crop((x, y, x + w, y + h))
            crop = crop.rotate(float(angle), expand=True, fillcolor=(255, 255, 255),
                               resample=Image.BICUBIC)
        elif args.allow_axis or grid:
            crop = base.crop((x, y, x + w, y + h))
        else:
            violations.append(
                f"{item.get('id')}: 缺 grid/quad/angle；轴对齐裁会把斜页裁歪")
            continue
        # 网格读数模式：格子就是最终框，脚本不再按墨迹行带二次吸附，
        # 也不做贴边/行数判定。切边由区段校验看图报 cut，回到格子改。
        snap = item.get("snap") != "false"
        if item.get("type") != "figure" and grid and snap:
            expected = max(1, int(item.get("lines") or 1))
            bands = ink_bands(crop)
            if len(bands) >= expected:
                top = max(0, bands[0][0] - 8)
                bottom = min(crop.height, bands[expected - 1][1] + 8)
                crop = crop.crop((0, top, crop.width, bottom))
        if snap and item.get("type") != "figure" and item.get("bleed") == "true" and w < base.width * 0.4:
            violations.append(
                f"{item.get('id')}: bleed 只用于满幅答案（当前宽 {w}/{base.width}）；"
                f"普通空贴边应扩格子，不能靠 bleed 绕过")
        if snap and item.get("type") != "figure" and item.get("bleed") != "true":
            geom = ink_geometry(crop)
            if geom:
                ix0, iy0, ix1, iy1, _ = geom
                if ix0 <= 1 or iy0 <= 1 or ix1 >= crop.width - 2 or iy1 >= crop.height - 2:
                    violations.append(
                        f"{item.get('id')}: 墨迹贴住裁框边（{ix0},{iy0})-({ix1},{iy1})，"
                        f"可能被切边或带进邻行；回精裁扩/缩框，确实满幅才写 bleed=true")
        crop = trim_white(crop, thresh=args.thresh, pad=args.pad)
        if snap and item.get("type") != "figure":
            bands = ink_bands(crop)
            expected = max(1, int(item.get("lines") or 1))
            if len(bands) > expected:
                violations.append(
                    f"{item.get('id')}: 块内检出 {len(bands)} 行墨迹，声明 lines={expected}；"
                    f"可能带进邻行，回精裁缩框或显式调大 lines")
        rel = item.get("crop")
        target = run_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        crop.save(target)
        cw, ch = crop.size
        written.append((item.get("id"), cw, ch))
        short, long_ = min(cw, ch), max(cw, ch)
        if item.get("type") != "figure" and short < SHORT_MIN:
            violations.append(
                f"{item.get('id')}: 块 {cw}x{ch} 太细（短边<{SHORT_MIN}px），像被 chunk 切碎；"
                f"一个空只能一块，按作答行重裁")
        if short > SHORT_MAX or long_ > LONG_MAX:
            violations.append(
                f"{item.get('id')}: 块尺寸 {cw}x{ch} 超限（短边<= {SHORT_MAX}, 长边<= {LONG_MAX}）")

    log(run_dir, f"[crop] {xml_path.name}: {len(written)} 块 -> {out_dir.relative_to(run_dir)}")
    if violations:
        for v in violations:
            print(f"[超限] {v}", file=sys.stderr)
        return 2
    print(f"裁剪完成: {len(written)} 块")
    return 0


def cmd_parts(args) -> int:
    """按 refine 里的 part 分数把块再切成逐空小图，供报告逐空取证。"""
    run_dir = find_batch_dir(args.batch)
    xml_path = Path(args.xml)
    if not xml_path.is_absolute():
        xml_path = run_dir / xml_path
    doc = etree.parse(str(xml_path))
    root = doc.getroot()
    meta = root.find("meta")
    student = meta.get("student") or "_paper"
    out_dir = run_dir / "02-scan" / student / "parts"
    out_dir.mkdir(parents=True, exist_ok=True)
    map_path = run_dir / "02-scan" / student / "parts.json"
    mapping = json.loads(map_path.read_text(encoding="utf-8")) if map_path.exists() else {}

    written = 0
    for item in root.findall("items/item"):
        parts = item.findall("part")
        if not parts:
            continue
        block_path = run_dir / (item.get("crop") or "")
        if not block_path.exists():
            print(f"[缺块] {item.get('id')}: {block_path}", file=sys.stderr)
            continue
        im = Image.open(block_path).convert("RGB")
        w, h = im.size
        for idx, p in enumerate(parts):
            top, bottom = float(p.get("top")), float(p.get("bottom"))
            left = float(p.get("left") or 0)
            right = float(p.get("right") or 1)
            if not (0 <= top < bottom <= 1 and 0 <= left < right <= 1):
                print(f"[分数越界] {item.get('id')} {p.get('blank')}: {left},{right},{top},{bottom}",
                      file=sys.stderr)
                continue
            box = (int(left * w), int(top * h), int(right * w), int(bottom * h))
            crop = trim_white(im.crop(box), thresh=args.thresh, pad=args.pad)
            target = out_dir / f"{item.get('id')}-{idx:02d}.png"
            crop.save(target)
            mapping[p.get("blank")] = str(target.relative_to(run_dir)).replace("\\", "/")
            written += 1
    map_path.write_text(json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8")
    log(run_dir, f"[crop] {xml_path.name}: 逐空小图 {written} 张 -> {out_dir.relative_to(run_dir)}")
    print(f"逐空小图完成: {written} 张，映射 {map_path.name}")
    return 0


def cmd_grid(args) -> int:
    im = Image.open(args.image).convert("RGB")
    scale = args.scale
    im = im.resize((im.width * scale, im.height * scale), Image.LANCZOS) if scale != 1 else im
    draw = ImageDraw.Draw(im)
    step = args.step * scale
    for x in range(0, im.width, step):
        draw.line([(x, 0), (x, im.height)], fill=(255, 0, 0), width=1)
        draw.text((x + 2, 2), str(x // scale), fill=(255, 0, 0))
    for y in range(0, im.height, step):
        draw.line([(0, y), (im.width, y)], fill=(255, 0, 0), width=1)
        draw.text((2, y + 1), str(y // scale), fill=(255, 0, 0))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    im.save(out)
    print(f"网格图: {out} ({im.size[0]}x{im.size[1]})")
    return 0


def cmd_preview(args) -> int:
    im = Image.open(args.image).convert("RGB")
    x, y, w, h = parse_bbox(args.bbox)
    crop = im.crop((x, y, x + w, y + h))
    if args.scale != 1:
        crop = crop.resize((int(crop.width * args.scale), int(crop.height * args.scale)), Image.LANCZOS)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    crop.save(out)
    print(f"预览: {out} ({crop.size[0]}x{crop.size[1]})")
    return 0


def cmd_sheet(args) -> int:
    files = sorted(Path(args.dir).glob("*.png"))
    if not files:
        raise SystemExit("目录内没有 png")
    cols = args.cols
    cell_w, cell_h = args.cell, args.cell
    rows = (len(files) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * cell_w, rows * (cell_h + 18)), "white")
    draw = ImageDraw.Draw(sheet)
    for i, f in enumerate(files):
        im = Image.open(f).convert("RGB")
        im.thumbnail((cell_w - 6, cell_h - 6))
        cx = (i % cols) * cell_w
        cy = (i // cols) * (cell_h + 18)
        sheet.paste(im, (cx + 3, cy + 18))
        draw.text((cx + 3, cy + 2), f.stem[:40], fill=(0, 0, 120))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    print(f"拼图: {out} ({sheet.size[0]}x{sheet.size[1]})")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("refine")
    r.add_argument("--batch", "--run", dest="batch")
    r.add_argument("--xml", required=True)
    r.add_argument("--thresh", type=int, default=215)
    r.add_argument("--pad", type=int, default=8)
    r.add_argument("--check", action="store_true")
    r.add_argument("--allow-axis", action="store_true",
                   help="允许没有 quad/angle 的旧轴对齐块；默认拒绝")
    r.set_defaults(func=cmd_refine)

    pp = sub.add_parser("parts")
    pp.add_argument("--batch", "--run", dest="batch")
    pp.add_argument("--xml", required=True)
    pp.add_argument("--thresh", type=int, default=215)
    pp.add_argument("--pad", type=int, default=6)
    pp.set_defaults(func=cmd_parts)

    g = sub.add_parser("grid")
    g.add_argument("--image", required=True)
    g.add_argument("--out", required=True)
    g.add_argument("--step", type=int, default=100)
    g.add_argument("--scale", type=int, default=1)
    g.set_defaults(func=cmd_grid)

    p = sub.add_parser("preview")
    p.add_argument("--image", required=True)
    p.add_argument("--bbox", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--scale", type=float, default=1.0)
    p.set_defaults(func=cmd_preview)

    s = sub.add_parser("sheet")
    s.add_argument("--dir", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--cols", type=int, default=3)
    s.add_argument("--cell", type=int, default=520)
    s.set_defaults(func=cmd_sheet)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
