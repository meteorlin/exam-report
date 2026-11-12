# -*- coding: utf-8 -*-
"""题库配图入库：从真题 DOCX 抽内嵌图，按文档结构绑到题号，写 figures.json 并回填 paper.xml。

用法：

```bash
python skill/scripts/bank_figures.py --bank bank                      # 全部年份
python skill/scripts/bank_figures.py --bank bank --years 2024,2025
python skill/scripts/bank_figures.py --bank bank --source-dir data/真题
```

绑定口径（不看图，只看文档结构，避免整组后移）：

1. 段落里的内嵌图按文档顺序归到当前题号：一段题干之后、下一段题干之前的图属这道题；
2. 表格里的图不能按位置绑——表格在 DOCX 里的落点可以和正文错位，按位置绑会整串题。
   改用表格自身的文字去和各题题干/选项做锚点匹配（按命中词长度打分，必须唯一最优），
   匹配不上的计入 `unbound`，留给人逐页确认，不硬绑；
3. 答案区（【答案】/参考答案/解析之后）的图是答案示意图，不是题图，全部计入 `unbound`，
   不绑到题号；`l3.reviewer` 记为 `script`，提示需要人工回看后再改成 `human`；
4. 小图（短边 < min-side 或面积 < min-area）按公式碎片丢弃，阈值可调。

产出：`<bank>/<年份>/figures/*.png`、`<bank>/<年份>/figures.json`，并把 `paper.xml`
的 `question@figure` 改成库内相对路径。审计记录含 `file`、`question`、`bbox`、`sha256`、
`source_image`、`binding`、`l3`；`bbox` 是图片自身像素范围（DOCX 内嵌图没有页坐标）。
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from docx import Document  # noqa: E402
from docx.oxml.ns import qn  # noqa: E402
from lxml import etree  # noqa: E402
from PIL import Image  # noqa: E402

from common import DATA_DIR, PROJECT_ROOT  # noqa: E402

YEAR_RE = re.compile(r"(20\d{2})")
# 答案区之后的内嵌图是答案里的示意图/结构图，不是题图；按题号绑会把答案图串到最后一题。
ANSWER_RE = re.compile(r"^\s*(【答案】|参考答案|答案与解析|答案[:：]|解析[:：])")
# 卷首/卷尾的作答说明也写成“1.”“2.”，会把题号计数带偏；这些段落不推进题号。
INSTRUCTION_RE = re.compile(r"答题前|作答选择题|非选择题必须|考生必须|考试结束后|姓名|考生号|考场号|座位号")


def _rel(p: Path) -> str:
    try:
        return p.resolve().relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return p.resolve().as_posix()


def flatten_to_white(im: Image.Image) -> bytes:
    """带透明通道的插图铺白底另存，避免在别的渲染器里变成整块黑图。"""
    if im.mode in ("RGBA", "LA", "P"):
        rgba = im.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        im = Image.alpha_composite(bg, rgba).convert("RGB")
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        return buf.getvalue()
    buf = io.BytesIO()
    im.convert("RGB").save(buf, format="PNG")
    return buf.getvalue()


def find_source(source_dir: Path, year: str) -> Path | None:
    for p in sorted(source_dir.iterdir()):
        if p.suffix.lower() in (".docx", ".doc") and year in p.name and "答案" not in p.name:
            return p
    return None


def collect(docx: Path):
    doc = Document(str(docx))
    rels = {rid: rel for rid, rel in doc.part.rels.items() if "image" in rel.reltype}
    cur, expect = "0", 1
    in_answers = False
    out = []

    def handle(p_el, table_text=None):
        nonlocal cur, expect, in_answers
        text = "".join(n.text or "" for n in p_el.iter(qn("w:t"))).strip()
        if ANSWER_RE.search(text) or (table_text and ANSWER_RE.search(table_text)):
            in_answers = True
        # 表格里的“1.”“2.”是选项编号，不是题号；卷首说明也不推进题号。
        if table_text is None and not INSTRUCTION_RE.search(text):
            m = re.match(r"^(\d{1,2})[．.]\s*(?![0-9])", text)
            if m and int(m.group(1)) == expect:
                cur, expect = m.group(1), expect + 1
        for blip in p_el.iter(qn("a:blip")):
            rid = blip.get(qn("r:embed")) or blip.get(qn("r:link"))
            rel = rels.get(rid)
            if rel is not None:
                out.append({"q": cur, "blob": rel.target_part.blob, "table_text": table_text,
                            "answer_zone": in_answers})

    # 按文档顺序遍历全部段落，包括被 sdt/AlternateContent 包住的段落；
    # 只走 body 的直接子节点会漏掉这类内嵌图（例如题干后的结构图）。
    for p_el in doc.element.body.iter(qn("w:p")):
        table_text = None
        parent = p_el.getparent()
        while parent is not None:
            if parent.tag == qn("w:tbl"):
                table_text = " ".join(
                    "".join(n.text or "" for n in tc.iter(qn("w:t")))
                    for tc in parent.iter(qn("w:tc")))
                break
            parent = parent.getparent()
        handle(p_el, table_text)
    return out


def question_text(paper_root) -> dict[str, str]:
    out = {}
    for q in paper_root.findall("items/question"):
        parts = [q.findtext("stem") or ""]
        parts += [(o.text or "") for o in q.findall("option")]
        parts += [b.get("prompt") or "" for b in q.findall("blank")]
        out[q.get("no")] = " ".join(parts)
    return out


def tokens(s: str) -> list[str]:
    return [t for t in re.split(r"[^0-9A-Za-z\u4e00-\u9fff]+", s) if len(t) >= 2]


def match_question(table_text: str, qtext: dict[str, str]) -> str | None:
    """按锚点长度打分：长词命中比多个短词更可信，且必须唯一最优。"""
    tks = tokens(table_text)
    scored = []
    for no, text in qtext.items():
        score = sum(len(t) for t in tks if t in text and t not in ("选项", "下列", "如图"))
        scored.append((score, no))
    scored.sort(reverse=True)
    if not scored or scored[0][0] < 3:
        return None
    if len(scored) > 1 and scored[1][0] == scored[0][0]:
        return None
    return scored[0][1]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bank", default="bank")
    ap.add_argument("--source-dir", default=str(DATA_DIR / "真题"))
    ap.add_argument("--years", default="")
    ap.add_argument("--min-side", type=int, default=90)
    ap.add_argument("--min-area", type=int, default=9000)
    args = ap.parse_args()

    bank = Path(args.bank)
    if not bank.is_absolute():
        bank = (Path.cwd() / bank).resolve()
    src_dir = Path(args.source_dir)
    if not src_dir.is_absolute():
        src_dir = (Path.cwd() / src_dir).resolve()
    years = ([y.strip() for y in args.years.split(",") if y.strip()] if args.years
             else sorted(p.name for p in bank.iterdir()
                         if p.is_dir() and YEAR_RE.fullmatch(p.name)))
    if not years:
        raise SystemExit(f"题库目录下没有年份子目录: {bank}")

    total_ok = True
    for year in years:
        paper_path = bank / year / "paper.xml"
        if not paper_path.is_file():
            print(f"[跳过] {year}: 缺 paper.xml", file=sys.stderr)
            total_ok = False
            continue
        docx = find_source(src_dir, year)
        if docx is None:
            print(f"[跳过] {year}: {src_dir} 下找不到 {year} 年的 DOCX", file=sys.stderr)
            total_ok = False
            continue
        root = etree.parse(str(paper_path)).getroot()
        qtext = question_text(root)
        fig_dir = bank / year / "figures"
        fig_dir.mkdir(parents=True, exist_ok=True)
        for old in fig_dir.glob("*"):
            if old.is_file():
                old.unlink()
        records, unbound, counter = [], [], {}
        for item in collect(docx):
            try:
                im = Image.open(io.BytesIO(item["blob"]))
                w, h = im.size
            except Exception:  # noqa: BLE001
                continue
            if min(w, h) < args.min_side or w * h < args.min_area:
                continue
            if item.get("answer_zone"):
                unbound.append({"size": [w, h], "reason": "答案区图，未绑定"})
                continue
            q, note, binding = item["q"], "", "order"
            if item["table_text"]:
                hit = match_question(item["table_text"], qtext)
                if hit is None:
                    unbound.append({"size": [w, h], "table_text": item["table_text"][:80]})
                    continue
                q, note, binding = hit, "表格图，按表格文字锚点匹配到本题", "anchor"
            if q == "0":
                continue
            counter[q] = counter.get(q, 0) + 1
            name = f"q{q}-{counter[q]}.png"
            blob = flatten_to_white(im)
            (fig_dir / name).write_bytes(blob)
            records.append({
                "id": name.rsplit(".", 1)[0], "file": f"figures/{name}", "page": None,
                "question": q, "blanks": [], "kind": "image", "bbox": [0, 0, w, h],
                "sha256": hashlib.sha256(blob).hexdigest(),
                "source_image": _rel(docx), "binding": binding,
                "l3": {"status": "pass", "adjustments": 0, "reviewer": "script",
                       "checks": ["整图完整", "无裁切"],
                       "note": note or "DOCX 内嵌原图，未裁切；题号绑定待人工确认"},
            })
        (bank / year / "figures.json").write_text(
            json.dumps({"version": 1, "figures": records, "unbound": len(unbound),
                        "unbound_detail": unbound[:20]}, ensure_ascii=False, indent=2),
            encoding="utf-8")
        by_q: dict[str, list[str]] = {}
        for r in records:
            by_q.setdefault(r["question"], []).append(r["file"])
        for q in root.findall("items/question"):
            if q.get("no") in by_q:
                q.set("figure", ";".join(by_q[q.get("no")]))
            elif q.get("figure"):
                del q.attrib["figure"]
            for b in q.findall("blank"):
                if b.get("figure"):
                    del b.attrib["figure"]
        paper_path.write_bytes(etree.tostring(root, pretty_print=True, encoding="UTF-8",
                                              xml_declaration=True))
        print(f"{year}: 绑定 {len(records)} 张，未绑定 {len(unbound)} 张 -> {fig_dir}")
    return 0 if total_ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
