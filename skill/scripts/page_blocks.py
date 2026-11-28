"""把 OCR 行变成子空候选、题块与空号清单，供 02 逐块读数使用。

模型不参与定位：子空候选来自 OCR 标签行，题块边界来自 OCR 题号行，
空号清单来自 paper.xml。脚本只做确定性解析与裁图；候选不写跨页坐标。

用法：

```bash
python skill/scripts/page_blocks.py --batch 工作区/批次/<卷面标识> --student <学生> --page 1 \
  --image data/答题情况/2025/<学生>/1.jpg \
  --ocr 工作区/批次/<卷面标识>/02-scan/<学生>/ocr-p1/ocr.json \
  --regions 工作区/批次/<卷面标识>/02-scan/<学生>/layout-p1/regions.json \
  --paper 工作区/批次/<卷面标识>/01-paper/paper.xml \
  --out 工作区/批次/<卷面标识>/02-scan/<学生>/blocks-p1
```

产出：`checklist-p1.json`（含 `subblanks`、`items`、`crosscheck`）、`blocks.json`、`blocks/q<题号>.png`。
退出码：0 成功；2 找不到题号或清单为空；3 OCR/Layout regions 缺失。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from PIL import Image, ImageOps

CIRCLED = {chr(0x2460 + i): str(i + 1) for i in range(10)}  # ①..⑩
CIRCLED.update({chr(0x2474 + i): str(i + 1) for i in range(1, 10)})  # ⑴..
CIRCLED_CHARS = set(CIRCLED)


def norm(s: str) -> str:
    """全角转半角，但保留圈号；NFKC 会把 ① 变成 1，标签解析就废了。"""
    out = []
    for ch in s or "":
        out.append(ch if ch in CIRCLED_CHARS else unicodedata.normalize("NFKC", ch))
    return re.sub(r"\s+", "", "".join(out))


def sub_of(blank_id: str) -> str | None:
    m = re.search(r"\((\d+)\)", blank_id)
    return m.group(1) if m else None


def parse_header(text: str) -> tuple[str, bool] | None:
    t = norm(text)
    if re.search(r"答题前|作答选择题|非选择题必须|考生必须|考试结束后|姓名|考生号|考场号|座位号", t):
        return None
    m = re.match(r"^续\s*(\d{1,2})$", t)
    if m:
        return m.group(1), True
    m = re.match(r"^(\d{1,2})\s*[.．、]{1,2}\s*(?:[（(]\s*(\d+)\s*分\s*[）)])?", t)
    if not m:
        return None
    no = m.group(1)
    # 题号行必须带“分”，或者是只有题号/括号分值的短行；避免把正文里的 1. 2. 当题号。
    if "分" in t or len(t) <= 12:
        return no, False
    return None


def parse_label(text: str) -> tuple[str | None, str | None, str] | None:
    """返回 (小问号, 圈号, 标签后的文本)。"""
    t = norm(text)
    m = re.match(r"^[（(](\d{1,2})[）)]\s*([①-⑩])?", t)
    if m:
        return m.group(1), m.group(2), t[m.end():]
    m = re.match(r"^([①-⑩])", t)
    if m:
        return None, m.group(1), t[m.end():]
    return None


def strip_rest(rest: str) -> str:
    return rest.strip(" _＿.,，。;；:：、-—")


def load_paper(path: Path) -> dict[str, dict]:
    from lxml import etree

    root = etree.parse(str(path)).getroot()
    out = {}
    for q in root.findall("items/question"):
        no = q.get("no")
        out[no] = {
            "no": no,
            "type": q.get("type") or "",
            "points": q.get("points") or "",
            "page": q.get("page") or "",
            "blanks": [{
                "id": b.get("id"),
                "prompt": b.get("prompt") or "",
                "points": b.get("points") or "",
                "topic": b.get("topic") or "",
                "kind": b.get("kind") or "",
            } for b in q.findall("blank")],
        }
    return out


def load_ocr(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def load_layout(path: Path) -> list[dict]:
    """兼容 page_layout.py 的 {images:[{regions:[]}]} 与裸 regions 列表。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return data
    images = data.get("images") or []
    if images:
        return images[0].get("regions") or []
    return data.get("regions") or []


