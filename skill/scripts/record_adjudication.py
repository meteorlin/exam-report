# -*- coding: utf-8 -*-
"""把「两遍读数不一致」的裁决写进 verify 记录，并按逐空重算 meta@consistent。

为什么需要这一步：`read_store.py` 落库时两遍不一致的空会标 `consistent=false`、
`decision=needs-human`，`verify_pack` 见到 needs-human 就阻断。裁决结果必须有人写回
`verify/page<页>.xml`，否则一致性字段和实际条目对不上（meta 写 100、条目里却有 false）。

用法：

```bash
python skill/scripts/record_adjudication.py --batch 工作区/批次/<卷面标识> --cases cases.json
```

`cases.json` 是裁决清单，一份一页一条：

```json
[
  {"student": "某生", "page": 1, "blank": "17(5)②",
   "pass1": "第一遍读到的文本", "pass2": "第二遍读到的文本",
   "adopted": "裁决采用的文本", "evidence": "06-review/adjudication/xxx.png",
   "note": "为什么这么定"}
]
```

`adopted` 为空串表示该空确认为空答。每条裁决必须带 `evidence`（放大裁图路径），
没有图的裁决会被拒绝——裁决不能只凭印象。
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

from common import find_batch_dir  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch", default="", help="批次目录或批次名；不给就用工作区里唯一的批次")
    ap.add_argument("--cases", required=True, help="裁决清单 JSON")
    args = ap.parse_args()

    run_dir = find_batch_dir(args.batch)
    cases_path = Path(args.cases)
    if not cases_path.is_absolute() and not cases_path.is_file():
        cases_path = run_dir / cases_path
    if not cases_path.is_file():
        raise SystemExit(f"裁决清单不存在：{cases_path}")
    cases = json.loads(cases_path.read_text(encoding="utf-8"))
    if not isinstance(cases, list) or not cases:
        raise SystemExit("cases.json 必须是非空数组")

    by_page: dict[tuple[str, int], list[dict]] = {}
    for c in cases:
        for key in ("student", "page", "blank", "adopted", "evidence", "note"):
            if key not in c:
                raise SystemExit(f"裁决条目缺字段 {key}: {c}")
        ev = (c.get("evidence") or "").strip()
        if not ev or not (run_dir / ev).is_file():
            raise SystemExit(f"{c['student']} {c['blank']}: 缺裁决裁图，不能只凭印象")
        by_page.setdefault((c["student"], int(c["page"])), []).append(c)

    total = 0
    for (student, page), rows in by_page.items():
        path = run_dir / "02-scan" / student / "verify" / f"page{page}.xml"
        if not path.is_file():
            raise SystemExit(f"缺复核记录: {path}")
        tree = etree.parse(str(path))
        root = tree.getroot()
        items = root.find("items")
        by_id = {it.get("id"): it for it in items.findall("item")}
        for c in rows:
            bid = c["blank"]
            it = by_id.get(bid)
            if it is None:
                raise SystemExit(f"verify 里没有 {student} p{page} {bid}")
            # 同步裁决文本到读库与转录，保证报告卡片、提醒、判分同源
            import json as _json
            rp = run_dir / "02-scan" / student / f"read-p{page}.json"
            if rp.is_file():
                try:
                    data = _json.loads(rp.read_text(encoding="utf-8"))
                    for item in data.get("items", []):
                        if str(item.get("id")) == bid:
                            item["text"] = (c.get("adopted") or "").strip()
                            item["empty"] = not bool(item["text"].strip())
                    rp.write_text(_json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                except Exception:  # noqa: BLE001
                    pass
            for tp in sorted((run_dir / "02-scan" / student).glob("transcribe-section-*.xml")):
                try:
                    ttree = etree.parse(str(tp))
                    titems = ttree.getroot().find("items")
                    changed = False
                    for tit in titems.findall("item"):
                        if tit.get("id") != bid:
                            continue
                        flags = [(f.get("kind"), f.text) for f in tit.findall("flag")]
                        for child in list(tit):
                            tit.remove(child)
                        tel = etree.SubElement(tit, "text")
                        adopted = (c.get("adopted") or "").strip()
                        if adopted:
                            tel.text = adopted
                        else:
                            tel.set("empty", "true")
                        for kind, body in flags:
                            fel = etree.SubElement(tit, "flag")
                            if kind:
                                fel.set("kind", kind)
                            fel.text = body
                        changed = True
                    if changed:
                        tp.write_bytes(etree.tostring(ttree.getroot(), pretty_print=True,
                                                      encoding="UTF-8", xml_declaration=True))
                except Exception:  # noqa: BLE001
                    pass
            it.set("consistent", "false")
            dec = it.find("decision")
            for old in it.findall("text"):
                it.remove(old)
            pos = list(it).index(dec)
            for idx, key in ((1, "pass1"), (2, "pass2")):
                e = etree.Element("text", **{"pass": str(idx)})
                val = (c.get(key) or "").strip()
                if val:
                    e.text = val
                else:
                    e.set("empty", "true")
                it.insert(pos + idx - 1, e)
            dec.text = "resolved"
            adopted = (c.get("adopted") or "").strip() or "（空答）"
            it.find("reason").text = (
                f"已裁决采用「{adopted}」。{c['note']} 裁图 {c['evidence']}")
            total += 1
        allit = items.findall("item")
        bad = sum(1 for x in allit if x.get("consistent") == "false")
        meta = root.find("meta")
        meta.set("consistent", f"{100.0 * (len(allit) - bad) / max(1, len(allit)):.1f}")
        notes = root.find("notes")
        etree.SubElement(notes, "note").text = (
            f"meta@consistent 按逐空重算：{len(allit)} 空中 {bad} 空两遍不一致并已裁决（resolved），"
            f"剩余 {len(allit) - bad} 空一致。")
        path.write_bytes(etree.tostring(root, pretty_print=True, encoding="UTF-8",
                                         xml_declaration=True))
    print(f"写回裁决 {total} 条，涉及 {len(by_page)} 页")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
