"""合并区段产物：coarse-part-*.xml / refine-part-*.xml -> coarse-pN / refine-pN。

用法：
  python merge_parts.py --batch 工作区/批次/<卷面标识> --student <姓名> --page 1
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree  # noqa: E402

from common import find_batch_dir  # noqa: E402


def merge(run_dir: Path, student: str, page: int, prefix: str, schema: str) -> int:
    out_dir = run_dir / "02-scan" / student
    parts = sorted(out_dir.glob(f"{prefix}-part-*.xml"))
    whole = out_dir / f"{prefix}-p{page}.xml"
    if not parts and not whole.exists():
        return 0
    source = ""
    items = []
    notes = []
    for p in parts:
        root = etree.parse(str(p)).getroot()
        meta = root.find("meta")
        try:
            part_page = int(meta.get("page") or 0)
        except Exception:  # noqa: BLE001
            part_page = 0
        if part_page and part_page != page:
            continue
        source = source or (meta.get("source") or "")
        items += root.findall("items/item")
        notes += root.findall("notes/note")
    if whole.exists():
        root = etree.parse(str(whole)).getroot()
        meta = root.find("meta")
        source = source or (meta.get("source") or "")
        items += root.findall("items/item")
        notes += root.findall("notes/note")
    out = etree.Element("result", schema=schema, version="1")
    etree.SubElement(out, "meta", page=str(page), source=source, student=student)
    box = etree.SubElement(out, "items")
    seen = set()
    for it in items:
        key = it.get("blank") or it.get("id")
        if key in seen:
            continue
        seen.add(key)
        box.append(it)
    items = box.findall("item")
    nt = etree.SubElement(out, "notes")
    for n in notes:
        nt.append(n)
    whole.write_bytes(etree.tostring(out, pretty_print=True, encoding="UTF-8", xml_declaration=True))
    print(f"{whole}  {len(items)} 块")
    return len(items)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch")
    ap.add_argument("--student", required=True)
    ap.add_argument("--page", type=int, required=True)
    args = ap.parse_args()
    run = find_batch_dir(args.batch)
    merge(run, args.student, args.page, "coarse", "coarse_partition")
    merge(run, args.student, args.page, "refine", "refine")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