def area(box) -> float:
    x0, y0, x1, y1 = [float(v) for v in box]
    return max(0.0, x1 - x0) * max(0.0, y1 - y0)


def intersect(a, b) -> float:
    x0 = max(float(a[0]), float(b[0]))
    y0 = max(float(a[1]), float(b[1]))
    x1 = min(float(a[2]), float(b[2]))
    y1 = min(float(a[3]), float(b[3]))
    return max(0.0, x1 - x0) * max(0.0, y1 - y0)


def center_in(inner, outer) -> bool:
    cx = (float(inner[0]) + float(inner[2])) / 2
    cy = (float(inner[1]) + float(inner[3])) / 2
    return float(outer[0]) <= cx <= float(outer[2]) and float(outer[1]) <= cy <= float(outer[3])


def crop_block(img: Image.Image, y0: int, y1: int, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    img.crop((0, max(0, y0), img.width, min(img.height, y1))).save(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch", default="", help="批次目录或批次名；不给就用工作区里唯一的批次")
    ap.add_argument("--student", required=True)
    ap.add_argument("--page", type=int, required=True)
    ap.add_argument("--image", required=True)
    ap.add_argument("--ocr", required=True, help="OCR JSON；02 默认必须先用 ocr_page.py")
    ap.add_argument("--regions", required=True, help="MinerU Layout regions.json；用于题块/图表交叉验证")
    ap.add_argument("--paper", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--questions", default="", help="只处理这些题号，逗号分隔；默认按 OCR 题号")
    ap.add_argument("--margin", type=int, default=8)
    ap.add_argument("--no-crop", action="store_true")
    args = ap.parse_args()

    from lxml import etree  # noqa: F401  (load_paper 内部用)

    warnings: list[str] = []
    paper = load_paper(Path(args.paper))
    img = ImageOps.exif_transpose(Image.open(args.image)).convert("RGB")
    width, height = img.size
    ocr_path = Path(args.ocr)
    if not ocr_path.is_absolute():
        ocr_path = (Path.cwd() / ocr_path).resolve()
    if not ocr_path.is_file():
        print(f"[page_blocks] OCR 不存在：{ocr_path}；02 必须先跑 ocr_page.py，不能跳过", file=sys.stderr)
        return 3
    ocr = load_ocr(ocr_path)
    lines = sorted(ocr.get("lines") or [], key=lambda x: (x["bbox"][1], x["bbox"][0]))
    layout_regions = []
    reg_path = Path(args.regions)
    if not reg_path.is_absolute():
        reg_path = (Path.cwd() / reg_path).resolve()
    if not reg_path.is_file():
        print(f"[page_blocks] Layout regions 不存在：{reg_path}；02 必须先跑 page_layout.py detect", file=sys.stderr)
        return 3
    layout_regions = load_layout(reg_path)
    if not layout_regions:
        print(f"[page_blocks] Layout regions 为空：{reg_path}", file=sys.stderr)
        return 2

    # 1) 题号行
    headers = []
    for ln in lines:
        parsed = parse_header(ln.get("text") or "")
        if parsed:
            no, cont = parsed
            headers.append({"no": no, "cont": cont, "y0": ln["bbox"][1], "text": ln.get("text")})
    # 去掉同一题号的重复标题，保留第一次
    dedup = []
    for h in headers:
        if dedup and dedup[-1]["no"] == h["no"]:
            continue
        dedup.append(h)
    headers = dedup

    wanted = {x.strip() for x in args.questions.split(",") if x.strip()}
    if wanted:
        headers = [h for h in headers if h["no"] in wanted]

    # 2) 题块边界；没有题号行就停，不跳过 OCR
    blocks = []
    if not headers:
        print("[page_blocks] 没找到题号行；检查 OCR 是否覆盖本页题号，不能跳过 OCR", file=sys.stderr)
        return 2
    for i, h in enumerate(headers):
        y0 = max(0, h["y0"] - args.margin)
        y1 = (headers[i + 1]["y0"] - args.margin) if i + 1 < len(headers) else height
        if y1 - y0 < 20:
            continue
        blocks.append({"no": h["no"], "cont": h["cont"], "y0": y0, "y1": y1,
                       "header": h["text"]})

    # 3) 选择题块：页面上有“选择题”标题，且 paper 有选择题
    choice_qs = [q for q in paper.values() if q["type"] == "choice"]
    choice_block = None
    if choice_qs:
        for ln in lines:
            if "选择题" in (ln.get("text") or ""):
                y0 = max(0, ln["bbox"][1] - args.margin)
                y1 = headers[0]["y0"] - args.margin if headers else height
                if y1 - y0 > 40:
                    choice_block = {"no": "choice", "cont": False, "y0": y0, "y1": y1,
                                    "header": ln.get("text")}
                break

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    fig_dir = out / "blocks"
    if not args.no_crop:
        if choice_block:
            crop_block(img, choice_block["y0"], choice_block["y1"], fig_dir / "choice.png")
        for b in blocks:
            crop_block(img, b["y0"], b["y1"], fig_dir / f"q{b['no']}.png")

    # 4) 每块的小问标签
    warnings: list[str] = []
    for b in blocks:
        seen_subs: list[str] = []
        labels = []
        last_sub = None
        for ln in lines:
            y = ln["bbox"][1]
            if not (b["y0"] <= y < b["y1"]):
                continue
            if parse_header(ln.get("text") or ""):
                continue
            parsed = parse_label(ln.get("text") or "")
            if not parsed:
                continue
            sub, item, rest = parsed
            if sub is None:
                sub = last_sub
            if sub:
                last_sub = sub
                if sub not in seen_subs:
                    seen_subs.append(sub)
            labels.append({"sub": sub, "item": item, "text": ln.get("text") or "",
                           "rest": strip_rest(rest), "bbox": ln["bbox"],
                           "score": ln.get("score")})
        b["seen_subs"] = seen_subs
        b["labels"] = labels

    # 5) 空号清单
    items = []
    labels_out = []
    covered: set[str] = set()
    if choice_block:
        for q in choice_qs:
            for bl in q["blanks"]:
                items.append({"id": bl["id"], "question": q["no"], "sub": None,
                              "prompt": bl["prompt"], "points": bl["points"],
                              "topic": bl["topic"], "kind": bl["kind"],
                              "block_key": "choice", "source": "choice"})
    for b in blocks:
        q = paper.get(b["no"])
        if not q:
            warnings.append(f"OCR 题号 {b['no']} 在 paper.xml 里不存在")
            continue
        for bl in q["blanks"]:
            sub = sub_of(bl["id"])
            # 只收这一页出现过的小问区间。区间内缺标签的小问仍然收（如 18(2)），
            # 区间外的（如 p1 上的 18(4)）不收。整题块也一样。
            if b["seen_subs"] and sub and sub.isdigit():
                subs = [int(x) for x in b["seen_subs"] if str(x).isdigit()]
                if subs and not (min(subs) <= int(sub) <= max(subs)):
                    continue
            items.append({"id": bl["id"], "question": q["no"], "sub": sub,
                          "prompt": bl["prompt"], "points": bl["points"],
                          "topic": bl["topic"], "kind": bl["kind"],
                          "block_key": f"q{q['no']}",
                          "source": "label" if sub in b["seen_subs"] else "inferred"})
            covered.add(bl["id"])
        # 标签候选
        for lab in b["labels"]:
            target = None
            for it in items:
                if it["question"] != b["no"] or it["sub"] != lab["sub"]:
                    continue
                if lab["item"]:
                    if lab["item"] in it["id"]:
                        target = it
                        break
                elif it["id"] not in [x.get("id") for x in labels_out]:
                    target = it
                    break
            if target is None:
                warnings.append(f"标签未匹配：{b['no']} {lab['text']}")
                continue
            if target["id"] in [x.get("id") for x in labels_out]:
                continue
            labels_out.append({
                "id": target["id"], "question": b["no"], "sub": target.get("sub"),
                "text": lab["text"], "rest": lab["rest"],
                "empty_candidate": lab["rest"] == "",
                "anchor_x": round((lab["bbox"][0] + lab["bbox"][2]) / 2, 1),
                "anchor_y": round((lab["bbox"][1] + lab["bbox"][3]) / 2, 1),
                "score": lab["score"],
            })

    # 6) 清单与标签合并
    by_label = {x["id"]: x for x in labels_out}
    for it in items:
        lab = by_label.get(it["id"])
        it["label_found"] = lab is not None
        it["ocr_text"] = lab["rest"] if lab else ""
        it["empty_candidate"] = bool(lab and lab["empty_candidate"])

    # 6b) Layout 交叉验证：只查题块覆盖与图表区域，不拿它定子空
    crosscheck = {"ok": None, "note": "未提供 Layout regions"}
    if layout_regions:
        text_labels = {"text", "title", "paragraph_title", "list", "abstract",
                       "content", "reference", "footnote"}
        graphic_labels = {"image", "table", "chart", "figure"}
        ignore_labels = {"header", "footer", "number", "header_image", "footer_image",
                         "seal", "doc_title"}
        all_blocks = ([choice_block] if choice_block else []) + blocks
        first_y = min((b["y0"] for b in all_blocks), default=0)
        last_y = max((b["y1"] for b in all_blocks), default=height)
        blocks_without = []
        for b in all_blocks:
            hit = False
            for r in layout_regions:
                if r.get("label") not in text_labels:
                    continue
                bbox = r.get("bbox") or [0, 0, 0, 0]
                if center_in(bbox, [0, b["y0"], width, b["y1"]]):
                    hit = True
                    break
                if area(bbox) and intersect(bbox, [0, b["y0"], width, b["y1"]]) / area(bbox) > 0.2:
                    hit = True
                    break
            if not hit:
                blocks_without.append(b["no"])
        uncovered, graphics, graphics_outside = [], [], []
        for r in layout_regions:
            label = r.get("label")
            if label in ignore_labels:
                continue
            bbox = r.get("bbox") or [0, 0, 0, 0]
            cy = (float(bbox[1]) + float(bbox[3])) / 2
            if cy < first_y or cy > last_y:
                continue
            host = None
            for b in all_blocks:
                if center_in(bbox, [0, b["y0"], width, b["y1"]]) or (
                        area(bbox) and intersect(bbox, [0, b["y0"], width, b["y1"]]) / area(bbox) > 0.2):
                    host = b["no"]
                    break
            if label in graphic_labels:
                if host:
                    graphics.append({"label": label, "block": host, "bbox": bbox})
                else:
                    graphics_outside.append({"label": label, "bbox": bbox})
            elif label in text_labels and host is None:
                uncovered.append({"label": label, "bbox": bbox})
        crosscheck = {
            "ok": not blocks_without and not uncovered and not graphics_outside,
            "layout_regions": len(layout_regions),
            "blocks_without_layout": blocks_without,
            "uncovered_layout_regions": uncovered,
            "graphic_regions": graphics,
            "graphics_outside_blocks": graphics_outside,
        }
        if blocks_without:
            warnings.append(f"题块没有 Layout 区域覆盖：{blocks_without}")
        if uncovered:
            warnings.append(f"{len(uncovered)} 个 Layout 文本区域不在任何题块内，可能漏题")
        if graphics_outside:
            warnings.append(f"{len(graphics_outside)} 个图表区域不在题块内")

    if not items:
        print("[page_blocks] 没有生成任何空号；检查 OCR 题号行或 paper.xml", file=sys.stderr)
        return 2

    payload = {
        "page": args.page,
        "student": args.student,
        "image": str(Path(args.image).resolve()),
        "size": {"width": width, "height": height},
        "choice_block": choice_block,
        "blocks": blocks,
        "items": items,
        "subblanks": labels_out,
        "labels": labels_out,
        "crosscheck": crosscheck,
        "warnings": warnings,
    }
    (out / f"checklist-p{args.page}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "blocks.json").write_text(
        json.dumps({"page": args.page, "blocks": blocks, "choice_block": choice_block},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[page_blocks] 题块 {len(blocks)} + 选择 {1 if choice_block else 0}，"
          f"空号 {len(items)}，子空候选 {len(labels_out)}，"
          f"Layout 交叉 {crosscheck.get('ok')} -> {out}")
    for w in warnings[:6]:
        print(f"  [提示] {w}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
