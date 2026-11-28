"""网格读数落库：把主模型一次读出的格子范围写成 refine XML、裁块、出区段拼图。

定位：`02-recognition.md` 第一步。主模型只看 `grid_page.py` 出的那一张网格图，
一次给出每个空的格子范围；本脚本只做机械换算与裁图，不做墨迹吸附、不回看、不再调框。

用法：
  python fine_parts.py --batch 工作区/批次/<卷面标识> --spec work/grids-<学生>.json [--no-crop]

spec 每生一份，字段：
  student / page / source  必填
  step                     该生该页的格距，默认 25；也可以写在每个空上
  sections: {"3": [{"blank": "3(1)", "grid": [c0, r0, c1, r1], "lines": 1,
                     "type": "work"}, ...], "choice": [...]}
  grid 是 0 起、闭区间的格子范围；`lines` 只作记录，不参与裁图。

产出：
  02-scan/<学生>/coarse-part-<区段>.xml
  02-scan/<学生>/refine-part-<区段>.xml    每块 snap="false"，格子即最终框
  02-scan/<学生>/blocks/<区段>/<空号>.png
  work/sheets/<学生>-p<页>-<区段>-*.png   逐空拼图，给区段 subagent 转录与判裁图

裁出来的块贴边不算错：一次读数允许贴着笔画，切边由区段校验看图报 cut 后再改格子。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from PIL import Image, ImageDraw, ImageFont, ImageOps
from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import PROJECT_ROOT, find_batch_dir, log  # noqa: E402

PER_SHEET = 6
MIN_ROWS = 3


def cell_of(item: dict, step: int) -> tuple[int, int, int, int]:
    """取该空的格子范围：优先 grid，其次把像素四至按格距换算。"""
    if item.get("grid"):
        return tuple(int(v) for v in item["grid"])
    x0, y0, x1, y1 = [int(v) for v in item["box"]]
    return (round(x0 / step), round(y0 / step),
            round(x1 / step) - 1, round(y1 / step) - 1)


def grid_str(c: tuple[int, int, int, int]) -> str:
    return " ".join(str(v) for v in c)


def box_of(c: tuple[int, int, int, int], step: int) -> tuple[int, int, int, int]:
    return c[0] * step, c[1] * step, (c[2] + 1) * step, (c[3] + 1) * step


def slug(blank: str) -> str:
    return (blank.replace("(", "_").replace(")", "")
            .replace("①", "1").replace("②", "2").replace("③", "3").replace("④", "4"))


def resolve_source(src: str, run_dir: Path) -> Path:
    p = Path(src)
    if p.is_absolute():
        return p
    for base in (run_dir, PROJECT_ROOT):
        cand = base / src
        if cand.exists():
            return cand
    raise SystemExit(f"找不到源图: {src}")


def write_xml(run_dir: Path, student: str, page: int, source: str, section: str,
              items: list[tuple[dict, tuple[int, int, int, int]]], step: int) -> None:
    d = run_dir / "02-scan" / student
    d.mkdir(parents=True, exist_ok=True)
    cid = f"p{page}-{section}-work"
    boxes = [box_of(c, step) for _, c in items]
    gx0, gy0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    gx1, gy1 = max(b[2] for b in boxes), max(b[3] for b in boxes)

    croot = etree.Element("result", schema="coarse_partition", version="1")
    etree.SubElement(croot, "meta", page=str(page), source=source, student=student)
    citems = etree.SubElement(croot, "items")
    etree.SubElement(citems, "item", id=cid, type="work", topic=section,
                     grid=grid_str((round(gx0 / step), round(gy0 / step),
                                    round(gx1 / step) - 1, round(gy1 / step) - 1)),
                     grid_step=str(step))
    cn = etree.SubElement(croot, "notes")
    etree.SubElement(cn, "note").text = (
        f"{section} 区段粗框（逐空格子的并集），覆盖本段 {len(items)} 块")
    (d / f"coarse-part-{section}.xml").write_bytes(
        etree.tostring(croot, pretty_print=True, encoding="UTF-8", xml_declaration=True))

    rroot = etree.Element("result", schema="refine", version="1")
    etree.SubElement(rroot, "meta", page=str(page), source=source, student=student)
    ritems = etree.SubElement(rroot, "items")
    for it, c in items:
        etree.SubElement(
            ritems, "item", id=f"p{page}-{slug(it['blank'])}", parent=cid,
            type=it.get("type", "work"),
            crop=f"02-scan/{student}/blocks/{section}/{slug(it['blank'])}.png",
            blank=it["blank"], grid=grid_str(c), grid_step=str(step),
            lines=str(it.get("lines", 1)), snap="false")
    rn = etree.SubElement(rroot, "notes")
    etree.SubElement(rn, "note", ref=cid).text = (
        f"{section} 区段：网格图读数一次落库，格子即最终框（snap=false）")
    (d / f"refine-part-{section}.xml").write_bytes(
        etree.tostring(rroot, pretty_print=True, encoding="UTF-8", xml_declaration=True))


def make_sheets(run_dir: Path, student: str, page: int, section: str,
                items: list[tuple[dict, tuple[int, int, int, int]]]) -> list[Path]:
    font = ImageFont.load_default()
    written: list[Path] = []
    for si, start in enumerate(range(0, len(items), PER_SHEET), start=1):
        group = items[start:start + PER_SHEET]
        thumbs = []
        for it, _c in group:
            p = run_dir / "02-scan" / student / "blocks" / section / f"{slug(it['blank'])}.png"
            if not p.exists():
                continue
            im = Image.open(p).convert("RGB")
            scale = 1
            while im.height * scale < MIN_ROWS * 20 and scale < 3:
                scale += 1
            if scale > 1:
                im = im.resize((im.width * scale, im.height * scale), Image.LANCZOS)
            thumbs.append((it["blank"], im))
        if not thumbs:
            continue
        w = max(im.width for _, im in thumbs) + 20
        h = sum(im.height + 26 for _, im in thumbs) + 12
        sheet = Image.new("RGB", (w, h), "white")
        draw = ImageDraw.Draw(sheet)
        y = 6
        for blank, im in thumbs:
            draw.text((8, y), blank, fill=(0, 0, 140), font=font)
            sheet.paste(im, (8, y + 13))
            y += im.height + 26
        out = run_dir / "work" / "sheets" / f"{student}-p{page}-{section}-{si}.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        sheet.save(out)
        written.append(out)
    return written


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch", default="", help="批次目录或批次名；不给就用工作区里唯一的批次")
    ap.add_argument("--spec", required=True)
    ap.add_argument("--no-crop", action="store_true", help="只写 XML 与拼图，不裁块")
    args = ap.parse_args()

    run_dir = find_batch_dir(args.batch)
    spec_path = Path(args.spec)
    if not spec_path.is_absolute():
        spec_path = run_dir / args.spec if (run_dir / args.spec).exists() else Path(args.spec)
    spec = json.loads(spec_path.read_text(encoding="utf-8-sig"))
    student = spec["student"]
    page = int(spec["page"])
    source = spec["source"]
    src = resolve_source(source, run_dir)
    base = ImageOps.exif_transpose(Image.open(src))
    W, H = base.size
    default_step = int(spec.get("step") or 25)

    problems: list[str] = []
    total = 0
    for section, raw_items in spec["sections"].items():
        steps = {int(it.get("step") or default_step) for it in raw_items}
        if len(steps) > 1:
            problems.append(f"{section}: 同一区段混用了格距 {sorted(steps)}，一个区段只能一种格距")
            continue
        step = steps.pop()
        items: list[tuple[dict, tuple[int, int, int, int]]] = []
        seen: list[tuple[int, int, int, int]] = []
        for it in raw_items:
            c = cell_of(it, step)
            x0, y0, x1, y1 = box_of(c, step)
            if not (0 <= x0 < x1 <= W and 0 <= y0 < y1 <= H):
                problems.append(f"{it['blank']}: 格子 {grid_str(c)} 超出原图 {W}x{H}")
                continue
            for other in seen:
                if x0 < other[2] and other[0] < x1 and y0 < other[3] and other[1] < y1:
                    problems.append(f"{it['blank']}: 与同区段另一块重叠 {grid_str(c)}")
            seen.append((x0, y0, x1, y1))
            if min(x1 - x0, y1 - y0) < 18:
                problems.append(f"{it['blank']}: 格子算出来 {x1 - x0}x{y1 - y0}px，短边小于 18px")
            items.append((it, c))

        total += len(items)
        write_xml(run_dir, student, page, source, section, items, step)
        if not args.no_crop:
            proc = subprocess.run(
                [sys.executable, str(Path(__file__).with_name("crop.py")), "refine",
                 "--batch", str(run_dir),
                 "--xml", str(Path("02-scan") / student / f"refine-part-{section}.xml")],
                capture_output=True, text=True, encoding="utf-8", errors="replace")
            warns = [ln.strip() for ln in (proc.stdout + proc.stderr).splitlines()
                     if "超限" in ln]
            for w in warns:
                problems.append(w)
            if proc.returncode != 0 and not warns:
                problems.append(f"{section}: crop.py 退出码 {proc.returncode}")
        sheets = make_sheets(run_dir, student, page, section, items)
        log(run_dir, f"[fine_parts] {student} p{page} {section}: {len(items)} 块 "
                     f"step={step} 拼图 {len(sheets)} 张")
        print(f"{student} p{page} {section}: {len(items)} 块 step={step} 拼图 {len(sheets)} 张")

    print(f"合计 {total} 块")
    for p in problems:
        print(f"[阻断] {p}", file=sys.stderr)
    return 2 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
