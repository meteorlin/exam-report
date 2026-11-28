"""区段粗裁（备用）：给一张答题卡图 + paper.xml，按题切出一个区段的线带候选。

定位：只在主链路拿不到逐空细框时用作兜底。默认入口是 `fine_parts.py`：
主链路直接给每个空的细框，不用线带候选。本脚本产出的主观题线带只是候选，
必须整页确认并拆成逐空后才能进转录。

用法：
  python section_crop.py --batch 工作区/批次/<卷面标识> --image <page.jpg> --paper 工作区/批次/<卷面标识>/01-paper/paper.xml \
    --student <学生> --page 1 --section <区段> --roi "140 630 1000 170"

section 支持 choice / 17 / 18 / 19 / 20。输出：
  02-scan/<学生>/coarse-part-<section>.xml
  02-scan/<学生>/refine-part-<section>.xml
  02-scan/<学生>/blocks/<section>/
  02-scan/<学生>/overlay-part-<section>.png
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

import numpy as np
from lxml import etree
from PIL import Image, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import find_batch_dir  # noqa: E402
from crop import ink_bands, trim_white  # noqa: E402


def rows_of(im: Image.Image) -> list[tuple[int, int]]:
    a = np.asarray(im.convert("L"))
    thr = int(min(150, float(np.median(a)) - 25))
    on = (a < thr).sum(axis=1) >= max(4, a.shape[1] // 100)
    bands, start = [], None
    for y, v in enumerate(on.tolist() + [False]):
        if v and start is None:
            start = y
        elif not v and start is not None:
            bands.append((start, y - 1))
            start = None
    merged = []
    for b in bands:
        if merged and b[0] - merged[-1][1] <= 3:
            merged[-1] = (merged[-1][0], b[1])
        else:
            merged.append(b)
    return [b for b in merged if b[1] - b[0] >= 4]


def write_xml(run: Path, student: str, page: int, section: str, image: Path,
              items: list[dict], source: str) -> None:
    d = run / "02-scan" / student
    d.mkdir(parents=True, exist_ok=True)
    cid = f"p{page}-{section}-work"
    croot = etree.Element("result", schema="coarse_partition", version="1")
    etree.SubElement(croot, "meta", page=str(page), source=source, student=student)
    citems = etree.SubElement(croot, "items")
    cells = [tuple(int(v) for v in it["grid"].split()) for it in items]
    g0 = (min(c[0] for c in cells), min(c[1] for c in cells),
          max(c[2] for c in cells), max(c[3] for c in cells))
    etree.SubElement(citems, "item", id=cid, type="work", topic=section,
                     grid=f"{g0[0]} {g0[1]} {g0[2]} {g0[3]}", grid_step="5")
    cn = etree.SubElement(croot, "notes")
    etree.SubElement(cn, "note").text = f"{section} 区段粗框，覆盖本段全部块"
    (d / f"coarse-part-{section}.xml").write_bytes(
        etree.tostring(croot, pretty_print=True, encoding="UTF-8", xml_declaration=True))

    rroot = etree.Element("result", schema="refine", version="1")
    etree.SubElement(rroot, "meta", page=str(page), source=source, student=student)
    ritems = etree.SubElement(rroot, "items")
    for it in items:
        etree.SubElement(ritems, "item", id=it["id"], parent=cid, type="work",
                         crop=it["crop"], blank=it["blank"], grid=it["grid"],
                         grid_step="5", lines=str(it["lines"]))
    rn = etree.SubElement(rroot, "notes")
    etree.SubElement(rn, "note", ref=cid).text = f"{section} 区段精裁，一块一空"
    etree.ElementTree(rroot).write(str(d / f"refine-part-{section}.xml"),
                                   pretty_print=True, encoding="UTF-8", xml_declaration=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch")
    ap.add_argument("--image", required=True)
    ap.add_argument("--paper", required=True)
    ap.add_argument("--student", required=True)
    ap.add_argument("--page", type=int, required=True)
    ap.add_argument("--section", required=True)
    ap.add_argument("--roi", help="x y w h，原图像素；不给则从 --coarse 的格子算")
    ap.add_argument("--coarse", help="本区段 coarse XML，用它的 100px 格子直接定 ROI")
    ap.add_argument("--allow-band", action="store_true",
                    help="主观题允许线带候选；必须再经每页整页确认，不能直接进转录")
    ap.add_argument("--cols", type=int, help="选择题答案区的列数，由整页确认给出")
    ap.add_argument("--rows", type=int, help="选择题答案区的行数，由整页确认给出")
    args = ap.parse_args()
    if args.section != "choice" and not args.allow_band:
        raise SystemExit(
            "主观题线带只是候选，必须加 --allow-band，并在整页确认后使用；"
            "直接拿它当最终逐空框会出重复整段。")
    run = find_batch_dir(args.batch)
    image = Path(args.image)
    if not image.is_absolute():
        image = Path.cwd() / image
    paper = etree.parse(str(args.paper)).getroot()
    qno = args.section
    blanks = []
    for q in paper.findall("items/question"):
        is_choice = (q.get("type") == "choice") or bool(q.findall("option"))
        if args.section == "choice" and is_choice:
            blanks += [b.get("id") for b in q.findall("blank")]
        elif args.section != "choice" and q.get("no") == qno:
            blanks += [b.get("id") for b in q.findall("blank")]
    if not blanks:
        raise SystemExit(f"paper.xml 里没有区段 {args.section} 的空")
    im = ImageOps.exif_transpose(Image.open(image)).convert("RGB")
    if args.roi:
        x, y, w, h = [int(v) for v in args.roi.split()]
    elif args.coarse:
        croot = etree.parse(str(args.coarse)).getroot()
        cit = croot.find("items/item")
        if cit is None:
            raise SystemExit("coarse 里没有 item")
        c0, r0, c1, r1 = [int(v) for v in (cit.get("grid") or "").split()]
        step = max(1, int(cit.get("grid_step") or 100))
        x, y = c0 * step, r0 * step
        w, h = (c1 - c0 + 1) * step, (r1 - r0 + 1) * step
    else:
        raise SystemExit("需要 --roi 或 --coarse")
    roi = im.crop((x, y, x + w, y + h))
    out = run / "02-scan" / args.student / "blocks" / args.section
    out.mkdir(parents=True, exist_ok=True)
    items = []
    if args.section == "choice":
        if not (args.cols and args.rows):
            raise SystemExit("选择题需要 --cols/--rows，由整页确认给出；不能写死 4×4")
        cols, rows = args.cols, args.rows
        for col in range(cols):
            for row in range(rows):
                idx = col * rows + row
                if idx >= len(blanks):
                    break
                x0 = x + round(col * w / cols) + 4
                y0 = y + round(row * h / rows) + 3
                x1 = x + round((col + 1) * w / cols) - 4
                y1 = y + round((row + 1) * h / rows) - 3
                crop = trim_white(im.crop((x0, y0, x1, y1)), pad=4)
                name = f"q{idx + 1:02d}.png"
                crop.save(out / name)
                items.append({"id": f"p{args.page}-{args.section}-{idx + 1:02d}",
                              "blank": blanks[idx], "crop": str((out / name).relative_to(run)),
                              "grid": f"{x0 // 5} {y0 // 5} {(x1 - 1) // 5} {(y1 - 1) // 5}",
                              "lines": 1})
    else:
        bands = rows_of(roi)
        if len(bands) < len(blanks):
            # 同一行多空：按剩余空数均分该行宽度
            bands = bands or [(0, h - 1)]
        for i, blank in enumerate(blanks):
            b = bands[min(i, len(bands) - 1)]
            y0, y1 = y + b[0], y + b[1]
            x0, x1 = x, x + w
            crop = trim_white(im.crop((x0, y0, x1, y1)), pad=6)
            name = f"{blank.replace('(', '_').replace(')', '').replace('①','1').replace('②','2').replace('③','3').replace('④','4')}.png"
            crop.save(out / name)
            items.append({"id": f"p{args.page}-{blank}", "blank": blank,
                          "crop": str((out / name).relative_to(run)),
                          "grid": f"{x0 // 5} {y0 // 5} {(x1 - 1) // 5} {(y1 - 1) // 5}",
                          "lines": 1})
    src = str(image).replace("\\", "/")
    write_xml(run, args.student, args.page, args.section, image, items, src)
    print(f"{args.student} p{args.page} {args.section}: {len(items)} 块")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
