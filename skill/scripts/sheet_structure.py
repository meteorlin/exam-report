"""把模型对横带拼图的读数落成逐空块、裁剪图与三段 XML。

模型只读 `page-layout` 产出的 `bands-sheet.png`，输出 `read.json`（空号 → 横带号 + 文本），
不写任何像素坐标；本脚本按横带四至算框、裁图、写 XML。

用法：

```bash
python skill/scripts/sheet_structure.py --batch 工作区/批次/<卷面标识> --student <学生> --page 2 \
  --read 工作区/批次/<卷面标识>/work/read-<学生>-p2.json
```

`read.json` 格式：

```json
{
  "student": "学生A",
  "page": 2,
  "blanks": [
    {"id": "3(1)", "bands": ["B4"], "text": "B"},
    {"id": "3(2)①", "bands": ["B5"], "span": [0.0, 0.45], "text": "…"},
    {"id": "3(2)②", "bands": ["B5"], "span": [0.45, 1.0], "text": "…"},
    {"id": "3(3)", "bands": ["B6", "B7", "B8", "B9"], "figure": "F2",
     "kind": "drawing", "text": "", "empty": false},
    {"id": "4(1)", "bands": ["B13"], "span": [0.0, 0.5], "empty": true},
    {"id": "4(2)", "bands": ["B13"], "span": [0.5, 1.0], "text": "…"}
  ],
  "ignored": ["B1", "B2", "B3"],
  "notes": ["B5 内有 3(2)① 与 3(2)② 两行，用 span 切开"]
}
```

规则：

1. 每个空必须给 `bands`，可多条（多行作答、画图区）。
2. 一条带里有同一行的两个小问时，用 `span: [起, 止]`（0 到 1 的带内比例）切开。
3. 空答写 `"empty": true`，不要写“无”。
4. 没被任何空引用、也不是表格/画图的带写进 `ignored`。
5. 空白处没成带（极少数漏检）时，可以写 `"insert_between": ["B3", "B4"]`，脚本取两带之间的
   空白区补一条；`bands` 仍然必填，可写成 `["B3","B4"]` 表示跨这两带之间。
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path


def _ensure_deps() -> None:
    """主环境没有 numpy/lxml/Pillow 时，换版面引擎的 venv 解释器重跑自己。"""
    try:
        import lxml  # noqa: F401
        import numpy  # noqa: F401
        import PIL  # noqa: F401
    except Exception:  # noqa: BLE001
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import layout_paths as lp
        py = lp.venv_python()
        if not py.is_file():
            raise SystemExit("缺少 numpy/lxml/Pillow，且版面引擎未部署；先运行 layout_setup.py")
        raise SystemExit(subprocess.run(
            [str(py), str(Path(__file__).resolve()), *sys.argv[1:]]).returncode)


_ensure_deps()

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree  # noqa: E402
from PIL import Image, ImageDraw, ImageFont, ImageOps  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import find_batch_dir, log  # noqa: E402

CIRCLED = {"①": "1", "②": "2", "③": "3", "④": "4", "⑤": "5",
           "⑥": "6", "⑦": "7", "⑧": "8", "⑨": "9", "⑩": "10"}


def slug(blank: str) -> str:
    s = blank
    for k, v in CIRCLED.items():
        s = s.replace(k, v)
    return s.replace("(", "_").replace(")", "").replace("（", "_").replace("）", "")


def section_of(blank: str) -> str:
    m = re.match(r"^(\d+)", blank.strip())
    return m.group(1) if m else "other"


def band_key(ref) -> str:
    s = str(ref).strip().upper()
    return s if s.startswith("B") else f"B{int(ref)}"


def edge_touch(img: "Image.Image", bbox, ring: int = 3) -> list[str]:
    """判断这一块是不是把笔迹切在半路上。

    做法：在框外再取一圈 ring 像素，若框内贴边一行/列有墨，且框外相邻的一圈也有墨，
    说明笔画跨过框边继续走，框切到了字。横线、纸纹这类只在框内一条线上的墨，
    框外一圈是干净的，不会误报。
    """
    import numpy as np
    x0, y0, x1, y1 = [int(v) for v in bbox]
    if x1 - x0 < 4 or y1 - y0 < 4:
        return ["tiny"]
    ex0, ey0 = max(0, x0 - ring), max(0, y0 - ring)
    ex1, ey1 = min(img.width, x1 + ring), min(img.height, y1 + ring)
    a = np.asarray(img.crop((ex0, ey0, ex1, ey1)).convert("L")).astype(np.int16)
    bg = int(np.median(a))
    ink = (bg - a) > 40
    if not ink.any():
        return []
    # 框内区域在扩展图里的位置
    ix0, iy0 = x0 - ex0, y0 - ey0
    ix1, iy1 = ix0 + (x1 - x0), iy0 + (y1 - y0)
    out = []
    if iy0 > 0 and ink[iy0].any() and ink[:iy0].any():
        out.append("top")
    if iy1 < ink.shape[0] - 1 and ink[iy1 - 1].any() and ink[iy1:].any():
        out.append("bottom")
    if ix0 > 0 and ink[:, ix0].any() and ink[:, :ix0].any():
        out.append("left")
    if ix1 < ink.shape[1] - 1 and ink[:, ix1 - 1].any() and ink[:, ix1:].any():
        out.append("right")
    return out


INK_DELTA = 26             # 与纸底比，超过这个灰度差算墨迹
NONEMPTY_INK_MIN = 0.0015  # 记了作答、框里却几乎没有墨迹，多半是裁错框或按答案补写


def ink_profile(img: "Image.Image", bbox) -> dict:
    """框内墨迹总量，只回答“有没有墨”。

    **不找作答横线、不用横线定位或切分任何空**。空号与子空的边界来自版面横带
    与读数给的 grid；横线是纸面印刷，让它参与判断会把横线识别和子空切分一起带坏。
    空答不由这个数判定——空答是读数结果，靠两遍独立读数不一致与逐块回看小图兜住；
    脚本只兜另一个方向：记了作答，框里却一片空白。
    """
    import numpy as np
    x0, y0, x1, y1 = [int(v) for v in bbox]
    if x1 - x0 < 8 or y1 - y0 < 4:
        return {"ok": False}
    a = np.asarray(img.crop((x0, y0, x1, y1)).convert("L")).astype(np.int16)
    bg = int(np.median(a))
    ink = (bg - a) > INK_DELTA
    return {"ok": True, "ink_ratio": round(float(ink.mean()), 4),
            "w": a.shape[1], "h": a.shape[0]}


def trim_white(im: Image.Image, thresh: int = 215, pad: int = 10) -> Image.Image:
    import numpy as np
    g = im.convert("L")
    if thresh == 215:
        thresh = int(max(80, min(215, float(np.median(np.asarray(g))) - 30)))
    mask = g.point(lambda v: 255 if v < thresh else 0)
    bbox = mask.getbbox()
    if not bbox:
        return im
    x0, y0, x1, y1 = bbox
    if (x1 - x0) * (y1 - y0) < 300:
        return im
    return im.crop((max(0, x0 - pad), max(0, y0 - pad),
                    min(im.width, x1 + pad), min(im.height, y1 + pad)))


def resolve_source(src: str, run_dir: Path, layout_dir: Path) -> Path:
    p = Path(src)
    if p.is_absolute() and p.is_file():
        return p
    for base in (run_dir, layout_dir, Path.cwd(), Path.cwd().parent):
        cand = base / src
        if cand.is_file():
            return cand
    raise SystemExit(f"找不到源图: {src}")


def load_layout(run_dir: Path, student: str, page: int) -> tuple[Path, dict]:
    d = run_dir / "02-scan" / student / f"layout-p{page}"
    f = d / "bands.json"
    if not f.is_file():
        raise SystemExit(f"缺少横带清单 {f}；先跑 page_layout.py answer")
    return d, json.loads(f.read_text(encoding="utf-8"))


def band_box(blanks: dict, refs: list[str], span: list[float] | None,
             image_h: int, span_x: list[float] | None = None) -> tuple[int, int, int, int]:
    bands = [blanks[r] for r in refs]
    first, last = bands[0], bands[-1]
    t = float(span[0]) if span else 0.0
    b = float(span[1]) if span else 1.0
    hf = max(1, first["y1"] - first["y0"] + 1)
    hl = max(1, last["y1"] - last["y0"] + 1)
    y0 = first.get("crop_top", first["y0"]) if t <= 0 else first["y0"] + int(t * hf)
    y1 = min(image_h - 1, last["y1"] + 8) if b >= 1 else last["y0"] + int(b * hl)
    xa = min(b["x0"] for b in bands)
    xb = max(b["x1"] for b in bands)
    if span_x:
        width = max(1, xb - xa)
        x0 = xa + int(float(span_x[0]) * width)
        x1 = xa + int(float(span_x[1]) * width)
        return x0, y0, max(x0 + 2, x1), y1
    return xa, y0, xb, y1


def write_coarse(run_dir: Path, student: str, page: int, source: str, section: str,
                 boxes: list[tuple[int, int, int, int]]) -> None:
    d = run_dir / "02-scan" / student
    d.mkdir(parents=True, exist_ok=True)
    cid = f"p{page}-{section}-layout"
    x0 = min(b[0] for b in boxes)
    y0 = min(b[1] for b in boxes)
    x1 = max(b[2] for b in boxes)
    y1 = max(b[3] for b in boxes)
    root = etree.Element("result", schema="coarse_partition", version="1")
    etree.SubElement(root, "meta", page=str(page), source=source, student=student)
    items = etree.SubElement(root, "items")
    etree.SubElement(items, "item", id=cid, type="work", topic=section,
                     grid=f"{x0} {y0} {x1 - 1} {y1 - 1}", grid_step="1")
    notes = etree.SubElement(root, "notes")
    etree.SubElement(notes, "note").text = (
        f"{section} 区段：版面横带并集，覆盖 {len(boxes)} 个空；grid_step=1 即原图像素")
    (d / f"coarse-part-{section}-p{page}.xml").write_bytes(
        etree.tostring(root, pretty_print=True, encoding="UTF-8", xml_declaration=True))


def write_refine(run_dir: Path, student: str, page: int, source: str, section: str,
                 items: list[dict]) -> None:
    d = run_dir / "02-scan" / student
    cid = f"p{page}-{section}-layout"
    root = etree.Element("result", schema="refine", version="1")
    etree.SubElement(root, "meta", page=str(page), source=source, student=student)
    box = etree.SubElement(root, "items")
    for it in items:
        x0, y0, x1, y1 = it["bbox"]
        etree.SubElement(
            box, "item", id=f"p{page}-{slug(it['id'])}", parent=cid, type="work",
            crop=it["crop"], blank=it["id"], grid=f"{x0} {y0} {x1 - 1} {y1 - 1}",
            grid_step="1", lines=str(it["lines"]), snap="false")
    notes = etree.SubElement(root, "notes")
    etree.SubElement(notes, "note", ref=cid).text = (
        f"{section} 区段：横带读数落库，格子由版面横带换算为原图像素（grid_step=1）")
    (d / f"refine-part-{section}-p{page}.xml").write_bytes(
        etree.tostring(root, pretty_print=True, encoding="UTF-8", xml_declaration=True))


def write_transcribe(run_dir: Path, student: str, page: int, section: str,
                     items: list[dict], notes: list[str]) -> None:
    d = run_dir / "02-scan" / student
    root = etree.Element("result", schema="transcribe", version="1")
    etree.SubElement(root, "meta", {"page": str(page), "student": student,
                                    "pass": "1", "blocks": str(len(items))})
    box = etree.SubElement(root, "items")
    for it in items:
        # id 用块 id（p<页>-<空号 slug>），与 refine 的块 id 一致；报告按块 id 取作答，
        # 空号放 blank 属性。两者混用会让 build_report 查不到文本、每张卡都显示「空答」。
        el = etree.SubElement(box, "item", id=f"p{page}-{slug(it['id'])}", blank=it["id"])
        text = etree.SubElement(el, "text")
        if it["empty"]:
            text.set("empty", "true")
        else:
            text.text = it["text"]
        for flag in it.get("flags", []):
            etree.SubElement(el, "flag", kind=flag).text = it.get("note", "")
    nt = etree.SubElement(root, "notes")
    for n in notes:
        etree.SubElement(nt, "note").text = n
    # 文件名带页号：同一题号跨两页作答时，按题号命名的区段文件会互相覆盖
    (d / f"transcribe-section-{section}-p{page}.xml").write_bytes(
        etree.tostring(root, pretty_print=True, encoding="UTF-8", xml_declaration=True))


def cjk_font(size: int = 13):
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


def make_sheet(img: Image.Image, items: list[dict], out_path: Path, scale: float = 2.0,
               per_page: int = 6) -> list[Path]:
    """逐块回看用的拼图：默认放大到 2 倍，每张最多 6 块，分页出图。

    1.2 倍时手写字高不到 10 像素，划改、涂改、连笔根本分不出来，回看等于没看；
    单张塞满一页块数会把图撑到被裁掉，所以按页拆开。放大只用于回看，
    不改 blocks/ 里落库的裁图。
    """
    f = cjk_font(14)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    groups = [items[i:i + per_page] for i in range(0, len(items), per_page)] or [[]]
    for gi, group in enumerate(groups, 1):
        width = max([int((it["bbox"][2] - it["bbox"][0]) * scale) for it in group] or [600]) + 130
        height = sum(int((it["bbox"][3] - it["bbox"][1]) * scale) + 30 for it in group) + 10
        sheet = Image.new("RGB", (max(600, width), height), "white")
        d = ImageDraw.Draw(sheet)
        y = 5
        for it in group:
            x0, y0, x1, y1 = it["bbox"]
            # 四周留一圈上下文，再把框线画出来：字被切在框外一眼就能看见
            m = 8
            cx0, cy0 = max(0, x0 - m), max(0, y0 - m)
            cx1, cy1 = min(img.width, x1 + m), min(img.height, y1 + m)
            crop = img.crop((cx0, cy0, cx1, cy1)).convert("RGB")
            crop = crop.resize((int(crop.width * scale), int(crop.height * scale)),
                               Image.LANCZOS)
            cd = ImageDraw.Draw(crop)
            bx0, by0 = int((x0 - cx0) * scale), int((y0 - cy0) * scale)
            bx1, by1 = int((x1 - cx0) * scale) - 1, int((y1 - cy0) * scale) - 1
            cd.rectangle((bx0, by0, bx1, by1), outline=(210, 0, 0), width=1)
            label = it["id"] + ("（空）" if it["empty"] else "")
            d.text((4, y + 2), label, fill=(0, 0, 150), font=f)
            sheet.paste(crop, (126, y))
            d.line((0, y - 2, sheet.width, y - 2), fill=(220, 220, 220))
            y += crop.height + 30
        target = out_path if len(groups) == 1 else out_path.with_name(
            f"{out_path.stem}-{gi}{out_path.suffix}")
        sheet.save(target)
        written.append(target)
    return written


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch", default="", help="批次目录或批次名；不给就用工作区里唯一的批次")
    ap.add_argument("--student", required=True)
    ap.add_argument("--page", type=int, required=True)
    ap.add_argument("--read", required=True)
    ap.add_argument("--read2",
                    help="第二遍独立读数的 read JSON（同页、同空号，只有 text/empty）；"
                         "给了才写 pass1-vs-pass2 的复核记录")
    ap.add_argument("--source", help="答题卡原图；默认取 bands.json 里的 source")
    ap.add_argument("--edge-report", action="store_true",
                    help="把疑似切边的块列出来；噪声偏高，只作参考")
    args = ap.parse_args()

    t0 = time.perf_counter()
    run_dir = find_batch_dir(args.batch)
    layout_dir, layout = load_layout(run_dir, args.student, args.page)
    read_path = Path(args.read)
    if not read_path.is_absolute():
        read_path = run_dir / args.read if (run_dir / args.read).is_file() else read_path
    read = json.loads(read_path.read_text(encoding="utf-8-sig"))
    pass2: dict[str, dict] = {}
    if args.read2:
        p2_path = Path(args.read2)
        if not p2_path.is_absolute():
            p2_path = run_dir / args.read2 if (run_dir / args.read2).is_file() else p2_path
        if not p2_path.is_file():
            raise SystemExit(f"找不到第二遍读数 {p2_path}")
        for raw2 in json.loads(p2_path.read_text(encoding="utf-8-sig")).get("blanks", []):
            bid2 = str(raw2.get("id") or "").strip()
            if bid2:
                t2 = str(raw2.get("text") or "")
                empty2 = raw2.get("empty")
                if empty2 is None:
                    empty2 = not t2.strip() and (raw2.get("kind") != "drawing")
                pass2[bid2] = {"text": "" if empty2 else t2, "empty": bool(empty2)}
        log(run_dir, f"[sheet] {args.student} p{args.page} 载入第二遍读数 {len(pass2)} 空")

    source = args.source or layout.get("source")
    src = resolve_source(source, run_dir, layout_dir)
    img = ImageOps.exif_transpose(Image.open(src)).convert("RGB")

    bands = {b["id"]: b for b in layout["bands"]}
    figures = {f["id"]: f for f in layout.get("figures", [])}
    problems: list[str] = []
    used: set[str] = set()
    items: list[dict] = []

    # 每条横带被多少个空引用：一条带上有多个子空时，按带内比例切会随学生的墨迹范围漂移
    band_use: dict[str, int] = {}
    for raw0 in read.get("blanks", []):
        for r0 in raw0.get("bands", []) or []:
            k0 = band_key(r0)
            band_use[k0] = band_use.get(k0, 0) + 1

    for raw in read.get("blanks", []):
        bid = str(raw.get("id") or "").strip()
        if not bid:
            problems.append("有一条空缺少 id")
            continue
        kind = raw.get("kind") or ("drawing" if raw.get("figure") else "work")
        fig = raw.get("figure")
        if fig and fig not in figures:
            problems.append(f"{bid}: 引用了不存在的图形块 {fig}")
            continue
        refs = [band_key(r) for r in raw.get("bands", [])]
        shared = [r for r in refs if band_use.get(r, 0) > 1]
        if shared and not fig and not raw.get("grid") and not raw.get("regions"):
            problems.append(
                f"{bid}: 横带 {'、'.join(shared)} 上不止这一个空，必须给 grid；"
                f"用 span_x 按带内比例切会跟着墨迹范围漂移（同一行在不同学生身上切出不同框）")
            continue
        if not fig and not raw.get("grid") and not raw.get("regions"):
            problems.append(
                f"{bid}: 缺 grid 或 regions。框由读数环节看过小图后给定，"
                f"横带只作定位参考，不参与裁框")
            continue
        missing = [r for r in refs if r not in bands]
        if missing:
            problems.append(f"{bid}: 引用了不存在的横带 {missing}")
            continue
        span = raw.get("span")
        if span is not None:
            if (not isinstance(span, list) or len(span) != 2
                    or not (0 <= float(span[0]) < float(span[1]) <= 1)):
                problems.append(f"{bid}: span 必须是 [起,止]，0 <= 起 < 止 <= 1")
                continue
        span_x = raw.get("span_x")
        if span_x is not None:
            if (not isinstance(span_x, list) or len(span_x) != 2
                    or not (0 <= float(span_x[0]) < float(span_x[1]) <= 1)):
                problems.append(f"{bid}: span_x 必须是 [起,止]，0 <= 起 < 止 <= 1")
                continue
        reg_refs = raw.get("regions")
        ins = raw.get("insert_between")
        if reg_refs:
            if not isinstance(reg_refs, list) or not reg_refs:
                problems.append(f"{bid}: regions 必须是非空列表，元素是 R1..Rn")
                continue
            pool = {r["id"]: r for r in layout.get("regions", [])}
            miss = [r for r in reg_refs if r not in pool]
            if miss:
                problems.append(f"{bid}: 引用了不存在的版面区域 {miss}")
                continue
            bx = [pool[r]["pad_bbox"] for r in reg_refs]
            rx0 = min(v[0] for v in bx)
            ry0 = min(v[1] for v in bx)
            rx1 = max(v[2] for v in bx)
            ry1 = max(v[3] for v in bx)
            rr = max(1, ry1 - ry0)
            rw = max(1, rx1 - rx0)
            if span:
                ry0, ry1 = ry0 + int(float(span[0]) * rr), ry0 + int(float(span[1]) * rr)
            if span_x:
                rx0, rx1 = rx0 + int(float(span_x[0]) * rw), rx0 + int(float(span_x[1]) * rw)
            bbox = (max(0, rx0), max(0, ry0), min(img.width, rx1), min(img.height, ry1))
        elif False and ins is not None:
            if (not isinstance(ins, list) or len(ins) != 2):
                problems.append(f"{bid}: insert_between 必须是 [上一带, 下一带]")
                continue
            a, b = band_key(ins[0]), band_key(ins[1])
            if a not in bands or b not in bands:
                problems.append(f"{bid}: insert_between 引用了不存在的横带 {ins}")
                continue
            aa, bb = bands[a], bands[b]
            y0 = aa["y1"] + 2
            y1 = max(y0 + 8, bb["y0"] - 2)
            xa = min(aa["x0"], bb["x0"])
            xb = max(aa["x1"], bb["x1"])
            if span_x:
                width = max(1, xb - xa)
                x0 = xa + int(float(span_x[0]) * width)
                x1 = xa + int(float(span_x[1]) * width)
                xa, xb = x0, max(x0 + 2, x1)
            bbox = (xa, y0, xb, y1)
        elif fig:
            bbox = tuple(figures[fig]["bbox"])
        else:
            bbox = tuple(figures[fig]["bbox"]) if fig else (0, 0, 1, 1)
        g = raw.get("grid")
        if g is not None:
            # 模型看过小块后可以直接给绝对像素框；横带与 MinerU 的框只作起点
            if not (isinstance(g, list) and len(g) == 4
                    and all(isinstance(v, (int, float)) for v in g)):
                problems.append(f"{bid}: grid 必须是 [x0, y0, x1, y1] 四个像素值")
                continue
            gx0, gy0, gx1, gy1 = [int(v) for v in g]
            bbox = (max(0, min(gx0, gx1)), max(0, min(gy0, gy1)),
                    min(img.width, max(gx0, gx1)), min(img.height, max(gy0, gy1)))
        pad = raw.get("pad")
        if pad is not None:
            if not (isinstance(pad, list) and len(pad) == 4
                    and all(isinstance(v, (int, float)) for v in pad)):
                problems.append(f"{bid}: pad 必须是 [左, 上, 右, 下] 四个像素值，正值向外扩")
                continue
            x0, y0, x1, y1 = [int(v) for v in bbox]
            bbox = (max(0, x0 - int(pad[0])), max(0, y0 - int(pad[1])),
                    min(img.width, x1 + int(pad[2])), min(img.height, y1 + int(pad[3])))
        edges = [] if fig else edge_touch(img, bbox)
        text = str(raw.get("text") or "")
        if raw.get("empty") is not None:
            empty = bool(raw["empty"])
        else:
            empty = (not text.strip()) and kind != "drawing"

        # 墨迹只兜一个方向：记了作答却一片空白。空答不在这里判——那是读数的事，
        # 由两遍独立读数不一致与逐块回看小图兜。任何横线都不参与定位、切分与判空。
        stats = {"ok": False} if (fig or kind == "drawing") else ink_profile(img, bbox)
        auto_flags: list[str] = []
        auto_note = ""
        if stats.get("ok") and (not empty) and kind != "drawing":
            if stats["ink_ratio"] < NONEMPTY_INK_MIN:
                problems.append(
                    f"{bid}: 记了作答「{text[:20]}」，但框内几乎没有墨迹"
                    f"（{stats['ink_ratio']:.4f}）。核对是否裁错框或凭答案补写")

        # 第二遍独立读数：两遍文本不一致的块一律进待裁决，不静默选一个
        p2 = pass2.get(bid)
        if p2 is not None:
            from common import norm_text
            same = (p2["empty"] == empty) and (
                (p2["empty"] and empty) or norm_text(p2["text"]) == norm_text(text))
            if not same and "ambiguous" not in auto_flags:
                auto_flags.append("ambiguous")
                shown = lambda x: x if x else "（空）"
                auto_note = (f"两遍读法不同：pass1「{shown(text[:30])}」/ "
                             f"pass2「{shown(p2['text'][:30])}」，回看小图裁一次")
        if kind == "drawing" and not empty and not text.strip():
            # 画图空没有文字转录，留空会让报告把学生作答显示成「空答」
            text = "（绘图，见答题卡截图）"
        items.append({
            "id": bid,
            "section": str(raw.get("section") or section_of(bid)),
            "bands": refs,
            "span": span,
            "span_x": span_x,
            "bbox": list(bbox),
            "text": "" if empty else text,
            "empty": empty,
            "kind": kind,
            "figure": fig,
            "flags": list(raw.get("flags") or []) + auto_flags,
            "note": str(raw.get("note") or "") or auto_note,
            "ink": stats,
            "pass2": (pass2.get(bid) or {}).get("text", "") if bid in pass2 else None,
            "lines": max(1, len(refs)),
            "crop": "",
            "edge": edges,
        })
        used.update(refs)

    ignored = {band_key(r) for r in read.get("ignored", [])}
    # 框不再由横带产生时，横带只作定位参考，不参与「未分配」判定
    unassigned = [] if not used else [b for b in bands if b not in used and b not in ignored]
    if unassigned:
        problems.append(f"有横带既未分配也未 ignored: {', '.join(unassigned)}")

    # 重号
    seen = set()
    for it in items:
        if it["id"] in seen:
            problems.append(f"空号重复: {it['id']}")
        seen.add(it["id"])

    # 落图与 XML
    sections: dict[str, list[dict]] = {}
    for it in items:
        sections.setdefault(it["section"], []).append(it)
    all_crops = []
    for section, group in sections.items():
        for it in group:
            x0, y0, x1, y1 = it["bbox"]
            crop = trim_white(img.crop((x0, y0, x1, y1)), pad=10)
            rel = f"02-scan/{args.student}/blocks/{section}/{slug(it['id'])}.png"
            target = run_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            crop.save(target)
            it["crop"] = rel
            all_crops.append(it)
            if min(crop.width, crop.height) < 10:
                problems.append(f"{it['id']}: 裁图过小 {crop.width}x{crop.height}")
        write_coarse(run_dir, args.student, args.page, src.as_posix(), section,
                     [it["bbox"] for it in group])
        write_refine(run_dir, args.student, args.page, src.as_posix(), section, group)
        write_transcribe(run_dir, args.student, args.page, section, group,
                         [str(n) for n in read.get("notes", [])])

    # 逐空小图映射：报告逐空取证直接读这个文件，不再需要 crop.py parts
    parts_path = run_dir / "02-scan" / args.student / "parts.json"
    parts = {}
    if parts_path.exists():
        try:
            parts = json.loads(parts_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            parts = {}
    for it in items:
        parts[it["id"]] = it["crop"]
    parts_path.write_text(json.dumps(parts, ensure_ascii=False, indent=2), encoding="utf-8")

    # 结构化清单
    out = {
        "version": 1,
        "student": args.student,
        "page": args.page,
        "source": src.as_posix(),
        "image_size": layout["image_size"],
        "layout": layout.get("layout", {}),
        "pass2_compared": bool(pass2),
        "pass2_missing": sorted(set(x["id"] for x in items) - set(pass2)) if pass2 else [],
        "counts": {
            "blanks": len(items),
            "empty": sum(1 for it in items if it["empty"]),
            "sections": len(sections),
            "bands": len(bands),
            "ignored": len(ignored),
            "auto_flag": sum(1 for it in items if it["flags"]),
        },
        "sections": {k: [it["id"] for it in v] for k, v in sections.items()},
        "blanks": [
            {k: it[k] for k in ("id", "section", "bands", "span", "span_x", "bbox", "text",
                                "empty", "kind", "figure", "flags", "note", "crop", "edge",
                                "ink", "pass2")}
            for it in items
        ],
        "notes": list(read.get("notes", [])),
    }
    (layout_dir / "blanks.json").write_text(json.dumps(out, ensure_ascii=False, indent=2),
                                            encoding="utf-8")
    read_copy = layout_dir / "read.json"
    read_copy.write_text(json.dumps(read, ensure_ascii=False, indent=2), encoding="utf-8")
    sheets = make_sheet(img, all_crops, run_dir / "work" / "sheets" /
                        f"{args.student}-p{args.page}-blanks.png")
    out["review_sheets"] = [str(p.relative_to(run_dir)).replace("\\", "/") for p in sheets]
    (layout_dir / "blanks.json").write_text(json.dumps(out, ensure_ascii=False, indent=2),
                                            encoding="utf-8")
    log(run_dir, f"[sheet] {args.student} p{args.page}: {len(items)} 空 "
                 f"（空答 {out['counts']['empty']}），{len(sections)} 区段，"
                 f"回看拼图 {len(sheets)} 张（2 倍），{time.perf_counter() - t0:.2f}s")
    edged = [f"{it['id']}({','.join(it['edge'])})" for it in items if it.get("edge") and it["edge"] != ["tiny"]]
    if edged and args.edge_report:
        print(f"[贴边] {args.student} p{args.page}: {len(edged)} 块 → {'、'.join(edged)}",
              file=sys.stderr)
    print(f"{args.student} p{args.page}: {len(items)} 空，空答 {out['counts']['empty']}，"
          f"区段 {sorted(sections)}")
    for p in problems:
        print(f"[阻断] {p}", file=sys.stderr)
    return 2 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
