"""两遍互检（可选）：抽检某一页时，把第二遍复读与区段转录逐块比文本，只报差异。

定位：不是必需环节。`02-recognition.md` 默认只做区段转录一遍加整页回看；
对不放心的页或块，另起一个 subagent 只看小图复读，再用本脚本比。

用法（抽检某一段）：
  python compare_passes.py --batch 工作区/批次/<卷面标识> --student <姓名> --page 1 \
      --pass1 02-scan/<姓名>/transcribe-section-<区段>.xml \
      --pass2 02-scan/<姓名>/recheck/<区段>.xml \
      --out work/verify-<区段>.xml --write

输出写到 `work/`，不覆盖 `02-scan/<姓名>/verify/page<N>.xml`（那份由 pack_verify.py 生成，
记录的是最终裁决，不用于放两遍文本）。

退出码：0 一致率 100%；1 存在差异（差异块进「需人工确认」，需裁决后再判分）。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import find_batch_dir, log, norm_text  # noqa: E402


def read_blocks(path: Path) -> dict[str, dict]:
    root = etree.parse(str(path)).getroot()
    out = {}
    for item in root.findall("items/item"):
        text_el = item.find("text")
        text = text_el.text or ""
        empty = text_el.get("empty") == "true"
        flags = [(f.get("kind"), f.get("span"), f.text or "") for f in item.findall("flag")]
        key = item.get("blank") or item.get("id")
        out[key] = {
            "text": text,
            "empty": empty,
            "flags": flags,
            "blank": item.get("blank") or key,
        }
    return out


def load_draw_blanks(run_dir: Path) -> set[str]:
    """作图空只认 paper.xml 里的 kind，不按题干关键词猜（换学科就失效）。"""
    path = run_dir / "01-paper" / "paper.xml"
    if not path.exists():
        return set()
    out = set()
    for q in etree.parse(str(path)).getroot().findall("items/question"):
        if q.get("type") == "draw":
            out.update(b.get("id") for b in q.findall("blank"))
        for b in q.findall("blank"):
            if b.get("kind") in ("draw", "drawing"):
                out.add(b.get("id"))
    return out


def draw_same(a: dict, b: dict, draw_blanks: set[str]) -> bool:
    """作图空按“两遍都非空”判，不逐字比标注文字。"""
    if a["blank"] not in draw_blanks:
        return False
    return (not a["empty"]) and (not b["empty"])


def kind_of(a: dict, b: dict) -> str:
    """差异分型只看长度与空答，不认学科符号。"""
    if a["empty"] != b["empty"]:
        return "missing"
    la, lb = len(a["text"]), len(b["text"])
    if abs(la - lb) >= 6 or max(la, lb) >= 3 * max(1, min(la, lb)):
        return "structure"
    return "char"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch")
    ap.add_argument("--student", required=True)
    ap.add_argument("--page", type=int, required=True)
    ap.add_argument("--pass1", required=True)
    ap.add_argument("--pass2", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--write", action="store_true", help="写出 verify XML（默认只打印）")
    args = ap.parse_args()

    run_dir = find_batch_dir(args.batch)
    p1 = run_dir / args.pass1
    p2 = run_dir / args.pass2
    draw_blanks = load_draw_blanks(run_dir)
    b1, b2 = read_blocks(p1), read_blocks(p2)
    # 键统一成 (是否数字, 值) 元组，避免 1 与 17(1) 混排时 int/str 比较报错
    ids = sorted(set(b1) | set(b2),
                 key=lambda x: [(0, int(t)) if t.isdigit() else (1, t)
                                for t in x.replace("-", " ").split()])

    missing = [i for i in ids if i not in b1 or i not in b2]
    diffs = []
    for i in ids:
        if i in missing:
            continue
        a, b = b1[i], b2[i]
        same = (a["empty"] == b["empty"]) and (
            (a["empty"] and b["empty"])
            or norm_text(a["text"]) == norm_text(b["text"])
            or draw_same(a, b, draw_blanks))
        if not same:
            diffs.append((i, a, b, kind_of(a, b)))

    total = max(1, len(ids))
    consistent = 100.0 * (len(ids) - len(diffs) - len(missing)) / total

    root = etree.Element("result", schema="verify", version="1")
    meta = etree.SubElement(root, "meta", page=str(args.page), student=args.student,
                            compared="pass-1", consistent=f"{consistent:.1f}")
    meta.set("pass", "2")
    items = etree.SubElement(root, "items")
    for i, a, b, kind in diffs:
        item = etree.SubElement(items, "item", id=i, consistent="false", kind=kind)
        t1 = etree.SubElement(item, "text")
        t1.set("pass", "1")
        t1.text = a["text"]
        t2 = etree.SubElement(item, "text")
        t2.set("pass", "2")
        t2.text = b["text"]
        etree.SubElement(item, "decision").text = "needs-human"
        etree.SubElement(item, "reason").text = f"两遍读法不同：pass1「{a['text'] or '空'}」/ pass2「{b['text'] or '空'}」"
    notes = etree.SubElement(root, "notes")
    etree.SubElement(notes, "note").text = (
        f"共 {len(ids)} 块，差异 {len(diffs)} 块，缺块 {len(missing)} 块，一致率 {consistent:.1f}%")
    for i in missing:
        etree.SubElement(notes, "note").text = f"缺块：{i}（两遍块清单不一致，回精裁）"

    xml = etree.tostring(root, pretty_print=True, encoding="UTF-8", xml_declaration=True)
    if args.write:
        out = run_dir / args.out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(xml)
        log(run_dir, f"[compare] {args.student} p{args.page}: {len(ids)} 块, 差异 {len(diffs)}, 一致率 {consistent:.1f}%")

    print(f"{args.student} p{args.page}: 块 {len(ids)}，差异 {len(diffs)}，缺块 {len(missing)}，一致率 {consistent:.1f}%")
    for i, a, b, kind in diffs:
        print(f"  DIFF {i} [{kind}] p1={a['text']!r} p2={b['text']!r}")
    return 0 if (not diffs and not missing) else 1


if __name__ == "__main__":
    raise SystemExit(main())
