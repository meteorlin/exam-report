"""按评论改写某条归因（cause），改完可以顺带给评论追加回复。

模型把老师的话翻成新的 cause 文本后，用它落盘；只改 analysis.xml，不碰判分。

用法：
  python set_cause.py --batch 工作区/批次/<卷面标识> --student 学生乙 --blank "17(3)" --text "新的归因…"
  python set_cause.py --batch ... --student 学生乙 --blank "17(3)" --text "…" --reply c-0007
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree  # noqa: E402

import review_store as rs  # noqa: E402
from common import find_batch_dir  # noqa: E402


def blanks_of(text: str) -> list[str]:
    raw = (text or "").replace("、", ";").replace(",", ";").replace("，", ";")
    return [x.strip() for x in raw.split(";") if x.strip()]


def save(root, path: Path, raw: bytes) -> None:
    out = etree.tostring(root, xml_declaration=True, encoding="UTF-8", pretty_print=False)
    if b"\r\n" in raw:
        out = out.replace(b"\n", b"\r\n")
    out += raw[len(raw.rstrip()):]
    path.write_bytes(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch")
    ap.add_argument("--student", required=True)
    ap.add_argument("--blank", required=True)
    ap.add_argument("--text", required=True)
    ap.add_argument("--reply", default="", help="改完给这条评论追加回复并置 addressed")
    args = ap.parse_args()

    run_dir = find_batch_dir(args.batch)
    path = run_dir / "04-analysis" / args.student / "analysis.xml"
    if not path.is_file():
        print(f"[失败] 没有这个学生的 analysis.xml：{path}", file=sys.stderr)
        return 2

    raw = path.read_bytes()
    root = etree.fromstring(raw, etree.XMLParser(remove_blank_text=False))
    target = None
    for it in root.findall("items/item"):
        if args.blank in blanks_of(it.get("blank")):
            target = it
            break
    if target is None:
        print(f"[失败] {args.student} 的 analysis.json 里没有覆盖空 {args.blank}", file=sys.stderr)
        return 2

    old = target.get("cause") or ""
    target.set("cause", args.text.strip())
    save(root, path, raw)

    # 报告卡片里的错因优先取 03-score 的 <reason>，同步改掉才不会出现“改完还是旧话”
    score_path = run_dir / "03-score" / args.student / "score.xml"
    synced = False
    if score_path.is_file():
        sraw = score_path.read_bytes()
        sroot = etree.fromstring(sraw, etree.XMLParser(remove_blank_text=False))
        for it in sroot.findall("items/item"):
            if it.get("blank") == args.blank:
                reason = it.find("reason")
                if reason is not None:
                    reason.text = args.text.strip()
                    save(sroot, score_path, sraw)
                    synced = True
                break

    print(f"[完成] {args.student} {args.blank} 归因已更新" + ("（同步了判分理由）" if synced else ""))
    print(f"       旧：{old[:60]}")
    print(f"       新：{args.text.strip()[:60]}")

    if args.reply:
        store = rs.load(run_dir)
        try:
            rs.reply(store, args.reply, "agent", "归因已重写，报告待重出。",
                     resolution={"field": "cause", "before": old, "after": args.text.strip()})
        except SystemExit as exc:
            print(exc, file=sys.stderr)
            return 2
        rs.save(run_dir, store)
        print(f"[完成] {args.reply} 已回复并置为 addressed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
