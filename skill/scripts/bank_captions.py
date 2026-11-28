# -*- coding: utf-8 -*-
"""题库配图的 caption：列出缺 caption 的图（带上下文），并把模型写的 caption 写回。

`bank_check.py` 会拦「图没有 caption」；caption 由模型看图+题面写，不由脚本猜。

用法：
  # 1) 列出待写 caption 的图，附题号/题干/文件名，供模型写
  python skill/scripts/bank_captions.py --bank 工作区/题库 --list work/caption-todo.txt
  # 2) 模型写出 captions.json（{"2023": {"figures/q3-1.png": "装置图：……"}}）后写回
  python skill/scripts/bank_captions.py --bank 工作区/题库 --apply captions.json
"""
from __future__ import annotations
import sys

import argparse
import json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree

import workspace as ws


def refs_of(paper: Path) -> list[tuple[str, str, str]]:
    """返回 [(题号, 文件名, 上下文)]。"""
    root = etree.parse(str(paper)).getroot()
    out = []
    for q in root.findall("items/question"):
        ctx = (q.findtext("stem") or "")[:80]
        for group in [q.get("figure") or ""] + [b.get("figure") or "" for b in q.findall("blank")]:
            for f in [x.strip() for x in group.split(";") if x.strip()]:
                out.append((q.get("no"), f, ctx))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bank", default="", help="题库目录，默认 工作区/题库")
    ap.add_argument("--list", dest="list_path", default="")
    ap.add_argument("--apply", dest="apply_path", default="")
    args = ap.parse_args()
    bank = ws.resolve_bank(args.bank or None)
    if bank is None:
        raise SystemExit(f"题库目录不存在，用 --bank 指定（默认 工作区/题库）：{args.bank or ws.bank_dir()}")

    if args.apply_path:
        data = json.loads(Path(args.apply_path).read_text(encoding="utf-8"))
        n = 0
        for year, caps in data.items():
            manifest = bank / year / "figures.json"
            if not manifest.is_file():
                print(f"[跳过] {year}: 没有 figures.json")
                continue
            obj = json.loads(manifest.read_text(encoding="utf-8"))
            for rec in obj.get("figures", []):
                cap = (caps.get(rec.get("file")) or "").strip()
                if cap:
                    rec["caption"] = cap
                    n += 1
            manifest.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"写入 caption {n} 条")
        return 0

    lines = []
    for paper in sorted(bank.glob("*/paper.xml")):
        year = paper.parent.name
        manifest = paper.parent / "figures.json"
        recs = {}
        if manifest.is_file():
            obj = json.loads(manifest.read_text(encoding="utf-8"))
            recs = {r.get("file"): r for r in obj.get("figures", [])}
        for qno, f, ctx in refs_of(paper):
            if not (recs.get(f) or {}).get("caption", "").strip():
                lines.append(f"{year}\tQ{qno}\t{f}\t{ctx}")
    text = "\n".join(lines) + ("\n" if lines else "")
    if args.list_path:
        Path(args.list_path).parent.mkdir(parents=True, exist_ok=True)
        Path(args.list_path).write_text(text, encoding="utf-8")
        print(f"待写 caption {len(lines)} 张 -> {args.list_path}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
