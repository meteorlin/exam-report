"""清单式读数落库：只收 id/text/empty/flags，校验覆盖、比两遍、对齐 OCR。

模型不写坐标；本脚本也不从模型取坐标。空号清单由 `page_blocks.py` 从
`paper.xml` 与 OCR 标签生成；两遍读数只比文本，框由题块裁图固定。

用法：

```bash
python skill/scripts/read_store.py --batch 工作区/批次/<卷面标识> --student <学生> --page 1 \
  --read work/read-<学生>-p1.json --read2 work/read-<学生>-p1-pass2.json \
  --checklist 02-scan/<学生>/blocks-p1/checklist-p1.json
```

产出：`02-scan/<学生>/read-p1.json`、`coverage-p1.json`、`parts.json`、
`transcribe-section-*.xml`、`verify/page1.xml`。
退出码：0 通过；2 覆盖不全、重复、坐标字段或需人工裁决。
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import find_batch_dir, log, norm_text  # noqa: E402

ALLOWED = {"id", "text", "empty", "flags", "confidence", "note"}
FORBIDDEN = {"bbox", "grid", "span", "span_x", "bands", "box", "polygon", "coords", "x", "y"}


def load_items(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    items = data.get("items") or data.get("blanks") or []
    if not isinstance(items, list):
        raise SystemExit(f"{path}: items 必须是列表")
    return items


def check_shape(items: list[dict], path: Path) -> list[str]:
    errors = []
    seen = set()
    for it in items:
        if not isinstance(it, dict):
            errors.append(f"{path.name}: 非对象条目")
            continue
        keys = set(it)
        bad = keys & FORBIDDEN
        if bad:
            errors.append(f"{path.name}: {it.get('id')} 含坐标字段 {sorted(bad)}")
        extra = keys - ALLOWED - FORBIDDEN
        if extra:
            errors.append(f"{path.name}: {it.get('id')} 含未知字段 {sorted(extra)}")
        bid = str(it.get("id") or "").strip()
        if not bid:
            errors.append(f"{path.name}: 有空 id")
            continue
        if bid in seen:
            errors.append(f"{path.name}: 重复空号 {bid}")
        seen.add(bid)
    return errors


def by_id(items: list[dict]) -> dict[str, dict]:
    out = {}
    for it in items:
        bid = str(it.get("id") or "").strip()
        if bid:
            out[bid] = it
    return out


def is_empty(it: dict) -> bool:
    return bool(it.get("empty")) or not str(it.get("text") or "").strip()


def write_transcribe(path: Path, student: str, page: int, section: str,
                     rows: list[dict]) -> None:
    root = etree.Element("result", schema="transcribe", version="1")
    meta = etree.SubElement(root, "meta", page=str(page), student=student, **{"pass": "1"})
    items = etree.SubElement(root, "items")
    for r in rows:
        it = etree.SubElement(items, "item", id=r["id"], blank=r["id"])
        t = etree.SubElement(it, "text")
        if r["empty"]:
            t.set("empty", "true")
        else:
            t.text = r["text"]
        for flag in r["flags"]:
            if flag != "ambiguous":
                continue
            etree.SubElement(it, "flag", kind="ambiguous").text = "两遍读数不一致"
    notes = etree.SubElement(root, "notes")
    etree.SubElement(notes, "note").text = "清单式读数落库；框由题块裁图固定，模型未提供坐标。"
    path.write_bytes(etree.tostring(root, pretty_print=True, encoding="UTF-8",
                                    xml_declaration=True))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch", default="", help="批次目录或批次名；不给就用工作区里唯一的批次")
    ap.add_argument("--student", required=True)
    ap.add_argument("--page", type=int, required=True)
    ap.add_argument("--read", required=True)
    ap.add_argument("--read2", required=True)
    ap.add_argument("--checklist", required=True)
    ap.add_argument("--blocks", help="page_blocks 的输出目录，默认取 checklist 所在目录")
    ap.add_argument("--allow-unresolved", action="store_true")
    ap.add_argument("--respect-adjudication", action="store_true",
                    help="沿用 verify/pageN.xml 里已裁决（decision=resolved）的空："
                         "它们不再计入待复核，文本取上一轮落库（裁决后）的 read-pN.json，"
                         "这样裁决之后再跑一次本脚本仍能退出码 0，不必用 --allow-unresolved 绕闸门")
    args = ap.parse_args()

    run_dir = find_batch_dir(args.batch)
    read1 = Path(args.read)
    read2 = Path(args.read2)
    for p in (read1, read2):
        if not p.is_absolute():
            p = run_dir / p
        if not p.is_file():
            raise SystemExit(f"读数不存在: {p}")
    read1 = read1 if read1.is_absolute() else run_dir / read1
    read2 = read2 if read2.is_absolute() else run_dir / read2

    chk_path = Path(args.checklist)
    if not chk_path.is_absolute():
        chk_path = run_dir / chk_path
    chk = json.loads(chk_path.read_text(encoding="utf-8"))
    items_chk = chk.get("items") or []
    block_dir = Path(args.blocks) if args.blocks else chk_path.parent
    if not block_dir.is_absolute():
        block_dir = run_dir / block_dir

    i1, i2 = load_items(read1), load_items(read2)
    errors = check_shape(i1, read1) + check_shape(i2, read2)
    m1, m2 = by_id(i1), by_id(i2)
    want = {it["id"] for it in items_chk}
    for name, got in (("pass1", set(m1)), ("pass2", set(m2))):
        miss = sorted(want - got)
        extra = sorted(got - want)
        if miss:
            errors.append(f"{name}: 缺 {len(miss)} 个空号 {miss[:6]}")
        if extra:
            errors.append(f"{name}: 多 {len(extra)} 个空号 {extra[:6]}")

    merged = []
    needs_human = []
    ocr_diff = []
    ocr_flags = []
    out_dir_early = run_dir / "02-scan" / args.student
    # 上一轮裁决过的空：verify 里 decision=resolved，文本以裁决后落库的 read-pN.json 为准
    adjudicated: dict[str, str] = {}
    old_resolved: dict[str, etree._Element] = {}
    if args.respect_adjudication:
        vp = out_dir_early / "verify" / f"page{args.page}.xml"
        rp = out_dir_early / f"read-p{args.page}.json"
        resolved_ids: set[str] = set()
        if vp.is_file():
            try:
                vroot = etree.parse(str(vp)).getroot()
                for nit in vroot.findall("items/item"):
                    if (nit.findtext("decision") or "").strip() == "resolved":
                        resolved_ids.add(nit.get("id"))
                        old_resolved[nit.get("id")] = nit
            except Exception:  # noqa: BLE001
                resolved_ids = set()
                old_resolved = {}
        if resolved_ids and rp.is_file():
            try:
                for x in (json.loads(rp.read_text(encoding="utf-8")).get("items") or []):
                    if x.get("id") in resolved_ids:
                        adjudicated[x["id"]] = str(x.get("text") or "")
            except Exception:  # noqa: BLE001
                adjudicated = {}
    for it in items_chk:
        bid = it["id"]
        a, b = m1.get(bid), m2.get(bid)
        if a is None or b is None:
            continue
        ea, eb = is_empty(a), is_empty(b)
        ta, tb = str(a.get("text") or "").strip(), str(b.get("text") or "").strip()
        flags = []
        if ea and eb:
            text, empty = "", True
        elif ea != eb:
            text, empty = (tb if ea else ta), False
            flags.append("ambiguous")
            needs_human.append(bid)
        elif norm_text(ta) == norm_text(tb):
            text, empty = ta, False
        else:
            text, empty = ta, False
            flags.append("ambiguous")
            needs_human.append(bid)

        # 已裁决的空：沿用裁决后的文本，不再计入待复核（答复核由 verify 的 resolved 记录承担）
        if bid in adjudicated:
            text = adjudicated[bid]
            empty = not text.strip()
            flags = [f for f in flags if f not in ("ambiguous",)]
            if bid in needs_human:
                needs_human.remove(bid)

        # 画图空：空文本是正常的，不进“需复核”；OCR 也不参与。
        kind = str(it.get("kind") or "")
        if kind in ("drawing", "draw"):
            flags.append("drawing")
            if bid in needs_human:
                needs_human.remove(bid)
            merged.append({"id": bid, "text": text, "empty": empty,
                           "flags": sorted(set(flags)),
                           "note": str(it.get("note") or "").strip(),
                           "question": it.get("question") or "",
                           "sub": it.get("sub"), "kind": kind,
                           "block_key": it.get("block_key") or ""})
            continue

        # OCR 候选交叉。OCR 只做提示，不改写模型读数。
        ocr_text = str(it.get("ocr_text") or "").strip()
        if it.get("label_found"):
            if empty and ocr_text:
                flags.append("ocr-filled")
                ocr_flags.append(f"{bid}: OCR 有候选「{ocr_text}」，模型读空")
            elif text and not ocr_text:
                flags.append("ocr-empty")
                ocr_flags.append(f"{bid}: 模型有文本，OCR 标签行为空")
            elif text and ocr_text and norm_text(text) != norm_text(ocr_text):
                flags.append("ocr-diff")
                ocr_diff.append(f"{bid}: 模型「{text}」 / OCR「{ocr_text}」")
        merged.append({"id": bid, "text": text, "empty": empty,
                       "flags": sorted(set(flags)),
                       "question": it.get("question") or "",
                       "sub": it.get("sub"), "kind": kind,
                       "block_key": it.get("block_key") or ""})

    # 输出规范读数
    out_dir = run_dir / "02-scan" / args.student
    out_dir.mkdir(parents=True, exist_ok=True)
    canonical = {
        "student": args.student,
        "page": args.page,
        "source": "pass1+pass2",
        "items": [{"id": x["id"], "text": x["text"], "empty": x["empty"],
                   "flags": x["flags"]} for x in merged],
    }
    (out_dir / f"read-p{args.page}.json").write_text(
        json.dumps(canonical, ensure_ascii=False, indent=2), encoding="utf-8")

    # 逐空截图：所有空共用题块裁图；P0 不追求逐空框。多页共用一份 parts.json，按页合并。
    parts_path = out_dir / "parts.json"
    parts = {}
    if parts_path.is_file():
        try:
            parts = json.loads(parts_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            parts = {}
    for x in merged:
        key = x.get("block_key") or ("choice" if x.get("kind") == "choice" else f"q{x.get('question')}")
        rel = (block_dir / "blocks" / f"{key}.png").relative_to(run_dir).as_posix()
        parts[x["id"]] = rel
    parts_path.write_text(json.dumps(parts, ensure_ascii=False, indent=2), encoding="utf-8")

    # 区段转录，兼容 03/05 的既有读取
    sections: dict[str, list[dict]] = {}
    for x in merged:
        sections.setdefault(x["question"] or "choice", []).append(x)
    for sec, rows in sections.items():
        write_transcribe(out_dir / f"transcribe-section-{sec}.xml", args.student,
                         args.page, sec, rows)

    # verify：两遍逐空对照，给 score/pack_verify 一个兼容记录
    vroot = etree.Element("result", schema="verify", version="1")
    vitems = etree.SubElement(vroot, "items")
    bad_count = 0
    for x in merged:
        bid = x["id"]
        if bid in old_resolved:
            # 已裁决的空：原样沿用上一轮 verify 条目（含两遍文本、reason 与裁图）
            vitems.append(copy.deepcopy(old_resolved[bid]))
            bad_count += 1
            continue
        a, b = m1[bid], m2[bid]
        same = x["id"] not in needs_human
        if not same:
            bad_count += 1
        it = etree.SubElement(vitems, "item", id=bid, consistent="true" if same else "false",
                              kind="char")
        ta = etree.SubElement(it, "text", **{"pass": "1"})
        if is_empty(a):
            ta.set("empty", "true")
        else:
            ta.text = str(a.get("text") or "")
        if not same:
            tb = etree.SubElement(it, "text", **{"pass": "2"})
            if is_empty(b):
                tb.set("empty", "true")
            else:
                tb.text = str(b.get("text") or "")
        decision = etree.SubElement(it, "decision")
        decision.text = "consistent" if same else "needs-human"
        reason = etree.SubElement(it, "reason")
        reason.text = "两遍文本一致" if same else "两遍文本不一致，需复核"
    consistent = 100.0 * (len(merged) - bad_count) / max(1, len(merged))
    vroot.insert(0, etree.Element("meta", page=str(args.page), student=args.student,
                                  **{"pass": "1", "compared": "pass1-vs-pass2",
                                     "consistent": f"{consistent:.1f}"}))
    vnotes = etree.SubElement(vroot, "notes")
    etree.SubElement(vnotes, "note").text = "清单式读数的两遍文本对照；不含坐标。"
    vdir = out_dir / "verify"
    vdir.mkdir(parents=True, exist_ok=True)
    (vdir / f"page{args.page}.xml").write_bytes(
        etree.tostring(vroot, pretty_print=True, encoding="UTF-8", xml_declaration=True))

    cross = chk.get("crosscheck") or {}
    coverage = {
        "page": args.page, "student": args.student,
        "checklist": len(want), "read": len(merged),
        "errors": errors, "needs_human": needs_human,
        "adjudicated": sorted(adjudicated),
        "ocr_flags": ocr_flags, "ocr_diff": ocr_diff,
        "layout_crosscheck": cross,
        "ok": not errors and (args.allow_unresolved or not needs_human)
              and cross.get("ok") is True,
    }
    (out_dir / f"coverage-p{args.page}.json").write_text(
        json.dumps(coverage, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[read_store] 清单 {len(want)}，读数 {len(merged)}，"
          f"需复核 {len(needs_human)}，OCR 分歧 {len(ocr_diff)}")
    for e in errors[:8]:
        print(f"  [错误] {e}")
    for x in ocr_flags[:6]:
        print(f"  [OCR] {x}")
    if errors:
        return 2
    if needs_human and not args.allow_unresolved:
        print("  [需复核] " + "、".join(needs_human[:12]))
        return 2
    if cross.get("ok") is not True:
        print(f"  [Layout] 交叉未通过：{cross}")
        return 2
    log(run_dir, f"[read_store] {args.student} p{args.page} 落库 {len(merged)} 空")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
