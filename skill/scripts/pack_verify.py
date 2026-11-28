"""全局校验汇总：把区段转录的 flag 与主链路裁决写成 verify XML。

定位：`02-recognition.md` 第三步。区段 subagent 只读一次并给出块级判定，主链路做
整页叠框回看后，用本脚本把「哪些块有疑虑、怎么裁的」落成 `verify/page<N>.xml`。

用法：
  python pack_verify.py --batch 工作区/批次/<卷面标识> --student <姓名> --page 1 \
      [--decisions work/decisions-<学生>-p<页>.json]

decisions 可选，形如：
  {"3(1)": {"decision": "resolved", "reason": "回看小图，作答完整，未串行"},
   "19(3)②": {"decision": "recheck-crop", "reason": "右侧括号贴边，已扩格子重裁"}}

判定规则：
  1. 转录该块无 flag、且 decisions 无记录  -> consistent=true,  consistent。
  2. 有 flag                               -> consistent=false, 待裁决。
  3. 有 decisions 记录                      -> consistent=false，按记录写 decision/reason。
  4. refine 里有、转录里没有的空            -> kind=missing, decision=recheck-crop。
退出码：0 表示没有未决块；2 表示仍有 needs-human / recheck-crop。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree  # noqa: E402

from common import find_batch_dir, log  # noqa: E402

KIND_OF_FLAG = {"missing": "missing", "cut": "structure", "ambiguous": "char"}


def paper_order(run_dir: Path) -> tuple[list[str], dict[str, str]]:
    path = run_dir / "01-paper" / "paper.xml"
    order: list[str] = []
    if not path.exists():
        return order, {}
    root = etree.parse(str(path)).getroot()
    for q in root.findall("items/question"):
        for b in q.findall("blank"):
            order.append(b.get("id"))
    return order, {}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch")
    ap.add_argument("--student", required=True)
    ap.add_argument("--page", type=int, required=True)
    ap.add_argument("--decisions")
    args = ap.parse_args()
    run_dir = find_batch_dir(args.batch)

    decisions: dict[str, dict] = {}
    if args.decisions:
        dp = Path(args.decisions)
        if not dp.is_absolute():
            dp = run_dir / args.decisions if (run_dir / args.decisions).exists() else dp
        decisions = json.loads(dp.read_text(encoding="utf-8-sig"))

    d = run_dir / "02-scan" / args.student
    block_of: dict[str, str] = {}
    for rp in sorted(d.glob("refine-part-*.xml")):
        rroot = etree.parse(str(rp)).getroot()
        if int((rroot.find("meta").get("page")) or 0) != args.page:
            continue
        for it in rroot.findall("items/item"):
            if it.get("blank"):
                block_of[it.get("blank")] = it.get("id")

    blocks: list[dict] = []
    for tp in sorted(d.glob("transcribe-section-*.xml")):
        root = etree.parse(str(tp)).getroot()
        meta = root.find("meta")
        if int(meta.get("page") or 0) != args.page:
            continue
        for it in root.findall("items/item"):
            text_el = it.find("text")
            flags = [{"kind": f.get("kind"), "span": f.get("span"), "note": f.text or ""}
                     for f in it.findall("flag")]
            blank = it.get("blank") or it.get("id")
            blocks.append({
                "blank": blank,
                "block": block_of.get(blank, it.get("id")),
                "text": text_el.text or "",
                "empty": text_el.get("empty") == "true",
                "flags": flags,
            })

    order, _ = paper_order(run_dir)
    idx = {b: i for i, b in enumerate(order)}
    blocks.sort(key=lambda b: idx.get(b["blank"], 10 ** 6))

    seen = {b["blank"] for b in blocks}
    for rp in sorted(d.glob(f"refine-part-*.xml")):
        root = etree.parse(str(rp)).getroot()
        meta = root.find("meta")
        if int(meta.get("page") or 0) != args.page:
            continue
        for it in root.findall("items/item"):
            blank = it.get("blank")
            if blank and blank not in seen:
                blocks.append({"blank": blank, "block": it.get("id"), "text": "", "empty": True,
                               "flags": [{"kind": "missing", "span": "", "note": "转录缺该空"}]})
                seen.add(blank)

    root = etree.Element("result", schema="verify", version="1")
    consistent_n = 0
    unresolved = []
    items = etree.SubElement(root, "items")
    for b in blocks:
        blank = b["blank"]
        block_id = b.get("block") or blank
        dec = decisions.get(blank)
        flagged = bool(b["flags"]) or bool(dec)
        if not flagged:
            consistent_n += 1
            item = etree.SubElement(items, "item", id=block_id, consistent="true", kind="char")
            t = etree.SubElement(item, "text")
            t.set("pass", "1")
            if b["empty"]:
                t.set("empty", "true")
            t.text = b["text"]
            etree.SubElement(item, "decision").text = "consistent"
            etree.SubElement(item, "reason").text = "区段转录与此块小图一致，整页叠框回看无切边"
            continue
        kind = "char"
        if b["flags"]:
            kind = KIND_OF_FLAG.get(b["flags"][0]["kind"] or "", "char")
        item = etree.SubElement(items, "item", id=block_id, consistent="false", kind=kind)
        t = etree.SubElement(item, "text")
        t.set("pass", "1")
        if b["empty"]:
            t.set("empty", "true")
        t.text = b["text"]
        if dec:
            decision = dec.get("decision", "needs-human")
            reason = dec.get("reason", "")
        elif b["flags"] and all((f["kind"] or "") == "missing" for f in b["flags"]):
            decision = "recheck-crop"
            reason = "；".join(f["note"] for f in b["flags"])
        else:
            decision = "needs-human"
            reason = "；".join(f"{f['kind']}: {f['note'] or f['span']}" for f in b["flags"])
        etree.SubElement(item, "decision").text = decision
        etree.SubElement(item, "reason").text = reason
        if decision in ("needs-human", "recheck-crop"):
            unresolved.append(f"{blank}:{decision}")

    total = max(1, len(blocks))
    pct = 100.0 * consistent_n / total
    pass2 = False
    bj = d / f"layout-p{args.page}" / "blanks.json"
    if bj.exists():
        try:
            pass2 = bool(json.loads(bj.read_text(encoding="utf-8")).get("pass2_compared"))
        except Exception:  # noqa: BLE001
            pass2 = False
    meta = etree.Element("meta", attrib={
        "page": str(args.page), "student": args.student, "pass": "1",
        "compared": "pass1-vs-pass2" if pass2 else "pass1-only",
        "consistent": f"{pct:.1f}"})
    root.insert(0, meta)
    notes = etree.SubElement(root, "notes")
    etree.SubElement(notes, "note").text = (
        f"共 {len(blocks)} 块：直接一致 {consistent_n}，待裁决 {len(blocks) - consistent_n}，"
        f"其中未决 {len(unresolved)}")
    if unresolved:
        for u in unresolved:
            etree.SubElement(notes, "note").text = f"未决：{u}"

    out = d / "verify" / f"page{args.page}.xml"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(etree.tostring(root, pretty_print=True, encoding="UTF-8", xml_declaration=True))
    log(run_dir, f"[verify] {args.student} p{args.page}: {len(blocks)} 块, "
                 f"直接一致 {consistent_n} ({pct:.1f}%), 未决 {len(unresolved)}")
    print(f"{args.student} p{args.page}: {len(blocks)} 块，直接一致 {consistent_n} "
          f"({pct:.1f}%)，未决 {len(unresolved)}")
    for u in unresolved:
        print(f"  [未决] {u}")
    return 0 if not unresolved else 2


if __name__ == "__main__":
    raise SystemExit(main())
