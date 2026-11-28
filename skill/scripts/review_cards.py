# -*- coding: utf-8 -*-
"""核对卡：一块一张，卡面只有这一块的图，候选文本放在 cards.json 里。

输入预算是硬约束：基模的视觉输入在 1024 像素量级，画布做大只会被缩回去，
画在卡上的中文标注先糊掉。所以：

1. 一块一张卡，画布长边不超过 `--max-side`（默认 1000），不再拼多块；
2. 图块按比例铺满画布——小图放大、宽图按宽对齐，视觉预算全花在这一块上；
3. 卡面不写中文，只画定位十字；
4. 候选文本写进 `cards.json`，由提示词交给核对者，不挤占图像预算。

用法：

```bash
python skill/scripts/review_cards.py --batch 工作区/批次/<卷面标识> --student 学生乙 --page 2
# 把 cards.json 与各张卡交给空上下文 subagent（prompts/02b-verify-cards.md）
python skill/scripts/review_cards.py --batch 工作区/批次/<卷面标识> --student 学生乙 --page 2 --check
```
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from PIL import Image, ImageDraw, ImageOps  # noqa: E402

from common import find_batch_dir, log  # noqa: E402

VERDICTS = ("same", "fixed", "uncertain")
MAX_SIDE = 1000
SLUG = {"①": "1", "②": "2", "③": "3", "④": "4", "⑤": "5", "⑥": "6",
        "⑦": "7", "⑧": "8", "⑨": "9", "⑩": "10"}


def slug(blank: str) -> str:
    s = blank
    for k, v in SLUG.items():
        s = s.replace(k, v)
    return s.replace("(", "_").replace(")", "").replace("（", "_").replace("）", "")


def load_blocks(run_dir: Path, student: str, page: int) -> tuple[list[dict], Path]:
    bj = run_dir / "02-scan" / student / f"layout-p{page}" / "blanks.json"
    if not bj.is_file():
        raise SystemExit(f"缺 {bj}；先跑 sheet_structure.py")
    data = json.loads(bj.read_text(encoding="utf-8"))
    src = Path(data["source"])
    if not src.is_absolute():
        src = run_dir / src
    return data["blanks"], src


def fit(crop: Image.Image, max_side: int) -> Image.Image:
    """把一块铺进画布：长边对齐 max_side，短边按比例，最短 24 像素。"""
    w, h = crop.size
    scale = max_side / max(1, max(w, h))
    nw, nh = max(24, int(round(w * scale))), max(24, int(round(h * scale)))
    if nh > max_side:
        nw, nh = int(round(w * max_side / max(1, h))), max_side
    return crop.resize((nw, nh), Image.LANCZOS)


def build_cards(student: str, page: int, blocks: list[dict], src: Path, out_dir: Path,
                max_side: int, pad: int) -> dict:
    img = ImageOps.exif_transpose(Image.open(src)).convert("RGB")
    out_dir.mkdir(parents=True, exist_ok=True)
    index = {"student": student, "page": page, "max_side": max_side, "cards": []}
    for b in blocks:
        x0, y0, x1, y1 = [int(v) for v in b["bbox"]]
        crop = img.crop((max(0, x0 - pad), max(0, y0 - pad),
                         min(img.width, x1 + pad), min(img.height, y1 + pad)))
        pic = fit(crop, max_side)
        # 画布就是这一块本身，不加方形留白：留白会白占视觉预算
        m = 6
        canvas = Image.new("RGB", (pic.width + 2 * m, pic.height + 2 * m), "white")
        canvas.paste(pic, (m, m))
        name = f"{student}-p{page}-{slug(b['id'])}.png"
        canvas.save(out_dir / name)
        index["cards"].append({
            "id": b["id"],
            "card": f"work/cards/{name}",
            "candidate": "（空答）" if b.get("empty") else (b.get("text") or ""),
            "kind": b.get("kind") or "work",
            "bbox": [x0, y0, x1, y1],
            "pixels": [pic.width, pic.height],
        })
    return index


def write_template(path: Path, index: dict) -> None:
    rows = [{"id": c["id"], "candidate": c["candidate"], "verdict": "", "corrected": "",
             "note": ""} for c in index["cards"]]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "verifier": {"kind": "", "context": "", "id": ""},
        "blanks": rows}, ensure_ascii=False, indent=2), encoding="utf-8")


def check(path: Path, blocks: list[dict]) -> int:
    if not path.is_file():
        print(f"[阻断] 没有判定表 {path}", file=sys.stderr)
        return 2
    raw = json.loads(path.read_text(encoding="utf-8"))
    data = {r["id"]: r for r in raw.get("blanks", [])}
    bad: list[str] = []
    # 判定必须由空上下文核对者做：主链路已经看过候选、也参与过读数，自己判等于自证
    ver = raw.get("verifier") or {}
    if ver.get("kind") != "subagent" or ver.get("context") != "empty" or not ver.get("id"):
        bad.append("缺 verifier 或未被空上下文 subagent 核对"
                   "（要写 verifier.kind=subagent、context=empty、id=<agent id>）")
    for b in blocks:
        r = data.get(b["id"])
        if not r:
            bad.append(f"{b['id']}: 没有判定")
            continue
        v = (r.get("verdict") or "").strip()
        if v not in VERDICTS:
            bad.append(f"{b['id']}: verdict 必须是 {'/'.join(VERDICTS)}")
        elif v == "fixed" and "corrected" not in r:
            bad.append(f"{b['id']}: fixed 必须写 corrected")
    extra = [k for k in data if k not in {b["id"] for b in blocks}]
    if extra:
        bad.append(f"判定表里有不存在的空号: {extra[:3]}")
    for b in bad:
        print(f"[阻断] {b}", file=sys.stderr)
    n_unc = sum(1 for r in data.values() if r.get("verdict") == "uncertain")
    print(f"{len(blocks)} 块，未决 {len(bad)}，存疑 {n_unc}")
    return 2 if bad else 0


def merge_parts(run_dir: Path, student: str, page: int, blocks: list[dict]) -> int:
    """把按区段分开核对的判定表合成一张页级判定表。

    一块一张卡时，一页二十几块交给一个 subagent 读很慢；按区段拆成几个批次并行，
    每批一个空上下文 subagent、写自己那份判定表，最后在这里合并。
    """
    parts = sorted((run_dir / "work" / "cards").glob(f"{student}-p{page}-*-verdict*.json"))
    parts = [p for p in parts if p.name != f"{student}-p{page}-verdict.json"]
    if not parts:
        print(f"[阻断] 没有可合并的分批判定表（{student} p{page}）", file=sys.stderr)
        return 2
    rows: dict[str, dict] = {}
    ids: list[str] = []
    for p in parts:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            print(f"[阻断] 判定表无法解析：{p.name}", file=sys.stderr)
            return 2
        ver = d.get("verifier") or {}
        if ver.get("kind") == "subagent" and ver.get("id"):
            ids.append(str(ver["id"]))
        for r in d.get("blanks", []):
            rows.setdefault(r["id"], r)
    merged = {"verifier": {"kind": "subagent", "context": "empty",
                           "id": ";".join(dict.fromkeys(ids)) or "unknown",
                           "parts": [p.name for p in parts]},
              "student": student, "page": page,
              "blanks": [rows.get(b["id"], {"id": b["id"], "candidate": "", "verdict": "",
                                            "corrected": "", "note": "缺该块判定"})
                         for b in blocks]}
    out = run_dir / "work" / "cards" / f"{student}-p{page}-verdict.json"
    out.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    log(run_dir, f"[cards] {student} p{page}: 合并 {len(parts)} 份分批判定 -> {out.name}")
    print(f"合并 {len(parts)} 份 -> {out}")
    return check(out, blocks)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch")
    ap.add_argument("--student", required=True)
    ap.add_argument("--page", type=int, required=True)
    ap.add_argument("--max-side", type=int, default=MAX_SIDE)
    ap.add_argument("--pad", type=int, default=24, help="裁卡时四周多留的像素；切边会把涂改符切掉，核对者只能判存疑")
    ap.add_argument("--section", help="只出这一区段的卡与判定表（并行核对时按区段分批）")
    ap.add_argument("--merge", action="store_true", help="把分批判定表合成页级判定表并校验")
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()

    run_dir = find_batch_dir(args.batch)
    blocks, src = load_blocks(run_dir, args.student, args.page)
    if args.section:
        blocks = [b for b in blocks if (b.get("section") or "") == args.section]
    suffix = f"-{args.section}" if args.section else ""
    vpath = run_dir / "work" / "cards" / f"{args.student}-p{args.page}{suffix}-verdict.json"
    if args.merge:
        return merge_parts(run_dir, args.student, args.page, blocks)
    if args.check:
        return check(vpath, blocks)
    index = build_cards(args.student, args.page, blocks, src, run_dir / "work" / "cards",
                        args.max_side, args.pad)
    ipath = run_dir / "work" / "cards" / f"{args.student}-p{args.page}{suffix}-cards.json"
    ipath.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    write_template(vpath, index)
    log(run_dir, f"[cards] {args.student} p{args.page}{suffix}: {len(blocks)} 块 -> 每块一张卡"
                 f"（长边 {args.max_side}）")
    print(f"卡片索引：{ipath}（{len(index['cards'])} 张，长边 {args.max_side}）")
    print(f"判定表：{vpath}")
    print("把这些卡与索引交给一个空上下文 subagent，按 prompts/02b-verify-cards.md 填判定表；"
          "主链路不要自己填。填完跑 --check 或 --merge。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
